"""Load and validate tech/xv2n.toml."""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .units import on_grid

KINDS = ("line", "cut", "block", "marker")
PATTERN_MULT = {"SE": 1, "LELE": 2, "LELELE": 3, "SADP": 2, "SAQP": 4}
LITHO_MPT = ("LELE", "LELELE")
SPACER_MPT = ("SADP", "SAQP")


class TechError(ValueError):
    """The tech table is malformed (as opposed to legal but unbuildable: that is lint)."""


@dataclass(frozen=True)
class Tool:
    name: str
    vendor: str
    platform: str
    model: str
    wavelength_nm: float
    na: float
    resolution_nm: float
    min_cd_nm: float
    field_mm: tuple[float, float]
    reduction: int
    sensor: str
    cdu_nm: float
    align_random_nm: float
    basis: str


@dataclass(frozen=True)
class Layer:
    name: str
    gds: int
    side: str
    kind: str
    w: float = 0.0
    s: float = 0.0
    seq: int = 0
    parent: str = ""
    tool: str = ""
    dir: str = ""
    pattern: str = "SE"
    block_w: float = 0.0
    drc: bool = False
    size: tuple[float, float] | None = None
    exact: tuple[str, ...] = ()
    c2c: float = 0.0
    a_um2: float = 0.0

    @property
    def var(self) -> str:
        """Name of the layer's local variable in the DRC deck."""
        return self.name.lower()

    @property
    def printed(self) -> bool:
        return self.kind != "marker"


@dataclass(frozen=True)
class ViaMetal:
    layer: str
    en: float
    landed: float


@dataclass(frozen=True)
class Via:
    cut: str
    lower: ViaMetal
    upper: ViaMetal
    source: str


@dataclass(frozen=True)
class Enclosure:
    id: str
    outer: str
    inner: str
    axis: str
    ref: float
    source: str
    room: str = ""  # architecture constant the rule must fit into, if any


@dataclass(frozen=True)
class Watch:
    a: str
    b: str
    room_nm: float
    text: str


@dataclass(frozen=True)
class Target:
    marker: str
    dx_um: float
    dy_um: float
    min_per_field: int
    kinds: tuple[str, ...]
    basis: str


@dataclass(frozen=True)
class MptConfig:
    mask_datatypes: tuple[int, ...]
    min_bridge_nm: float
    stitch_min_nm: float
    spacer_cdu_nm: float
    basis: str


@dataclass(frozen=True)
class MemoryConfig:
    array_marker: str
    row_marker: str
    col_marker: str
    bist_marker: str
    fuse_marker: str
    min_array_area_um2: float
    max_array_area_um2: float
    bitcell_row_pitch_nm: float
    bitcell_col_pitch_nm: float
    base_spare_rows: int
    base_spare_cols: int
    extra_spare_per_nm: float
    sram_layers: tuple[str, ...]
    bist_collar_nm: float
    bist_collar_per_spare_nm: float
    bist_min_area_um2: float
    fuse_min_area_um2: float
    fuse_power_layers: tuple[str, ...]
    fuse_keepout_nm: float
    basis: str


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    binding: dict[str, str]  # layer -> tool, every printed layer
    patterns: dict[str, str] = field(default_factory=dict)  # layer -> pattern scheme, every printed layer

    def pattern(self, layer: str) -> str:
        return self.patterns.get(layer, "SE")


