"""Tech lint and schema validation."""

from __future__ import annotations

import pytest

from xv2n import lint, schema


def codes(findings, severity=lint.ERROR):
    return [f.code for f in findings if f.severity == severity]


def test_shipped_profiles_have_no_errors(tech):
    assert lint.errors(lint.run(tech, "P0")) == []
    assert lint.errors(lint.run(tech, "P1")) == []
    assert codes(lint.run(tech, "P0"), lint.WARN) == []
    assert codes(lint.run(tech, "P1"), lint.WARN) == []


def test_study_profile_builds_but_warns(tech):
    findings = lint.run(tech, "P2")
    assert lint.errors(findings) == []
    assert set(codes(findings, lint.WARN)) == {"PRINT", "FIT"}
    fit = [f.message for f in findings if f.code == "FIT"]
    assert any("w31" in m and "opt" in m and "nom" in m for m in fit)  # the tight flavour fails everywhere
    assert any("w13" in m and "pes" in m and "nom" not in m for m in fit)  # the roomy one only at pes
    assert all(m.startswith("NSEL.3, PSEL.3:") for m in fit)  # VT layers declare no room


def test_fine_pitch_layer_on_canon_is_unprintable(tech):
    bad = lint.errors(lint.run(tech.with_binding("P1", BM1="krf_canon"), "P1"))
    assert "PRINT" in codes(bad)
    assert any("BM1" in f.message and "unprintable" in f.message for f in bad)


def test_asml_layer_may_not_align_to_a_canon_layer(tech):
    bad = lint.errors(lint.run(tech.with_binding("P1", V12="krf_asml"), "P1"))
    assert codes(bad) == ["LEAF"]
    assert "V12" in bad[0].message and "M12" in bad[0].message


def test_canon_island_must_reach_the_top_of_its_stack(tech):
    """Canon layers have to be leaves of the alignment tree, so an island can give layers
    back to ASML from the bottom but not from the top."""
    from xv2n import overlay

    bad = lint.errors(lint.run(tech.with_binding("P1", RDL="krf_asml"), "P1"))
    assert codes(bad) == ["LEAF"] and "RDL" in bad[0].message and "V13" in bad[0].message

    shrunk = tech.with_binding("P1", M12="krf_asml")
    assert lint.errors(lint.run(shrunk, "P1")) == []
    edges = [(e.child, e.parent) for e in overlay.cross_vendor_edges(shrunk, shrunk.profile("P1"))]
    assert edges == [("V12", "M12"), ("BM3", "BV2")]


def test_exposure_order(raw):
    raw["layers"]["M12"]["seq"] = 315  # before V11, its alignment parent
    assert "ORDER" in codes(lint.run(schema.parse(raw), "P1"))


def test_one_shot_map(raw):
    raw["tools"]["krf_canon"]["field_mm"] = [26.0, 32.0]
    assert "SHOT" in codes(lint.run(schema.parse(raw), "P1"))


def test_target_window_must_give_enough_targets(raw, tech):
    assert lint.targets_per_field(tech) == 12
    raw["xv"]["target"]["dx_um"] = 13000.0
    t = schema.parse(raw)
    assert lint.targets_per_field(t) == 3
    assert "TGT" in codes(lint.run(t, "P1"))
    assert "TGT" not in codes(lint.run(t, "P0"))  # no cross-vendor edge, no targets needed


def test_borderless_via_must_still_fit_the_wire(raw):
    raw["vias"][0]["upper"]["landed"] = 355.0  # V11 on a 360 nm M12
    findings = lint.run(schema.parse(raw), "P1")
    assert "FIT" in codes(findings)
    assert any("V11.M12.OV.1" in f.message for f in lint.errors(findings))


def test_mark_plan(tech):
    cross = {(d.layer, d.for_layer, d.family) for d in lint.mark_plan(tech, tech.profile("P1")) if d.cross_vendor}
    assert cross == {("V11", "M12", "image-based marks"), ("BV2", "BM3", "image-based marks")}
    assert not any(d.cross_vendor for d in lint.mark_plan(tech, tech.profile("P0")))
    # inside the island the Canon tool reads Canon marks printed by a Canon layer
    inside = [d for d in lint.mark_plan(tech, tech.profile("P1")) if d.layer == "M12"]
    assert [(d.for_layer, d.family, d.cross_vendor) for d in inside] == [("V12", "image-based marks", False)]


