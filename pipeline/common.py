"""Shared helpers: repo root, config loading and the Series type. No network code lives in this repository."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

# A Series is a list of (ISO date, value) sorted ascending, one point per date.
Series = list[tuple[str, float]]


def load_config() -> dict:
    return yaml.safe_load((ROOT / "conflict.yaml").read_text(encoding="utf-8"))["conflict"]


def to_series(pairs) -> Series:
    """Sort, de-duplicate by date (last wins) and drop non-finite values."""
    d = {}
    for day, v in pairs:
        if v is None or v != v:
            continue
        d[str(day)] = float(v)
    return sorted(d.items())
