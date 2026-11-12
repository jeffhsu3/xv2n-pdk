"""Expand the tech table into concrete rules for one profile.

Three kinds of generated rule:

  LayerRule    width / space / area / shape for layers flagged drc = true. Independent of
               the overlay corner.
  OverlayRule  a rule whose value follows the overlay model, in one of two forms:
                 delta  value = ref + max(0, M(profile) - M(reference)), snapped up.
                        The reference profile reproduces `ref` literally; a would-be
                        relaxation is recorded but not applied.
                 shift  value = M snapped up: the worst-case displacement a borderless
                        via must survive with `landed` nm of contact left.
  InsideRule / TargetRule   structural companions.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import overlay
from .overlay import Budget
from .schema import Profile, Tech
from .units import fmt, snap_up

AXIS_OF_DIR = {"H": "x", "V": "y"}
OTHER = {"x": "y", "y": "x"}


@dataclass(frozen=True)
class LayerRule:
    id: str
    layer: str
    check: str  # width | space | c2c | area | rect | exact_x | exact_y | min_x | min_y
    value: float
    text: str


@dataclass(frozen=True)
class OverlayRule:
    id: str
    form: str  # delta | shift
    outer: str
    inner: str
    axis: str
    ref: float  # delta: reference value; shift: landed length that must remain
    source: str
    values: dict[str, float]  # per corner, on grid
    raw: dict[str, float]  # per corner, before clamp and snap
    budgets: dict[str, Budget]
    budget_ref: dict[str, Budget]
    in_deck_section: str  # "A" (baseline reads it from r[...]) or "C"
    room: str = ""  # architecture constant the value must fit into, if any

    def relaxation(self, corner: str) -> float:
        """How much the delta form would have shrunk the rule; never applied."""
        return max(0.0, self.ref - self.raw[corner]) if self.form == "delta" else 0.0

    def delta(self, corner: str) -> float:
        return self.budgets[corner].margin - self.budget_ref[corner].margin

    def cross_vendor(self) -> bool:
        b = next(iter(self.budgets.values()))
        return b.tool_a != b.tool_b and any(e.cross_vendor for e in b.path)

    def text(self, corner: str) -> str:
        v = fmt(self.values[corner])
        if self.form == "delta":
            return f"{self.id} : {self.inner} enclosure by {self.outer} in {self.axis} >= {v} nm"
        return (
            f"{self.id} : {self.inner} landed on {self.outer} in {self.axis} >= {fmt(self.ref)} nm "
            f"after a +/-{v} nm shift (drawn overlap >= {fmt(self.ref + self.values[corner])} nm)"
        )

    def derivation(self, corner: str) -> list[str]:
        b, b0 = self.budgets[corner], self.budget_ref[corner]
        lines = [f"{self.inner} [{b.tool_b}] vs {self.outer} [{b.tool_a}], corner {corner}"]
        lines += b.explain()
        if self.form == "delta":
            lines.append(f"reference profile: [{b0.tool_b}] vs [{b0.tool_a}], M0 = {b0.margin:.2f}")
            lines.append(f"ref {fmt(self.ref)} ({self.source})")
            d = b.margin - b0.margin
            if d > 0:
                lines.append(f"value = {fmt(self.ref)} + ({b.margin:.2f} - {b0.margin:.2f}) = {self.raw[corner]:.2f} -> {fmt(self.values[corner])}")
            elif d < 0:
                lines.append(f"M - M0 = {d:.2f}: relaxation of {-d:.2f} not applied, value stays {fmt(self.values[corner])}")
            else:
                lines.append(f"M = M0: value stays {fmt(self.values[corner])}")
        else:
            lines.append(f"shift = M snapped up = {fmt(self.values[corner])}; {fmt(self.ref)} nm must stay landed")
        return lines


@dataclass(frozen=True)
class InsideRule:
    id: str
    cut: str
    metal: str

    @property
    def text(self) -> str:
        return f"{self.id} : {self.cut} must be drawn inside {self.metal}"


@dataclass(frozen=True)
class TargetRule:
    id: str
    child: str
    parent: str
    tool_child: str
    tool_parent: str


@dataclass(frozen=True)
class RuleSet:
    profile: Profile
    layer_rules: tuple[LayerRule, ...]
    via_rules: tuple[OverlayRule | InsideRule, ...]
    enclosure_rules: tuple[OverlayRule, ...]
    target_rules: tuple[TargetRule, ...]

    def overlay_rules(self) -> list[OverlayRule]:
        return [r for r in self.via_rules if isinstance(r, OverlayRule)] + list(self.enclosure_rules)

    def table(self, corner: str) -> dict[str, float]:
        """Rule id -> value, as embedded in the deck."""
        return {r.id: r.values[corner] for r in self.overlay_rules()}

    def get(self, rule_id: str) -> OverlayRule:
        for r in self.overlay_rules():
            if r.id == rule_id:
                return r
        raise KeyError(rule_id)


def _overlay_rule(tech: Tech, profile: Profile, *, rule_id, form, outer, inner, axis, ref, source, section, room="") -> OverlayRule:
    reference = tech.profile(tech.reference_profile)
    values, raw, budgets, budget_ref = {}, {}, {}, {}
    for c in tech.corners:
        b = overlay.budget(tech, profile, outer, inner, c)
        b0 = overlay.budget(tech, reference, outer, inner, c)
        budgets[c], budget_ref[c] = b, b0
        if form == "delta":
            raw[c] = ref + (b.margin - b0.margin)
            values[c] = snap_up(max(ref, raw[c]), tech.dbu_nm)
        else:
            raw[c] = b.margin
            values[c] = snap_up(b.margin, tech.dbu_nm)
    return OverlayRule(rule_id, form, outer, inner, axis, ref, source, values, raw, budgets, budget_ref, section, room)


def _layer_rules(tech: Tech, profile: Profile) -> list[LayerRule]:
    out: list[LayerRule] = []
    for l in tech.layers.values():
        if not l.drc:
            continue
        n, tool = l.name, profile.binding[l.name]
        tag = f"[{tool}]"
        if l.kind == "cut":
            assert l.size is not None  # schema guarantees it for drc cuts
            for i, (axis, v) in enumerate(zip("xy", l.size), start=1):
                if axis in l.exact:
                    out.append(LayerRule(f"{n}.W.{i}", n, f"exact_{axis}", v, f"{n}.W.{i} : {n} size in {axis} = {fmt(v)} nm {tag}"))
                else:
                    out.append(LayerRule(f"{n}.W.{i}", n, f"min_{axis}", v, f"{n}.W.{i} : {n} size in {axis} >= {fmt(v)} nm {tag}"))
            out.append(LayerRule(f"{n}.S.1", n, "space", l.s, f"{n}.S.1 : {n} spacing >= {fmt(l.s)} nm {tag}"))
            out.append(LayerRule(f"{n}.G.1", n, "rect", 0.0, f"{n}.G.1 : {n} must be a rectangle {tag}"))
        else:
            out.append(LayerRule(f"{n}.W.1", n, "width", l.w, f"{n}.W.1 : {n} width >= {fmt(l.w)} nm {tag}"))
            out.append(LayerRule(f"{n}.S.1", n, "space", l.s, f"{n}.S.1 : {n} spacing >= {fmt(l.s)} nm {tag}"))
            if l.c2c:
                out.append(LayerRule(f"{n}.S.2", n, "c2c", l.c2c, f"{n}.S.2 : {n} corner-to-corner spacing >= {fmt(l.c2c)} nm {tag}"))
            if l.a_um2:
                out.append(LayerRule(f"{n}.A.1", n, "area", l.a_um2, f"{n}.A.1 : {n} area >= {l.a_um2:g} um2 {tag}"))
    return out


def build(tech: Tech, profile_name: str) -> RuleSet:
    profile = tech.profile(profile_name)
    via_rules: list[OverlayRule | InsideRule] = []
    for via in tech.vias:
        for m in (via.lower, via.upper):
            along = AXIS_OF_DIR[tech.layers[m.layer].dir]
            across = OTHER[along]
            base = f"{via.cut}.{m.layer}"
            via_rules.append(
                _overlay_rule(tech, profile, rule_id=f"{base}.EN.1", form="delta", outer=m.layer, inner=via.cut,
                              axis=along, ref=m.en, source=via.source, section="C")
            )
            via_rules.append(
                _overlay_rule(tech, profile, rule_id=f"{base}.OV.1", form="shift", outer=m.layer, inner=via.cut,
                              axis=across, ref=m.landed, source="landed length assumed", section="C")
            )
            via_rules.append(InsideRule(f"{base}.IN.1", via.cut, m.layer))

    enclosure_rules = [
        _overlay_rule(tech, profile, rule_id=e.id, form="delta", outer=e.outer, inner=e.inner, axis=e.axis,
                      ref=e.ref, source=e.source, section="A", room=e.room)
        for e in tech.enclosures
    ]

    target_rules = [
        TargetRule(f"XV.TGT.1.{e.child}_{e.parent}", e.child, e.parent, e.tool_child, e.tool_parent)
        for e in overlay.cross_vendor_edges(tech, profile)
        if tech.layers[e.child].kind in tech.target.kinds and tech.layers[e.parent].kind in tech.target.kinds
    ]
    return RuleSet(profile, tuple(_layer_rules(tech, profile)), tuple(via_rules), tuple(enclosure_rules), tuple(target_rules))
