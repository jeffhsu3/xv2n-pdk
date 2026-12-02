"""Test layouts, built with gdstk. Dimensions are nm; the default GDS grid is 0.5 nm.

`Slots` puts independent test structures in one flat GDS, one per slot on a coarse row, so a
single DRC run covers them all and each marker maps back to its slot by x coordinate.
"""

from __future__ import annotations

from pathlib import Path

import gdstk

PITCH_NM = 20_000.0
WIRE_NM = 2_000.0


class Slot:
    def __init__(self, owner: "Slots", name: str, index: int):
        self.owner, self.name, self.x0 = owner, name, index * owner.pitch_nm

    def rect(self, layer: str, x0: float, y0: float, x1: float, y1: float, transpose: bool = False, *, datatype: int = 0) -> None:
        if transpose:
            x0, y0, x1, y1 = y0, x0, y1, x1
        self.owner.rect(layer, self.x0 + x0, y0, self.x0 + x1, y1, datatype=datatype)


class Slots:
    def __init__(self, gds_of: dict[str, int], pitch_nm: float = PITCH_NM, *, dbu_nm: float = 0.5):
        self.gds_of = gds_of
        self.pitch_nm = pitch_nm
        self.dbu_nm = dbu_nm
        self.lib = gdstk.Library(unit=1e-6, precision=dbu_nm * 1e-9)
        self.top = self.lib.new_cell("TOP")
        self.names: list[str] = []

    def rect(self, layer: str, x0: float, y0: float, x1: float, y1: float, *, datatype: int = 0) -> None:
        for v in (x0, y0, x1, y1):
            units = v / self.dbu_nm
            assert abs(units - round(units)) < 1e-6, f"{v} nm is off the {self.dbu_nm} nm grid"
        self.top.add(gdstk.rectangle((x0 / 1000, y0 / 1000), (x1 / 1000, y1 / 1000), layer=self.gds_of[layer], datatype=datatype))

    def slot(self, name: str) -> Slot:
        assert name not in self.names
        self.names.append(name)
        return Slot(self, name, len(self.names) - 1)

    def locate(self, x_um: float) -> str:
        return self.names[int((x_um * 1000 + self.pitch_nm / 4) // self.pitch_nm)]

    def write(self, path: Path) -> Path:
        self.lib.write_gds(str(path))
        return path


def cross_via(slot: Slot, cut: str, lower: str, upper: str, *, ext: float = 12.0, cut_len: float = 360.0,
              cut_w: float = 56.0, offset: float = 0.0, transpose: bool = False) -> None:
    """GT2N's V11-style via: a bar across the fat upper wire, at the upper wire's line end.

    Drawn for the front side (upper metal runs in x, lower in y); `transpose` gives the
    back-side BV2 arrangement. `ext` is the upper metal's extension past the cut, `cut_len`
    the cut's length across the 360 nm upper wire, `offset` moves the cut across the wire.
    """
    slot.rect(upper, -ext, 0, WIRE_NM, 360, transpose)
    slot.rect(cut, 0, offset, cut_w, offset + cut_len, transpose)
    slot.rect(lower, 0, offset - 12, cut_w, offset + cut_len + 12, transpose)


def square_via(slot: Slot, cut: str, lower: str, upper: str, *, ext: float, lower_dir: str) -> None:
    """A 360 nm square cut where two 360 nm wires cross, each ending `ext` past the cut."""
    horizontal, vertical = (lower, upper) if lower_dir == "H" else (upper, lower)
    slot.rect(horizontal, -ext, 0, WIRE_NM, 360)
    slot.rect(vertical, 0, -ext, 360, WIRE_NM)
    slot.rect(cut, 0, 0, 360, 360)


def implant_cell(slot: Slot, implant: str, enclosure: float) -> None:
    """ACT under an implant with a given vertical enclosure, legal for the FEOL baseline:
    gates on the 42 nm pitch, ACT ending under DUMMY gates."""
    for i in range(6):
        slot.rect("GATE", 42 * i, -40, 42 * i + 14, 100)
    for i in (0, 5):
        slot.rect("DUMMY", 42 * i, -40, 42 * i + 14, 100)
    slot.rect("ACT", 7, 0, 217, 60)
    slot.rect(implant, -30, -enclosure, 254, 60 + enclosure)


def memory_macro(
    slot: Slot,
    *,
    w_nm: float = 10_000.0,
    h_nm: float = 10_000.0,
    row_h_nm: float | None = 336.0,
    col_w_nm: float | None = 252.0,
    collar_nm: float | None = 500.0,
    row_span_nm: float | None = None,
    col_span_nm: float | None = None,
    row_y0_nm: float = 0.0,
    efuse_gap_nm: float | None = 1_500.0,
    efuse_size_nm: float = 1_500.0,
    efuse_power: str | None = "M12",
) -> None:
    """Memory array (MEMARRAY) with optional redundant rows/cols, MBIST wrapper and EFUSE bank."""
    slot.rect("MEMARRAY", 0, 0, w_nm, h_nm)
    if row_h_nm is not None:
        rw = w_nm if row_span_nm is None else row_span_nm
        slot.rect("REDROW", 0, row_y0_nm, rw, row_y0_nm + row_h_nm)
    if col_w_nm is not None:
        ch = h_nm if col_span_nm is None else col_span_nm
        slot.rect("REDCOL", 0, 0, col_w_nm, ch)
    if collar_nm is not None:
        slot.rect("MBIST", -collar_nm, -collar_nm, w_nm + collar_nm, h_nm + collar_nm)
    if efuse_gap_nm is not None:
        fx0 = w_nm + efuse_gap_nm
        slot.rect("EFUSE", fx0, 0, fx0 + efuse_size_nm, efuse_size_nm)
        if efuse_power is not None:
            # Legal fat-metal rail (360 nm wide, >= 720 nm long -> >= 0.2592 um2 area)
            if efuse_power in ("M12", "BM4"):
                slot.rect(efuse_power, fx0, 0, fx0 + max(efuse_size_nm, 1000.0), 360.0)
            else:
                slot.rect(efuse_power, fx0, 0, fx0 + 360.0, max(efuse_size_nm, 1000.0))


def chip(path: Path, gds_of: dict[str, int], targets: list[tuple[float, float]], in_target: tuple[str, ...],
         size_um: tuple[float, float] = (10_000.0, 12_000.0), *, with_memory: bool = False, with_efuse: bool = False) -> Path:
    """A chip-sized layout: two corner wires fix the extent; each target is an XVTGT marker
    (20 um square, centred at the given um coordinates) holding a shape of every layer in
    `in_target`."""
    lib = gdstk.Library(unit=1e-6, precision=5e-10)
    top = lib.new_cell("CHIP")
    w, h = size_um
    top.add(gdstk.rectangle((0, 0), (2.0, 0.36), layer=gds_of["M12"]))
    top.add(gdstk.rectangle((w - 2.0, h - 0.36), (w, h), layer=gds_of["M12"]))
    for x, y in targets:
        top.add(gdstk.rectangle((x - 10, y - 10), (x + 10, y + 10), layer=gds_of["XVTGT"]))
        for i, layer in enumerate(in_target):
            top.add(gdstk.rectangle((x - 8 + 3 * i, y - 8), (x - 6 + 3 * i, y + 8), layer=gds_of[layer]))
    if with_memory:
        # Place a valid repaired memory macro away from targets (at 500, 500 um)
        mx, my = 500.0, 500.0
        top.add(gdstk.rectangle((mx, my), (mx + 20.0, my + 20.0), layer=gds_of["MEMARRAY"]))
        top.add(gdstk.rectangle((mx, my), (mx + 20.0, my + 1.0), layer=gds_of["REDROW"]))
        top.add(gdstk.rectangle((mx, my), (mx + 1.0, my + 20.0), layer=gds_of["REDCOL"]))
        top.add(gdstk.rectangle((mx - 1.0, my - 1.0), (mx + 21.0, my + 21.0), layer=gds_of["MBIST"]))
        if with_efuse:
            top.add(gdstk.rectangle((mx + 25.0, my), (mx + 27.0, my + 2.0), layer=gds_of["EFUSE"]))
            top.add(gdstk.rectangle((mx + 25.0, my), (mx + 27.0, my + 0.36), layer=gds_of["M12"]))
    lib.write_gds(str(path))
    return path


def gallery(src: Path, dst: Path) -> list[str]:
    """Place every top cell of a cell library side by side under one GALLERY cell.
    Returns the cell names."""
    lib = gdstk.read_gds(str(src))
    out = gdstk.Library(unit=lib.unit, precision=lib.precision)
    top = gdstk.Cell("GALLERY")
    cells = sorted((c for c in lib.top_level() if isinstance(c, gdstk.Cell)), key=lambda c: c.name)
    seen: set[str] = set()
    x = 0.0
    for c in cells:
        box = c.bounding_box()
        if box is None:
            continue
        for d in [c, *c.dependencies(True)]:
            if d.name not in seen:
                seen.add(d.name)
                out.add(d)
        (x0, _), (x1, _) = box
        top.add(gdstk.Reference(c, (round((x - x0) / 0.0005) * 0.0005, 0)))
        x += (x1 - x0) + 2.0
    out.add(top)
    out.write_gds(str(dst))
    return [c.name for c in cells]
