from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from xv2n import rules, schema  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KLAYOUT = shutil.which("klayout")
PROFILES = ("P0", "P1", "P2")

needs_klayout = pytest.mark.skipif(KLAYOUT is None, reason="klayout is not on PATH")


@pytest.fixture(scope="session")
def tech() -> schema.Tech:
    return schema.load(ROOT)


@pytest.fixture()
def raw() -> dict:
    """The tech table as a plain dict, for tests that break it on purpose."""
    return tomllib.loads((ROOT / "tech" / "xv2n.toml").read_text())


@pytest.fixture(scope="session")
def rulesets(tech) -> dict[str, rules.RuleSet]:
    return {p: rules.build(tech, p) for p in PROFILES}


@pytest.fixture(scope="session")
def gds_of(tech) -> dict[str, int]:
    return {l.name: l.gds for l in tech.layers.values()}


@dataclass
class Marker:
    rule: str
    cell: str
    x_um: float
    y_um: float


@dataclass
class Result:
    returncode: int
    output: str
    markers: list[Marker]

    def rules(self) -> set[str]:
        return {m.rule for m in self.markers}

    def by_cell(self) -> dict[str, set[str]]:
        out: dict[str, set[str]] = defaultdict(set)
        for m in self.markers:
            out[m.cell].add(m.rule)
        return dict(out)


_POINT = re.compile(r"(-?\d+(?:\.\d+)?(?:e-?\d+)?),(-?\d+(?:\.\d+)?(?:e-?\d+)?)")


def parse_report(path: Path) -> list[Marker]:
    markers = []
    for item in ET.parse(path).getroot().iter("item"):
        rule = (item.findtext("category") or "").strip("'")
        cell = (item.findtext("cell") or "").split(":")[0]
        pts = [(float(a), float(b)) for v in item.iter("value") for a, b in _POINT.findall(v.text or "")]
        xs, ys = [p[0] for p in pts] or [0.0], [p[1] for p in pts] or [0.0]
        markers.append(Marker(rule, cell, (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2))
    return markers


def run_drc(profile: str, gds: Path, report: Path, **knobs: str) -> Result:
    """Run a generated deck in batch mode. KLayout exits 0 even with violations, so the
    report is deleted first and must exist afterwards."""
    assert KLAYOUT is not None
    report.unlink(missing_ok=True)
    cmd = [KLAYOUT, "-b", "-r", str(ROOT / "drc" / f"xv2n_{profile}.lydrc"), "-rd", f"in_gds={gds}", "-rd", f"report_file={report}"]
    for k, v in knobs.items():
        cmd += ["-rd", f"{k}={v}"]
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=env)
    output = proc.stdout + proc.stderr
    if proc.returncode != 0 or not report.is_file():
        return Result(proc.returncode or 1, output, [])
    return Result(0, output, parse_report(report))
