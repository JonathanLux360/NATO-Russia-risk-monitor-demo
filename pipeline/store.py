"""Per-series store used by the compute layer. In the demo it lives in a throwaway temporary folder filled by pipeline/scenario.py.
A store file looks like
  {"key": ..., "fetched_at": ISO-UTC, "points": [[date, value], ...], "meta": {...}}
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .common import ROOT, Series, to_series

STORE_DIR = ROOT / "data" / "store"


def _file(key: str):
    return STORE_DIR / (re.sub(r"[^A-Za-z0-9_.-]", "_", key) + ".json")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load(key: str) -> dict | None:
    f = _file(key)
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def points(key: str) -> Series:
    d = load(key)
    return [(p[0], p[1]) for p in d["points"]] if d else []


def save(key: str, pts: Series, meta: dict | None = None, fetched_at: str | None = None) -> None:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    doc = {"key": key, "fetched_at": fetched_at or now_iso(), "meta": meta or {}, "points": [[d, round(v, 6)] for d, v in pts]}
    _file(key).write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")


def merge(key: str, new: Series, meta: dict | None = None) -> Series:
    """Merge new points over the stored ones (new wins on the same date), save, return the full series."""
    full = to_series(points(key) + new)
    save(key, full, meta)
    return full


def age_hours(key: str) -> float | None:
    d = load(key)
    if not d:
        return None
    t = dt.datetime.strptime(d["fetched_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    return (dt.datetime.now(dt.timezone.utc) - t).total_seconds() / 3600
