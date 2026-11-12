"""Optional: run the decks on GT2N's own standard cells.

    GT2N_ROOT=/path/to/GT2N uv run pytest -m gt2n

The cells are placed side by side under one top cell; KLayout's deep mode reports each
marker in the cell it belongs to. Set XV2N_UPDATE_SNAPSHOT=1 to rewrite the expected
violations after a deliberate change to the baseline rules.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import gdstk
import pytest
from conftest import needs_klayout, run_drc
from layouts import gallery

GT2N = Path(os.environ.get("GT2N_ROOT", "")).expanduser() if os.environ.get("GT2N_ROOT") else None
LIBS = sorted((GT2N / "gds").glob("gt2_6t_std_cells_*.gds")) if GT2N else []
SNAPSHOT = Path(__file__).parent / "data" / "gt2n_p0_expected.json"

pytestmark = [pytest.mark.gt2n, needs_klayout, pytest.mark.skipif(not LIBS, reason="set GT2N_ROOT to a GT2N checkout")]


def lib_name(path: Path) -> str:
    return path.stem.removeprefix("gt2_6t_std_cells_")


def flavour(path: Path) -> str:
    return lib_name(path).split("_")[0]


@pytest.fixture(scope="module")
def galleries(tmp_path_factory) -> dict[str, tuple[Path, list[str]]]:
    out = tmp_path_factory.mktemp("gt2n")
    result = {}
    for src in LIBS:
        dst = out / f"{lib_name(src)}.gds"
        result[lib_name(src)] = (dst, gallery(src, dst))
    return result


def cells_by_rule(profile: str, gds: Path, report: Path, corner: str = "nom") -> dict[str, list[str]]:
    res = run_drc(profile, gds, report, topcell="GALLERY", xv_corner=corner)
    assert res.returncode == 0, res.output
    out: dict[str, set[str]] = {}
    for m in res.markers:
        out.setdefault(m.rule, set()).add(m.cell)
    return {rule: sorted(cells) for rule, cells in sorted(out.items())}


@pytest.fixture(scope="module")
def p0(galleries, tmp_path_factory) -> dict[str, dict[str, list[str]]]:
    out = tmp_path_factory.mktemp("gt2n_p0")
    return {lib: cells_by_rule("P0", gds, out / f"{lib}.lyrdb") for lib, (gds, _) in galleries.items()}


def test_reference_profile_matches_the_recorded_violations(p0):
    if os.environ.get("XV2N_UPDATE_SNAPSHOT"):
        SNAPSHOT.write_text(json.dumps(p0, indent=1, sort_keys=True) + "\n")
    assert p0 == json.loads(SNAPSHOT.read_text())


def test_every_library_was_checked(galleries):
    assert len(galleries) == 10
    assert all(len(cells) == 72 for _, cells in galleries.values())


@pytest.mark.parametrize("src", LIBS, ids=lib_name)
def test_implant_room_matches_the_tech_table(tech, gds_of, src):
    """architecture.flavors.*.implant_room_nm is the tightest NSEL/PSEL-over-ACT enclosure
    in the library."""
    room = None
    implants = {gds_of["NSEL"], gds_of["PSEL"]}
    for cell in gdstk.read_gds(str(src)).top_level():
        if not isinstance(cell, gdstk.Cell):
            continue
        boxes = [(p.layer, p.bounding_box()) for p in cell.get_polygons() if p.datatype == 0]
        acts = [b for layer, b in boxes if layer == gds_of["ACT"]]
        for layer, ((ix0, iy0), (ix1, iy1)) in boxes:
            if layer not in implants:
                continue
            for (ax0, ay0), (ax1, ay1) in acts:
                if iy0 <= ay0 and ay1 <= iy1 and ix0 < ax1 and ax0 < ix1:
                    here = min(ay0 - iy0, iy1 - ay1) * 1000
                    room = here if room is None else min(room, here)
    assert room == pytest.approx(tech.flavors[flavour(src)]["implant"])


@pytest.mark.parametrize("lib", ["w13_svt", "w31_svt"])
def test_canon_islands_leave_the_standard_cells_alone(galleries, p0, tmp_path, lib):
    assert cells_by_rule("P1", galleries[lib][0], tmp_path / "p1.lyrdb") == p0[lib]
    assert cells_by_rule("P1", galleries[lib][0], tmp_path / "p1_pes.lyrdb", corner="pes") == p0[lib]


@pytest.mark.parametrize("lib", ["w13_svt", "w31_svt"])
def test_implants_on_canon_decide_which_flavour_survives(tech, rulesets, galleries, p0, tmp_path, lib):
    gds, cells = galleries[lib]
    room = tech.flavors[lib.split("_")[0]]["implant"]
    for corner in tech.corners:
        got = cells_by_rule("P2", gds, tmp_path / f"p2_{corner}.lyrdb", corner=corner)
        for rule in ("NSEL.3", "PSEL.3"):
            fits = rulesets["P2"].get(rule).values[corner] <= room
            assert got.get(rule, []) == ([] if fits else cells), (lib, corner, rule)
        # nothing else changes except the implant-family enclosures
        other = {r: c for r, c in got.items() if r not in {e.id for e in tech.enclosures}}
        assert other == p0[lib], (lib, corner)
