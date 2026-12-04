# XV2N design-rule notes: mixing a Canon KrF scanner into an ASML fleet

XV2N ("cross-vendor 2 nm") is a **fictional** process. It takes the layer stack of
[GT2N](https://github.com/azadnaeemi/GT2N) (2 nm nanosheet with backside power, BSD-3) and
asks one question: what has to change in the PDK if some layers are exposed on Canon's
FPA-6400ES6a KrF scanner while the rest stay on ASML tools?

## 1. The problem

Canon announced the FPA-6400ES6a: 248 nm, NA 0.50–0.86, resolution ≤ 90 nm,
26 × 33 mm field at 4:1, overlay ≤ 4 nm, 400 wafers/hour, tolerance for 700 µm of wafer
warps, an image-based alignment with an optional selectable-wavelength source, and
unspecified "mix & match overlay improvement options".

The release does not say what kind of overlay the 4 nm is. It could be:

- **single-machine** overlay: a layer printed on a tool against a layer printed on the same tool;
- **matched-machine** overlay: two tools of the same family;
- cross-vendor overlay: a Canon layer against a layer from another vendor's tool.

A fab needs the last one. A KrF layer never overlays another KrF layer from the same tool
only; it has to land on immersion and EUV layers below it. ASML's KrF scanner shares a
stage platform with ASML's immersion tools, so that matching is a known quantity (≤ 7.5 nm
published for the NXT:870). Canon-to-ASML matching has no public information, and it stacks
three errors that same-vendor matching avoids: the single-machine overlay, the
lens-distortion mismatch between the two projection systems, and the wafer-grid mismatch
between the two stages.

A conventional PDK cannot express this. It carries one enclosure number per layer pair and
assumes one matched fleet. GT2N states no lithography assumptions at all; ASAP7 derives its
inter-layer rules from a single assumed machine-to-machine overlay. Once two vendors are
involved, the overlay between two layers depends on **which tool prints each of them and
what each one aligns to**.

## 2. What XV2N tries to model

| Matching issue | Mechanism in the PDK | Where |
|---|---|---|
| The overlay figure depends on the tool pair, and the cross-vendor one is unknown | A tool-pair overlay matrix with three corners (`opt` / `nom` / `pes`) instead of one number; every overlay-driven rule is generated per corner | `[[overlay.pair]]`, `-rd xv_corner=` |
| Rules must say which tools they assume | Every layer is bound to a tool; profiles rebind layers; each generated rule carries its derivation | `[layers]`, `[profiles]`, `xv2n explain` |
| "Global matching": the anchor fleet must never chase another vendor's grid | Lint: a Canon-printed layer may not be the alignment parent of an ASML-printed layer, so Canon layers form closed islands at the top of each stack | lint `LEAF` |
| Systematic fingerprints differ per vendor and can only be corrected if they are measured | Chip-level rule: every point of the die lies within a window of an in-die overlay target for each cross-vendor pair | `XV.TGT.1`, lint `TGT` |
| The two vendors read different alignment marks (ASML: diffraction gratings; Canon: imaging) | Generated mark plan: the layer under a cross-vendor edge must print the other vendor's mark family | lint `MARK`, report |
| Bonded, thinned wafers are bowed; backside layers align through the bond | A per-edge chucking term on backside alignment edges and a bond term between front and back layers | `[overlay.terms]` |
| The Canon tool resolves 90 nm, not everything | Printability lint per binding (half pitch and minimum CD against the bound tool) | lint `PRINT` |
| Layers on different tools must share one shot map | Lint: one field size and reduction across the fleet | lint `SHOT` |
| GT2N's fat vias are borderless across the wire, so "more enclosure" is not available | A landed-length rule under a worst-case shift instead of an enclosure on that axis | `OV` rules |
| A tighter Canon-to-Canon number must not silently loosen rules | Rules only ever grow from the reference; would-be relaxations are reported | delta form |
| Some constructs are tight on any fleet | A watch list, evaluated in every profile, so they are not blamed on the vendor mix | lint `WATCH` |
| Sub-resolution DUV and EUV layers split across multiple masks | Explicit mask datatypes (`gds/1..k`), optical same-colour spacing (`2R − w`), mask-to-mask overlay-driven different-colour/stitch rules, and uncoloured odd-cycle checking | `[mpt]`, Section E, lint `MPT` |
| Memory array yield degrades when cross-vendor overlay grows on power or implant layers | Block/chip rules requiring redundant rows (`REDROW`), redundant columns (`REDCOL`), an `MBIST`/BISR wrapper, overlay-target keepout, and a chip `EFUSE` bank scaled by worst SRAM overlay delta | `[memory]`, Section F, lint `MEM` |