@dataclass(frozen=True)
class Tech:
    name: str
    dbu_nm: float
    corners: tuple[str, ...]
    default_corner: str
    reference_profile: str
    default_profile: str
    anchor_vendor: str
    tools: dict[str, Tool]
    pairs: dict[frozenset[str], dict[str, float]]  # tool pair -> corner -> S
    pair_basis: dict[frozenset[str], str]
    bond_nm: float
    backside_edge_nm: float
    terms_basis: str
    layers: dict[str, Layer]
    vias: tuple[Via, ...]
    enclosures: tuple[Enclosure, ...]
    flavors: dict[str, dict[str, float]]  # flavour -> room name -> nm
    watches: tuple[Watch, ...]
    target: Target
    mpt: MptConfig
    memory: MemoryConfig
    profiles: dict[str, Profile]
    digest: str = field(default="", compare=False)

    def profile(self, name: str) -> Profile:
        try:
            return self.profiles[name]
        except KeyError:
            raise TechError(f"unknown profile {name!r}; have {sorted(self.profiles)}") from None

    def s(self, tool_a: str, tool_b: str, corner: str) -> float:
        return self.pairs[frozenset((tool_a, tool_b))][corner]

    def vendor(self, profile: Profile, layer: str) -> str:
        return self.tools[profile.binding[layer]].vendor

    def with_binding(self, profile: str, **bind: str) -> "Tech":
        """A copy with `profile` rebound; used by tests and what-if runs."""
        import dataclasses

        old = self.profile(profile)
        new = Profile(old.name, old.description, {**old.binding, **bind}, dict(old.patterns))
        for layer, tool in bind.items():
            if layer not in self.layers or not self.layers[layer].printed or tool not in self.tools:
                raise TechError(f"cannot bind {layer!r} to {tool!r}")
        return dataclasses.replace(self, profiles={**self.profiles, profile: new})

    def with_pattern(self, profile: str, **pat: str) -> "Tech":
        """A copy with `profile` multi-patterning schemes overridden; used by tests and what-if runs."""
        import dataclasses

        old = self.profile(profile)
        for layer, scheme in pat.items():
            if layer not in self.layers or not self.layers[layer].printed:
                raise TechError(f"cannot set pattern for non-printed layer {layer!r}")
            if scheme not in PATTERN_MULT:
                raise TechError(f"unknown pattern {scheme!r}; expected one of {sorted(PATTERN_MULT)}")
        new = Profile(old.name, old.description, dict(old.binding), {**old.patterns, **pat})
        return dataclasses.replace(self, profiles={**self.profiles, profile: new})


def find_root(start: Path | None = None) -> Path:
    """The PDK root: the directory holding tech/xv2n.toml."""
    candidates = [start or Path.cwd(), Path(__file__).resolve().parents[2]]
    for c in candidates:
        if (c / "tech" / "xv2n.toml").is_file():
            return c
    raise TechError("tech/xv2n.toml not found; run from the PDK root or pass --root")


def _need(table: dict, key: str, where: str):
    if key not in table:
        raise TechError(f"{where}: missing key {key!r}")
    return table[key]


def _pair(value, where: str) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) != 2:
        raise TechError(f"{where}: expected [x, y], got {value!r}")
    return float(value[0]), float(value[1])


def load(root: Path | None = None) -> Tech:
    root = find_root(root)
    raw_bytes = (root / "tech" / "xv2n.toml").read_bytes()
    baseline = root / "tech" / "gt2n_baseline.drc.in"
    digest = hashlib.sha256(raw_bytes + (baseline.read_bytes() if baseline.is_file() else b"")).hexdigest()[:12]
    return parse(tomllib.loads(raw_bytes.decode()), digest)


