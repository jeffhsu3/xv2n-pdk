"""Tech lint: is a tool assignment buildable, before any layout exists?

Each check answers one of the mix-and-match questions the DRC deck cannot:

  PRINT  can the bound tool print the layer at all?
  SHOT   do all tools share one field size and reduction (one shot map)?
  ORDER  is every alignment parent exposed before its child?
  LEAF   does any anchor-fleet layer have to align to another vendor's layer?
  FIT    do the overlay-driven rules still fit the architecture?
  MARK   which layers must carry the other vendor's alignment marks?
  TGT    does the in-die target window give enough targets per field?
  WATCH  constructs that are tight for every vendor (not a matching problem).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import overlay, rules
from .schema import PATTERN_MULT, Profile, Tech
from .units import fmt

ERROR, WARN, INFO = "ERROR", "WARN", "INFO"

MARK_FAMILY = {"diffraction": "diffraction-grating marks", "image": "image-based marks"}


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.severity:5} {self.code:5} {self.message}"


@dataclass(frozen=True)
class MarkDuty:
    layer: str  # the layer that prints the mark
    tool: str
    for_layer: str  # the layer that reads it
    for_tool: str
    family: str
    cross_vendor: bool


def mark_plan(tech: Tech, profile: Profile) -> list[MarkDuty]:
    """Every alignment edge needs a mark on the parent, of the family the child's tool reads."""
    return [
        MarkDuty(e.parent, e.tool_parent, e.child, e.tool_child, MARK_FAMILY[tech.tools[e.tool_child].sensor], e.cross_vendor)
        for e in overlay.alignment_edges(tech, profile)
    ]


def targets_per_field(tech: Tech) -> int:
    """Targets a full field needs so that every point is within the dx / dy window."""
    fx, fy = next(iter(tech.tools.values())).field_mm
    return math.ceil(fx * 1000 / (2 * tech.target.dx_um)) * math.ceil(fy * 1000 / (2 * tech.target.dy_um))


def _print(tech: Tech, profile: Profile) -> list[Finding]:
    out = []
    merged: dict[tuple, list[str]] = {}
    for l in tech.layers.values():
        if not l.printed:
            continue
        tool = tech.tools[profile.binding[l.name]]
        w = l.block_w or l.w
        s = l.block_w or l.s
        half_pitch = (w + s) / 2 * PATTERN_MULT[l.pattern]
        where = f"{l.name} on {tool.name} ({tool.model})"
        problems = []
        if half_pitch < tool.resolution_nm:
            problems.append(f"half pitch {fmt(half_pitch)} nm < resolution {fmt(tool.resolution_nm)} nm")
        if w < tool.min_cd_nm:
            problems.append(f"width {fmt(w)} nm < minimum CD {fmt(tool.min_cd_nm)} nm")
        if problems:
            out.append(Finding(ERROR, "PRINT", f"{where}: unprintable, " + " and ".join(problems)))
        elif l.block_w and ((l.w + l.s) / 2 < tool.resolution_nm or l.w < tool.min_cd_nm):
            merged.setdefault((tool.name, tool.model, l.block_w, l.w), []).append(l.name)
    for (tool_name, model, block_w, w), names in merged.items():
        out.append(Finding(WARN, "PRINT", f"{', '.join(names)} on {tool_name} ({model}): prints only as merged {fmt(block_w)} nm rows; "
                                          f"a {fmt(w)} nm cell-level shape on its own does not. Block-level shape rules for "
                                          f"these layers are not generated yet."))
    return out


def _shot(tech: Tech) -> list[Finding]:
    shots = {(t.field_mm, t.reduction) for t in tech.tools.values()}
    if len(shots) == 1:
        return []
    detail = ", ".join(f"{t.name} {t.field_mm[0]:g}x{t.field_mm[1]:g} mm {t.reduction}:1" for t in tech.tools.values())
    return [Finding(ERROR, "SHOT", f"tools do not share one field size and reduction, so layers cannot share a shot map: {detail}")]


def _order(tech: Tech) -> list[Finding]:
    return [
        Finding(ERROR, "ORDER", f"{l.name} (seq {l.seq}) aligns to {l.parent} (seq {tech.layers[l.parent].seq}), which is exposed later")
        for l in tech.layers.values()
        if l.printed and l.parent and tech.layers[l.parent].seq >= l.seq
    ]


