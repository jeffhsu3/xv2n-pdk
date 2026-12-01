"""Expand the tech table into concrete rules for one profile.

Five kinds of generated rule:

  LayerRule    width / space / area / shape for layers flagged drc = true. Independent of
               the overlay corner.
  OverlayRule  a rule whose value follows the overlay model, in one of two forms:
                 delta  value = ref + max(0, M(profile) - M(reference)), snapped up.
                        The reference profile reproduces `ref` literally; a would-be
                        relaxation is recorded but not applied.
                 shift  value = M snapped up: the worst-case displacement a borderless
                        via must survive with `landed` nm of contact left.
  InsideRule / TargetRule   structural companions.
  MptRule      DUV/EUV multi-patterning colouring rules (same-colour optical limit,
               mask-to-mask overlay-driven different-colour spacing & stitch overlap,
               odd-cycle / colourability and strict-colouring checks).
  MemoryRule   redundant row/column repair, MBIST/BISR wrapper, and eFuse repair rules
               whose spare counts and collar width scale with cross-vendor SRAM overlay.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import overlay
from .overlay import Budget
from .schema import LITHO_MPT, PATTERN_MULT, SPACER_MPT, Profile, Tech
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
    in_deck_section: str  # "A" (baseline reads it from r[...]), "C", or "E"
    room: str = ""  # architecture constant the value must fit into, if any
    desc: str = ""  # optional human description prefix overriding the enclosure template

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
        if self.desc:
            return f"{self.id} : {self.desc} >= {v} nm"
        if self.form == "delta":
            return f"{self.id} : {self.inner} enclosure by {self.outer} in {self.axis} >= {v} nm"
        return (
            f"{self.id} : {self.inner} landed on {self.outer} in {self.axis} >= {fmt(self.ref)} nm "
            f"after a +/-{v} nm shift (drawn overlap >= {fmt(self.ref + self.values[corner])} nm)"
        )

    def derivation(self, corner: str) -> list[str]:
        b, b0 = self.budgets[corner], self.budget_ref[corner]
        if self.inner == self.outer:
            lines = [f"{self.inner} mask-to-mask [{b.tool_a}], corner {corner}"]
        else:
            lines = [f"{self.inner} [{b.tool_b}] vs {self.outer} [{b.tool_a}], corner {corner}"]
        lines += b.explain()
        if self.form == "delta":
            if self.inner == self.outer:
                lines.append(f"reference profile: [{b0.tool_a}] mask-to-mask, M0 = {b0.margin:.2f}")
            else:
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
class MptRule:
    id: str
    layer: str
    tool: str
    scheme: str  # LELE | LELELE | SADP | SAQP
    colors: int
    check: str  # same_color | diff_color | stitch | overlap | mix | uncolored | bad_color | odd_cycle | unidir
    value: float  # nm (static checks) or 0.0 when corner-dependent / structural
    text: str
    overlay_rule: OverlayRule | None = None


@dataclass(frozen=True)
class MemoryRule:
    id: str
    check: str  # row_req | row_in | row_span | row_full | col_req | col_in | col_span | col_full | max_area | tgt_ko | bist_req | bist_collar | bist_orphan | bist_area | fuse_req | fuse_area | fuse_ko | fuse_pwr
    level: str  # block | chip
    static_text: str
    ref: float = 0.0
    values: dict[str, float] | None = None
    spares: dict[str, int] | None = None
    extra_spares: dict[str, int] | None = None
    deltas: dict[str, tuple[float, str, Budget | None, Budget | None]] | None = None
    step_nm: float = 0.0
    per_nm: float = 0.0

    @property
    def corner_dependent(self) -> bool:
        return self.values is not None

    def text(self, corner: str) -> str:
        if self.values is None:
            return f"{self.id} : {self.static_text}"
        v = fmt(self.values[corner])
        if self.spares is not None:
            return f"{self.id} : {self.static_text} >= {v} nm ({self.spares[corner]} spare(s))"
        return f"{self.id} : {self.static_text} >= {v} nm"

    def derivation(self, corner: str) -> list[str]:
        if self.values is None or self.deltas is None or self.extra_spares is None:
            return [self.static_text]
        delta, layer, b, b0 = self.deltas[corner]
        extra = self.extra_spares[corner]
        lines = [f"memory DFY/BIST rule, corner {corner}"]
        if layer and b is not None and b0 is not None:
            lines.append(f"driving SRAM layer: {layer} [{b.tool_a}] vs {b.b} [{b.tool_b}]")
            lines += b.explain()
            lines.append(f"reference profile margin M0 = {b0.margin:.2f}; delta = M - M0 = {delta:+.2f} nm")
        else:
            lines.append("no SRAM layer has a positive overlay delta over the reference profile (delta = 0.00 nm)")
        lines.append(f"extra spares = floor({delta:.2f} / {fmt(self.per_nm)}) = {extra}")
        if self.spares is not None:
            base = self.spares[corner] - extra
            lines.append(f"spares = {base} + {extra} = {self.spares[corner]}; value = {self.spares[corner]} * {fmt(self.step_nm)} = {fmt(self.values[corner])} nm")
        else:
            lines.append(f"value = {fmt(self.ref)} + {extra} * {fmt(self.step_nm)} = {fmt(self.values[corner])} nm")
        return lines


@dataclass(frozen=True)
class RuleSet:
    profile: Profile
    layer_rules: tuple[LayerRule, ...]
    via_rules: tuple[OverlayRule | InsideRule, ...]
    enclosure_rules: tuple[OverlayRule, ...]
    target_rules: tuple[TargetRule, ...]
    mpt_rules: tuple[MptRule, ...] = ()
    memory_rules: tuple[MemoryRule, ...] = ()

    def overlay_rules(self) -> list[OverlayRule]:
        mpt_ov = [r.overlay_rule for r in self.mpt_rules if r.overlay_rule is not None]
        return [r for r in self.via_rules if isinstance(r, OverlayRule)] + list(self.enclosure_rules) + mpt_ov

    def corner_memory_rules(self) -> list[MemoryRule]:
        return [r for r in self.memory_rules if r.corner_dependent]

    def table(self, corner: str) -> dict[str, float]:
        """Rule id -> value, as embedded in the deck."""
        out = {r.id: r.values[corner] for r in self.overlay_rules()}
        for r in self.corner_memory_rules():
            assert r.values is not None
            out[r.id] = r.values[corner]
        return out

    def get(self, rule_id: str) -> OverlayRule | MemoryRule:
        for r in self.overlay_rules():
            if r.id == rule_id:
                return r
        for r in self.corner_memory_rules():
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


def _mpt_overlay_rule(tech: Tech, profile: Profile, *, rule_id, layer, scheme, axis, ref, source, desc) -> OverlayRule:
    reference = tech.profile(tech.reference_profile)
    values, raw, budgets, budget_ref = {}, {}, {}, {}
    for c in tech.corners:
        b = overlay.mpt_budget(tech, profile, layer, c, scheme=scheme)
        b0 = overlay.mpt_budget(tech, reference, layer, c, scheme=scheme)
        budgets[c], budget_ref[c] = b, b0
        raw[c] = ref + (b.margin - b0.margin)
        values[c] = snap_up(max(ref, raw[c]), tech.dbu_nm)
    return OverlayRule(rule_id, "delta", layer, layer, axis, ref, source, values, raw, budgets, budget_ref, "E", desc=desc)


def same_color_space_nm(tech: Tech, profile: Profile, layer_name: str) -> float:
    """Optical single-mask minimum spacing: 2 * tool.resolution_nm - w, snapped up to grid."""
    l = tech.layers[layer_name]
    tool = tech.tools[profile.binding[layer_name]]
    return snap_up(max(2.0 * tool.resolution_nm - l.w, l.s), tech.dbu_nm)


def _mpt_rules(tech: Tech, profile: Profile) -> list[MptRule]:
    out: list[MptRule] = []
    for l in sorted((l for l in tech.layers.values() if l.printed), key=lambda l: l.seq):
        scheme = profile.pattern(l.name)
        if scheme == "SE":
            continue
        n = l.name
        tool_name = profile.binding[n]
        colors = PATTERN_MULT[scheme]
        s_same = same_color_space_nm(tech, profile, n)
        tag = f"[{tool_name} {scheme}]"
        axis = AXIS_OF_DIR.get(l.dir, "xy")

        out.append(MptRule(
            f"{n}.MP.SC.1", n, tool_name, scheme, colors, "same_color", s_same,
            f"{n}.MP.SC.1 : {n} same-colour spacing >= {fmt(s_same)} nm {tag}",
        ))

        dc_ov = _mpt_overlay_rule(
            tech, profile, rule_id=f"{n}.MP.DC.1", layer=n, scheme=scheme, axis="xy",
            ref=l.s, source=f"drawn space {fmt(l.s)} nm + mask-to-mask overlay delta",
            desc=f"{n} different-colour spacing",
        )
        out.append(MptRule(
            dc_ov.id, n, tool_name, scheme, colors, "diff_color", 0.0,
            f"{dc_ov.id} : {n} different-colour spacing >= r[{dc_ov.id}] nm {tag}",
            overlay_rule=dc_ov,
        ))

        if scheme in LITHO_MPT and l.kind == "line" and l.dir:
            st_ov = _mpt_overlay_rule(
                tech, profile, rule_id=f"{n}.MP.ST.1", layer=n, scheme=scheme, axis=axis,
                ref=tech.mpt.stitch_min_nm, source="mpt.stitch_min_nm + mask-to-mask overlay delta",
                desc=f"{n} different-colour stitch overlap in {axis}",
            )
            out.append(MptRule(
                st_ov.id, n, tool_name, scheme, colors, "stitch", 0.0,
                f"{st_ov.id} : {n} different-colour stitch overlap >= r[{st_ov.id}] nm in {axis} and >= {fmt(l.w)} nm across {tag}",
                overlay_rule=st_ov,
            ))
        else:
            out.append(MptRule(
                f"{n}.MP.OV.1", n, tool_name, scheme, colors, "overlap", 0.0,
                f"{n}.MP.OV.1 : {n} different-colour shapes must not touch or overlap {tag}",
            ))

        out.append(MptRule(
            f"{n}.MP.MIX.1", n, tool_name, scheme, colors, "mix", s_same,
            f"{n}.MP.MIX.1 : {n} uncoloured shape (dt 0) must not mix within {fmt(s_same)} nm of coloured shapes {tag}",
        ))
        out.append(MptRule(
            f"{n}.MP.COL.1", n, tool_name, scheme, colors, "uncolored", 0.0,
            f"{n}.MP.COL.1 : {n} uncoloured shape (dt 0) forbidden when drc_mpt_colored=1 {tag}",
        ))
        if len(tech.mpt.mask_datatypes) > colors:
            out.append(MptRule(
                f"{n}.MP.COL.2", n, tool_name, scheme, colors, "bad_color", 0.0,
                f"{n}.MP.COL.2 : {n} mask datatype outside 1..{colors} is invalid for {colors}-mask {scheme} {tag}",
            ))
        if scheme in LITHO_MPT:
            out.append(MptRule(
                f"{n}.MP.ODD.1", n, tool_name, scheme, colors, "odd_cycle", s_same,
                f"{n}.MP.ODD.1 : {n} uncoloured conflict graph at < {fmt(s_same)} nm must be {colors}-colourable {tag}",
            ))
        if scheme in SPACER_MPT:
            out.append(MptRule(
                f"{n}.MP.DIR.1", n, tool_name, scheme, colors, "unidir", 0.0,
                f"{n}.MP.DIR.1 : {n} spacer-defined {scheme} layer must be 1D rectangles (no bends) {tag}",
            ))
    return out


def _memory_rules(tech: Tech, profile: Profile) -> list[MemoryRule]:
    m = tech.memory
    deltas: dict[str, tuple[float, str, Budget | None, Budget | None]] = {}
    extra: dict[str, int] = {}
    rows_n: dict[str, int] = {}
    cols_n: dict[str, int] = {}
    row_vals: dict[str, float] = {}
    col_vals: dict[str, float] = {}
    collar_vals: dict[str, float] = {}

    for c in tech.corners:
        d, lyr, b, b0 = overlay.sram_overlay_delta(tech, profile, c)
        deltas[c] = (d, lyr, b, b0)
        ex = int(math.floor(d / m.extra_spare_per_nm + 1e-9)) if d > 0 else 0
        extra[c] = ex
        rows_n[c] = m.base_spare_rows + ex
        cols_n[c] = m.base_spare_cols + ex
        row_vals[c] = snap_up(rows_n[c] * m.bitcell_row_pitch_nm, tech.dbu_nm)
        col_vals[c] = snap_up(cols_n[c] * m.bitcell_col_pitch_nm, tech.dbu_nm)
        collar_vals[c] = snap_up(m.bist_collar_nm + ex * m.bist_collar_per_spare_nm, tech.dbu_nm)

    pwr = "/".join(m.fuse_power_layers)
    return [
        MemoryRule("MEM.RED.ROW.1", "row_req", "block", f"{m.array_marker} >= {m.min_array_area_um2:g} um2 must contain a {m.row_marker} spare-row band"),
        MemoryRule("MEM.RED.ROW.2", "row_in", "block", f"{m.row_marker} must lie inside {m.array_marker}"),
        MemoryRule(
            "MEM.RED.ROW.3", "row_span", "block",
            f"{m.row_marker} vertical spare-row band height",
            ref=snap_up(m.base_spare_rows * m.bitcell_row_pitch_nm, tech.dbu_nm),
            values=row_vals, spares=rows_n, extra_spares=extra, deltas=deltas,
            step_nm=m.bitcell_row_pitch_nm, per_nm=m.extra_spare_per_nm,
        ),
        MemoryRule("MEM.RED.ROW.4", "row_full", "block", f"{m.row_marker} must span the full horizontal width of {m.array_marker}"),
        MemoryRule("MEM.RED.COL.1", "col_req", "block", f"{m.array_marker} >= {m.min_array_area_um2:g} um2 must contain a {m.col_marker} spare-column band"),
        MemoryRule("MEM.RED.COL.2", "col_in", "block", f"{m.col_marker} must lie inside {m.array_marker}"),
        MemoryRule(
            "MEM.RED.COL.3", "col_span", "block",
            f"{m.col_marker} horizontal spare-column band width",
            ref=snap_up(m.base_spare_cols * m.bitcell_col_pitch_nm, tech.dbu_nm),
            values=col_vals, spares=cols_n, extra_spares=extra, deltas=deltas,
            step_nm=m.bitcell_col_pitch_nm, per_nm=m.extra_spare_per_nm,
        ),
        MemoryRule("MEM.RED.COL.4", "col_full", "block", f"{m.col_marker} must span the full vertical height of {m.array_marker}"),
        MemoryRule("MEM.ARR.1", "max_area", "block", f"single un-banked {m.array_marker} area must be <= {m.max_array_area_um2:g} um2"),
        MemoryRule("MEM.TGT.1", "tgt_ko", "block", f"{tech.target.marker} overlay target must not overlap {m.array_marker}"),
        MemoryRule("MEM.BIST.1", "bist_req", "block", f"every qualifying or repaired {m.array_marker} must lie inside an {m.bist_marker} wrapper"),
        MemoryRule(
            "MEM.BIST.2", "bist_collar", "block",
            f"{m.bist_marker} wrapper periphery enclosure around {m.array_marker}",
            ref=snap_up(m.bist_collar_nm, tech.dbu_nm),
            values=collar_vals, extra_spares=extra, deltas=deltas,
            step_nm=m.bist_collar_per_spare_nm, per_nm=m.extra_spare_per_nm,
        ),
        MemoryRule("MEM.BIST.3", "bist_orphan", "block", f"{m.bist_marker} wrapper must enclose at least one {m.array_marker}"),
        MemoryRule("MEM.BIST.4", "bist_area", "block", f"{m.bist_marker} wrapper periphery area outside {m.array_marker} must be >= {m.bist_min_area_um2:g} um2"),
        MemoryRule("MEM.FUSE.1", "fuse_req", "chip", f"chip with redundant memory arrays requires an {m.fuse_marker} repair fusebank (>= {m.fuse_min_area_um2:g} um2)"),
        MemoryRule("MEM.FUSE.2", "fuse_area", "block", f"{m.fuse_marker} repair fusebank area must be >= {m.fuse_min_area_um2:g} um2"),
        MemoryRule("MEM.FUSE.3", "fuse_ko", "block", f"{m.fuse_marker} blow-zone separation from {m.array_marker} must be >= {fmt(m.fuse_keepout_nm)} nm"),
        MemoryRule("MEM.FUSE.4", "fuse_pwr", "block", f"{m.fuse_marker} must connect to a thick programming power rail ({pwr})"),
    ]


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
    return RuleSet(
        profile,
        tuple(_layer_rules(tech, profile)),
        tuple(via_rules),
        tuple(enclosure_rules),
        tuple(target_rules),
        tuple(_mpt_rules(tech, profile)),
        tuple(_memory_rules(tech, profile)),
    )