def parse(raw: dict, digest: str = "") -> Tech:
    meta = _need(raw, "meta", "top level")
    dbu = float(_need(meta, "dbu_nm", "meta"))
    corners = tuple(_need(meta, "corners", "meta"))

    tools: dict[str, Tool] = {}
    for name, t in _need(raw, "tools", "top level").items():
        where = f"tools.{name}"
        tools[name] = Tool(
            name=name,
            vendor=_need(t, "vendor", where),
            platform=_need(t, "platform", where),
            model=_need(t, "model", where),
            wavelength_nm=float(_need(t, "wavelength_nm", where)),
            na=float(_need(t, "na", where)),
            resolution_nm=float(_need(t, "resolution_nm", where)),
            min_cd_nm=float(_need(t, "min_cd_nm", where)),
            field_mm=_pair(_need(t, "field_mm", where), where),
            reduction=int(_need(t, "reduction", where)),
            sensor=_need(t, "sensor", where),
            cdu_nm=float(_need(t, "cdu_nm", where)),
            align_random_nm=float(_need(t, "align_random_nm", where)),
            basis=_need(t, "basis", where),
        )

    overlay = _need(raw, "overlay", "top level")
    pairs: dict[frozenset[str], dict[str, float]] = {}
    pair_basis: dict[frozenset[str], str] = {}
    for p in _need(overlay, "pair", "overlay"):
        a, b = _need(p, "tools", "overlay.pair")
        where = f"overlay.pair {a}|{b}"
        for t in (a, b):
            if t not in tools:
                raise TechError(f"{where}: unknown tool {t!r}")
        key = frozenset((a, b))
        if key in pairs:
            raise TechError(f"{where}: given twice")
        if "value" in p:
            pairs[key] = {c: float(p["value"]) for c in corners}
        else:
            pairs[key] = {c: float(_need(p, c, where)) for c in corners}
        if any(v <= 0 for v in pairs[key].values()):
            raise TechError(f"{where}: overlay must be positive")
        pair_basis[key] = _need(p, "basis", where)
    names = sorted(tools)
    for i, a in enumerate(names):
        for b in names[i:]:
            if frozenset((a, b)) not in pairs:
                raise TechError(f"overlay.pair: no entry for {a}|{b}")
    terms = _need(overlay, "terms", "overlay")

    layers: dict[str, Layer] = {}
    for name, l in _need(raw, "layers", "top level").items():
        where = f"layers.{name}"
        kind = _need(l, "kind", where)
        if kind not in KINDS:
            raise TechError(f"{where}: kind must be one of {KINDS}")
        side = _need(l, "side", where)
        if side not in ("front", "back"):
            raise TechError(f"{where}: side must be front or back")
        if name != name.upper() or not name.isalnum():
            raise TechError(f"{where}: layer names are upper-case alphanumerics")
        layer = Layer(
            name=name,
            gds=int(_need(l, "gds", where)),
            side=side,
            kind=kind,
            w=float(l.get("w", 0)),
            s=float(l.get("s", 0)),
            seq=int(l.get("seq", 0)),
            parent=l.get("parent", ""),
            tool=l.get("tool", ""),
            dir=l.get("dir", ""),
            pattern=l.get("pattern", "SE"),
            block_w=float(l.get("block_w", 0)),
            drc=bool(l.get("drc", False)),
            size=_pair(l["size"], where) if "size" in l else None,
            exact=tuple(l.get("exact", ())),
            c2c=float(l.get("c2c", 0)),
            a_um2=float(l.get("a_um2", 0)),
        )
        unknown = set(l) - set(Layer.__dataclass_fields__)
        if unknown:
            raise TechError(f"{where}: unknown keys {sorted(unknown)}")
        if layer.printed:
            if layer.tool not in tools:
                raise TechError(f"{where}: unknown tool {layer.tool!r}")
            if layer.w <= 0 or layer.s <= 0 or layer.seq <= 0:
                raise TechError(f"{where}: a printed layer needs w, s and seq")
            if layer.pattern not in PATTERN_MULT:
                raise TechError(f"{where}: pattern must be one of {sorted(PATTERN_MULT)}")
        if layer.dir not in ("", "H", "V"):
            raise TechError(f"{where}: dir must be H or V")
        if layer.drc and layer.kind == "cut" and layer.size is None:
            raise TechError(f"{where}: a cut with drc = true needs size = [x, y]")
        for v in (layer.w, layer.s, layer.c2c, *(layer.size or ())):
            if not on_grid(v, dbu):
                raise TechError(f"{where}: {v} nm is off the {dbu} nm grid")
        layers[name] = layer

    roots = [l.name for l in layers.values() if l.printed and not l.parent]
    if len(roots) != 1:
        raise TechError(f"layers: exactly one printed layer may have no parent, found {roots}")
    for l in layers.values():
        if not l.printed:
            continue
        seen, cur = {l.name}, l
        while cur.parent:
            if cur.parent not in layers or not layers[cur.parent].printed:
                raise TechError(f"layers.{cur.name}: parent {cur.parent!r} is not a printed layer")
            cur = layers[cur.parent]
            if cur.name in seen:
                raise TechError(f"layers.{l.name}: alignment tree has a cycle through {cur.name}")
            seen.add(cur.name)
    gds_seen: dict[int, str] = {}
    for l in layers.values():
        if l.gds in gds_seen:
            raise TechError(f"layers.{l.name}: GDS layer {l.gds} already used by {gds_seen[l.gds]}")
        gds_seen[l.gds] = l.name

    def metal(v: dict, key: str, cut: str) -> ViaMetal:
        m = _need(v, key, f"vias.{cut}")
        vm = ViaMetal(_need(m, "layer", f"vias.{cut}.{key}"), float(m["en"]), float(m["landed"]))
        if vm.layer not in layers or layers[vm.layer].dir not in ("H", "V"):
            raise TechError(f"vias.{cut}.{key}: {vm.layer!r} must be a line layer with a dir")
        return vm

    vias = []
    for v in raw.get("vias", ()):
        cut = _need(v, "cut", "vias")
        if cut not in layers or layers[cut].kind != "cut" or layers[cut].size is None:
            raise TechError(f"vias.{cut}: needs a cut layer with size = [x, y]")
        via = Via(cut, metal(v, "lower", cut), metal(v, "upper", cut), _need(v, "source", f"vias.{cut}"))
        if layers[via.lower.layer].dir == layers[via.upper.layer].dir:
            raise TechError(f"vias.{cut}: the two metals must run in different directions")
        vias.append(via)

    enclosures = []
    for e in raw.get("enclosures", ()):
        enc = Enclosure(e["id"], e["outer"], e["inner"], e["axis"], float(e["ref"]), e["source"], e.get("room", ""))
        if enc.outer not in layers or enc.inner not in layers or enc.axis not in ("x", "y"):
            raise TechError(f"enclosures.{enc.id}: bad layer or axis")
        enclosures.append(enc)

    flavors = {
        name: {k.removesuffix("_room_nm"): float(v) for k, v in f.items() if k.endswith("_room_nm")}
        for name, f in raw.get("architecture", {}).get("flavors", {}).items()
    }
    for enc in enclosures:
        if enc.room and not all(enc.room in rooms for rooms in flavors.values()):
            raise TechError(f"enclosures.{enc.id}: every architecture flavour needs {enc.room}_room_nm")
    watches = tuple(Watch(w["a"], w["b"], float(w["room_nm"]), w["text"]) for w in raw.get("watch", ()))
    for w in watches:
        if w.a not in layers or w.b not in layers:
            raise TechError(f"watch {w.a}|{w.b}: unknown layer")

    tg = _need(_need(raw, "xv", "top level"), "target", "xv")
    target = Target(tg["marker"], float(tg["dx_um"]), float(tg["dy_um"]), int(tg["min_per_field"]), tuple(tg["kinds"]), tg["basis"])
    if target.marker not in layers or layers[target.marker].kind != "marker":
        raise TechError("xv.target.marker must name a marker layer")

    mp = _need(raw, "mpt", "top level")
    mask_dts = tuple(int(d) for d in _need(mp, "mask_datatypes", "mpt"))
    if len(mask_dts) < max(PATTERN_MULT.values()) or any(d <= 0 for d in mask_dts) or len(set(mask_dts)) != len(mask_dts):
        raise TechError("mpt.mask_datatypes must provide distinct positive integers for every mask colour")
    mpt = MptConfig(
        mask_datatypes=mask_dts,
        min_bridge_nm=float(_need(mp, "min_bridge_nm", "mpt")),
        stitch_min_nm=float(_need(mp, "stitch_min_nm", "mpt")),
        spacer_cdu_nm=float(_need(mp, "spacer_cdu_nm", "mpt")),
        basis=_need(mp, "basis", "mpt"),
    )
    if mpt.min_bridge_nm < 0 or mpt.stitch_min_nm <= 0 or mpt.spacer_cdu_nm < 0:
        raise TechError("mpt: min_bridge_nm and spacer_cdu_nm must be non-negative and stitch_min_nm positive")
    for v in (mpt.min_bridge_nm, mpt.stitch_min_nm):
        if not on_grid(v, dbu):
            raise TechError(f"mpt: {v} nm is off the {dbu} nm grid")

    mm = _need(raw, "memory", "top level")
    memory = MemoryConfig(
        array_marker=_need(mm, "array_marker", "memory"),
        row_marker=_need(mm, "row_marker", "memory"),
        col_marker=_need(mm, "col_marker", "memory"),
        bist_marker=_need(mm, "bist_marker", "memory"),
        fuse_marker=_need(mm, "fuse_marker", "memory"),
        min_array_area_um2=float(_need(mm, "min_array_area_um2", "memory")),
        max_array_area_um2=float(_need(mm, "max_array_area_um2", "memory")),
        bitcell_row_pitch_nm=float(_need(mm, "bitcell_row_pitch_nm", "memory")),
        bitcell_col_pitch_nm=float(_need(mm, "bitcell_col_pitch_nm", "memory")),
        base_spare_rows=int(_need(mm, "base_spare_rows", "memory")),
        base_spare_cols=int(_need(mm, "base_spare_cols", "memory")),
        extra_spare_per_nm=float(_need(mm, "extra_spare_per_nm", "memory")),
        sram_layers=tuple(_need(mm, "sram_layers", "memory")),
        bist_collar_nm=float(_need(mm, "bist_collar_nm", "memory")),
        bist_collar_per_spare_nm=float(_need(mm, "bist_collar_per_spare_nm", "memory")),
        bist_min_area_um2=float(_need(mm, "bist_min_area_um2", "memory")),
        fuse_min_area_um2=float(_need(mm, "fuse_min_area_um2", "memory")),
        fuse_power_layers=tuple(_need(mm, "fuse_power_layers", "memory")),
        fuse_keepout_nm=float(_need(mm, "fuse_keepout_nm", "memory")),
        basis=_need(mm, "basis", "memory"),
    )
    mem_markers = (memory.array_marker, memory.row_marker, memory.col_marker, memory.bist_marker, memory.fuse_marker)
    if len(set(mem_markers)) != len(mem_markers) or target.marker in mem_markers:
        raise TechError("memory: marker layers must be distinct from each other and from xv.target.marker")
    for m in mem_markers:
        if m not in layers or layers[m].kind != "marker":
            raise TechError(f"memory: {m!r} must name a marker layer")
    if memory.min_array_area_um2 <= 0 or memory.max_array_area_um2 <= memory.min_array_area_um2:
        raise TechError("memory: require 0 < min_array_area_um2 < max_array_area_um2")
    if memory.bitcell_row_pitch_nm <= 0 or memory.bitcell_col_pitch_nm <= 0:
        raise TechError("memory: bitcell pitches must be positive")
    if memory.base_spare_rows < 1 or memory.base_spare_cols < 1 or memory.extra_spare_per_nm <= 0:
        raise TechError("memory: base spare counts must be >= 1 and extra_spare_per_nm positive")
    if memory.bist_collar_nm <= 0 or memory.bist_collar_per_spare_nm < 0 or memory.bist_min_area_um2 <= 0:
        raise TechError("memory: invalid MBIST dimensions")
    if memory.fuse_min_area_um2 <= 0 or memory.fuse_keepout_nm < 0 or not memory.fuse_power_layers:
        raise TechError("memory: invalid EFUSE parameters")
    for l_name in memory.sram_layers:
        if l_name not in layers or not layers[l_name].printed or not layers[l_name].parent:
            raise TechError(f"memory.sram_layers: {l_name!r} must be a printed non-root layer")
    for l_name in memory.fuse_power_layers:
        if l_name not in layers or layers[l_name].kind != "line":
            raise TechError(f"memory.fuse_power_layers: {l_name!r} must be a line layer")
    for v in (memory.bitcell_row_pitch_nm, memory.bitcell_col_pitch_nm, memory.bist_collar_nm, memory.bist_collar_per_spare_nm, memory.fuse_keepout_nm):
        if not on_grid(v, dbu):
            raise TechError(f"memory: {v} nm is off the {dbu} nm grid")

    reference = {l.name: l.tool for l in layers.values() if l.printed}
    ref_patterns = {l.name: l.pattern for l in layers.values() if l.printed}
    raw_profiles = _need(raw, "profiles", "top level")
    profiles: dict[str, Profile] = {}

    def resolve(name: str, stack: tuple[str, ...] = ()) -> tuple[dict[str, str], dict[str, str]]:
        if name in stack:
            raise TechError(f"profiles.{name}: extends itself")
        if name not in raw_profiles:
            raise TechError(f"profiles: unknown profile {name!r}")
        p = raw_profiles[name]
        base, pats = resolve(p["extends"], stack + (name,)) if "extends" in p else (dict(reference), dict(ref_patterns))
        for layer, tool in p.get("bind", {}).items():
            if layer not in reference:
                raise TechError(f"profiles.{name}: {layer!r} is not a printed layer")
            if tool not in tools:
                raise TechError(f"profiles.{name}: unknown tool {tool!r}")
            base[layer] = tool
        for layer, scheme in p.get("pattern", {}).items():
            if layer not in reference:
                raise TechError(f"profiles.{name}: pattern layer {layer!r} is not a printed layer")
            if scheme not in PATTERN_MULT:
                raise TechError(f"profiles.{name}: unknown pattern {scheme!r}")
            pats[layer] = scheme
        return base, pats

    for name, p in raw_profiles.items():
        bind_map, pat_map = resolve(name)
        profiles[name] = Profile(name, p.get("description", ""), bind_map, pat_map)

    for key in ("reference_profile", "default_profile"):
        if meta[key] not in profiles:
            raise TechError(f"meta.{key}: unknown profile {meta[key]!r}")
    if profiles[meta["reference_profile"]].binding != reference or profiles[meta["reference_profile"]].patterns != ref_patterns:
        raise TechError("the reference profile must not rebind any layer")
    if meta["default_corner"] not in corners:
        raise TechError("meta.default_corner is not one of meta.corners")
    if meta["anchor_vendor"] not in {t.vendor for t in tools.values()}:
        raise TechError("meta.anchor_vendor matches no tool")

    return Tech(
        name=meta["name"],
        dbu_nm=dbu,
        corners=corners,
        default_corner=meta["default_corner"],
        reference_profile=meta["reference_profile"],
        default_profile=meta["default_profile"],
        anchor_vendor=meta["anchor_vendor"],
        tools=tools,
        pairs=pairs,
        pair_basis=pair_basis,
        bond_nm=float(_need(terms, "bond_nm", "overlay.terms")),
        backside_edge_nm=float(_need(terms, "backside_edge_nm", "overlay.terms")),
        terms_basis=_need(terms, "basis", "overlay.terms"),
        layers=layers,
        vias=tuple(vias),
        enclosures=tuple(enclosures),
        flavors=flavors,
        watches=watches,
        target=target,
        mpt=mpt,
        memory=memory,
        profiles=profiles,
        digest=digest,
    )