## 3. Overlay model

All terms are 3-sigma, in nm.

```
ovl(a, b) = RSS( S[tool(a)][tool(b)],            tool-pair mismatch, per corner
                 sqrt(sum of r_e^2 on the path),  one random term per alignment edge
                 bond )                           only if a and b are on different sides

r_e       = RSS( align_random(tool of the edge's child),
                 backside_edge   if the child is a back-side layer )

M(a, b)   = RSS( ovl(a, b), CDU(a)/2, CDU(b)/2 )
```

The path is the route between the two layers through the alignment tree (each layer names
the layer it aligns to). The systematic term belongs to the **tool pair**, not to the
path: two Canon layers aligned to the same ASML layer see Canon-to-Canon mismatch against
each other, not twice the cross-vendor one. `M` has the form of ASAP7's edge-placement
budget with its single overlay number replaced by the matrix.

### Rule forms

**Delta form** (enclosures with a GT2N reference value):

```
value(profile, corner) = ref + max(0, M(profile, corner) - M(reference profile))   snapped up to 0.5 nm
```

The reference profile P0 (all ASML) therefore reproduces GT2N's numbers literally, and a
rule moves only where a tool assignment moves. Nothing is calibrated: P0 is declared to be
what GT2N's numbers already assume.

**Shift form** (borderless axis, no GT2N reference): the value is `M` itself, snapped up.
The deck shifts the metal by ±M and requires the landed length that remains to be at least
the declared minimum.

### Worked example: V11 under M12, profile P1, nominal corner

```
$ python -m xv2n explain V11.M12.EN.1 --corner nom
V11.M12.EN.1 : V11 enclosure by M12 in x >= 14.5 nm
  V11 [arfi] vs M12 [krf_canon], corner nom
  S[krf_canon][arfi] = 10.00 (nom)
  alignment path M12 -> V11: random = 2.50
  overlay = 10.31
  CDU/2 = 4.00 (M12), 1.25 (V11)
  margin M = 11.13
  reference profile: [arfi] vs [krf_asml], M0 = 8.95
  ref 12 (GT2N gt2_tech.lef VIARULE Via11Array)
  value = 12 + (11.13 - 8.95) = 14.18 -> 14.5
```

## 4. Profiles and corners

| Profile | Assignment | Cross-vendor alignment edges |
|---|---|---|
| `P0` | All ASML: EUV for FEOL to M5, ArF immersion for M6–M11 and BM1–BM2, ASML KrF for the fat metals | none |
| `P1` (default) | Canon islands: M12, V12, M13, V13, RDL on the front; BM3, BV3, BM4, BV4, BRDL on the back | M12→V11, BM3→BV2 |
| `P2` (study) | P1 plus the implant and VT block layers on Canon | adds NSEL, PSEL, VT → ACT |

The fat metals are where a 90 nm tool belongs: 720 nm pitch, on bonded and thinned wafers
for the back side, which is the use Canon's release describes.

| Corner | Canon ↔ Canon | Canon ↔ ASML | Reading of the announced 4 nm |
|---|---|---|---|
| `opt` | 4.0 | 6 | it is matched-machine overlay |
| `nom` | 5.7 | 10 | it is single-machine; matched is 5/3.5 worse, the ratio ASML publishes for the XT:1060K |
| `pes` | 8.0 | 15 | matched is twice the announced figure |

The Canon ↔ ASML column is **assumed**. Replace it with fab data when there is any.

### What the model says

| Rule | P0 | P1 `opt` | P1 `nom` | P1 `pes` |
|---|---|---|---|---|
| `V11.M12.EN.1` M12 enclosure of V11 along the wire | 12 | 12 | 14.5 | 19 |
| `BV2.BM3.EN.1` same on the back side | 12 | 12 | 14.5 | 19 |
| `V11.M12.OV.1` shift V11 must survive across the wire | 9 | 8 | 11.5 | 16 |
| `BV2.BM3.OV.1` same on the back side | 9.5 | 8.5 | 12 | 16.5 |
| `V12.M12.EN.1` inside the Canon island | 20 | 20 | 20 | 20.5 |
| `NSEL.3` implant enclosure of ACT (profile P2) | 15 | 20 | 23.5 | 28.5 |

- **The cost of P1 is two rules per side, and it is small.** The cross-vendor error lands
  on 360 nm wires. The enclosure along the wire grows by 2.5 nm at nominal and 7 nm in the
  pessimistic corner; the borderless axis has 60 nm of slack and would tolerate a
  Canon-to-ASML overlay of about 60 nm before 300 nm of contact is lost.
