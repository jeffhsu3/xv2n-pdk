"""Run the generated decks in KLayout on small layouts and compare markers with the model.

Slot geometry is taken from the model's own values (the reference value, the P1 nominal
value, ...) and the expected markers are recomputed from the model for every profile and
corner, so these tests check that the deck implements the rule table, whatever the tech
table's numbers are.
"""

from __future__ import annotations

import pytest
from conftest import PROFILES, needs_klayout, run_drc
from layouts import WIRE_NM, Slots, chip, cross_via, implant_cell, memory_macro, square_via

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

    # Each complete via edge must coincide with the corresponding wire edge.
    for cut, vertical, horizontal, vrule, hrule in (
        ("V0", "M1", "M0", "V0.7", "V0.8"),
        ("V1", "M1", "M2", "V1.3", "V1.4"),
        ("V2", "M3", "M2", "V2.3", "V2.4"),
    ):
        for offset in (0, 20):
            name = f"{cut}_alignment_{offset}"
            sl = s.slot(name)
            sl.rect(vertical, -offset, -60, 14, 60)
            sl.rect(horizontal, -60, -offset, 60, 12)
            sl.rect(cut, 0, 0, 14, 12)
            if offset:
                plan.always[name] = {vrule, hrule}
                if horizontal == "M0":
                    plan.always[name].add("M0.1")  # the widened M0 also fails exact width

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


@pytest.mark.parametrize("dbu_nm,below,passing", [(2, 14, 16), (0.5, 14, 14.5), (0.25, 14.25, 14.5), (0.2, 14.4, 14.6)])
def test_nominal_enclosure_keeps_its_physical_threshold(gds_of, tmp_path, dbu_nm, below, passing):
    s = Slots(gds_of, dbu_nm=dbu_nm)
    for name, ext in [("below", below), ("passing", passing)]:
        cross_via(s.slot(name), "V11", "M11", "M12", ext=ext)
    path = s.write(tmp_path / "grid.gds")
    result = run_drc("P1", path, tmp_path / "grid.lyrdb", xv_corner="nom")
    assert result.returncode == 0, result.output
    hits = {(s.locate(m.x_um), m.rule) for m in result.markers}
    assert hits == {("below", "V11.M12.EN.1")}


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


@pytest.mark.parametrize(
    "knob,value,message",
    [
        ("xv_corner", "typ", "xv_corner=typ"),
        ("drc_level", "die", "drc_level=die"),
        ("drc_mode", "fast", "drc_mode=fast"),
        ("drc_mpt", "2", "drc_mpt=2"),
        ("drc_mpt_colored", "yes", "drc_mpt_colored=yes"),
        ("drc_mem", "no", "drc_mem=no"),
    ],
)
def test_bad_knob_is_an_error_not_a_clean_run(slots, tmp_path, knob, value, message):
    res = run_drc("P1", slots[2], tmp_path / "bad.lyrdb", **{knob: value})
    assert res.returncode != 0
    assert message in res.output
    assert not (tmp_path / "bad.lyrdb").exists()


# ------------------------------------------------------------------ multi-patterning