def test_common_mode_watch_is_not_blamed_on_the_vendor_mix(tech):
    for p in ("P0", "P1"):
        watch = [f for f in lint.run(tech, p) if f.code == "WATCH"]
        assert len(watch) == 1 and watch[0].severity == lint.INFO
        assert "same in the reference profile" in watch[0].message


def test_mpt_lint_catches_illegal_spacer_and_bridge_margin(tech, raw):
    # Spacer patterning is forbidden on cut layers and directionless layers
    bad_cut = lint.errors(lint.run(tech.with_pattern("P1", V0="SADP"), "P1"))
    assert "MPT" in codes(bad_cut)
    bad_dir = lint.errors(lint.run(tech.with_pattern("P1", GATE="SADP"), "P1"))
    assert "MPT" in codes(bad_dir)

    # Unnecessary MPT on a relaxed layer warns
    unneeded = lint.run(tech.with_pattern("P1", M12="LELE"), "P1")
    assert lint.errors(unneeded) == []
    assert "MPT" in codes(unneeded, lint.WARN)

    # Valid DUV ArFi SADP trade-off on M4 passes both PRINT and MPT without errors
    sadp = tech.with_binding("P1", M4="arfi").with_pattern("P1", M4="SADP")
    assert lint.errors(lint.run(sadp, "P1")) == []

    # Tight bridge clearance fails MPT when mask-to-mask shift exceeds remaining dielectric
    raw["mpt"]["min_bridge_nm"] = 11.0  # M0 space 12 - M_mm 2.32 = 9.68 < 11
    bad_bridge = lint.errors(lint.run(schema.parse(raw), "P1"))
    assert "MPT" in codes(bad_bridge)


def test_memory_lint_checks_target_window_and_spare_fit(raw):
    # A bank wider than 2 * min(dx_um, dy_um) cannot satisfy both XV.TGT.1 and MEM.TGT.1
    raw["memory"]["max_array_area_um2"] = 50_000_000.0  # ~7071 um square > 6500 um
    t = schema.parse(raw)
    assert "MEM" in codes(lint.run(t, "P1"))
    assert "MEM" not in codes(lint.run(t, "P0"))  # P0 has no cross-vendor target rules

    # Minimum array too tiny for the required spare row band fails MEM
    raw["memory"]["max_array_area_um2"] = 160_000.0
    raw["memory"]["min_array_area_um2"] = 0.25  # 500 nm side, half = 250 nm < 336 nm spare rows
    assert "MEM" in codes(lint.run(schema.parse(raw), "P1"))


@pytest.mark.parametrize(
    "mutate,message",
    [
        (lambda r: r["profiles"]["P1"]["bind"].update(M12="nikon"), "unknown tool"),
        (lambda r: r["profiles"]["P1"]["bind"].update(M99="krf_canon"), "not a printed layer"),
        (lambda r: r["profiles"]["P0"].update(bind={"M12": "krf_canon"}), "reference profile"),
        (lambda r: r["layers"]["ACT"].update(parent="M0"), "exactly one printed layer"),
        (lambda r: r["layers"]["M12"].update(w=360.2), "off the 0.5 nm grid"),
        (lambda r: r["layers"]["M12"].update(colour="red"), "unknown keys"),
        (lambda r: r["overlay"]["pair"].pop(), "no entry for"),
        (lambda r: r["meta"].update(default_corner="typ"), "default_corner"),
        (lambda r: r["layers"]["V12"].pop("size"), "needs size"),
        (lambda r: r["architecture"]["flavors"]["w13"].pop("implant_room_nm"), "implant_room_nm"),
        (lambda r: r["mpt"].update(mask_datatypes=[1, 2]), "mask_datatypes"),
        (lambda r: r["mpt"].update(stitch_min_nm=16.3), "off the 0.5 nm grid"),
        (lambda r: r["memory"].update(array_marker="M12"), "must name a marker layer"),
        (lambda r: r["memory"].update(max_array_area_um2=10.0), "min_array_area_um2"),
        (lambda r: r["memory"].update(fuse_power_layers=["V12"]), "must be a line layer"),
        (lambda r: r["profiles"]["P1"].update(pattern={"M12": "BOGUS"}), "unknown pattern"),
    ],
)
def test_malformed_tech_table_is_rejected(raw, mutate, message):
    mutate(raw)
    with pytest.raises(schema.TechError, match=message):
        schema.parse(raw)


def test_alignment_cycle_is_rejected(raw):
    raw["layers"]["GATE"]["parent"] = "GCUT"  # GCUT already aligns to GATE
    with pytest.raises(schema.TechError, match="cycle"):
        schema.parse(raw)
