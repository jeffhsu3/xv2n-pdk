# XV2N: a mix-and-match-aware PDK sketch

![XV2N logo. In profile P1, Canon patterns the orange M12 and BM3 metal layers. They align to ASML’s blue V11 and BV2 via layers.](docs/assets/xv2n-logo.png)

XV2N ("cross-vendor 2 nm") is a **fictional** process design kit. It takes the layer stack
of GT2N (2 nm nanosheet, backside power) and works out what a PDK has to carry when some
layers are exposed on Canon's FPA-6400ES6a KrF scanner and the rest on ASML tools.

Everything here is heavy speculation. Canon's announced figures and ASML's published ones are
marked; the Canon-to-ASML matched overlay, for which no public figure exists, is
an assumption with three corners. See `docs/generated/assumptions.md`.

## Quick start

```
uv sync
uv run python -m xv2n lint --all            # is each tool assignment buildable?
uv run python -m xv2n rules --profile P1    # overlay-driven rule table per corner
uv run python -m xv2n explain V11.M12.EN.1  # where one number comes from
uv run python -m xv2n build                 # regenerate decks, layer views, reports
uv run pytest                               # needs klayout on PATH for the DRC tests

# Full signoff DRC with gdscheck (recommended, 20-50x faster than KLayout; `xv2n` branch):
gdscheck run --process xv2n --suite chip --topcell TOP --input chip.gds --report chip.lyrdb

# Reference KLayout deck (used by pytest on small synthetic fixtures):
klayout -b -r drc/xv2n_P1.lydrc -rd in_gds=chip.gds -rd report_file=chip.lyrdb \
        -rd xv_corner=nom -rd drc_level=chip
```

Try a bad assignment:

```
uv run python -m xv2n lint --profile P1 --bind BM1=krf_canon        # 56 nm half pitch on a 90 nm tool
uv run python -m xv2n lint --profile P1 --bind V12=krf_asml         # an ASML layer aligned to a Canon layer
uv run python -m xv2n lint --profile P1 --pattern V0=SADP           # spacer patterning on a cut layer
uv run python -m xv2n lint --profile P1 --bind M4=arfi --pattern M4=SADP  # DUV ArFi SADP trade-off
```

## The idea in one table