- **Break-even is ASML's own published KrF figure.** The table gives Canon and ASML KrF
  the same CD uniformity and random term, so the Canon edge is rule-neutral exactly when
  Canon-to-ASML matching reaches 7.5 nm. At 6 nm the rule would shrink by 1.2 nm; XV2N
  reports that and keeps 12.
- **Inside the island Canon is at least as good as ASML KrF** unless its matched overlay
  is worse than 7.5 nm, which only the pessimistic corner assumes.
- **P2 is where it breaks.** Implants on Canon can never be rule-neutral: the KrF CD
  uniformity and alignment terms alone exceed the whole ArF-immersion margin. GT2N's
  narrow-sheet cells (`w13`, 24 nm of room) survive the optimistic and nominal corners and
  need Canon-to-EUV overlay ≤ 10.6 nm; the wide-sheet cells (`w31`, 15 nm) fail in every
  corner. This was confirmed on all 720 GT2N standard cells.

## 5. Generated rules

`<cut>.<metal>.EN.1` enclosure along the wire (delta form) · `<cut>.<metal>.OV.1` landed
length across the wire after a ±M shift · `<cut>.<metal>.IN.1` the cut is drawn inside the
metal · `<layer>.W/S/A/G` width, space, area and shape for the layers GT2N's deck does not
check (V11–RDL, BV2–BRDL) · `XV.TGT.1.<child>_<parent>` target coverage · `<layer>.MP.*`
DUV/EUV multi-patterning colouring rules (Section E) · `MEM.*` redundant row/column repair,
MBIST wrapper, and eFuse rules (Section F).

```
        along the wire (EN)                 across the wire (OV)
   ┌──────────────────────────           metal shifted by +M
   │ M12      ┌────┐                     ┌ ─ ─ ─ ─ ─ ─ ─ ─ ┐
   │◄── EN ──►│V11 │                     ┌─────────────────┐ ▲
   │          │    │                     │    ┌────┐       │ │  landed length left
   │          └────┘                     │    │V11 │       │ │  must be >= 300 nm
   └──────────────────────────           └────┴────┴───────┘ ▼
```

Why `OV` instead of an enclosure: GT2N's V11 is a 56 × 360 nm bar spanning the full width
of the 360 nm M12 wire. Any positive enclosure on that axis would outlaw every via in the
kit. What matters there is how much contact survives a misalignment.

Why `IN`: KLayout's `enclosing` check reports nothing for a cut that crosses the metal
edge, so each enclosure rule has a must-be-inside companion.

**Targets.** An overlay target is an `XVTGT` (300/0) marker shape containing at least one
whole shape from each layer of a cross-vendor pair. `XV.TGT.1` runs at `drc_level=chip` and flags every
part of the die farther than 3250 µm (across the scanner slit) or 5500 µm (along the scan)
from one: twelve per full field, the assumed minimum for a per-field high-order
correction. The window is tighter across the slit on the assumption that the
lens-distortion mismatch between the two vendors varies mostly in that direction. Geometry
inside a marker is exempt from the layer and via rules.

**DUV/EUV multi-patterning (Section E).** Layers whose single-exposure half pitch falls
below their bound tool's resolution (`M0`, `V0`, `V1`, `M2`, `V2` on EUV `LELE`; `BV0` on
DUV ArFi `LELE`; and any `LELE`/`LELELE`/`SADP`/`SAQP` override) carry colouring rules:

- **GDS convention:** datatype `0` stays uncoloured/merged (so GT2N's uncoloured standard
  cells still work); datatypes `1..k` carry explicit mask colours (`gds/1` Mask A, `gds/2`
  Mask B, `gds/3` Mask C). Baseline rules run on the union `dt0 + dt1 + ... + dtk`.
- **Same-colour optical spacing (`<L>.MP.SC.1`):** `max(2 * resolution - w, s)` snapped up
  to 0.5 nm (`14 nm` for EUV `LELE` on `M0..V2`; `44 nm` for DUV ArFi `LELE` on `BV0`).
- **Different-colour spacing (`<L>.MP.DC.1`) and line stitch (`<L>.MP.ST.1`):** delta-form
  rules driven by the mask-to-mask overlay budget `M_mm` (for `LELE`/`LELELE`, two exposures
  each aligned to `parent` with `S[tool][tool]` and `CDU/2` per mask; for self-aligned
  `SADP`/`SAQP`, ALD spacer uniformity `spacer_cdu_nm` only). Cuts and spacer layers forbid
  cross-colour touch/overlap (`<L>.MP.OV.1`); `SADP`/`SAQP` layers additionally require 1D
  rectangles (`<L>.MP.DIR.1`).