@pytest.fixture(scope="session")
def mpt_slots(gds_of, tmp_path_factory):
    s = Slots(gds_of)

    # EUV LELE on M0 (w=12, s=12, s_same=14 nm, stitch>=16 nm)
    sl = s.slot("m0_alt_ok")
    sl.rect("M0", 0, 0, 60, 12, datatype=1)
    sl.rect("M0", 0, 24, 60, 36, datatype=2)
    sl.rect("M0", 0, 48, 60, 60, datatype=1)

    sl = s.slot("m0_same_color")
    sl.rect("M0", 0, 0, 60, 12, datatype=1)
    sl.rect("M0", 0, 24, 60, 36, datatype=1)

    sl = s.slot("m0_diff_color")
    sl.rect("M0", 0, 0, 60, 12, datatype=1)
    sl.rect("M0", 0, 22, 60, 34, datatype=2)

    sl = s.slot("m0_stitch_ok")
    sl.rect("M0", 0, 0, 40, 12, datatype=1)
    sl.rect("M0", 24, 0, 64, 12, datatype=2)

    sl = s.slot("m0_stitch_short")
    sl.rect("M0", 0, 0, 40, 12, datatype=1)
    sl.rect("M0", 26, 0, 66, 12, datatype=2)

    sl = s.slot("m0_stitch_kiss")
    sl.rect("M0", 0, 0, 40, 12, datatype=1)
    sl.rect("M0", 40, 0, 80, 12, datatype=2)

    sl = s.slot("m0_odd_3cycle")
    sl.rect("M0", 0, 0, 40, 12, datatype=0)
    sl.rect("M0", 0, 24, 40, 36, datatype=0)
    sl.rect("M0", 52, 0, 76, 36, datatype=0)

    sl = s.slot("m0_mix")
    sl.rect("M0", 0, 0, 60, 12, datatype=0)
    sl.rect("M0", 0, 24, 60, 36, datatype=1)

    sl = s.slot("m0_bad_dt")
    sl.rect("M0", 0, 0, 60, 12, datatype=3)

    sl = s.slot("m0_uncol_ok")
    sl.rect("M0", 0, 0, 60, 12, datatype=0)
    sl.rect("M0", 0, 24, 60, 36, datatype=0)
    sl.rect("M0", 0, 48, 60, 60, datatype=0)

    # DUV ArFi LELE on backside BV0 (w=32, s=32, s_same=44 nm)
    sl = s.slot("bv0_alt_ok")
    sl.rect("BV0", 0, 0, 32, 32, datatype=1)
    sl.rect("BV0", 64, 0, 96, 32, datatype=2)
    sl.rect("BV0", 128, 0, 160, 32, datatype=1)

    sl = s.slot("bv0_same_color")
    sl.rect("BV0", 0, 0, 32, 32, datatype=1)
    sl.rect("BV0", 64, 0, 96, 32, datatype=1)  # 32 nm < 44 nm

    sl = s.slot("bv0_diff_color")
    sl.rect("BV0", 0, 0, 32, 32, datatype=1)
    sl.rect("BV0", 60, 0, 92, 32, datatype=2)  # 28 nm < 32 nm

    for name, gap in [("tight", 31.5), ("boundary", 32)]:
        sl = s.slot(f"bv0_uncoloured_{name}")
        sl.rect("BV0", 0, 0, 40, 32)
        sl.rect("BV0", 40 + gap, 0, 80 + gap, 32)

    sl = s.slot("bv0_overlap")
    sl.rect("BV0", 0, 0, 32, 32, datatype=1)
    sl.rect("BV0", 16, 0, 48, 32, datatype=2)

    sl = s.slot("bv0_odd_5cycle")
    # 5-cycle of 32x32 BV0 cuts (adjacent gaps < 44 nm; non-adjacent gaps >= 64 nm)
    sl.rect("BV0", 0, 0, 32, 32, datatype=0)
    sl.rect("BV0", 68, 0, 100, 32, datatype=0)
    sl.rect("BV0", 90, 66, 122, 98, datatype=0)
    sl.rect("BV0", 34, 126, 66, 158, datatype=0)
    sl.rect("BV0", -22, 66, 10, 98, datatype=0)

    path = s.write(tmp_path_factory.mktemp("mpt_slots") / "mpt_slots.gds")
    return s, path


