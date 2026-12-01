"""The generated files: fresh, well-formed, and complete."""

from __future__ import annotations

import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest
from conftest import KLAYOUT, PROFILES, ROOT, needs_klayout

from xv2n import build, cli, schema


def test_generated_files_are_up_to_date(tech):
    stale = build.stale(build.generate(tech, ROOT))
    assert stale == [], "run `uv run python -m xv2n build`"


def test_build_is_deterministic(tech):
    assert build.generate(tech, ROOT) == build.generate(schema.load(ROOT), ROOT)


@pytest.mark.parametrize("profile", PROFILES)
def test_deck_is_a_klayout_macro_holding_every_rule(tech, rulesets, profile):
    root = ET.parse(ROOT / "drc" / f"xv2n_{profile}.lydrc").getroot()
    assert root.tag == "klayout-macro" and root.findtext("interpreter") == "dsl"
    text = root.findtext("text") or ""
    rs = rulesets[profile]
    ids = (
        [r.id for r in rs.layer_rules]
        + [r.id for r in rs.via_rules]
        + [t.id for t in rs.target_rules]
        + [r.id for r in rs.mpt_rules]
        + [r.id for r in rs.memory_rules]
    )
    assert len(ids) == len(set(ids))
    for rule_id in ids:
        assert f'output("{rule_id}"' in text, rule_id
    for rule_id in [r.id for r in rs.enclosure_rules] + [r.id for r in rs.corner_memory_rules()]:
        assert f'"{rule_id}" =>' in text, rule_id
    assert "BSD 3-Clause License" in text and "Georgia Institute of Technology" in text


def test_p0_deck_has_no_target_rule_and_p1_has_two(rulesets):
    assert rulesets["P0"].target_rules == ()
    assert [t.id for t in rulesets["P1"].target_rules] == ["XV.TGT.1.M12_V11", "XV.TGT.1.BM3_BV2"]
    # implants are block layers: P2 adds cross-vendor edges but no interconnect target pair
    assert rulesets["P2"].target_rules == rulesets["P1"].target_rules


@pytest.mark.parametrize("profile", PROFILES)
def test_layer_view_lists_every_layer_once_under_its_tool(tech, profile):
    root = ET.parse(ROOT / "klayout" / f"xv2n_{profile}.lyp").getroot()
    prof = tech.profile(profile)
    binding = prof.binding
    seen: dict[str, str] = {}
    for group in root.findall("properties"):
        title = group.findtext("name") or ""
        for member in group.findall("group-members"):
            source = member.findtext("source") or ""
            assert source not in seen
            seen[source] = title.split(":")[0]
    expected_mpt = sum(
        schema.PATTERN_MULT[prof.pattern(l.name)]
        for l in tech.layers.values()
        if l.printed and prof.pattern(l.name) != "SE"
    )
    assert len(seen) == len(tech.layers) + expected_mpt
    for l in tech.layers.values():
        assert seen[f"{l.gds}/0@1"] == (binding[l.name] if l.printed else "markers")
        if l.printed and prof.pattern(l.name) != "SE":
            for dt in tech.mpt.mask_datatypes[: schema.PATTERN_MULT[prof.pattern(l.name)]]:
                assert seen[f"{l.gds}/{dt}@1"] == "mpt"


