"""Command line: python -m xv2n lint | build | rules | explain."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import build as build_mod
from . import lint, rules, schema
from .units import fmt


def _lint(tech: schema.Tech, args) -> int:
    names = list(tech.profiles) if args.all else [args.profile or tech.default_profile]
    if args.bind or args.pattern:
        if args.all:
            raise schema.TechError("--bind / --pattern apply to one profile; drop --all")
        notes: list[str] = []
        if args.bind:
            pairs = dict(b.split("=", 1) for b in args.bind if "=" in b)
            if len(pairs) != len(args.bind):
                raise schema.TechError("--bind takes LAYER=TOOL")
            tech = tech.with_binding(names[0], **pairs)
            notes += [f"{k} on {v}" for k, v in pairs.items()]
        if args.pattern:
            pats = dict(p.split("=", 1) for p in args.pattern if "=" in p)
            if len(pats) != len(args.pattern):
                raise schema.TechError("--pattern takes LAYER=SCHEME")
            tech = tech.with_pattern(names[0], **pats)
            notes += [f"{k} as {v}" for k, v in pats.items()]
        print(f"what-if: {names[0]} with " + ", ".join(notes))
    failed = False
    for name in names:
        findings = lint.run(tech, name)
        bad = lint.errors(findings)
        failed |= bool(bad)
        print(f"== {tech.name} profile {name}: {'FAIL' if bad else 'ok'} "
              f"({len(bad)} error(s), {sum(f.severity == lint.WARN for f in findings)} warning(s))")
        for f in findings:
            print(f"  {f}")
    return 1 if failed else 0


def _build(tech: schema.Tech, root: Path, args) -> int:
    try:
        files = build_mod.generate(tech, root)
    except build_mod.LintFailed as e:
        print(f"build refused: profile {e.profile} fails lint", file=sys.stderr)
        for f in e.findings:
            print(f"  {f}", file=sys.stderr)
        return 1
    old = build_mod.stale(files)
    if args.check:
        for p in old:
            print(f"stale: {p.relative_to(root)}")
        print(f"{len(files) - len(old)} of {len(files)} generated files are up to date")
        return 1 if old else 0
    for p, text in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    print(f"wrote {len(files)} files ({len(old)} changed), tech digest {tech.digest}")
    return 0


def _rules(tech: schema.Tech, args) -> int:
    rs = rules.build(tech, args.profile or tech.default_profile)
    ov = rs.overlay_rules()
    mem = rs.corner_memory_rules()
    width = max(len(r.id) for r in [*ov, *mem])
    print(f"{'rule':<{width}}  form   " + "  ".join(f"{c:>6}" for c in tech.corners))
    for r in ov:
        print(f"{r.id:<{width}}  {r.form:<5}  " + "  ".join(f"{fmt(r.values[c]):>6}" for c in tech.corners))
    for r in mem:
        assert r.values is not None
        print(f"{r.id:<{width}}  {'mem':<5}  " + "  ".join(f"{fmt(r.values[c]):>6}" for c in tech.corners))
    return 0


def _explain(tech: schema.Tech, args) -> int:
    rs = rules.build(tech, args.profile or tech.default_profile)
    try:
        r = rs.get(args.rule)
    except KeyError:
        print(f"no overlay-driven rule {args.rule!r}; try `python -m xv2n rules`", file=sys.stderr)
        return 1
    for c in [args.corner] if args.corner else tech.corners:
        print(r.text(c))
        for line in r.derivation(c):
            print(f"  {line}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="xv2n", description="XV2N mix-and-match PDK generator")
    ap.add_argument("--root", type=Path, help="PDK root (default: current directory or the source checkout)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("lint", help="check that a tool assignment is buildable")
    p.add_argument("--profile")
    p.add_argument("--all", action="store_true", help="every profile")
    p.add_argument("--bind", action="append", metavar="LAYER=TOOL", help="what-if: rebind a layer before linting (repeatable)")
    p.add_argument("--pattern", action="append", metavar="LAYER=SCHEME", help="what-if: override a layer's multi-patterning scheme (repeatable)")

    p = sub.add_parser("build", help="regenerate DRC decks, layer views and docs")
    p.add_argument("--check", action="store_true", help="write nothing; fail if a generated file is stale")

    p = sub.add_parser("rules", help="print the overlay-driven rule table")
    p.add_argument("--profile")

    p = sub.add_parser("explain", help="show how one overlay-driven rule value was derived")
    p.add_argument("rule")
    p.add_argument("--profile")
    p.add_argument("--corner")

    args = ap.parse_args(argv)
    try:
        root = schema.find_root(args.root)
        tech = schema.load(root)
        if getattr(args, "profile", None):
            tech.profile(args.profile)
        if getattr(args, "corner", None) and args.corner not in tech.corners:
            raise schema.TechError(f"unknown corner {args.corner!r}; have {list(tech.corners)}")
        if args.cmd == "lint":
            return _lint(tech, args)
    except schema.TechError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.cmd == "build":
        return _build(tech, root, args)
    if args.cmd == "rules":
        return _rules(tech, args)
    return _explain(tech, args)