def test_mpt_coloring_and_odd_cycles_in_klayout(mpt_slots, tmp_path):
    s, path = mpt_slots
    res = run_drc("P1", path, tmp_path / "mpt.lyrdb", xv_corner="nom")
    assert res.returncode == 0, res.output
    fired: dict[str, set[str]] = {name: set() for name in s.names}
    for m in res.markers:
        fired[s.locate(m.x_um)].add(m.rule)

    assert fired["m0_alt_ok"] == set()
    assert fired["m0_same_color"] == {"M0.MP.SC.1"}
    assert "M0.MP.DC.1" in fired["m0_diff_color"]
    assert fired["m0_stitch_ok"] == set()
    assert fired["m0_stitch_short"] == {"M0.MP.ST.1"}
    assert "M0.MP.ST.1" in fired["m0_stitch_kiss"]
    assert "M0.MP.ODD.1" in fired["m0_odd_3cycle"]
    assert fired["m0_mix"] == {"M0.MP.MIX.1"}
    assert fired["m0_bad_dt"] == {"M0.MP.COL.2"}
    assert fired["m0_uncol_ok"] == set()

    assert fired["bv0_alt_ok"] == set()
    assert fired["bv0_same_color"] == {"BV0.MP.SC.1"}
    assert fired["bv0_diff_color"] == {"BV0.MP.DC.1"}
    assert fired["bv0_uncoloured_tight"] == {"BV0.MP.DC.1"}
    assert fired["bv0_uncoloured_boundary"] == set()
    assert "BV0.MP.OV.1" in fired["bv0_overlap"]
    assert fired["bv0_odd_5cycle"] == {"BV0.MP.ODD.1"}

    # Strict pre-colouring signoff flags uncoloured shapes on dt 0
    strict = run_drc("P1", path, tmp_path / "mpt_strict.lyrdb", xv_corner="nom", drc_mpt_colored="1")
    assert strict.returncode == 0, strict.output
    strict_fired: dict[str, set[str]] = {name: set() for name in s.names}
    for m in strict.markers:
        strict_fired[s.locate(m.x_um)].add(m.rule)
    assert "M0.MP.COL.1" in strict_fired["m0_uncol_ok"]
    assert strict_fired["m0_alt_ok"] == set()

    # Disabling Section E suppresses all MP rules
    off = run_drc("P1", path, tmp_path / "mpt_off.lyrdb", xv_corner="nom", drc_mpt="0")
    assert off.returncode == 0, off.output
    assert not any(".MP." in r for r in off.rules())


# --------------------------------------------------------- memory redundancy & BIST

@pytest.fixture(scope="session")
def mem_slots(gds_of, tmp_path_factory):
    s = Slots(gds_of, pitch_nm=50_000.0)

    # 1. Sized for P0 / P1 nom (2 spares: 336/252 nm, 500 nm collar) -> fails P1 pes and P2
    memory_macro(s.slot("mem_p1_nom"), row_h_nm=336.0, col_w_nm=252.0, collar_nm=500.0)

    # 2. Sized for P1 pes / P2 opt (3 spares: 504/378 nm, 620 nm collar) -> fails P2 nom/pes
    memory_macro(s.slot("mem_p1_pes"), row_h_nm=504.0, col_w_nm=378.0, collar_nm=620.0)

    # 3. Sized for P2 pes (5 spares: 840/630 nm, 860 nm collar) -> passes everywhere
    memory_macro(s.slot("mem_p2_pes"), row_h_nm=840.0, col_w_nm=630.0, collar_nm=860.0)

    # 4. Tiny sub-threshold array (4x4 um = 16 um2 < 25 um2), no spares or MBIST -> legal
    memory_macro(s.slot("mem_tiny_ok"), w_nm=4_000.0, h_nm=4_000.0, row_h_nm=None, col_w_nm=None, collar_nm=None, efuse_gap_nm=None)

    # 5. Qualifying array missing spares and MBIST wrapper
    memory_macro(s.slot("mem_bare"), row_h_nm=None, col_w_nm=None, collar_nm=None, efuse_gap_nm=None)

    # 6. Partial-width REDROW and partial-height REDCOL
    memory_macro(s.slot("mem_partial_spares"), row_h_nm=840.0, col_w_nm=630.0, collar_nm=860.0, row_span_nm=5_000.0, col_span_nm=5_000.0)

    # 7. REDROW protruding outside MEMARRAY
    memory_macro(s.slot("mem_row_out"), row_h_nm=840.0, col_w_nm=630.0, collar_nm=860.0, row_y0_nm=-200.0)

    # 8. XVTGT target overlapping MEMARRAY (MEM.TGT.1)
    sl = s.slot("mem_tgt_hit")
    memory_macro(sl, row_h_nm=840.0, col_w_nm=630.0, collar_nm=860.0)
    sl.rect("XVTGT", 2_000.0, 2_000.0, 4_000.0, 4_000.0)

    # 9. Orphan MBIST wrapper without MEMARRAY (MEM.BIST.3)
    sl = s.slot("mem_bist_orphan")
    sl.rect("MBIST", 0, 0, 5_000.0, 5_000.0)

    # 10. EFUSE violations: undersized (< 1 um2), too close (< 1000 nm), no M12/BM3 rail
    memory_macro(s.slot("mem_fuse_bad"), row_h_nm=840.0, col_w_nm=630.0, collar_nm=860.0, efuse_gap_nm=500.0, efuse_size_nm=800.0, efuse_power=None)

    # 11. Valid EFUSE fed by backside BM3 instead of frontside M12
    memory_macro(s.slot("mem_fuse_bm3_ok"), row_h_nm=840.0, col_w_nm=630.0, collar_nm=860.0, efuse_power="BM3")

    # 12. Small repaired array with collar >= 500 nm but collar area < 4 um2 (MEM.BIST.4)
    # 1x1 um array with 500 nm collar -> outer 2x2 um = 4 um2, collar area = 3 um2 < 4 um2
    memory_macro(s.slot("mem_bist_small_area"), w_nm=1_000.0, h_nm=1_000.0, row_h_nm=840.0, col_w_nm=630.0, collar_nm=500.0, efuse_gap_nm=None)

    path = s.write(tmp_path_factory.mktemp("mem_slots") / "mem_slots.gds")
    return s, path


