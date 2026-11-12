"""Run the generated decks in KLayout on small layouts and compare markers with the model.

Slot geometry is taken from the model's own values (the reference value, the P1 nominal
value, ...) and the expected markers are recomputed from the model for every profile and
corner, so these tests check that the deck implements the rule table, whatever the tech
table's numbers are.
"""

from __future__ import annotations

import pytest
from conftest import PROFILES, needs_klayout, run_drc
from layouts import WIRE_NM, Slots, chip, cross_via, implant_cell, square_via

pytestmark = needs_klayout

RUNS = [("P0", "nom"), ("P1", "opt"), ("P1", "nom"), ("P1", "pes"), ("P2", "opt"), ("P2", "nom"), ("P2", "pes")]


class Plan:
    """What each slot holds: drawn dimensions tied to model rules, and unconditional hits."""

    def __init__(self):
        self.en: dict[str, list[tuple[str, float]]] = {}  # slot -> [(rule, drawn enclosure)]
        self.ov: dict[str, list[tuple[str, float]]] = {}  # slot -> [(rule, drawn overlap)]
        self.always: dict[str, set[str]] = {}
        self.at_least: set[str] = set()  # slots where extra baseline hits are tolerated

    def expected(self, slot: str, rs, corner: str) -> set[str]:
        out = set(self.always.get(slot, ()))
        out |= {rule for rule, drawn in self.en.get(slot, ()) if drawn < rs.get(rule).values[corner]}
        for rule, drawn in self.ov.get(slot, ()):
            r = rs.get(rule)
            if drawn - r.values[corner] < r.ref:
                out.add(rule)
        return out


