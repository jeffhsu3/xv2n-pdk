"""The overlay model and the rule table, without KLayout."""

from __future__ import annotations

import math

import pytest
from conftest import PROFILES

from xv2n import overlay, schema
from xv2n.units import fmt, on_grid, rss, snap_up


def test_units():
    assert rss(3, 4) == 5
    assert snap_up(14.18, 0.5) == 14.5
    assert snap_up(14.5, 0.5) == 14.5
    assert snap_up(12.0, 0.5) == 12.0
    assert snap_up(0.1 + 0.2, 0.1) == pytest.approx(0.3)  # float noise does not round up a grid step
    assert on_grid(311.5, 0.5) and not on_grid(311.3, 0.5)
    assert fmt(12.0) == "12" and fmt(14.5) == "14.5"


def test_reference_profile_reproduces_gt2n_literally(tech, rulesets):
    for r in rulesets["P0"].overlay_rules():
        if r.form == "delta":
            assert {r.values[c] for c in tech.corners} == {r.ref}, r.id
    table = rulesets["P0"].table("nom")
    assert table["NSEL.3"] == 15.0 and table["PSEL.3"] == 15.0
    assert table["V11.M12.EN.1"] == 12.0 and table["V12.M12.EN.1"] == 20.0
    assert table["V13.RDL.EN.1"] == 200.0 and table["BV4.BRDL.EN.1"] == 200.0


def test_enclosure_axis_follows_the_wire(rulesets):
    """GT2N's VIARULEs enclose along the wire and are borderless across it."""
    rs = rulesets["P0"]
    assert rs.get("V11.M12.EN.1").axis == "x" and rs.get("V11.M12.OV.1").axis == "y"  # M12 horizontal
    assert rs.get("V11.M11.EN.1").axis == "y" and rs.get("V11.M11.OV.1").axis == "x"  # M11 vertical
    assert rs.get("BV2.BM3.EN.1").axis == "y" and rs.get("BV2.BM2.EN.1").axis == "x"


def test_path_goes_through_the_alignment_tree(tech):
    p1 = tech.profile("P1")
    edges = overlay.path(tech, p1, "M13", "V11")
    assert [(e.child, e.parent) for e in edges] == [("M13", "V12"), ("V12", "M12"), ("M12", "V11")]
    # siblings meet at their common parent
    edges = overlay.path(tech, p1, "NSEL", "GATE")
    assert [(e.child, e.parent) for e in edges] == [("NSEL", "ACT"), ("GATE", "ACT")]
    assert overlay.path(tech, p1, "M12", "M12") == ()


def test_random_terms_add_along_the_path_but_the_tool_pair_term_counts_once(tech):
    p1 = tech.profile("P1")
    b = overlay.budget(tech, p1, "M13", "V11", "nom")
    r = tech.tools["krf_canon"].align_random_nm
    assert b.r_path == pytest.approx(math.sqrt(3) * r)
    assert b.s_pair == tech.s("krf_canon", "arfi", "nom")
    assert b.ovl == pytest.approx(rss(b.s_pair, b.r_path))


def test_two_canon_layers_do_not_pay_the_cross_vendor_term_against_each_other(tech):
    p1 = tech.profile("P1")
    b = overlay.budget(tech, p1, "M13", "M12", "nom")
    assert b.s_pair == tech.s("krf_canon", "krf_canon", "nom")
    assert b.s_pair < tech.s("krf_canon", "arfi", "nom")


def test_margin_is_overlay_plus_half_cdu(tech):
    b = overlay.budget(tech, tech.profile("P1"), "M12", "V11", "nom")
    assert b.margin == pytest.approx(rss(b.ovl, tech.tools["krf_canon"].cdu_nm / 2, tech.tools["arfi"].cdu_nm / 2))