def _run_mem_slots(mem_slots, tmp_path, profile, corner, level="block", **knobs):
    s, path = mem_slots
    res = run_drc(profile, path, tmp_path / f"mem_{profile}_{corner}_{level}.lyrdb", xv_corner=corner, drc_level=level, **knobs)
    assert res.returncode == 0, res.output
    fired: dict[str, set[str]] = {name: set() for name in s.names}
    for m in res.markers:
        fired[s.locate(m.x_um)].add(m.rule)
    return fired


def test_memory_redundancy_and_bist_scale_in_klayout(mem_slots, tmp_path):
    p0_nom = _run_mem_slots(mem_slots, tmp_path, "P0", "nom")
    p1_nom = _run_mem_slots(mem_slots, tmp_path, "P1", "nom")
    p1_pes = _run_mem_slots(mem_slots, tmp_path, "P1", "pes")
    p2_opt = _run_mem_slots(mem_slots, tmp_path, "P2", "opt")
    p2_nom = _run_mem_slots(mem_slots, tmp_path, "P2", "nom")

    scaled = {"MEM.RED.ROW.3", "MEM.RED.COL.3", "MEM.BIST.2"}
    assert p0_nom["mem_p1_nom"] == set()
    assert p1_nom["mem_p1_nom"] == set()
    assert p1_pes["mem_p1_nom"] == scaled
    assert p2_opt["mem_p1_nom"] == scaled
    assert p1_pes["mem_p1_pes"] == set()
    assert p2_opt["mem_p1_pes"] == set()
    assert p2_nom["mem_p1_pes"] == scaled
    assert p2_nom["mem_p2_pes"] == set()

    # Structural rules at block level
    assert p1_nom["mem_tiny_ok"] == set()
    assert p1_nom["mem_bare"] == {"MEM.RED.ROW.1", "MEM.RED.COL.1", "MEM.BIST.1"}
    assert p1_nom["mem_partial_spares"] == {"MEM.RED.ROW.4", "MEM.RED.COL.4"}
    assert "MEM.RED.ROW.2" in p1_nom["mem_row_out"]
    assert p1_nom["mem_tgt_hit"] == {"MEM.TGT.1"}
    assert p1_nom["mem_bist_orphan"] == {"MEM.BIST.3"}
    assert p1_nom["mem_fuse_bad"] == {"MEM.FUSE.2", "MEM.FUSE.3", "MEM.FUSE.4"}
    assert p1_nom["mem_fuse_bm3_ok"] == set()
    assert p1_nom["mem_bist_small_area"] == {"MEM.BIST.4"}

    # Section F is skipped at cell level or when drc_mem=0
    cell_run = _run_mem_slots(mem_slots, tmp_path, "P1", "nom", level="cell")
    assert all(v == set() for v in cell_run.values())
    off_run = _run_mem_slots(mem_slots, tmp_path, "P1", "nom", level="block", drc_mem="0")
    assert all(v == set() for v in off_run.values())