@pytest.fixture(scope="session")
def slots(tech, rulesets, gds_of, tmp_path_factory):
    p1 = rulesets["P1"]
    s, plan = Slots(gds_of), Plan()

    def val(rule: str, corner: str) -> float:
        return p1.get(rule).values[corner]

    safe = max(val("V11.M12.EN.1", "pes"), val("BV2.BM3.EN.1", "pes"))

    # Cross-vendor edge, front: V11 (ASML ArFi) under M12 (Canon in P1).
    for name, ext in (("v11_en_ref", p1.get("V11.M12.EN.1").ref), ("v11_en_nom", val("V11.M12.EN.1", "nom")), ("v11_en_pes", val("V11.M12.EN.1", "pes"))):
        cross_via(s.slot(name), "V11", "M11", "M12", ext=ext)
        plan.en[name] = [("V11.M12.EN.1", ext)]

    # Cross-vendor edge, back: BV2 (ASML ArFi) under BM3 (Canon in P1).
    for name, ext in (("bv2_en_ref", p1.get("BV2.BM3.EN.1").ref), ("bv2_en_nom", val("BV2.BM3.EN.1", "nom"))):
        cross_via(s.slot(name), "BV2", "BM2", "BM3", ext=ext, transpose=True)
        plan.en[name] = [("BV2.BM3.EN.1", ext)]

    # Borderless axis: a cut just long enough for the front-side nominal shift, on both sides.
    front_len = p1.get("V11.M12.OV.1").ref + val("V11.M12.OV.1", "nom")
    cross_via(s.slot("v11_ov_nom"), "V11", "M11", "M12", ext=safe, cut_len=front_len)
    plan.ov["v11_ov_nom"] = [("V11.M12.OV.1", front_len)]
    cross_via(s.slot("bv2_ov_front_nom"), "BV2", "BM2", "BM3", ext=safe, cut_len=front_len, transpose=True)
    plan.ov["bv2_ov_front_nom"] = [("BV2.BM3.OV.1", front_len)]

    # Inside the Canon island: V12 between M12 and M13 at GT2N's enclosure.
    ext = p1.get("V12.M12.EN.1").ref
    square_via(s.slot("v12_en_ref"), "V12", "M12", "M13", ext=ext, lower_dir="H")
    plan.en["v12_en_ref"] = [("V12.M12.EN.1", ext), ("V12.M13.EN.1", ext)]

    # A cut drawn 0.5 nm outside the wire: only the IN companion can see it.
    cross_via(s.slot("v11_protrude"), "V11", "M11", "M12", ext=safe, offset=-0.5)
    plan.always["v11_protrude"] = {"V11.M12.IN.1"}

    # Implant enclosure at the two rooms GT2N's cell flavours leave.
    for name, enc in (("nsel_w31", tech.flavors["w31"]["implant"]), ("nsel_w13", tech.flavors["w13"]["implant"])):
        implant_cell(s.slot(name), "NSEL", enc)
        plan.en[name] = [("NSEL.3", enc)]

    # Section B negatives.
    sl = s.slot("m12_narrow")
    sl.rect("M12", 0, 0, WIRE_NM, 300)
    plan.always["m12_narrow"] = {"M12.W.1"}
    sl = s.slot("m12_space")
    sl.rect("M12", 0, 0, WIRE_NM, 360)
    sl.rect("M12", 0, 660, WIRE_NM, 1020)
    plan.always["m12_space"] = {"M12.S.1"}
    sl = s.slot("m12_c2c")
    sl.rect("M12", 0, 0, WIRE_NM, 360)
    sl.rect("M12", WIRE_NM + 300, 660, 2 * WIRE_NM + 300, 1020)
    plan.always["m12_c2c"] = {"M12.S.2"}
    sl = s.slot("m12_area")
    sl.rect("M12", 0, 0, 400, 360)
    plan.always["m12_area"] = {"M12.A.1"}
    cross_via(s.slot("v11_wide"), "V11", "M11", "M12", ext=safe, cut_w=60)
    plan.always["v11_wide"] = {"V11.W.1"}
    cross_via(s.slot("v11_short"), "V11", "M11", "M12", ext=safe, cut_len=290)
    plan.always["v11_short"] = {"V11.W.2", "V11.M12.OV.1"}
    sl = s.slot("v12_narrow")
    sl.rect("M12", -safe - 20, 0, WIRE_NM, 360)
    sl.rect("M13", 0, -safe - 20, 360, WIRE_NM)
    sl.rect("V12", 0, 0, 290, 360)
    plan.always["v12_narrow"] = {"V12.W.1", "V12.M13.OV.1"}

    # Baseline idioms that were dead or wrong in GT2N's KLayout deck.
    sl = s.slot("m1_c2c")
    sl.rect("M1", 0, 0, 14, 100)
    sl.rect("M1", 22, 108, 36, 208)
    plan.always["m1_c2c"] = {"M1.5"}
    sl = s.slot("gate_gap")
    for x in (0, 42, 84, 168):
        sl.rect("GATE", x, 0, x + 14, 100)
    plan.always["gate_gap"] = {"GATE.2"}
    sl = s.slot("gate_ok")
    for x in (0, 42, 84, 126):
        sl.rect("GATE", x, 0, x + 14, 100)
    sl = s.slot("v1_half_off")
    sl.rect("M1", 0, 0, 14, 200)
    sl.rect("M2", -50, 100, 64, 112)
    sl.rect("V1", 0, 106, 14, 118)
    plan.always["v1_half_off"] = {"V1.8"}
    plan.at_least.add("v1_half_off")

    path = s.write(tmp_path_factory.mktemp("slots") / "slots.gds")
    return s, plan, path


@pytest.fixture(scope="session")
def slot_runs(slots, tmp_path_factory):
    s, _, path = slots
    out = tmp_path_factory.mktemp("slot_runs")
    cache: dict[tuple[str, str], dict[str, set[str]]] = {}

    def get(profile: str, corner: str) -> dict[str, set[str]]:
        key = (profile, corner)
        if key not in cache:
            res = run_drc(profile, path, out / f"{profile}_{corner}.lyrdb", xv_corner=corner)
            assert res.returncode == 0, res.output
            fired: dict[str, set[str]] = {name: set() for name in s.names}
            for m in res.markers:
                fired[s.locate(m.x_um)].add(m.rule)
            cache[key] = fired
        return cache[key]

    return get


@pytest.mark.parametrize("profile,corner", RUNS)
def test_markers_match_the_model(slots, slot_runs, rulesets, profile, corner):
    s, plan, _ = slots
    fired = slot_runs(profile, corner)
    rs = rulesets[profile]
    want = {name: plan.expected(name, rs, corner) for name in s.names}
    for name in plan.at_least:
        assert want[name] <= fired[name], name
        fired = {**fired, name: want[name]}
    assert fired == want