def test_backside_and_bond_terms(tech):
    p1 = tech.profile("P1")
    front, back = overlay.edge(tech, p1, "M12"), overlay.edge(tech, p1, "BM3")
    assert front.random_nm == tech.tools["krf_canon"].align_random_nm
    assert back.random_nm == pytest.approx(rss(front.random_nm, tech.backside_edge_nm))
    assert overlay.budget(tech, p1, "BM3", "BV2", "nom").bond == 0  # both on the back
    assert overlay.budget(tech, p1, "BV0", "BPR", "nom").bond == tech.bond_nm  # through the bond
    assert overlay.budget(tech, p1, "BM3", "BV2", "nom").margin > overlay.budget(tech, p1, "M12", "V11", "nom").margin


def test_cross_vendor_edges(tech):
    def edges(p):
        return [(e.child, e.parent) for e in overlay.cross_vendor_edges(tech, tech.profile(p))]

    assert edges("P0") == []
    assert edges("P1") == [("M12", "V11"), ("BM3", "BV2")]
    assert set(edges("P2")) > set(edges("P1"))


@pytest.mark.parametrize("profile", PROFILES)
def test_rules_are_on_grid_monotonic_in_the_corner_and_never_relaxed(tech, rulesets, profile):
    for r in rulesets[profile].overlay_rules():
        vals = [r.values[c] for c in tech.corners]
        assert vals == sorted(vals), r.id
        assert all(on_grid(v, tech.dbu_nm) for v in vals), r.id
        if r.form == "delta":
            assert min(vals) >= r.ref, r.id


def test_only_rules_that_touch_a_rebound_layer_move(tech, rulesets):
    p0, p1 = tech.profile("P0"), tech.profile("P1")
    moved = {l for l in p0.binding if p0.binding[l] != p1.binding[l]}
    for r in rulesets["P1"].overlay_rules():
        if r.outer not in moved and r.inner not in moved:
            assert r.values == rulesets["P0"].get(r.id).values, r.id


def test_relaxation_is_reported_not_applied(rulesets):
    r = rulesets["P1"].get("V12.M12.EN.1")
    assert r.delta("nom") < 0
    assert r.relaxation("nom") == pytest.approx(-r.delta("nom"))
    assert r.values["nom"] == r.ref
    assert "not applied" in "\n".join(r.derivation("nom"))


def test_published_values(rulesets):
    """Regression pins for the numbers quoted in the docs. They move with tech/xv2n.toml."""
    p1, p2 = rulesets["P1"], rulesets["P2"]
    assert p1.get("V11.M12.EN.1").values == {"opt": 12.0, "nom": 14.5, "pes": 19.0}
    assert p1.get("BV2.BM3.EN.1").values == {"opt": 12.0, "nom": 14.5, "pes": 19.0}
    assert p1.get("V11.M12.OV.1").values == {"opt": 8.0, "nom": 11.5, "pes": 16.0}
    assert p1.get("BV2.BM3.OV.1").values == {"opt": 8.5, "nom": 12.0, "pes": 16.5}
    assert p1.get("V12.M12.EN.1").values == {"opt": 20.0, "nom": 20.0, "pes": 20.5}
    assert p1.get("NSEL.3").values == {"opt": 15.0, "nom": 15.0, "pes": 15.0}
    assert p2.get("NSEL.3").values == {"opt": 20.0, "nom": 23.5, "pes": 28.5}


def test_break_even_is_the_reference_pair_when_the_tools_are_otherwise_alike(tech, rulesets):
    """Canon and ASML KrF carry the same CDU and random term in the table, so the Canon
    edge is rule-neutral exactly when Canon-to-ASML matches as well as ASML KrF does."""
    r = rulesets["P1"].get("V11.M12.EN.1")
    neutral = overlay.s_for_margin(r.budgets["nom"], r.budget_ref["nom"].margin)
    assert neutral == pytest.approx(tech.s("krf_asml", "arfi", "nom"))
    assert overlay.s_for_margin(r.budgets["nom"], 0.1) is None


def test_with_binding_makes_a_what_if_copy(tech):
    alt = tech.with_binding("P1", RDL="krf_asml")
    assert alt.profile("P1").binding["RDL"] == "krf_asml"
    assert tech.profile("P1").binding["RDL"] == "krf_canon"
    with pytest.raises(schema.TechError):
        tech.with_binding("P1", RDL="nikon")


