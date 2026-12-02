# XV2N: a mix-and-match-aware PDK sketch

![XV2N logo. In profile P1, Canon patterns the orange M12 and BM3 metal layers. They align to ASML’s blue V11 and BV2 via layers.](docs/assets/xv2n-logo.png)

XV2N ("cross-vendor 2 nm") is a **fictional** process design kit. It takes the layer stack
of GT2N (2 nm nanosheet, backside power) and works out what a PDK has to carry when some
layers are exposed on Canon's FPA-6400ES6a KrF scanner and the rest on ASML tools.

Everything here is heavy speculation. Canon's announced figures and ASML's published ones are
marked; the Canon-to-ASML matched overlay, for which no public figure exists, is
an assumption with three corners. See `docs/generated/assumptions.md`.

In addition to the 

## Quick start

```
uv sync
uv run python -m xv2n lint --all            # is each tool assignment buildable?
uv run python -m xv2n rules --profile P1    # overlay-driven rule table per corner
uv run python -m xv2n explain V11.M12.EN.1  # where one number comes from
uv run python -m xv2n build                 # regenerate decks, layer views, reports
uv run pytest                               # needs klayout on PATH for the DRC tests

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