@needs_klayout
def test_layer_view_loads_in_klayout(tech, tmp_path):
    script = tmp_path / "load.rb"
    script.write_text(
        "v = RBA::LayoutView::new\n"
        "v.load_layer_props($lyp)\n"
        "n = 0\n"
        "it = v.begin_layers\n"
        "while !it.at_end?\n"
        "  n += 1 unless it.current.has_children?\n"
        "  it.next\n"
        "end\n"
        'puts "LEAVES=#{n}"\n'
    )
    assert KLAYOUT is not None
    prof = tech.profile("P1")
    expected = len(tech.layers) + sum(
        schema.PATTERN_MULT[prof.pattern(l.name)]
        for l in tech.layers.values()
        if l.printed and prof.pattern(l.name) != "SE"
    )
    proc = subprocess.run([KLAYOUT, "-b", "-r", str(script), "-rd", f"lyp={ROOT / 'klayout' / 'xv2n_P1.lyp'}"],
                          capture_output=True, text=True, timeout=120, env={"QT_QPA_PLATFORM": "offscreen", "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert f"LEAVES={expected}" in proc.stdout, proc.stdout + proc.stderr


def test_reports_carry_the_numbers(tech, rulesets):
    p1 = (ROOT / "docs" / "generated" / "P1.md").read_text()
    assert "CROSS-VENDOR EDGE" in p1 and "`V11.M12.EN.1`" in p1 and "Break-even" in p1
    assert "relaxation not applied" in p1
    assert "DUV/EUV multi-patterning colouring rules" in p1 and "Memory redundancy, MBIST wrapper, and eFuse rules" in p1
    assert "`MEM.RED.ROW.3`" in p1 and "`MEM.BIST.2`" in p1
    p0 = (ROOT / "docs" / "generated" / "P0.md").read_text()
    assert "CROSS-VENDOR EDGE" not in p0 and "Break-even" not in p0
    p2 = (ROOT / "docs" / "generated" / "P2.md").read_text()
    assert "Implant enclosure against the cell architecture" in p2
    assert "672 (4 spares)" in p2
    assumptions = (ROOT / "docs" / "generated" / "assumptions.md").read_text()
    assert "FPA-6400ES6a" in assumptions and "assumed" in assumptions and "announced" in assumptions
    assert "DUV/EUV multi-patterning" in assumptions and "MEMARRAY" in assumptions


def test_cli(capsys, tmp_path):
    assert cli.main(["lint", "--all"]) == 0
    assert "profile P1: ok" in capsys.readouterr().out
    assert cli.main(["build", "--check"]) == 0
    assert cli.main(["explain", "V11.M12.EN.1", "--corner", "nom"]) == 0
    assert "14.18 -> 14.5" in capsys.readouterr().out
    assert cli.main(["explain", "M0.MP.DC.1", "--corner", "nom"]) == 0
    assert "mask-to-mask" in capsys.readouterr().out
    assert cli.main(["explain", "MEM.RED.ROW.3", "--profile", "P2", "--corner", "nom"]) == 0
    assert "672 nm" in capsys.readouterr().out
    assert cli.main(["explain", "NOPE.1"]) == 1
    assert cli.main(["lint", "--profile", "P9"]) == 2
    capsys.readouterr()
    assert cli.main(["lint", "--profile", "P1", "--bind", "V12=krf_asml"]) == 1
    assert "LEAF" in capsys.readouterr().out
    assert cli.main(["lint", "--profile", "P1", "--pattern", "V0=SADP"]) == 1
    assert "MPT" in capsys.readouterr().out
    assert cli.main(["lint", "--profile", "P1", "--bind", "M4=arfi", "--pattern", "M4=SADP"]) == 0
    capsys.readouterr()
    assert cli.main(["lint", "--profile", "P1", "--bind", "V12=nikon"]) == 2
    assert cli.main(["--root", str(tmp_path), "lint"]) == 0  # falls back to the source checkout


def test_build_refuses_a_profile_that_fails_lint(tech, tmp_path):
    with pytest.raises(build.LintFailed) as e:
        build.generate(tech.with_binding("P1", BM1="krf_canon"), tmp_path)
    assert e.value.profile == "P1"
    assert not any(tmp_path.iterdir())


def test_check_reports_stale_files(tech, tmp_path):
    shutil.copytree(ROOT / "tech", tmp_path / "tech")
    files = build.generate(schema.load(tmp_path), tmp_path)
    assert len(build.stale(files)) == len(files)
    for p, text in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    assert build.stale(files) == []
    deck = tmp_path / "drc" / "xv2n_P1.lydrc"
    deck.write_text(deck.read_text().replace("14.5", "14.0", 1))
    assert build.stale(files) == [deck]