def test_with_pattern_makes_a_what_if_copy(tech):
    alt = tech.with_pattern("P1", M4="SADP")
    assert alt.profile("P1").pattern("M4") == "SADP"
    assert tech.profile("P1").pattern("M4") == "SE"
    with pytest.raises(schema.TechError):
        tech.with_pattern("P1", M4="QUADRUPLE")
    with pytest.raises(schema.TechError):
        tech.with_pattern("P1", XVTGT="LELE")


def test_mpt_same_color_and_mask_to_mask_budgets(tech, rulesets):
    from xv2n import rules as rules_mod

    p1 = tech.profile("P1")
    # EUV LELE (R=13, w=12 -> 14 nm) and DUV ArFi LELE (R=38, w=32 -> 44 nm)
    assert rules_mod.same_color_space_nm(tech, p1, "M0") == 14.0
    assert rules_mod.same_color_space_nm(tech, p1, "BV0") == 44.0

    # LELE mask-to-mask aligns both masks to parent; backside BV0 includes backside edge term twice
    b_m0 = overlay.mpt_budget(tech, p1, "M0", "nom")
    b_bv0 = overlay.mpt_budget(tech, p1, "BV0", "nom")
    assert len(b_m0.path) == 2 and b_m0.s_pair == tech.s("euv", "euv", "nom")
    assert b_bv0.r_path > b_m0.r_path
    assert b_bv0.margin > b_m0.margin

    # Self-aligned SADP carries spacer CDU only (zero scanner-to-scanner overlay)
    sadp = tech.with_binding("P1", M4="arfi").with_pattern("P1", M4="SADP")
    b_m4 = overlay.mpt_budget(sadp, sadp.profile("P1"), "M4", "nom")
    assert b_m4.s_pair == 0.0 and b_m4.margin == tech.mpt.spacer_cdu_nm

    # Moving a LELE layer onto Canon KrF makes different-colour spacing grow with corner
    alt = tech.with_binding("P1", BV0="krf_canon")
    dc = rules_mod.build(alt, "P1").get("BV0.MP.DC.1")
    assert dc.values["opt"] < dc.values["nom"] < dc.values["pes"]
    assert dc.values["opt"] > 32.0


def test_memory_redundancy_and_bist_scale_with_cross_vendor_overlay(rulesets):
    p0, p1, p2 = rulesets["P0"], rulesets["P1"], rulesets["P2"]
    assert p0.get("MEM.RED.ROW.3").values == {"opt": 336.0, "nom": 336.0, "pes": 336.0}
    assert p0.get("MEM.RED.COL.3").values == {"opt": 252.0, "nom": 252.0, "pes": 252.0}
    assert p0.get("MEM.BIST.2").values == {"opt": 500.0, "nom": 500.0, "pes": 500.0}

    # P1 is redundancy-neutral at opt/nom and steps up +1 spare row/col at pes
    assert p1.get("MEM.RED.ROW.3").values == {"opt": 336.0, "nom": 336.0, "pes": 504.0}
    assert p1.get("MEM.RED.COL.3").values == {"opt": 252.0, "nom": 252.0, "pes": 378.0}
    assert p1.get("MEM.BIST.2").values == {"opt": 500.0, "nom": 500.0, "pes": 620.0}

    # P2 puts SRAMVT/NSEL/PSEL on Canon: 3 / 4 / 5 spare rows & cols across opt / nom / pes
    assert p2.get("MEM.RED.ROW.3").values == {"opt": 504.0, "nom": 672.0, "pes": 840.0}
    assert p2.get("MEM.RED.COL.3").values == {"opt": 378.0, "nom": 504.0, "pes": 630.0}
    assert p2.get("MEM.BIST.2").values == {"opt": 620.0, "nom": 740.0, "pes": 860.0}
    assert "SRAMVT" in "\n".join(p2.get("MEM.RED.ROW.3").derivation("nom"))