- **Uncoloured decomposition and signoff (`<L>.MP.ODD.1`, `MIX.1`, `COL.1/2`):** uncoloured
  shapes on datatype `0` are checked for `k`-colourability of the `< s_same` conflict graph
  (exact BFS odd-cycle extraction for 2-mask `LELE`; backtracking 3-colourability for
  `LELELE`). Two distinct uncoloured regions must also meet the smaller of the same- and
  different-colour spacing limits (`DC.1`). Uncoloured shapes are flagged if mixed
  within `s_same` of pre-coloured shapes (`MIX.1`), and rejected
  outright under tapeout pre-colouring signoff (`-rd drc_mpt_colored=1`, `COL.1`). Invalid
  mask datatypes beyond `k` are always flagged (`COL.2`).

**Redundant row/column repair and MBIST wrappers (Section F).** Memory macros are marked
with `MEMARRAY` (310/0), spare wordline/bitline bands with `REDROW` (311/0) and `REDCOL`
(312/0), BIST/BISR wrappers with `MBIST` (313/0), and chip-level repair fusebanks with
`EFUSE` (314/0). At `drc_level=block|chip`:

- Every `MEMARRAY` ≥ 25 µm² must carry full-width `REDROW` (`MEM.RED.ROW.1–4`) and
  full-height `REDCOL` (`MEM.RED.COL.1–4`) bands, stay ≤ 160,000 µm² per bank (`MEM.ARR.1`),
  and keep `XVTGT` overlay targets out of the bitcell array (`MEM.TGT.1`, placing targets
  in the `MBIST` collar or inter-bank channels instead).
- Every qualifying or repaired array must lie inside an `MBIST` wrapper (`MEM.BIST.1–4`)
  with ≥ 4 µm² periphery area outside the array and an enclosure collar that grows with the
  spare count.
- **Cross-vendor yield scaling:** `MEM.RED.ROW.3`, `MEM.RED.COL.3`, and `MEM.BIST.2` grow
  with the worst positive overlay margin delta across `sram_layers` (`SRAMVT`, `NSEL`,
  `PSEL`, `M12`, `BM3`): +1 spare row and +1 spare column per 4 nm of delta, plus +120 nm
  of MBIST/BISR collar per added spare pair. In `P1` this is neutral at `opt`/`nom` and
  adds 1 spare row/column at `pes`; in `P2` (implants on Canon) it rises to 3/4/5 spares
  across `opt`/`nom`/`pes`.
- At `drc_level=chip`, any chip containing redundant memory arrays must include an `EFUSE`
  repair fusebank ≥ 1 µm² (`MEM.FUSE.1–2`), separated ≥ 1 µm from `MEMARRAY` (`MEM.FUSE.3`)
  and fed by a thick programming power rail (`M12` or `BM3`, `MEM.FUSE.4`).

## 6. Lint

`python -m xv2n lint` runs before every build, and a build refuses a profile with errors.

| Code | Checks | Example of a failure |
|---|---|---|
| `PRINT` | half pitch and minimum CD against the bound tool | `--bind BM1=krf_canon`: 56 nm half pitch on a 90 nm tool |
| `SHOT` | one field size and reduction across all tools | a 26 × 32 mm field on one tool |
| `ORDER` | a layer is exposed after the layer it aligns to | |
| `LEAF` | no ASML-printed layer aligns to a Canon-printed layer | `--bind V12=krf_asml` inside the island |
| `FIT` | overlay-driven rules still fit the wire width and the cell architecture | P2: `NSEL.3` against the `w31` cells |
| `MARK` | lists the layers that must print the other vendor's marks | |
| `TGT` | the target window gives enough targets per field | |
| `MPT` | multi-patterning legality (`SADP` on lines only), unnecessary MPT warnings, and `LELE`/`LELELE` mask-to-mask bridge clearance | `--pattern V0=SADP`, or `LELE` on a tool whose mask-to-mask shift breaks bridge margin |
| `MEM` | memory bank size vs `XVTGT` target window (given `MEM.TGT.1`) and spare-band fit inside `min_array_area_um2` | bank side > `2 * min(dx, dy)` |
| `WATCH` | constructs that are tight in every profile | BV0 on the buried rail |

A consequence of `LEAF` worth stating: a Canon island can hand layers back to ASML from the
bottom (the cross-vendor edge moves up) but not from the top, because the returned layer
would have to align to a Canon layer.

## 7. Running the deck

