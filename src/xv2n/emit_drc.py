"""Emit one self-contained KLayout DRC deck (.lydrc) for a profile."""

from __future__ import annotations

from pathlib import Path

from .rules import InsideRule, LayerRule, RuleSet
from .schema import Tech
from .units import fmt

ANGLE = {"x": 90, "y": 0}  # KLayout: an x dimension is measured between vertical edges

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<klayout-macro>
 <description>{name} DRC, profile {profile} (generated)</description>
 <version/>
 <category>drc</category>
 <prolog/>
 <epilog/>
 <doc/>
 <autorun>false</autorun>
 <autorun-early>false</autorun-early>
 <shortcut/>
 <show-in-menu>true</show-in-menu>
 <group-name>drc_scripts</group-name>
 <menu-path>tools_menu.drc.end</menu-path>
 <interpreter>dsl</interpreter>
 <dsl-interpreter-name>drc-dsl-xml</dsl-interpreter-name>
 <text><![CDATA[
"""

TAIL = """]]></text>
</klayout-macro>
"""

PROLOGUE = """\
# ---------------------------------------------------------------------------- knobs
# Batch use:
#   klayout -b -r {deck} -rd in_gds=chip.gds -rd report_file=chip.lyrdb \\
#           [-rd topcell=TOP] [-rd xv_corner=opt|nom|pes] [-rd drc_level=cell|block|chip]
#           [-rd drc_mode=full|route] [-rd drc_use_nets=1|0] [-rd drc_threads=N]
#           [-rd xv_tgt_dx_um=..] [-rd xv_tgt_dy_um=..]
# From the KLayout GUI the deck runs on the current layout and opens the marker browser.
in_gds      = ($in_gds || $input || $gds).to_s
topcell     = $topcell.to_s
report_file = $report_file.to_s
xv_corner   = ($xv_corner || "{default_corner}").to_s
drc_level   = ($drc_level || "cell").to_s
drc_mode    = ($drc_mode || "full").to_s
use_nets    = ($drc_use_nets || "1").to_s != "0"
tgt_dx      = ($xv_tgt_dx_um || {dx}).to_f
tgt_dy      = ($xv_tgt_dy_um || {dy}).to_f

{table}
r = xv_rules[xv_corner]
raise "xv_corner=#{{xv_corner}} is not one of #{{xv_rules.keys.join(', ')}}" unless r
raise "drc_level=#{{drc_level}} is not one of cell, block, chip" unless %w(cell block chip).include?(drc_level)
raise "drc_mode=#{{drc_mode}} is not one of full, route" unless %w(full route).include?(drc_mode)
raise "xv_tgt_dx_um and xv_tgt_dy_um must be positive" unless tgt_dx > 0 && tgt_dy > 0
level_block = (drc_level != "cell")
level_chip  = (drc_level == "chip")
full_mode   = (drc_mode == "full")

if in_gds.empty?
  raise "in_gds is required in batch mode" unless RBA::Application.instance.main_window
  report("{name} DRC {profile} #{{xv_corner}}")
else
  raise "report_file is required" if report_file.empty?
  topcell.empty? ? source(in_gds) : source(in_gds, topcell)
  report("{name} DRC {profile} #{{xv_corner}}", report_file)
end
deep
threads(($drc_threads || "1").to_i)
log("{name} DRC profile={profile} corner=#{{xv_corner}} level=#{{drc_level}} mode=#{{drc_mode}} nets=#{{use_nets}} tech={digest}")

