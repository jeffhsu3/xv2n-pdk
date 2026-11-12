"""Everything `python -m xv2n build` writes, as {path: text}."""

from __future__ import annotations

from pathlib import Path

from . import emit_docs, emit_drc, emit_lyp, lint, rules
from .schema import Tech


class LintFailed(RuntimeError):
    def __init__(self, profile: str, findings: list[lint.Finding]):
        super().__init__(f"profile {profile} fails lint")
        self.profile = profile
        self.findings = findings


def generate(tech: Tech, root: Path) -> dict[Path, str]:
    """Render every generated file. Refuses a profile with lint errors."""
    for name in tech.profiles:
        bad = lint.errors(lint.run(tech, name))
        if bad:
            raise LintFailed(name, bad)
    files: dict[Path, str] = {root / "docs" / "generated" / "assumptions.md": emit_docs.assumptions(tech)}
    for name in tech.profiles:
        rs = rules.build(tech, name)
        path, text = emit_drc.write(tech, rs, root)
        files[path] = text
        files[root / "klayout" / f"{tech.name.lower()}_{name}.lyp"] = emit_lyp.render(tech, rs.profile)
        files[root / "docs" / "generated" / f"{name}.md"] = emit_docs.report(tech, rs)
    return files


def stale(files: dict[Path, str]) -> list[Path]:
    """Generated files that are missing or differ from what the tech table produces."""
    return [p for p, text in files.items() if not p.is_file() or p.read_text() != text]
