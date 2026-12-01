"""Overlay between two layers as a function of the tools that print them.

Two-part model (all terms 3-sigma, nm):

    ovl(a, b) = RSS( S[tool(a)][tool(b)],          systematic tool-pair mismatch
                     sqrt(sum r_e^2 over the path), random, one term per alignment edge
                     bond )                         only if a and b are on different sides

    r_e       = RSS( align_random(tool of the edge's child),
                     backside_edge if the child is a back-side layer )

    M(a, b)   = RSS( ovl(a, b), CDU(a) / 2, CDU(b) / 2 )

The systematic term belongs to the tool pair, not to the path: two Canon layers aligned
to the same ASML parent do not pay the cross-vendor mismatch against each other. M has the
form of ASAP7's edge-placement budget, with its single machine-to-machine overlay replaced
by the tool-pair matrix.
"""

from __future__ import annotations

from dataclasses import dataclass

from .schema import SPACER_MPT, Profile, Tech
from .units import rss


@dataclass(frozen=True)
class Edge:
    child: str
    parent: str
    tool_child: str
    tool_parent: str
    random_nm: float
    cross_vendor: bool


@dataclass(frozen=True)
class Budget:
    a: str
    b: str
    tool_a: str
    tool_b: str
    corner: str
    s_pair: float
    path: tuple[Edge, ...]
    r_path: float
    bond: float
    ovl: float
    half_cdu_a: float
    half_cdu_b: float
    margin: float

    @property
    def rest(self) -> float:
        """Everything in the margin except the tool-pair term."""
        return rss(self.r_path, self.bond, self.half_cdu_a, self.half_cdu_b)

    def explain(self) -> list[str]:
        if self.a == self.b and not self.path and self.s_pair == 0.0:
            return [
                f"self-aligned spacer ({self.a}): spacer CDU = {self.ovl:.2f}",
                f"margin M = {self.margin:.2f}",
            ]
        if self.a == self.b and self.path:
            if len(self.path) == 2 and self.path[0].parent == self.path[1].parent:
                hops = f"{self.a}[mask1] -> {self.path[0].parent} <- {self.a}[mask2]"
            else:
                hops = f"{self.a}[mask2] -> {self.a}[mask1]"
        elif self.path:
            hops = " -> ".join([self.path[0].child] + [e.parent for e in self.path])
        else:
            hops = self.a
        lines = [
            f"S[{self.tool_a}][{self.tool_b}] = {self.s_pair:.2f} ({self.corner})",
            f"alignment path {hops}: random = {self.r_path:.2f}"
            + (f" from {', '.join(f'{e.random_nm:.2f}' for e in self.path)}" if len(self.path) > 1 else ""),
        ]
        if self.bond:
            lines.append(f"wafer-bond term = {self.bond:.2f}")
        lines.append(f"overlay = {self.ovl:.2f}")
        lines.append(f"CDU/2 = {self.half_cdu_a:.2f} ({self.a}), {self.half_cdu_b:.2f} ({self.b})")
        lines.append(f"margin M = {self.margin:.2f}")
        return lines


def chain(tech: Tech, layer: str) -> list[str]:
    """The layer and its alignment ancestors up to the root."""
    out = [layer]
    while tech.layers[out[-1]].parent:
        out.append(tech.layers[out[-1]].parent)
    return out


def edge(tech: Tech, profile: Profile, child: str) -> Edge:
    l = tech.layers[child]
    tc, tp = profile.binding[child], profile.binding[l.parent]
    random = rss(tech.tools[tc].align_random_nm, tech.backside_edge_nm if l.side == "back" else 0.0)
    return Edge(child, l.parent, tc, tp, random, tech.tools[tc].vendor != tech.tools[tp].vendor)


def alignment_edges(tech: Tech, profile: Profile) -> list[Edge]:
    """Every alignment edge, in exposure order of the child."""
    kids = [l for l in tech.layers.values() if l.printed and l.parent]
    return [edge(tech, profile, l.name) for l in sorted(kids, key=lambda l: l.seq)]