```
klayout -b -r drc/xv2n_P1.lydrc -rd in_gds=chip.gds -rd report_file=chip.lyrdb \
        -rd topcell=TOP -rd xv_corner=nom -rd drc_level=chip
```

| Knob | Values | Default |
|---|---|---|
| `xv_corner` | `opt`, `nom`, `pes` | `nom` |
| `drc_level` | `cell`, `block` (adds rules that only hold after abutment), `chip` (adds `XV.TGT.1`) | `cell` |
| `drc_mode` | `full`, `route` (skips FEOL / M0 / V0) | `full` |
| `drc_use_nets` | `1`, `0` | `1` |
| `drc_mpt` | `1`, `0` (enable/disable Section E multi-patterning checks) | `1` |
| `drc_mpt_colored` | `0`, `1` (`1` forbids uncoloured dt 0 shapes on MPT layers) | `0` |
| `drc_mem` | `1`, `0` (enable/disable Section F memory redundancy / MBIST / eFuse checks) | `1` |
| `xv_tgt_dx_um`, `xv_tgt_dy_um` | target window | from the tech table |

An unknown knob value is an error, not a clean run. KLayout exits 0 when there are
violations; read the report.

KLayout measures on a common grid for the input GDS coordinates and the PDK database
unit. The 14.5 nm nominal `V11.M12.EN.1` threshold therefore also applies to files
written with a 2 nm database unit.

## 8. Changes to GT2N's baseline rules

Sections FEOL to M6 come from GT2N's ICV runset and its KLayout port
(`tech/gt2n_baseline.drc.in`, BSD-3 notice retained). Running GT2N's KLayout deck on its
own cells showed several problems, fixed here:

1. Corner-to-corner rules (`Mn.5`, `Vn.6`) used a filter that never matched; they now fire.
2. `GATE.2` flagged the outer edge of the first and last gate of every cell.
3. `V1`–`V5` `.7`/`.8` accepted a cut hanging half off its metal.
4. `SDCON.2` is a different-net rule in the ICV deck and now runs on nets.
5. `ACT.2`, `NSEL.2`, `PSEL.2`, `BPR.3` only hold after abutment and run at block level.
6. A tiling option that deep mode cancelled is gone.
7. Exact-size rules (`GATE.1`, `M0.1`, `V0.1`, `VSD.1`, ...) passed a shape whose other
   side was no longer than the target: a 20 × 12 nm `V0` passed `V0.1`. They now read
   the shape's extent across the axis.
8. "Must not bend" rules read the drawn rectangles, so an L drawn as two of them passed;
   they now read the merged layer.
9. `GCUT.7` caught a GCUT edge on a gate's wall but not one inside the gate.
10. `ACT.6` passed an active whose end a `DUMMY` covered only in part.
11. `VG.ACT.1` is gone, as upstream removed it (GT2N 5bc689f): a gate contact may sit
    near or over an active.
12. Each required edge of a self-aligned V0–V5 cut must coincide with the corresponding
    metal boundary over its full length. A cut aligned on only one side fails.

With these, GT2N's ten libraries (720 cells) show one recorded hit under P0, left as
found: `V0.M1.1` in `mux2_x1`.

## 9. What this does not do

Left to the fab, and not something a PDK can decide: the real matching data, per-tool and
per-chuck dedication, the correction model the targets feed, reticle-frame mark layout.

Not modelled: lens heating and other dose-dependent drift, pattern-density effects on
either tool, the Canon tool's mix-and-match options (their effect would enter as a smaller
`krf_canon` pair value).

Deferred to later milestones:

- a `dual` binding for layers qualified on both vendors' KrF tools, with the restricted
  pitches that implies;
- block-level shape rules for implants on a 90 nm tool (P2 warns about this);
- frame-level alignment-mark presence and clear-out rules, and a mark / target cell kit;
- density and field-position rules on cross-vendor layers;
- generated rules for M7–M11 and BV0–BM2;
- LVS, a tech LEF with corrected vias (GT2N's `BV2_0` appears x/y-swapped), an OpenROAD platform.

## Sources

- Canon news release on the FPA-6400ES6a, 2026-11-10,
  <https://global.canon/en/news/2026/20261110.html>
- @lithos_graphein on the single- vs matched-machine reading of the 4 nm figure,
  <https://x.com/lithos_graphein/status/2120193448128999496>
- ASML product pages for the TWINSCAN NXT:870 and XT:1060K (overlay figures)
- L. T. Clark et al., "ASAP7: A 7-nm finFET predictive process design kit",
  Microelectronics Journal 53 (2016): edge-placement budget
- GT2N PDK, Georgia Institute of Technology: layer stack, rules, cells