def _leaf(tech: Tech, profile: Profile) -> list[Finding]:
    out = []
    edges = overlay.alignment_edges(tech, profile)
    for e in edges:
        vc, vp = tech.tools[e.tool_child].vendor, tech.tools[e.tool_parent].vendor
        if vc == tech.anchor_vendor and vp != tech.anchor_vendor:
            out.append(Finding(ERROR, "LEAF", f"{e.child} on {e.tool_child} ({vc}) aligns to {e.parent} on {e.tool_parent} ({vp}): "
                                              f"{vp}-printed layers may not be alignment parents of {vc}-printed layers. Everything the "
                                              f"{vc} fleet prints afterwards would inherit the {vp} grid."))
        elif vc != vp and vc != tech.anchor_vendor and vp != tech.anchor_vendor:
            out.append(Finding(ERROR, "LEAF", f"{e.child} ({vc}) aligns to {e.parent} ({vp}): two non-anchor vendors matched to each other"))
    cross = [e for e in edges if e.cross_vendor]
    if cross:
        out.append(Finding(INFO, "LEAF", f"{len(cross)} cross-vendor alignment edge(s): " + ", ".join(f"{e.child}->{e.parent}" for e in cross)))
    return out


def _fit(tech: Tech, rs: rules.RuleSet) -> list[Finding]:
    out = []
    for r in rs.overlay_rules():
        if r.form == "shift":
            width = tech.layers[r.outer].w
            for c in tech.corners:
                need = r.ref + r.values[c]
                if need > width:
                    sev = ERROR if c == tech.default_corner else WARN
                    out.append(Finding(sev, "FIT", f"{r.id} at {c}: needs {fmt(need)} nm of drawn overlap but {r.outer} is only {fmt(width)} nm wide"))
    groups: dict[tuple, list[rules.OverlayRule]] = {}
    for r in rs.enclosure_rules:
        if r.room and any(r.values[c] != r.ref for c in tech.corners):
            groups.setdefault((r.room, r.ref, *(r.values[c] for c in tech.corners)), []).append(r)
    for same in groups.values():
        r, ids = same[0], ", ".join(x.id for x in same)
        rooms = {f: v[r.room] for f, v in tech.flavors.items()}
        fits = {f: [c for c in tech.corners if r.values[c] <= room] for f, room in rooms.items()}
        for f, room in rooms.items():
            bad = [c for c in tech.corners if c not in fits[f]]
            if bad:
                vals = ", ".join(f"{c} {fmt(r.values[c])}" for c in bad)
                out.append(Finding(WARN, "FIT", f"{ids}: cell flavour {f} has {fmt(room)} nm of room, rule needs {vals} nm"))
        if rooms and not any(tech.default_corner in ok for ok in fits.values()):
            out.append(Finding(ERROR, "FIT", f"{ids}: no cell flavour fits at the {tech.default_corner} corner"))
    return out


def _mark(tech: Tech, profile: Profile) -> list[Finding]:
    groups: dict[tuple, list[str]] = {}
    for d in mark_plan(tech, profile):
        if d.cross_vendor:
            groups.setdefault((d.layer, d.tool, tech.tools[d.for_tool].vendor, d.family, d.for_tool), []).append(d.for_layer)
    return [
        Finding(INFO, "MARK", f"{layer} ({tool}) must print {vendor} {family} for {', '.join(kids)} ({for_tool})")
        for (layer, tool, vendor, family, for_tool), kids in groups.items()
    ]


def _tgt(tech: Tech, rs: rules.RuleSet) -> list[Finding]:
    if not rs.target_rules:
        return []
    n = targets_per_field(tech)
    t = tech.target
    msg = f"target window {t.dx_um:g} x {t.dy_um:g} um gives {n} targets per full field per cross-vendor pair (minimum {t.min_per_field})"
    return [Finding(INFO if n >= t.min_per_field else ERROR, "TGT", msg)]


def _watch(tech: Tech, profile: Profile) -> list[Finding]:
    out = []
    reference = tech.profile(tech.reference_profile)
    for w in tech.watches:
        worst = max(overlay.budget(tech, profile, w.a, w.b, c).margin for c in tech.corners)
        ref = max(overlay.budget(tech, reference, w.a, w.b, c).margin for c in tech.corners)
        same = "same in the reference profile" if abs(worst - ref) < 1e-9 else f"{ref:.1f} nm in the reference profile"
        sev = WARN if worst > w.room_nm else INFO
        out.append(Finding(sev, "WATCH", f"{w.a}/{w.b}: margin {worst:.1f} nm of {fmt(w.room_nm)} nm available ({same}). {w.text}"))
    return out


def run(tech: Tech, profile_name: str) -> list[Finding]:
    profile = tech.profile(profile_name)
    rs = rules.build(tech, profile_name)
    return (
        _print(tech, profile)
        + _shot(tech)
        + _order(tech)
        + _leaf(tech, profile)
        + _fit(tech, rs)
        + _mark(tech, profile)
        + _tgt(tech, rs)
        + _watch(tech, profile)
    )


def errors(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == ERROR]