def cross_vendor_edges(tech: Tech, profile: Profile) -> list[Edge]:
    return [e for e in alignment_edges(tech, profile) if e.cross_vendor]


def path(tech: Tech, profile: Profile, a: str, b: str) -> tuple[Edge, ...]:
    """Alignment edges between a and b, through their lowest common ancestor."""
    ca, cb = chain(tech, a), chain(tech, b)
    common = next(x for x in ca if x in set(cb))
    up = ca[: ca.index(common)]
    down = cb[: cb.index(common)]
    return tuple(edge(tech, profile, c) for c in up) + tuple(edge(tech, profile, c) for c in reversed(down))


def budget(tech: Tech, profile: Profile, a: str, b: str, corner: str) -> Budget:
    ta, tb = profile.binding[a], profile.binding[b]
    edges = path(tech, profile, a, b)
    s_pair = tech.s(ta, tb, corner)
    r_path = rss(*(e.random_nm for e in edges))
    bond = tech.bond_nm if tech.layers[a].side != tech.layers[b].side else 0.0
    ovl = rss(s_pair, r_path, bond)
    ha, hb = tech.tools[ta].cdu_nm / 2, tech.tools[tb].cdu_nm / 2
    return Budget(a, b, ta, tb, corner, s_pair, edges, r_path, bond, ovl, ha, hb, rss(ovl, ha, hb))


def mpt_budget(tech: Tech, profile: Profile, layer: str, corner: str, scheme: str | None = None) -> Budget:
    """Mask-to-mask overlay budget between two exposures of a multi-patterned layer.

    LELE / LELELE exposures each align to the layer's alignment parent (two alignment
    edges) and pay the tool's own matched-machine S[tool][tool] plus CDU/2 per mask.
    SADP / SAQP adjacent edges are defined by a self-aligned ALD spacer, so they carry
    only the spacer uniformity term rather than scanner-to-scanner overlay.
    """
    tool = profile.binding[layer]
    pat = scheme or profile.pattern(layer)
    if pat in SPACER_MPT:
        sc = tech.mpt.spacer_cdu_nm
        return Budget(layer, layer, tool, tool, corner, 0.0, (), 0.0, 0.0, sc, 0.0, 0.0, sc)
    l = tech.layers[layer]
    if l.parent:
        e = edge(tech, profile, layer)
        edges: tuple[Edge, ...] = (e, e)
    else:
        r = rss(tech.tools[tool].align_random_nm, tech.backside_edge_nm if l.side == "back" else 0.0)
        edges = (Edge(layer, layer, tool, tool, r, False),)
    s_pair = tech.s(tool, tool, corner)
    r_path = rss(*(e.random_nm for e in edges))
    ovl = rss(s_pair, r_path)
    hc = tech.tools[tool].cdu_nm / 2
    return Budget(layer, layer, tool, tool, corner, s_pair, edges, r_path, 0.0, ovl, hc, hc, rss(ovl, hc, hc))


def sram_overlay_delta(tech: Tech, profile: Profile, corner: str) -> tuple[float, str, Budget | None, Budget | None]:
    """Worst positive overlay margin delta across tech.memory.sram_layers against their parents."""
    ref = tech.profile(tech.reference_profile)
    worst = 0.0
    worst_layer = ""
    worst_b: Budget | None = None
    worst_b0: Budget | None = None
    for name in tech.memory.sram_layers:
        parent = tech.layers[name].parent
        b = budget(tech, profile, name, parent, corner)
        b0 = budget(tech, ref, name, parent, corner)
        delta = b.margin - b0.margin
        if delta > worst:
            worst, worst_layer, worst_b, worst_b0 = delta, name, b, b0
    return worst, worst_layer, worst_b, worst_b0


def s_for_margin(b: Budget, margin: float) -> float | None:
    """The tool-pair overlay at which this pair's margin equals `margin`; None if the
    other terms alone already exceed it."""
    room = margin * margin - b.rest * b.rest
    return room**0.5 if room > 0 else None