def test_memory_max_bank_area_rule(gds_of, tmp_path):
    s = Slots(gds_of, pitch_nm=500_000.0)
    # 410 x 410 um = 168,100 um2 > 160,000 um2 max_array_area_um2
    memory_macro(s.slot("huge"), w_nm=410_000.0, h_nm=410_000.0, row_h_nm=840.0, col_w_nm=630.0, collar_nm=860.0)
    path = s.write(tmp_path / "huge.gds")
    res = run_drc("P1", path, tmp_path / "huge.lyrdb", drc_level="block")
    assert res.returncode == 0, res.output
    assert res.rules() == {"MEM.ARR.1"}


# ----------------------------------------------------------------------- chip level

GRID = [(2500.0, 3000.0), (7500.0, 3000.0), (2500.0, 9000.0), (7500.0, 9000.0)]
BOTH_PAIRS = ("M12", "V11", "BM3", "BV2")
TGT = {"XV.TGT.1.M12_V11", "XV.TGT.1.BM3_BV2"}


def _chip_rules(tmp_path, gds_of, profile, targets, in_target, level="chip", *, with_memory=False, with_efuse=False, **knobs):
    gds = chip(tmp_path / "chip.gds", gds_of, targets, in_target, with_memory=with_memory, with_efuse=with_efuse)
    res = run_drc(profile, gds, tmp_path / "chip.lyrdb", drc_level=level, **knobs)
    assert res.returncode == 0, res.output
    return res.rules()


def test_target_grid_covers_the_chip(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID, BOTH_PAIRS) == set()


def test_missing_target_leaves_a_hole(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID[:3], BOTH_PAIRS) == TGT


def test_target_must_hold_both_layers_of_its_pair(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID, ("M12", "BM3", "BV2")) == {"XV.TGT.1.M12_V11"}


@pytest.mark.parametrize("left,missing", [(100, True), (90, True), (80, False)])
def test_target_requires_a_whole_shape_from_each_layer(tmp_path, gds_of, left, missing):
    s = Slots(gds_of)
    s.rect("XVTGT", 0, 0, 100, 100)
    s.rect("M12", 10, 10, 20, 20)
    s.rect("V11", left, 20, left + 20, 40)
    s.rect("BM3", left, 40, left + 20, 60)
    s.rect("BV2", 60, 60, 80, 80)
    result = run_drc("P1", s.write(tmp_path / "target.gds"), tmp_path / "target.lyrdb", drc_level="chip")
    assert result.returncode == 0, result.output
    assert result.rules() & TGT == (TGT if missing else set())


def test_target_rule_is_chip_level_only(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", [], BOTH_PAIRS, level="block") == set()


def test_all_asml_profile_needs_no_targets(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P0", [], BOTH_PAIRS) == set()


def test_target_window_knob(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID[:1], BOTH_PAIRS, xv_tgt_dx_um="20000", xv_tgt_dy_um="20000") == set()


def test_chip_with_redundant_memory_requires_efuse(tmp_path, gds_of):
    assert _chip_rules(tmp_path, gds_of, "P1", GRID, BOTH_PAIRS, with_memory=True, with_efuse=False) == {"MEM.FUSE.1"}
    assert _chip_rules(tmp_path, gds_of, "P1", GRID, BOTH_PAIRS, with_memory=True, with_efuse=True) == set()
