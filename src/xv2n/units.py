"""Arithmetic shared by the overlay model and the rule generator. All lengths are nm."""

from __future__ import annotations

import math

_EPS = 1e-9


def rss(*terms: float) -> float:
    """Root-sum-square of independent 3-sigma terms."""
    return math.sqrt(sum(t * t for t in terms))


def snap_up(value_nm: float, dbu_nm: float) -> float:
    """Round up to the database unit; a value already on grid is left alone."""
    return math.ceil(value_nm / dbu_nm - _EPS) * dbu_nm


def on_grid(value_nm: float, dbu_nm: float) -> bool:
    return abs(value_nm / dbu_nm - round(value_nm / dbu_nm)) < _EPS


def fmt(value_nm: float) -> str:
    """Shortest exact text for an on-grid value: 12.0 -> '12', 14.5 -> '14.5'."""
    return f"{value_nm:.3f}".rstrip("0").rstrip(".")
