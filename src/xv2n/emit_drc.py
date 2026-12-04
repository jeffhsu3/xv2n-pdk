"""Emit one self-contained KLayout DRC deck (.lydrc) for a profile."""

from __future__ import annotations

from pathlib import Path

from .rules import AXIS_OF_DIR, InsideRule, LayerRule, MptRule, RuleSet
from .schema import PATTERN_MULT, Tech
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
#           [-rd drc_mpt=1|0] [-rd drc_mpt_colored=0|1] [-rd drc_mem=1|0]
#           [-rd xv_tgt_dx_um=..] [-rd xv_tgt_dy_um=..]
# From the KLayout GUI the deck runs on the current layout and opens the marker browser.
in_gds      = ($in_gds || $input || $gds).to_s
topcell     = $topcell.to_s
report_file = $report_file.to_s
xv_corner   = ($xv_corner || "{default_corner}").to_s
drc_level   = ($drc_level || "cell").to_s
drc_mode    = ($drc_mode || "full").to_s
use_nets    = ($drc_use_nets || "1").to_s != "0"
drc_mpt     = ($drc_mpt || "1").to_s
drc_mpt_col = ($drc_mpt_colored || "0").to_s
drc_mem     = ($drc_mem || "1").to_s
tgt_dx      = ($xv_tgt_dx_um || {dx}).to_f
tgt_dy      = ($xv_tgt_dy_um || {dy}).to_f

{table}
r = xv_rules[xv_corner]
raise "xv_corner=#{{xv_corner}} is not one of #{{xv_rules.keys.join(', ')}}" unless r
raise "drc_level=#{{drc_level}} is not one of cell, block, chip" unless %w(cell block chip).include?(drc_level)
raise "drc_mode=#{{drc_mode}} is not one of full, route" unless %w(full route).include?(drc_mode)
raise "drc_mpt=#{{drc_mpt}} is not one of 0, 1" unless %w(0 1).include?(drc_mpt)
raise "drc_mpt_colored=#{{drc_mpt_col}} is not one of 0, 1" unless %w(0 1).include?(drc_mpt_col)
raise "drc_mem=#{{drc_mem}} is not one of 0, 1" unless %w(0 1).include?(drc_mem)
raise "xv_tgt_dx_um and xv_tgt_dy_um must be positive" unless tgt_dx > 0 && tgt_dy > 0
level_block = (drc_level != "cell")
level_chip  = (drc_level == "chip")
full_mode   = (drc_mode == "full")
use_mpt     = (drc_mpt == "1")
mpt_colored = (drc_mpt_col == "1")
use_mem     = (drc_mem == "1")

if in_gds.empty?
  raise "in_gds is required in batch mode" unless RBA::Application.instance.main_window
  report("{name} DRC {profile} #{{xv_corner}}")
else
  raise "report_file is required" if report_file.empty?
  topcell.empty? ? source(in_gds) : source(in_gds, topcell)
  report("{name} DRC {profile} #{{xv_corner}}", report_file)
end
# Measure on a grid which represents both the layout coordinates and the PDK rules.
# GDS stores its unit as a floating-point number; ignore roundoff in the unit ratio.
rule_dbu = {rule_dbu_um}
unit_ratio = (source.layout.dbu / rule_dbu).rationalize(1e-10)
dbu(rule_dbu / unit_ratio.denominator)
deep
threads(($drc_threads || "1").to_i)
log("{name} DRC profile={profile} corner=#{{xv_corner}} level=#{{drc_level}} mode=#{{drc_mode}} nets=#{{use_nets}} mpt=#{{use_mpt}} mpt_col=#{{mpt_colored}} mem=#{{use_mem}} tech={digest}")

# A layer's shapes one by one for an exact size: two pieces meeting only at a corner are
# two shapes, not one the size of both.  Bends still read the layer merged as drawn.
def xv_pieces(layer)
  pieces = layer.dup
  pieces.data.min_coherence = true
  pieces