def test_cross_vendor_edge_grows_with_the_profile_and_corner(slot_runs, rulesets):
    """The story the PDK tells, in one place."""
    p1 = rulesets["P1"].get("V11.M12.EN.1")
    if not p1.ref < p1.values["nom"] < p1.values["pes"]:
        pytest.skip("tech table no longer separates the reference, nominal and pessimistic values")
    en = "V11.M12.EN.1"
    assert en not in slot_runs("P0", "nom")["v11_en_ref"]  # GT2N's 12 nm is fine on an all-ASML fleet
    assert en in slot_runs("P1", "nom")["v11_en_ref"]  # ... and too small once M12 is on the Canon tool
    assert en not in slot_runs("P1", "nom")["v11_en_nom"]
    assert en in slot_runs("P1", "pes")["v11_en_nom"]
    assert en not in slot_runs("P1", "pes")["v11_en_pes"]


def test_backside_edge_has_its_own_number(slot_runs, rulesets):
    front, back = rulesets["P1"].get("V11.M12.OV.1"), rulesets["P1"].get("BV2.BM3.OV.1")
    if not back.values["nom"] > front.values["nom"]:
        pytest.skip("tech table gives the front and back edges the same shift")
    nom = slot_runs("P1", "nom")
    assert "V11.M12.OV.1" not in nom["v11_ov_nom"]
    assert "BV2.BM3.OV.1" in nom["bv2_ov_front_nom"]


def test_canon_island_is_untouched_at_nominal(slot_runs):
    for profile in PROFILES:
        assert slot_runs(profile, "nom")["v12_en_ref"] == set()


def test_implants_on_canon_break_the_tight_cell_flavour(slot_runs):
    assert slot_runs("P0", "nom")["nsel_w31"] == set()
    assert slot_runs("P1", "nom")["nsel_w31"] == set()
    assert slot_runs("P2", "nom")["nsel_w31"] == {"NSEL.3"}
    assert slot_runs("P2", "nom")["nsel_w13"] == set()


@pytest.mark.parametrize("knob,value,message", [("xv_corner", "typ", "xv_corner=typ"), ("drc_level", "die", "drc_level=die"), ("drc_mode", "fast", "drc_mode=fast")])
def test_bad_knob_is_an_error_not_a_clean_run(slots, tmp_path, knob, value, message):
    res = run_drc("P1", slots[2], tmp_path / "bad.lyrdb", **{knob: value})
    assert res.returncode != 0
    assert message in res.output
    assert not (tmp_path / "bad.lyrdb").exists()


# ----------------------------------------------------------------------- chip level

GRID = [(2500.0, 3000.0), (7500.0, 3000.0), (2500.0, 9000.0), (7500.0, 9000.0)]
BOTH_PAIRS = ("M12", "V11", "BM3", "BV2")
TGT = {"XV.TGT.1.M12_V11", "XV.TGT.1.BM3_BV2"}


def _chip_rules(tmp_path, gds_of, profile, targets, in_target, level="chip", **knobs):
    gds = chip(tmp_path / "chip.gds", gds_of, targets, in_target)
    res = run_drc(profile, gds, tmp_path / "chip.lyrdb", drc_level=level, **knobs)
    assert res.returncode == 0, res.output
    return res.rules()


def test_target_grid_covers_the_chip(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID, BOTH_PAIRS) == set()


def test_missing_target_leaves_a_hole(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID[:3], BOTH_PAIRS) == TGT


def test_target_must_hold_both_layers_of_its_pair(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID, ("M12", "BM3", "BV2")) == {"XV.TGT.1.M12_V11"}


def test_target_rule_is_chip_level_only(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", [], BOTH_PAIRS, level="block") == set()


def test_all_asml_profile_needs_no_targets(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P0", [], BOTH_PAIRS) == set()


def test_target_window_knob(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID[:1], BOTH_PAIRS, xv_tgt_dx_um="20000", xv_tgt_dy_um="20000") == set()