Three profiles bind layers to tools: `P0` all ASML (reproduces GT2N's numbers), `P1` Canon
on the fat top and backside metals, `P2` additionally Canon on implants. Three corners
bracket what Canon's announced "overlay ≤ 4 nm" might mean and how well Canon matches ASML.

| Rule (nm) | P0 | P1 `opt` | P1 `nom` | P1 `pes` |
|---|---|---|---|---|
| M12 enclosure of V11, along the wire | 12 | 12 | 14.5 | 19 |
| BM3 enclosure of BV2 (back side) | 12 | 12 | 14.5 | 19 |
| V12 enclosure inside the Canon island | 20 | 20 | 20 | 20.5 |
| NSEL enclosure of ACT, with implants on Canon (P2) | 15 | 20 | 23.5 | 28.5 |
| `M0` / `BV0` same-colour spacing (EUV / ArFi `LELE`) | 14 / 44 | 14 / 44 | 14 / 44 | 14 / 44 |
| `MEM.RED.ROW.3` spare-row band (P1 / P2) | 336 (2) | 336 / 504 | 336 / 672 | 504 / 840 |
| `MEM.BIST.2` MBIST/BISR wrapper collar (P1 / P2) | 500 | 500 / 620 | 500 / 740 | 620 / 860 |

Read: putting Canon on the fat metals costs two slightly larger rules per side, and is
rule-neutral if Canon-to-ASML matching reaches the 7.5 nm ASML publishes for its own KrF
tool; memory arrays only need an extra spare row/column and wider MBIST collar at the
pessimistic corner. Putting Canon on implants breaks GT2N's wide-sheet cells in every
corner and steps memory redundancy up to 3–5 spare rows/columns. The decks also enforce
DUV/EUV multi-patterning colouring (`MP.SC/DC/ST/OV/MIX/COL/ODD`) on `M0`, `V0`, `V1`,
`M2`, `V2` (EUV `LELE`) and `BV0` (DUV ArFi `LELE`), plus block/chip memory redundancy,
MBIST wrapper, and eFuse repair checks (`MEM.RED/ARR/TGT/BIST/FUSE`).

`docs/drm_mix_and_match.md` explains the mechanisms; `docs/generated/P1.md` has the full
budget, rule table, alignment tree and mark plan for the default profile.

## Multi-patterning and colourable rules

Layers whose single-exposure half pitch falls below their bound tool's resolution carry
Section E multi-patterning colouring rules (`M0`, `V0`, `V1`, `M2`, `V2` on ASML EUV 2-mask
`LELE`; `BV0` on ASML DUV ArFi 2-mask `LELE`; plus `LELELE`/`SADP`/`SAQP` overrides via
`python -m xv2n lint --pattern`):

- **GDS mask datatypes:** datatype `0` holds uncoloured/merged geometry (so GT2N's
  uncoloured standard cells work unchanged); datatypes `1..k` hold explicit mask colours
  (`1` = Mask A, `2` = Mask B, `3` = Mask C). Baseline geometry rules and connectivity run
  on the physical union `dt 0 + dt 1..k`. Shapes inside `XVTGT` (`300/0`) are metrology and
  exempt.
- **Colourable / odd-cycle checking (`<L>.MP.ODD.1`):** on uncoloured datatype `0` shapes,
  both KLayout (`xv_mp_uncolorable`) and `gdscheck` (`check: colorable`) build the
  Euclidean conflict graph of merged regions separated by `< s_same` (`14 nm` for EUV
  `LELE` on `M0`–`V2`; `44 nm` for DUV ArFi `LELE` on `BV0`) and verify `k`-colourability.
  `MP.DC.1` also flags two uncoloured regions closer than both mask-spacing limits,
  including a pair of `BV0` cuts with less than 32 nm between them.

  - For 2-mask `LELE` (`colors: 2`), exact BFS bipartiteness checking traces any odd cycle
    back to its lowest common ancestor and flags only the odd-cycle polygons (so a 3-track
    alternating ladder passes, while a 3-cycle or 5-cycle fails).
  - For 3-mask `LELELE` (`colors: 3`), connected components with more than `k` shapes are
    solved by degree-ordered backtracking and uncolourable components are flagged.
- **Explicit mask & signoff rules:**
  - `<L>.MP.SC.1` — same-colour optical spacing (`>= 14 nm` EUV, `>= 44 nm` ArFi).
  - `<L>.MP.DC.1` — different-colour spacing driven by mask-to-mask overlay (`>= 12 nm`
    EUV, `>= 32 nm` ArFi).
  - `<L>.MP.ST.1` — `LELE` line stitch overlap (`M0`, `M2`: `>= 16 nm` along the wire and
    `>= 12 nm` across; zero-overlap kissing stitches forbidden).
  - `<L>.MP.OV.1` — different-colour touch/overlap forbidden on cuts (`V0`, `V1`, `V2`,
    `BV0`) and spacer layers.
  - `<L>.MP.MIX.1` — uncoloured (`dt 0`) shapes may not touch or sit within `s_same` of
    pre-coloured (`dt 1..k`) shapes.
  - `<L>.MP.COL.1` / `<L>.MP.COL.2` — `COL.2` always forbids invalid mask datatypes beyond
    `k` (e.g. `dt 3..4` on 2-mask `LELE`); `COL.1` forbids any uncoloured `dt 0` shape
    under strict pre-colouring signoff (`-rd drc_mpt_colored=1` in KLayout or
    `--suite mpt_colored` in `gdscheck`).
  - `<L>.MP.DIR.1` — 1D rectangle requirement on `SADP`/`SAQP` spacer layers.

## Signoff DRC with `gdscheck`

For full-block and full-chip signoff DRC, use
**[`gdscheck`](https://github.com/jeffhsu3/gdscheck)** (on the
[`xv2n` branch](https://github.com/jeffhsu3/gdscheck/tree/xv2n)) — a
standalone Rust DRC engine that embeds `xv2n` natively, requires no KLayout runtime,
writes KLayout-compatible `.lyrdb` marker reports, and runs 20–50× faster than KLayout
(e.g. `gcd` in 5 s vs 3 m 14 s; 74k-cell `aes` with 3.65M shapes in 3 m 50 s). The
[OpenROAD-flow-scripts `xv2n` platform](https://github.com/jeffhsu3/OpenROAD-flow-scripts/tree/xv2n/flow/platforms/xv2n)
invokes `gdscheck` directly for `make drc`; the generated
KLayout `.lydrc` decks remain available as a reference for small unit-test fixtures.

To use the decks from a local `gdscheck` checkout, pass `--pdk-path /path/to/gdscheck/pdks`
to `gdscheck run`. By default the binary uses its embedded decks.

| Mode | `gdscheck` (`--process xv2n`) | KLayout reference (`drc/xv2n_*.lydrc`) |
|---|---|---|
| Default P1 nominal (block) | `--suite main` (or `--suite p1_nom`) | `xv2n_P1.lydrc -rd xv_corner=nom -rd drc_level=block` |
| Profile P0 all-ASML reference | `--suite p0` | `xv2n_P0.lydrc -rd drc_level=block` |
| P1 / P2 overlay corners (block) | `--suite p1_{opt,nom,pes}` / `--suite p2_{opt,nom,pes}` | `xv2n_{P1,P2}.lydrc -rd xv_corner={opt,nom,pes} -rd drc_level=block` |
| Standard-cell level | `--suite cell`, `cell_p0`, `cell_p2_{opt,nom,pes}` | `-rd drc_level=cell` |
| Chip level (`XV.TGT.1`, `MEM.FUSE.1`) | `--suite chip` | `xv2n_P1.lydrc -rd xv_corner=nom -rd drc_level=chip` |
| Multi-patterning only / strict signoff | `--suite mpt` / `--suite mpt_colored` | `-rd drc_mpt=1` / `-rd drc_mpt_colored=1` |
| Memory redundancy & MBIST only | `--suite memory` | `-rd drc_mem=1 -rd drc_level=block` |

Example `gdscheck` commands:

```bash
gdscheck list-suites --process xv2n
gdscheck run --process xv2n --suite p1_nom      --topcell TOP --input block.gds --report block.lyrdb
gdscheck run --process xv2n --suite cell_p2_nom --topcell INV --input cell.gds  --report cell.lyrdb
gdscheck run --process xv2n --suite mpt_colored --topcell TOP --input color.gds --report mpt.lyrdb
gdscheck run --process xv2n --suite chip        --topcell TOP --input chip.gds  --report chip.lyrdb
```

## Example OpenROAD-routed layout

[`OpenROAD-flow-scripts`](https://github.com/jeffhsu3/OpenROAD-flow-scripts)
([`xv2n` branch](https://github.com/jeffhsu3/OpenROAD-flow-scripts/tree/xv2n))
runs full RTL-to-GDSII on XV2N with Canon KrF
`BM3` backside power stripes connected through cross-vendor ASML ArFi `BV2` vias. Below is
a routed 128-bit AES core (`aes_cipher_top`, Profile P1 nominal, 74,267 standard cells,
41.7 × 41.7 µm die, 3.65M flattened shapes, 0 DRT errors, and 0 violations across all 483
XV2N rules in `gdscheck`, including `MP.ODD.1` 2-colourability checks):

![XV2N Profile P1 OpenROAD-routed AES-128 core layout showing the full 41.7 x 41.7 um die and a 5.0 x 5.0 um detail crop of Canon KrF orange BM3 backside power stripes and ASML ArFi cyan BV2 cross-vendor via cuts over ASML EUV M0-M9 routing.](docs/assets/xv2n-aes-layout.png)

## Layout

```
tech/xv2n.toml               source of truth: tools, overlay matrix, layers, profiles
tech/gt2n_baseline.drc.in    FEOL-M6 rules adapted from GT2N (BSD-3 notice inside)
src/xv2n/                    schema, overlay model, rule expansion, lint, emitters, CLI
drc/xv2n_{P0,P1,P2}.lydrc    GENERATED KLayout decks, one self-contained file per profile
klayout/xv2n_{P0,P1,P2}.lyp  GENERATED layer views, grouped and coloured by exposure tool
docs/generated/              GENERATED assumptions page and one report per profile
docs/drm_mix_and_match.md    design-rule notes
tests/                       model, lint, build freshness, KLayout runs on built layouts
```

Generated files are checked in; `python -m xv2n build --check` (and the test suite) fail
if they are stale.

## Tests

`uv run pytest` runs the model and lint tests and, if `klayout` is on PATH, runs the three
decks on small gdstk-built layouts and compares the markers with the model for every
profile and corner.

```
GT2N_ROOT=/path/to/GT2N uv run pytest -m gt2n
```

additionally runs the decks on GT2N's ten standard-cell libraries: the reference profile
against a recorded snapshot, P1 to confirm the cells are untouched, and P2 to confirm which
cell flavour survives each corner.

## Credits

Layer stack, layer numbers, baseline rules and reference values come from the GT2N PDK
(Georgia Institute of Technology, BSD 3-Clause). The edge-placement budget follows the
ASAP7 PDK paper. Canon and ASML figures are from their public announcements and product
pages; everything else is assumed and labelled so.

## License

BSD 3-Clause; see [`LICENSE`](LICENSE). Rules adapted from GT2N keep GT2N's BSD 3-Clause
notice in `tech/gt2n_baseline.drc.in` and in each generated deck.