end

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
    width = max(len(l.var) + 4 for l in tech.layers.values())
    dts = tech.mpt.mask_datatypes
    lines = []
    for l in tech.layers.values():
        tool = rs.profile.binding.get(l.name, "marker")
        scheme = rs.profile.pattern(l.name) if l.printed else "SE"
        if scheme == "SE":
            lines.append(f"{l.var:<{width}} = input({l.gds}, 0)   # {tool}")
        else:
            k = PATTERN_MULT[scheme]
            lines.append(f"{l.var + '_raw':<{width}} = input({l.gds}, 0)   # {tool} ({scheme} uncoloured)")
            color_vars = []
            for idx in range(k):
                cv = f"{l.var}_c{idx + 1}"
                color_vars.append(cv)
                lines.append(f"{cv:<{width}} = input({l.gds}, {dts[idx]})   # {tool} ({scheme} mask {idx + 1})")
            extra_dts = dts[k:]
            if extra_dts:
                expr = " + ".join(f"input({l.gds}, {d})" for d in extra_dts)
                lines.append(f"{l.var + '_cx':<{width}} = {expr}   # invalid mask datatype(s) for {k}-mask {scheme}")
            lines.append(f"{l.var:<{width}} = " + " + ".join([f"{l.var}_raw", *color_vars]))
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
        # The shape's extent across the axis: `drc(width(projection) != v)` lets a cut
        # through whose other side is no longer than v.
        "exact_x": f"xv_pieces({d}).without_bbox_width({v}.nm)",
        "exact_y": f"xv_pieces({d}).without_bbox_height({v}.nm)",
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
            f'  (chip - {marker}.covering({a}).covering({b}).sized(tgt_dx.um, tgt_dy.um))'
            f'.output("{t.id}", "{t.id} : no {t.child}/{t.parent} overlay target within #{{tgt_dx}} x #{{tgt_dy}} um")'
        )
    out.append("else")
    out.append('  log("XV.TGT.1 runs at drc_level=chip only")')
    out.append("end")
    return out


MPT_HELPER = """\
def xv_mp_uncolorable(layer, s_same_nm, max_colors)
  pairs = layer.space(s_same_nm.nm, euclidian)
  return polygon_layer if pairs.data.is_empty?
  s_dbu = (s_same_nm / (1000.0 * dbu)).round
  reg = layer.interacting(pairs.edges).merged.data.dup
  reg.flatten
  polys = []
  reg.each { |p| polys << p }
  n = polys.length
  return polygon_layer if n <= max_colors
  bboxes = polys.map(&:bbox)
  order = (0...n).sort_by { |i| bboxes[i].left }
  adj = Array.new(n) { [] }
  order.each_with_index do |i, idx|
    bi = bboxes[i]
    ri = nil
    ((idx + 1)...n).each do |jdx|
      j = order[jdx]
      bj = bboxes[j]
      break if bj.left - bi.right >= s_dbu
      next if bj.bottom - bi.top >= s_dbu || bi.bottom - bj.top >= s_dbu
      ri ||= RBA::Region.new(polys[i])
      rj = RBA::Region.new(polys[j])
      unless ri.separation_check(rj, s_dbu, false, RBA::Region::Euclidian).is_empty?
        adj[i] << j
        adj[j] << i
      end
    end
  end
  bad = {}
  if max_colors == 2
    color = Array.new(n, -1)
    parent = Array.new(n, -1)
    depth = Array.new(n, 0)
    (0...n).each do |start|
      next if color[start] != -1 || adj[start].empty?
      color[start] = 0
      q = [start]
      qi = 0
      while qi < q.length
        u = q[qi]; qi += 1
        adj[u].each do |v|
          if color[v] == -1
            color[v] = 1 - color[u]
            parent[v] = u
            depth[v] = depth[u] + 1
            q << v
          elsif color[v] == color[u]
            a, b = u, v
            while depth[a] > depth[b]; bad[a] = true; a = parent[a]; end
            while depth[b] > depth[a]; bad[b] = true; b = parent[b]; end
            while a != b
              bad[a] = true; bad[b] = true
              a = parent[a]; b = parent[b]
            end
            bad[a] = true
          end
        end
      end
    end
  else
    seen = Array.new(n, false)
    (0...n).each do |start|
      next if seen[start] || adj[start].empty?
      comp = []
      q = [start]; seen[start] = true
      while !q.empty?
        u = q.shift; comp << u
        adj[u].each { |v| unless seen[v]; seen[v] = true; q << v; end }
      end
      next if comp.length <= max_colors
      comp.sort_by! { |u| -adj[u].length }
      col = {}
      steps = 0
      solve = lambda do |pos|
        return true if pos == comp.length
        steps += 1
        return false if steps > 50_000
        u = comp[pos]
        used = 0
        adj[u].each { |v| used |= (1 << col[v]) if col.key?(v) }
        max_colors.times do |c|
          next if (used & (1 << c)) != 0
          col[u] = c
          return true if solve.call(pos + 1)
          col.delete(u)
        end
        false
      end
      comp.each { |u| bad[u] = true } unless solve.call(0)
    end
  end
  out = RBA::Region.new
  bad.each_key { |i| out.insert(polys[i]) }
  DRC::DRCLayer.new(self, out)
end"""