# --------------------------------------------------------------------------- layers
{layers}
"""


def _ruby_table(tech: Tech, rs: RuleSet) -> str:
    lines = ["# Overlay-driven rule values in nm, one table per overlay corner (see docs/generated).", "xv_rules = {"]
    for c in tech.corners:
        lines.append(f'  "{c}" => {{')
        items = [f'"{k}" => {v:.1f}' for k, v in rs.table(c).items()]
        for i in range(0, len(items), 4):
            lines.append("    " + ", ".join(items[i : i + 4]) + ",")
        lines.append("  },")
    lines.append("}")
    return "\n".join(lines)


def _layers(tech: Tech, rs: RuleSet) -> str:
    width = max(len(l.var) for l in tech.layers.values())
    lines = []
    for l in tech.layers.values():
        tool = rs.profile.binding.get(l.name, "marker")
        lines.append(f"{l.var:<{width}} = input({l.gds}, 0)   # {tool}")
    return "\n".join(lines)


def _comment(lines: list[str]) -> list[str]:
    return [f"#   {s}" for s in lines]


def _layer_rule(r: LayerRule) -> str:
    d = f"{r.layer.lower()}_d"
    v = fmt(r.value)
    check = {
        "width": f"{d}.width({v}.nm, projection)",
        "space": f"{d}.space({v}.nm, projection)",
        "space_cut": f"{d}.space({v}.nm, euclidian)",
        "c2c": f"{d}.space({v}.nm, euclidian, projecting < 1.dbu)",
        "area": f"{d}.with_area(nil, {r.value:g}.um2)",
        "rect": f"{d}.non_rectangles",
        "exact_x": f"{d}.drc(width(projection) != {v}.nm).with_angle(90)",
        "exact_y": f"{d}.drc(width(projection) != {v}.nm).with_angle(0)",
        "min_x": f"{d}.width({v}.nm, projection).with_angle(90)",
        "min_y": f"{d}.width({v}.nm, projection).with_angle(0)",
    }[r.check]
    return f'{check}.output("{r.id}", "{r.text}")'


def _section_b(tech: Tech, rs: RuleSet) -> list[str]:
    out = [
        "################################################################################",
        "# Section B: width / space / area for the relaxed-pitch layers (GT2N checks none)",
        "# Geometry inside an XVTGT marker is metrology, not circuit, and is exempt.",
        "################################################################################",
    ]
    marker = tech.target.marker.lower()
    current = None
    for r in rs.layer_rules:
        if r.layer != current:
            current = r.layer
            l = tech.layers[r.layer]
            tool = tech.tools[rs.profile.binding[r.layer]]
            out.append("")
            out.append(f"# {r.layer}: {tool.name} ({tool.vendor} {tool.model}), resolution {fmt(tool.resolution_nm)} nm")
            out.append(f"{l.var}_d = {l.var}.not_inside({marker})")
        if r.check == "space" and tech.layers[r.layer].kind == "cut":
            r = LayerRule(r.id, r.layer, "space_cut", r.value, r.text)
        out.append(_layer_rule(r))
    return out


def _section_c(tech: Tech, rs: RuleSet) -> list[str]:
    out = [
        "",
        "################################################################################",
        "# Section C: via rules. Values come from the overlay model through r[...].",
        "#   EN  enclosure along the wire: GT2N's value plus the overlay delta of the tools",
        "#   OV  across the wire the cut is borderless: the contact left after a worst-case",
        "#       shift must still be the landed minimum",
        "#   IN  the cut is drawn inside the metal (enclosing() does not flag a protruding cut)",
        f"# Derivations are shown for the {tech.default_corner} corner.",
        "################################################################################",
    ]
    for r in rs.via_rules:
        if isinstance(r, InsideRule):
            out.append(f'{r.cut.lower()}_d.not_inside({r.metal.lower()}).output("{r.id}", "{r.text}")')
            continue
        cut, metal = f"{r.inner.lower()}_d", r.outer.lower()
        key = f'r["{r.id}"]'
        if r.form == "delta":
            out.append("")
            tag = "CROSS-VENDOR" if r.cross_vendor() else "same vendor"
            out.append(f"# ---- {r.inner} on {r.outer} ({tag}) " + "-" * max(4, 52 - len(r.inner) - len(r.outer) - len(tag)))
            out += _comment(r.derivation(tech.default_corner))
            out.append(
                f'{metal}.enclosing({cut}, {key}.nm, projection).with_angle({ANGLE[r.axis]})'
                f'.output("{r.id}", "{r.id} : {r.inner} enclosure by {r.outer} in {r.axis} >= #{{{key}}} nm")'
            )
        else:
            out += _comment([r.derivation(tech.default_corner)[-1]])
            mv = "(sg * {k}).nm, 0.0" if r.axis == "x" else "0.0, (sg * {k}).nm"
            mv = mv.format(k=key)
            out.append(
                f"[1, -1].map {{ |sg| ({cut} & {metal}.moved({mv})).width({fmt(r.ref)}.nm, projection).with_angle({ANGLE[r.axis]}) }}"
                f'.reduce(:+).output("{r.id}", "{r.id} : {r.inner} landed on {r.outer} in {r.axis} >= {fmt(r.ref)} nm after a +/-#{{{key}}} nm shift")'
            )
    return out


def _section_d(tech: Tech, rs: RuleSet) -> list[str]:
    out = [
        "",
        "################################################################################",
        "# Section D: in-die overlay targets for cross-vendor alignment edges (chip level)",
        "# A target is an XVTGT marker shape that holds geometry of both layers of the pair.",
        "# Every point of the chip must lie within tgt_dx (across the slit) / tgt_dy (along",
        "# the scan) of one, so the cross-vendor fingerprint can be measured and corrected",
        "# per field.",
        "################################################################################",
    ]
    if not rs.target_rules:
        out.append("# No cross-vendor alignment edge in this profile: nothing to check.")
        return out
    marker = tech.target.marker.lower()
    out.append("if level_chip")
    out.append("  chip = extent")
    for t in rs.target_rules:
        a, b = t.child.lower(), t.parent.lower()
        out.append(f"  # {t.child} [{t.tool_child}] aligns to {t.parent} [{t.tool_parent}]")
        out.append(
            f'  (chip - {marker}.interacting({a}).interacting({b}).sized(tgt_dx.um, tgt_dy.um))'
            f'.output("{t.id}", "{t.id} : no {t.child}/{t.parent} overlay target within #{{tgt_dx}} x #{{tgt_dy}} um")'
        )
    out.append("else")
    out.append('  log("XV.TGT.1 runs at drc_level=chip only")')
    out.append("end")
    return out


def render(tech: Tech, rs: RuleSet, baseline: str) -> str:
    p = rs.profile
    deck = f"drc/{tech.name.lower()}_{p.name}.lydrc"
    moved = sorted(l for l, t in p.binding.items() if t != tech.profile(tech.reference_profile).binding[l])
    header = [
        f"# {tech.name} DRC deck, profile {p.name}: {p.description}",
        f"# GENERATED by `python -m xv2n build` from tech/xv2n.toml and tech/gt2n_baseline.drc.in",
        f"# (tech digest {tech.digest}). Do not edit; change the tech table and rebuild.",
        "#",
        f"# {tech.name} is a fictional process. Layers rebound from the reference profile "
        f"{tech.reference_profile}:",
    ]
    if moved:
        by_tool: dict[str, list[str]] = {}
        for l in moved:
            by_tool.setdefault(p.binding[l], []).append(l)
        for tool, ls in by_tool.items():
            ls.sort(key=lambda n: tech.layers[n].seq)
            header.append(f"#   {tool} ({tech.tools[tool].vendor} {tech.tools[tool].model}): {' '.join(ls)}")
    else:
        header.append("#   none")
    header += ["", ""]
    prologue = PROLOGUE.format(
        deck=deck,
        name=tech.name,
        profile=p.name,
        default_corner=tech.default_corner,
        dx=tech.target.dx_um,
        dy=tech.target.dy_um,
        table=_ruby_table(tech, rs),
        layers=_layers(tech, rs),
        digest=tech.digest,
    )
    body = "\n".join(header) + prologue + "\n" + baseline.rstrip("\n") + "\n\n"
    body += "\n".join(_section_b(tech, rs) + _section_c(tech, rs) + _section_d(tech, rs)) + "\n"
    if "]]>" in body:
        raise ValueError("deck text contains ']]>' and cannot be wrapped in CDATA")
    return HEAD.format(name=tech.name, profile=p.name) + body + TAIL


def write(tech: Tech, rs: RuleSet, root: Path) -> tuple[Path, str]:
    baseline = (root / "tech" / "gt2n_baseline.drc.in").read_text()
    return root / "drc" / f"{tech.name.lower()}_{rs.profile.name}.lydrc", render(tech, rs, baseline)
