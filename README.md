# XV2N: a mix-and-match-aware PDK sketch

![XV2N logo. In profile P1, Canon patterns the orange M12 and BM3 metal layers. They align to ASML’s blue V11 and BV2 via layers.](docs/assets/xv2n-logo.png)

XV2N ("cross-vendor 2 nm") is a fictional process design kit. It starts from GT2N
[[1]](#references), an open 2 nm nanosheet PDK with backside power, and asks what the PDK
would look like if some layers were exposed on Canon's FPA-6400ES6a KrF scanner
[[2]](#references) while the rest stay on ASML tools.

Everything here is speculation. There is no public data on Canon-to-ASML matched overlay,
so it is a guess with three corners; see
[`docs/generated/assumptions.md`](docs/generated/assumptions.md).

## Quick start

```
uv sync
uv run python -m xv2n lint --all    # is each tool assignment buildable?
uv run pytest
```

Check a layout with [gdscheck](https://github.com/jeffhsu3/gdscheck/tree/xv2n), which
embeds the decks and runs 20–50× faster, or with the generated KLayout deck:

```
gdscheck run --process xv2n --suite main --topcell TOP --input top.gds --report top.lyrdb
klayout -b -r drc/xv2n_P1.lydrc -rd in_gds=top.gds -rd report_file=top.lyrdb -rd drc_level=block
```

Both check profile P1 at the nominal corner. `gdscheck list-suites --process xv2n` lists
the other profiles, corners and levels; the KLayout knobs are in
[section 7](docs/drm_mix_and_match.md#7-running-the-deck) of the design-rule notes.

## Profiles and corners

Three profiles bind layers to tools: P0 is all ASML and reproduces GT2N's numbers, P1 puts
the top and backside metals on Canon, and P2 the implants as well. Three corners (`opt`,
`nom`, `pes`) bracket what Canon's "overlay ≤ 4 nm" means against ASML.

| Rule (nm) | P0 | `opt` | `nom` | `pes` |
|---|---|---|---|---|
| M12 enclosure of V11, along the wire (P1) | 12 | 12 | 14.5 | 19 |
| BM3 enclosure of BV2, back side (P1) | 12 | 12 | 14.5 | 19 |
| NSEL enclosure of ACT, implants on Canon (P2) | 15 | 20 | 23.5 | 28.5 |
| Spare-row band `MEM.RED.ROW.3` (P1 / P2) | 336 | 336 / 504 | 336 / 672 | 504 / 840 |

On the metals, Canon costs two slightly larger rules per side, and none if Canon-to-ASML
matching reaches the 7.5 nm ASML publishes for its own KrF tool. On the implants, it breaks
GT2N's wide-sheet cells at every corner and needs 3–5 spare memory rows and columns.

## What the decks check

- **Sections A–C:** GT2N's FEOL–M6 rules, the relaxed-pitch layers V11–RDL and BV2–BRDL,
  and via enclosure and landing at each overlay corner.
- **Section D:** an in-die overlay target near every point of the chip for each
  cross-vendor edge.
- **Section E:** multi-patterning on `M0`, `V0`, `V1`, `M2`, `V2` (EUV `LELE`) and `BV0`
  (ArFi `LELE`). Datatypes 1 and 2 are the two masks; uncoloured shapes on datatype 0 are
  checked for 2-colourability.
- **Section F:** memory spare rows and columns, the MBIST collar, and eFuses.

[`docs/drm_mix_and_match.md`](docs/drm_mix_and_match.md) explains the model and each rule
family; [`docs/generated/P1.md`](docs/generated/P1.md) has the full budget, rule table,
alignment tree and mark plan for the default profile.

## Example: a routed AES core

The [OpenROAD-flow-scripts `xv2n` platform](https://github.com/jeffhsu3/OpenROAD-flow-scripts/tree/xv2n/flow/platforms/xv2n)
runs RTL to GDS on XV2N and calls gdscheck for `make drc`. A 128-bit AES core (P1 nominal,
74,267 cells, 41.7 × 41.7 µm) routes DRC-clean, with Canon `BM3` backside power stripes
landing on ASML `BV2` vias:

![XV2N Profile P1 OpenROAD-routed AES-128 core layout showing the full 41.7 x 41.7 um die and a 5.0 x 5.0 um detail crop of Canon KrF orange BM3 backside power stripes and ASML ArFi cyan BV2 cross-vendor via cuts over ASML EUV M0-M9 routing.](docs/assets/xv2n-aes-layout.png)

## Files

```
tech/xv2n.toml               source of truth: tools, overlay matrix, layers, profiles
tech/gt2n_baseline.drc.in    FEOL-M6 rules adapted from GT2N (BSD-3 notice inside)
src/xv2n/                    schema, overlay model, rule expansion, lint, emitters, CLI
drc/xv2n_{P0,P1,P2}.lydrc    GENERATED KLayout decks, one per profile
klayout/xv2n_{P0,P1,P2}.lyp  GENERATED layer views, coloured by exposure tool
docs/generated/              GENERATED assumptions page and one report per profile
docs/drm_mix_and_match.md    design-rule notes
tests/                       model, lint, build freshness, KLayout runs on built layouts
```

Generated files are checked in, and `python -m xv2n build --check` fails if they are
stale. `GT2N_ROOT=/path/to/GT2N uv run pytest -m gt2n` also runs the decks on GT2N's ten
standard-cell libraries.

## References

1. D. Jang, P. Kumar, M. N. H. Shazon, S. J. Ram, A. Svizhenko, V. Moroz, A. Ceyhan,
   N. A. Radhakrishn, and A. Naeemi, "GT2N: An Open-Source 2nm Nanosheet PDK Enabling
   Multi-Width/VT Benchmarking," IEEE International Symposium on Circuits and Systems
   (ISCAS), 2026. <https://ieeexplore.ieee.org/document/11562058>. PDK:
   <https://github.com/azadnaeemi/GT2N>.
2. Canon Inc., "Canon launches FPA-6400ES6a KrF semiconductor lithography system with high
   throughput and industry-leading overlay accuracy," news release, 10 November 2026.
   <https://global.canon/en/news/2026/20261110.html>.

The layer stack, layer numbers, baseline rules and reference values come from GT2N. The
edge-placement budget follows the ASAP7 paper (L. T. Clark et al., Microelectronics
Journal 53, 2016), and the ASML overlay figures its product pages; everything else is
assumed and labelled so.

## License

BSD 3-Clause; see [`LICENSE`](LICENSE). Rules adapted from GT2N keep GT2N's BSD 3-Clause
notice in `tech/gt2n_baseline.drc.in` and in each generated deck.