def _section_e(tech: Tech, rs: RuleSet) -> list[str]:
    out = [
        "",
        "################################################################################",
        "# Section E: DUV/EUV multi-patterning colouring rules",
        "#   SC   same-colour optical spacing >= 2*resolution - w",
        "#   DC   different-colour spacing >= r[...], mask-to-mask overlay-driven",
        "#   ST   LELE/LELELE line stitch overlap >= r[...] along the wire and full width across",
        "#   OV   cuts and SADP/SAQP layers forbid different-colour contact/overlap",
        "#   MIX  uncoloured (dt 0) shapes may not mix near coloured shapes (dt 1..k)",
        "#   COL  strict pre-colouring signoff (drc_mpt_colored=1) and invalid mask datatypes",
        "#   ODD  uncoloured conflict graph at < s_same must be k-colourable (no odd cycle)",
        "#   DIR  SADP/SAQP spacer layers must remain 1D rectangles (no bends)",
        "################################################################################",
    ]
    if not rs.mpt_rules:
        out.append("# No multi-patterned layers in this profile.")
        return out
    out.append("if use_mpt")
    for line in MPT_HELPER.splitlines():
        out.append("  " + line)

    marker = tech.target.marker.lower()
    by_layer: dict[str, list[MptRule]] = {}
    for r in rs.mpt_rules:
        by_layer.setdefault(r.layer, []).append(r)

    for layer_name, lrules in by_layer.items():
        l = tech.layers[layer_name]
        v = l.var
        tool = tech.tools[rs.profile.binding[layer_name]]
        scheme = rs.profile.pattern(layer_name)
        k = PATTERN_MULT[scheme]
        same_space = next(r.value for r in lrules if r.check == "same_color")
        c_vars = [f"{v}_c{i}_d" for i in range(1, k + 1)]
        pairs = [(c_vars[i], c_vars[j]) for i in range(k) for j in range(i + 1, k)]
        is_local = layer_name in ("M0", "V0")
        ind = "    " if is_local else "  "

        out.append("")
        out.append(f"  # ---- {layer_name} ({tool.vendor} {tool.name}, {scheme}, {k} masks) ----")
        if is_local:
            out.append("  if full_mode")
        out.append(f"{ind}{v}_raw_d = {v}_raw.not_inside({marker})")
        for i in range(1, k + 1):
            out.append(f"{ind}{v}_c{i}_d = {v}_c{i}.not_inside({marker})")
        out.append(f"{ind}{v}_col_d = " + " + ".join(c_vars))

        for r in lrules:
            if r.check == "same_color":
                expr = " + ".join(f"{c}.space({fmt(r.value)}.nm, euclidian)" for c in c_vars)
                out.append(f'{ind}({expr}).output("{r.id}", "{r.text}")')
            elif r.check == "diff_color":
                assert r.overlay_rule is not None
                out += [ind + s for s in _comment(r.overlay_rule.derivation(tech.default_corner))]
                key = f'r["{r.id}"]'
                has_stitch = any(x.check == "stitch" for x in lrules)
                if has_stitch:
                    expr = " + ".join(f"({a} - {b}).separation({b} - {a}, {key}.nm, euclidian)" for a, b in pairs)
                else:
                    expr = " + ".join(f"{a}.separation({b}, {key}.nm, euclidian)" for a, b in pairs)
                # Even two uncoloured regions cannot be assigned masks below both limits.
                expr += f" + {v}_raw_d.isolated([{fmt(same_space)}, {key}].min.nm, euclidian)"
                out.append(
                    f'{ind}({expr}).output("{r.id}", "{r.id} : {layer_name} different-colour spacing >= #{{{key}}} nm, '
                    f'uncoloured spacing >= #{{[{fmt(same_space)}, {key}].min}} nm [{tool.name} {scheme}]")'
                )
            elif r.check == "stitch":
                assert r.overlay_rule is not None
                out += [ind + s for s in _comment(r.overlay_rule.derivation(tech.default_corner))]
                key = f'r["{r.id}"]'
                along_ang = ANGLE[AXIS_OF_DIR[l.dir]]
                across_ang = 90 - along_ang
                terms = []
                for pi, (a, b) in enumerate(pairs):
                    ov = f"{v}_st{pi}"
                    out.append(f"{ind}{ov} = {a} & {b}")
                    terms.append(
                        f"{ov}.width({key}.nm, projection).with_angle({along_ang}).polygons + "
                        f"{ov}.width({fmt(l.w)}.nm, projection).with_angle({across_ang}).polygons + "
                        f"{a}.interacting({b}).not_interacting({ov})"
                    )
                expr = " + ".join(terms)
                out.append(
                    f'{ind}({expr}).output("{r.id}", "{r.id} : {layer_name} stitch overlap >= #{{{key}}} nm in {AXIS_OF_DIR[l.dir]} and >= {fmt(l.w)} nm across [{tool.name} {scheme}]")'
                )
            elif r.check == "overlap":
                expr = " + ".join(f"{a}.interacting({b})" for a, b in pairs)
                out.append(f'{ind}({expr}).output("{r.id}", "{r.text}")')
            elif r.check == "mix":
                out.append(
                    f'{ind}({v}_raw_d.interacting({v}_col_d) + {v}_raw_d.separation({v}_col_d, {fmt(r.value)}.nm, euclidian).polygons)'
                    f'.output("{r.id}", "{r.text}")'
                )
            elif r.check == "uncolored":
                out.append(f"{ind}if mpt_colored")
                out.append(f'{ind}  {v}_raw_d.output("{r.id}", "{r.text}")')
                out.append(f"{ind}end")
            elif r.check == "bad_color":
                out.append(f'{ind}{v}_cx.not_inside({marker}).output("{r.id}", "{r.text}")')
            elif r.check == "odd_cycle":
                out.append(f'{ind}xv_mp_uncolorable({v}_raw_d, {fmt(r.value)}, {k}).output("{r.id}", "{r.text}")')
            elif r.check == "unidir":
                out.append(f'{ind}{v}.not_inside({marker}).non_rectangles.output("{r.id}", "{r.text}")')
        if is_local:
            out.append("  end")
    out.append("else")
    out.append('  log("Section E multi-patterning checks disabled (drc_mpt=0)")')
    out.append("end")
    return out


def _section_f(tech: Tech, rs: RuleSet) -> list[str]:
    m = tech.memory
    arr = m.array_marker.lower()
    row = m.row_marker.lower()
    col = m.col_marker.lower()
    bist = m.bist_marker.lower()
    fuse = m.fuse_marker.lower()
    tgt = tech.target.marker.lower()
    pwr = " + ".join(l.lower() for l in m.fuse_power_layers)
    by_check = {r.check: r for r in rs.memory_rules}

    out = [
        "",
        "################################################################################",
        "# Section F: memory redundant row/column repair, MBIST/BISR wrapper, and eFuse",
        "# Runs at block and chip level (drc_level=block|chip); MEM.FUSE.1 is chip level.",
        f"# Spare band widths and MBIST collar follow r[...] (derivations for {tech.default_corner}).",
        "################################################################################",
        "if use_mem && level_block",
        f"  mem_big = {arr}.with_area({m.min_array_area_um2:g}.um2, nil)",
        f"  mem_repaired = {arr}.interacting({row} + {col})",
        f"  mem_need_bist = mem_big + mem_repaired",
        "",
        "  # Redundant row repair (REDROW)",
        f'  mem_big.not_interacting({row}).output("{by_check["row_req"].id}", "{by_check["row_req"].text(tech.default_corner)}")',
        f'  {row}.not_inside({arr}).output("{by_check["row_in"].id}", "{by_check["row_in"].text(tech.default_corner)}")',
    ]
    out += ["  " + s for s in _comment(by_check["row_span"].derivation(tech.default_corner))]
    out += [
        f'  {row}.width(r["MEM.RED.ROW.3"].nm, projection).with_angle(0)'
        f'.output("MEM.RED.ROW.3", "MEM.RED.ROW.3 : {m.row_marker} spare-row band height >= #{{r[\"MEM.RED.ROW.3\"]}} nm")',
        f'  {row}.edges.with_angle(90).not_interacting({arr}.edges.with_angle(90))'
        f'.output("{by_check["row_full"].id}", "{by_check["row_full"].text(tech.default_corner)}")',
        "",
        "  # Redundant column repair (REDCOL)",
        f'  mem_big.not_interacting({col}).output("{by_check["col_req"].id}", "{by_check["col_req"].text(tech.default_corner)}")',
        f'  {col}.not_inside({arr}).output("{by_check["col_in"].id}", "{by_check["col_in"].text(tech.default_corner)}")',
    ]
    out += ["  " + s for s in _comment(by_check["col_span"].derivation(tech.default_corner))]
    out += [
        f'  {col}.width(r["MEM.RED.COL.3"].nm, projection).with_angle(90)'
        f'.output("MEM.RED.COL.3", "MEM.RED.COL.3 : {m.col_marker} spare-column band width >= #{{r[\"MEM.RED.COL.3\"]}} nm")',
        f'  {col}.edges.with_angle(0).not_interacting({arr}.edges.with_angle(0))'
        f'.output("{by_check["col_full"].id}", "{by_check["col_full"].text(tech.default_corner)}")',
        "",
        "  # Array sub-banking and cross-vendor overlay target keepout",
        f'  ({arr}.with_area({m.max_array_area_um2:g}.um2, nil) - {arr}.with_area({m.max_array_area_um2:g}.um2))'
        f'.output("{by_check["max_area"].id}", "{by_check["max_area"].text(tech.default_corner)}")',
        f'  {tgt}.overlapping({arr}).output("{by_check["tgt_ko"].id}", "{by_check["tgt_ko"].text(tech.default_corner)}")',
        "",
        "  # MBIST / BISR wrapper",
        f'  mem_need_bist.not_inside({bist}).output("{by_check["bist_req"].id}", "{by_check["bist_req"].text(tech.default_corner)}")',
    ]
    out += ["  " + s for s in _comment(by_check["bist_collar"].derivation(tech.default_corner))]
    out += [
        f'  {bist}.enclosing({arr}, r["MEM.BIST.2"].nm, projection)'
        f'.output("MEM.BIST.2", "MEM.BIST.2 : {m.bist_marker} wrapper collar around {m.array_marker} >= #{{r[\"MEM.BIST.2\"]}} nm")',
        f'  {bist}.not_overlapping({arr}).output("{by_check["bist_orphan"].id}", "{by_check["bist_orphan"].text(tech.default_corner)}")',
        f"  mem_bist_collar = {bist} - {arr}",
        f'  (mem_bist_collar.with_area(nil, {m.bist_min_area_um2:g}.um2) + {bist}.not_interacting(mem_bist_collar))'
        f'.output("{by_check["bist_area"].id}", "{by_check["bist_area"].text(tech.default_corner)}")',
        "",
        "  # Non-volatile repair fusebank (EFUSE)",
        f'  {fuse}.with_area(nil, {m.fuse_min_area_um2:g}.um2).output("{by_check["fuse_area"].id}", "{by_check["fuse_area"].text(tech.default_corner)}")',
        f'  ({fuse}.interacting({arr}) + {fuse}.separation({arr}, {fmt(m.fuse_keepout_nm)}.nm, euclidian).polygons)'
        f'.output("{by_check["fuse_ko"].id}", "{by_check["fuse_ko"].text(tech.default_corner)}")',
        f'  {fuse}.not_interacting({pwr}).output("{by_check["fuse_pwr"].id}", "{by_check["fuse_pwr"].text(tech.default_corner)}")',
        "  if level_chip",
        f"    mem_valid_efuse = {fuse}.with_area({m.fuse_min_area_um2:g}.um2, nil)",
        "    if mem_valid_efuse.data.is_empty?",
        f'      mem_repaired.output("{by_check["fuse_req"].id}", "{by_check["fuse_req"].text(tech.default_corner)}")',
        "    end",
        "  end",
        "else",
        '  log("Section F memory redundancy and MBIST checks run at drc_level=block|chip with drc_mem=1")',
        "end",
    ]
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
        rule_dbu_um=tech.dbu_nm / 1000,
        dx=tech.target.dx_um,
        dy=tech.target.dy_um,
        table=_ruby_table(tech, rs),
        layers=_layers(tech, rs),
        digest=tech.digest,
    )
    body = "\n".join(header) + prologue + "\n" + baseline.rstrip("\n") + "\n\n"
    body += "\n".join(_section_b(tech, rs) + _section_c(tech, rs) + _section_d(tech, rs) + _section_e(tech, rs) + _section_f(tech, rs)) + "\n"
    if "]]>" in body:
        raise ValueError("deck text contains ']]>' and cannot be wrapped in CDATA")
    return HEAD.format(name=tech.name, profile=p.name) + body + TAIL


def write(tech: Tech, rs: RuleSet, root: Path) -> tuple[Path, str]:
    baseline = (root / "tech" / "gt2n_baseline.drc.in").read_text()
    return root / "drc" / f"{tech.name.lower()}_{rs.profile.name}.lydrc", render(tech, rs, baseline)
