"""Compute layer: turns stored series into the numbers the page shows. Pure functions of (store contents, as_of date),
so the same code can be run for any date.

Statistics follow the build plan's "percentile vs z-score, by metric" table:
  incident tempo, GPR, hedging tile     -> percentile vs own trailing history
  cross-asset heatmap                   -> z-score of the window move vs the 1y daily-move distribution
  odds-vs-premium chart                 -> z-score of each series vs its own trailing window (same window for both)
Everything conflict-specific is read from conflict.yaml.

PUBLIC DEMO: this copy only ever sees simulated series (see pipeline/scenario.py); nothing here fetches data.
"""
from __future__ import annotations

import datetime as dt
import math
from statistics import mean, pstdev

from . import store
from .common import Series

SCHEMA_VERSION = 1

# Where each number comes from, for the "as of / source" line on every tile and panel. Keys are referenced by the tiles below.
SOURCES = {
    "odds": {"name": "simulated prediction-market odds", "url": None},
    "media": {"name": "simulated media-volume index", "url": None},
    "gpr": {"name": "simulated geopolitical-risk index", "url": None},
    "prices": {"name": "simulated market prices", "url": None},
    "vol": {"name": "simulated volatility index", "url": None},
    "bonds": {"name": "simulated bond yields", "url": None},
}
D = dt.date.fromisoformat

# ---------------------------------------------------------------- series helpers


def upto(s: Series, as_of: str) -> Series:
    return [p for p in s if p[0] <= as_of]


def last_on_or_before(s: Series, day: str):
    for d, v in reversed(s):
        if d <= day:
            return d, v
    return None


def since_anchor(day: str) -> str:
    """Baseline for "since incident": the close BEFORE the incident's date. Only daily closes are stored, so this stands in for the
    open (it also takes in the overnight gap) and keeps the incident day's own reaction inside the window."""
    return days_before(day, 1)


def days_before(day: str, n: int) -> str:
    return (D(day) - dt.timedelta(days=n)).isoformat()


def trailing(s: Series, n_days: int) -> Series:
    if not s:
        return []
    lo = days_before(s[-1][0], n_days)
    return [p for p in s if p[0] > lo]


def pct_rank(value: float, sample: list[float]) -> int:
    """Share of the sample at or below `value`, 0-100."""
    return round(100 * sum(1 for x in sample if x <= value) / len(sample)) if sample else 0


def logit(p_pct: float) -> float:
    """Log-odds of a probability given in percent (clamped to 0.5-99.5 so a 0% or 100% print cannot blow up)."""
    p = min(max(p_pct, 0.5), 99.5) / 100
    return math.log(p / (1 - p))


def zscore(x: float, sample: list[float]) -> float:
    sd = pstdev(sample) if len(sample) > 1 else 0
    return (x - mean(sample)) / sd if sd else 0.0


def change(s: Series, days: int, pct: bool = False):
    """Change between the last point and the last point at or before (last date - days)."""
    if len(s) < 2:
        return None
    ref = last_on_or_before(s, days_before(s[-1][0], days))
    if not ref or ref[1] == 0 and pct:
        return None
    return (s[-1][1] / ref[1] - 1) * 100 if pct else s[-1][1] - ref[1]


def one_day(s: Series, pct: bool = False):
    if len(s) < 2:
        return None
    return (s[-1][1] / s[-2][1] - 1) * 100 if pct else s[-1][1] - s[-2][1]


def age(s: Series, as_of: str) -> int | None:
    return (D(as_of) - D(s[-1][0])).days if s else None


def r(x, nd=2):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(x, nd)


# Instruments listed under `weekday_only` use weekday quotes only: weekend prints for thinly traded pairs are unreliable and would create phantom moves.
WEEKDAY_ONLY: set[str] = set()      # filled from `weekday_only` in the config by configure()


def configure(cfg: dict) -> None:
    WEEKDAY_ONLY.clear()
    WEEKDAY_ONLY.update(f"px_{t}" for t in cfg.get("weekday_only", []))


def S(key: str, as_of: str) -> Series:
    s = upto(store.points(key), as_of)
    return [p for p in s if D(p[0]).weekday() < 5] if key in WEEKDAY_ONLY else s


# ---------------------------------------------------------------- hedging tile (VSTOXX)


def hedging_series(cfg: dict, as_of: str, stale_days: int = 5) -> tuple[Series, dict]:
    """The configured volatility gauge; its fallback ticker (relabelled) only if the primary is missing/stale."""
    p, f = cfg["hedging"]["primary"], cfg["hedging"]["fallback"]
    chain = [(p["key"], p["label"], p.get("caption", "")), (f"px_{f['ticker']}", f["label"], f.get("caption", ""))]
    for key, lab, caption in chain:
        s = S(key, as_of)
        a = age(s, as_of)
        if s and a is not None and a <= stale_days:
            return s, {"source": key, "label": lab, "caption": caption, "fallback": key != p["key"]}
    return [], {"source": None, "label": p["label"], "caption": "", "fallback": False}


def hedging_tile(cfg: dict, as_of: str) -> dict:
    s, meta = hedging_series(cfg, as_of)
    if not s:
        return {**meta, "available": False}
    win = [v for _, v in trailing(s, 365)]
    src = "prices" if meta["fallback"] else "vol"
    return {**meta, "available": True, "sources": [src], "age_days": age(s, as_of), "stale": (age(s, as_of) or 0) > 5, "date": s[-1][0], "value": r(s[-1][1]), "d1": r(one_day(s)), "d7": r(change(s, 7)),
            "percentile": pct_rank(s[-1][1], win), "window_points": len(win), "spark": [[d, r(v)] for d, v in s[-60:]]}


# ---------------------------------------------------------------- prediction market: contract selection & chaining


def pm_index(slug: str) -> dict:
    return (store.load(f"pm_{slug}") or {}).get("meta", {}).get("contracts", {})


def pm_pick(ev: dict, as_of: str):
    """Current contract for an event: deepest-volume open contract (latest end date breaks ties), plus a history that is
    spliced with the previous contract(s)' history for dates before the current one began.
    Returns None if nothing is stored."""
    idx = pm_index(ev["slug"])
    cands = {q: m for q, m in idx.items() if m.get("open")}
    if ev.get("chain_only"):
        cands = {q: m for q, m in cands.items() if any(c.lower() in q.lower() for c in ev["chain_only"])}
    if not cands:
        return None
    q, m = max(cands.items(), key=lambda kv: (kv[1]["volume"], kv[1]["end"] or ""))
    hist = [(d, v * 100) for d, v in S(m["hist_key"], as_of)]
    inception = hist[0][0] if hist else None
    spliced_from = None
    if hist:   # splice earlier-ended / earlier-listed contracts of the same event in front of the current history
        earlier = []
        for q2, m2 in idx.items():
            if q2 == q:
                continue
            h2 = [(d, v * 100) for d, v in S(m2["hist_key"], as_of) if d < inception]
            if h2:
                earlier.append((m2["end"] or "", h2, q2))
        if earlier:
            _, h2, q2 = max(earlier, key=lambda t: (len(t[1]), t[0]))
            hist = h2 + hist
            spliced_from = q2
    return {"question": q, "end": m["end"], "volume": m["volume"], "price": m["price"] * 100, "history": hist,
            "inception": inception, "spliced_from": spliced_from}


# ---------------------------------------------------------------- conflict basket


def _weekday_calendar(series_list: list[Series], as_of: str) -> list[str]:
    days = {d for s in series_list for d, _ in s if D(d).weekday() < 5 and d <= as_of}
    return sorted(days)


def _ffill(s: Series, cal: list[str]) -> list:
    m, out, cur, i = dict(s), [], None, 0
    first = s[0][0] if s else None
    for d in cal:
        if d in m:
            cur = m[d]
        out.append(cur if first and d >= first else None)
    return out


def _rets(levels: list, rate: bool = False, scale: list | None = None) -> list:
    out = [None]
    for i in range(1, len(levels)):
        a, b = levels[i - 1], levels[i]
        if a is None or b is None or a == 0:
            out.append(None)
        elif rate:
            out.append((b - a) / (scale[i - 1] if scale and scale[i - 1] else a))
        else:
            out.append(b / a - 1)
    return out


def build_basket(cfg: dict, as_of: str, stale_days: int = 5) -> dict:
    """Daily basket index (=100 at start). Channel return = signed mean of component returns (defence: minus STOXX 600;
    rates: change in yield over the yield level). Basket return = weight-averaged channel returns, weights renormalised
    over channels that have data on that day. Channels whose data is stale are dropped and listed under `missing`."""
    bs, rates = cfg["basket"], set(cfg.get("rates", []))
    need: dict[str, Series] = {}
    for ch in bs.values():
        for t in ch.get("tickers", []) + ([ch["vs"]] if ch.get("vs") else []):
            need[f"px_{t}"] = S(f"px_{t}", as_of)
        if "spread" in ch:
            for k in (ch["spread"]["long"], ch["spread"]["short"]):
                need[k] = S(k, as_of)
    cal = _weekday_calendar([s for s in need.values() if s and (age(s, as_of) or 0) <= stale_days] or [[]], as_of)
    if len(cal) < 30:
        return {"available": False}
    lv = {k: _ffill(s, cal) for k, s in need.items()}
    missing = [k for k, s in need.items() if not s or (age(s, as_of) or 0) > stale_days]
    chan_r: dict[str, list] = {}
    for name, ch in bs.items():
        signs = ch.get("ticker_signs", {})
        if "spread" in ch:
            long_k, short_k = ch["spread"]["long"], ch["spread"]["short"]
            if long_k in missing or short_k in missing:
                continue
            pl, bu = lv[long_k], lv[short_k]
            spread = [None if a is None or b is None else a - b for a, b in zip(pl, bu)]
            rs = _rets(spread, rate=True, scale=pl)
            chan_r[name] = [None if x is None else ch["sign"] * x for x in rs]
            continue
        comps = []
        for t in ch["tickers"]:
            if f"px_{t}" in missing:
                continue
            rate = t in rates
            comps.append([None if x is None else x * signs.get(t, 1) for x in _rets(lv[f"px_{t}"], rate=rate)])
        if not comps:
            continue
        if ch.get("vs"):
            if f"px_{ch['vs']}" in missing:
                continue
            base = _rets(lv[f"px_{ch['vs']}"])
        else:
            base = [0.0] * len(cal)
        rs = []
        for i in range(len(cal)):
            vals = [c[i] for c in comps if c[i] is not None]
            rs.append(None if not vals or base[i] is None else ch["sign"] * (mean(vals) - base[i]))
        chan_r[name] = rs
    if not chan_r:
        return {"available": False}
    comb = combine_channels(chan_r, cal, {k: v["weight"] for k, v in bs.items()}, as_of, cap=cfg.get("risk_scale_cap", 3.0))
    return {"available": True, "series": comb["series"], "channels": list(chan_r), "missing": sorted(missing), "rets": {k: dict(zip(cal, v)) for k, v in chan_r.items()},
            "scales": comb["scales"], "vols": comb["vols"], "contrib": comb["contrib"], "levels": comb["levels"]}


def combine_channels(chan_r: dict, cal: list[str], weights: dict, as_of: str, cap: float = 3.0, lookback: int = 365, min_obs: int = 100) -> dict:
    """Equal-risk combination. Each channel's daily return is multiplied by (average channel volatility / its own volatility),
    with the multiplier capped at `cap`, then channels are weighted (equal by config) and renormalised over those with data
    that day. Volatility is measured over the `lookback` days ending at as_of, so nothing after as_of leaks in.
    Returns the basket level series plus, per channel, each day's contribution to the basket's level (in index points)."""
    lo = days_before(as_of, lookback)
    vols = {}
    for k, v in chan_r.items():
        obs = [x for d, x in zip(cal, v) if x is not None and d > lo]
        vols[k] = pstdev(obs) if len(obs) >= min_obs else None
    known = [x for x in vols.values() if x]
    avg = mean(known) if known else None
    scales = {k: (min(cap, avg / vols[k]) if avg and vols[k] else 1.0) for k in chan_r}
    level, series, levels = 100.0, [], {}
    contrib: dict[str, dict[str, float]] = {k: {} for k in chan_r}
    for i, d in enumerate(cal):
        avail = {k: v[i] * scales[k] for k, v in chan_r.items() if v[i] is not None}
        if i == 0 or not avail:
            continue
        tw = sum(weights[k] for k in avail)
        for k, x in avail.items():
            contrib[k][d] = level * weights[k] / tw * x
        level *= 1 + sum(weights[k] / tw * x for k, x in avail.items())
        series.append((d, level))
        levels[d] = level
    return {"series": series, "scales": {k: r(v, 2) for k, v in scales.items()}, "vols": {k: r(v, 5) if v else None for k, v in vols.items()},
            "contrib": contrib, "levels": levels}


def _channel_breakdown(cfg: dict, b: dict, ref_date: str | None, end: str) -> dict:
    """Per channel over (ref_date, end]: its actual move (unscaled, compounded) and its contribution to the basket move
    (index points / starting level, so the contributions add up to the basket's own change)."""
    if not ref_date or ref_date >= end:
        return {"rows": [], "total_pct": None, "ex_channel": None, "ex_channel_pct": None}
    start_level = b["levels"].get(ref_date) or last_on_or_before(b["series"], ref_date)[1]
    rows = []
    for k in b["channels"]:
        move = 1.0
        for d, x in b["rets"][k].items():
            if ref_date < d <= end and x is not None:
                move *= 1 + x
        con = sum(v for d, v in b["contrib"][k].items() if ref_date < d <= end)
        rows.append({"channel": k, "actual_pct": r((move - 1) * 100), "contribution_pct": r(con / start_level * 100)})
    return {"rows": rows, "total_pct": r(sum(x["contribution_pct"] or 0 for x in rows)), **excluding(rows, cfg.get("breakdown_exclude", "energy"))}


def excluding(rows: list, channel: str) -> dict:
    """Basket move left after removing one channel's contribution (energy by default: it moves on supply shocks that are
    not about this conflict). Simple subtraction, so it is comparable with the contribution column."""
    total = sum(x["contribution_pct"] or 0 for x in rows)
    mine = next((x["contribution_pct"] or 0 for x in rows if x["channel"] == channel), None)
    return {"ex_channel": channel, "ex_channel_pct": None if mine is None else r(total - mine)}


def basket_tile(cfg: dict, as_of: str, since: str | None, option_dates: tuple | list = ()) -> dict:
    b = build_basket(cfg, as_of)
    if not b["available"]:
        return {"available": False}
    s = b["series"]
    since_v = None
    if since:
        ref = last_on_or_before(s, since_anchor(since))
        since_v = r((s[-1][1] / ref[1] - 1) * 100) if ref else None
    end = s[-1][0]
    ref1, ref7 = s[-2][0], (last_on_or_before(s, days_before(end, 7)) or (None,))[0]
    refs = {"d1": ref1, "d7": ref7, "since_incident": (last_on_or_before(s, since_anchor(since)) or (None,))[0] if since else None}
    # The same "since" numbers for every logged incident date, so the page can switch the reference incident without recomputing.
    options = {}
    for d in option_dates:
        ref_pt = last_on_or_before(s, since_anchor(d))
        options[d] = {"pct": r((s[-1][1] / ref_pt[1] - 1) * 100) if ref_pt else None, "breakdown": _channel_breakdown(cfg, b, ref_pt[0] if ref_pt else None, end)}
    return {"available": True, "date": end, "index": r(s[-1][1]), "d1_pct": r(one_day(s, True)), "d7_pct": r(change(s, 7, True)),
            "since_incident_pct": since_v, "since_incident": since, "since_options": options, "channels": b["channels"], "missing": b["missing"],
            "sources": ["prices"] + (["bonds"] if any("spread" in bs_ch for name, bs_ch in cfg["basket"].items() if name in b["channels"]) else []),
            "labels": {k: v.get("label", k) for k, v in cfg["basket"].items()},
            "age_days": age(s, as_of), "stale": (age(s, as_of) or 0) > 5,
            "n_channels": len(b["channels"]), "weights": {k: cfg["basket"][k]["weight"] for k in cfg["basket"]},
            "method": "equal-risk: each channel rescaled to the average channel volatility (trailing 1y, scale-up capped), then equal-weighted",
            "risk_scale": b["scales"], "breakdown": {w: _channel_breakdown(cfg, b, ref, end) for w, ref in refs.items()}}


# ---------------------------------------------------------------- odds tile / board / premium chart


def odds_tile(cfg: dict, as_of: str) -> dict:
    ev = next(e for e in cfg["odds_events"] if e.get("role") == "headline")
    p = pm_pick(ev, as_of)
    if not p or not p["history"]:
        return {"available": False}
    h = p["history"]
    floor = ev.get("min_daily_volume_usd", 0)
    ref = last_on_or_before(h, days_before(h[-1][0], 7))
    d7_logit = logit(h[-1][1]) - logit(ref[1]) if ref and ref[0] < h[-1][0] else None
    return {"available": True, "sources": ["odds"], "age_days": age(h, as_of), "stale": (age(h, as_of) or 0) > 2, "url": None, "d7_logit": r(d7_logit, 3), "date": h[-1][0], "value": r(h[-1][1], 1), "d1_pp": r(one_day(h), ) if len(h) > 1 else None, "d7_pp": r(change(h, 7)),
            "question": p["question"], "end": p["end"], "volume_usd": round(p["volume"]), "inception": p["inception"],
            "history_days": len(h), "thin": p["volume"] < floor * 25, "spark": [[d, r(v, 1)] for d, v in h[-60:]]}


def event_board(cfg: dict, as_of: str, days: int = 180) -> list[dict]:
    out = []
    for ev in cfg["odds_events"]:
        p = pm_pick(ev, as_of)
        if not p or not p["history"]:
            continue
        h = p["history"]
        out.append({"slug": ev["slug"], "question": p["question"], "role": ev.get("role"), "direction": ev.get("direction", "escalation"),
                    "value": r(h[-1][1], 1), "d1_pp": r(one_day(h)), "d7_pp": r(change(h, 7)), "volume_usd": round(p["volume"]),
                    "thin": p["volume"] < 250_000, "history_days": len(h), "url": None,
                    "series": [[d, r(v, 1)] for d, v in h[-days:]]})
    return out


def odds_vs_basket(cfg: dict, as_of: str) -> dict:
    """z-scores of clash odds and basket index over the SAME window: min(365, days since the current contract's inception)."""
    ev = next(e for e in cfg["odds_events"] if e.get("role") == "headline")
    p, b = pm_pick(ev, as_of), build_basket(cfg, as_of)
    if not p or not p["history"] or not b["available"]:
        return {"available": False}
    end = min(p["history"][-1][0], b["series"][-1][0])
    window = min(365, (D(end) - D(p["inception"])).days + 1)
    lo = days_before(end, window)
    o = {d: v for d, v in p["history"] if lo < d <= end}
    bk = {d: v for d, v in b["series"] if lo < d <= end}
    dates = sorted(set(o) | set(bk))
    # Odds trade every calendar day; basket only weekdays. Align on the odds calendar by carrying the basket forward.
    of, bf, cur = [], [], None
    for d in dates:
        cur = bk.get(d, cur)
        if d in o and cur is not None:
            of.append((d, o[d]))
            bf.append((d, cur))
    if len(of) < 10:
        return {"available": False}
    ov, bv = [v for _, v in of], [v for _, v in bf]
    return {"available": True, "window_days": window, "points": len(of), "inception": p["inception"],
            "caption": f"z-score over the trailing {window} days",
            "series": [[d, r(zscore(o_, ov)), r(zscore(b_, bv))] for (d, o_), (_, b_) in zip(of, bf)]}


# ---------------------------------------------------------------- incident tempo (media volume) + geopolitical-risk index


def clean_media(s: Series, floor_frac: float = 0.3) -> Series:
    """Media-volume feeds have outage days where the count collapses or whole days are missing.
    Those are feed gaps, not quiet days, so drop any day below floor_frac x the series median instead of ranking it."""
    if len(s) < 30:
        return s
    vals = sorted(v for _, v in s)
    med = vals[len(vals) // 2]
    return [p for p in s if p[1] >= floor_frac * med]


def weekday_adjust(s: Series) -> Series:
    """Divide each day's count by the mean of the same weekday over the trailing year (incl. that day), so a quiet Sunday is
    'normal' for a Sunday. Fixes the weekend bias in both the percentile and the trend marker."""
    out = []
    for d, v in s:
        same = [x for dd, x in s if days_before(d, 365) < dd <= d and D(dd).weekday() == D(d).weekday()]
        out.append((d, v / mean(same)))
    return out


def tempo_tile(as_of: str, display_days: int = 90, trend_flat_pct: float = 15.0) -> dict:
    """Tile = percentile of the weekday-adjusted daily count vs the trailing year (no smoothing, so tile and sentence agree).
    Trend marker = mean of the last 3 adjusted days vs the mean of the 7 before that."""
    raw_pts = S("media_vol", as_of)
    s = weekday_adjust(clean_media(raw_pts))
    if len(s) < 60:
        return {"available": False}
    last_day = s[-1][0]
    lo = days_before(last_day, display_days)
    disp = []
    for d, v in s:
        if d > lo:     # last `display_days` CALENDAR days (not the last N points), so gaps keep their real width on the chart
            win = [x for dd, x in s if days_before(d, 365) < dd <= d]
            disp.append((d, pct_rank(v, win)))
    # Why is a day missing? The feed has no row at all (collection gap) or its count collapsed (outage) and was excluded
    have, raw_days = {d for d, _ in disp}, {d for d, _ in raw_pts}
    excluded = {}
    day = D(disp[0][0])
    while day <= D(last_day):
        k = day.isoformat()
        if k not in have:
            excluded[k] = "no data from the feed (collection gap)" if k not in raw_days else "feed count collapsed (outage), excluded"
        day += dt.timedelta(days=1)
    vals = [v for _, v in s]
    trend = (mean(vals[-3:]) / mean(vals[-10:-3]) - 1) * 100
    label = "rising" if trend > trend_flat_pct else "easing" if trend < -trend_flat_pct else "steady"
    return {"available": True, "sources": ["media"], "age_days": age(s, as_of), "stale": (age(s, as_of) or 0) > 4, "date": s[-1][0], "percentile": disp[-1][1], "adjusted_ratio": r(vals[-1], 3),
            "window_points": len([1 for dd, _ in s if days_before(s[-1][0], 365) < dd]),
            "trend": {"label": label, "pct": r(trend, 0), "basis": "3-day average vs the prior 7 days, weekday-adjusted", "flat_band_pct": trend_flat_pct},
            "excluded": excluded, "series": [[d, p] for d, p in disp]}


def gpr_series(as_of: str, display_days: int = 90) -> dict:
    s = S("gpr", as_of)
    if not s:
        return {"available": False}
    disp = []
    for d, v in s[-display_days:]:
        win = [x for dd, x in s if days_before(d, 365) < dd <= d]
        disp.append((d, pct_rank(v, win)))
    # The daily series is only republished on Mondays (next business day if a federal holiday), so days after the last
    # print are normal, not stale. It is stale only once the latest Monday has passed without a new print.
    asd = D(as_of)
    last_monday = asd - dt.timedelta(days=asd.weekday())
    grace = dt.timedelta(days=1)
    stale = D(s[-1][0]) < last_monday and asd > last_monday + grace
    return {"available": True, "last_updated": s[-1][0], "days_since_last_point": age(s, as_of), "stale": stale,
            "next_update_expected": (last_monday + dt.timedelta(days=7) if not stale else last_monday).isoformat(),
            "series": [[d, p] for d, p in disp]}


# ---------------------------------------------------------------- heatmap


def label(cfg: dict, key: str, default: str | None = None) -> str:
    """Display name for an instrument or feed, from `names` in conflict.yaml (falls back to the default, then the key)."""
    return (cfg.get("names") or {}).get(key, default or key)


def _moves(s: Series, rate: bool):
    """Daily moves: log-returns for prices, simple differences for yields/spreads."""
    return [(b[0], (b[1] - a[1]) if rate else math.log(b[1] / a[1])) for a, b in zip(s, s[1:]) if rate or (a[1] > 0 and b[1] > 0)]


def heat_row(s: Series, rate: bool, since: str | None) -> list | None:
    mv = _moves(s, rate)
    if len(mv) < 120:
        return None
    base = [v for _, v in trailing(mv, 365)]
    mu, sd = mean(base), pstdev(base)
    if not sd:
        return None

    def z(n):   # window of n daily moves: move vs n * mean, scaled by sd * sqrt(n)
        n = max(1, n)
        tot = sum(v for _, v in mv[-n:])
        return (tot - n * mu) / (sd * math.sqrt(n))
    n_since = sum(1 for d, _ in mv if since and d > since)
    return [r(z(1), 1), r(z(5), 1), r(z(21), 1), r(z(n_since), 1) if since and n_since else None]


def _ols(y: list[float], xs: list[list[float]]) -> list[float] | None:
    """Least squares y ~ 1 + xs (columns). Returns [intercept, b1, b2, ...], or None if the system is singular."""
    k = len(xs) + 1
    rows = [[1.0] + [x[i] for x in xs] for i in range(len(y))]
    a = [[sum(r[i] * r[j] for r in rows) for j in range(k)] + [sum(r[i] * v for r, v in zip(rows, y))] for i in range(k)]
    for c in range(k):                      # Gauss-Jordan with partial pivoting
        p = max(range(c, k), key=lambda i: abs(a[i][c]))
        if abs(a[p][c]) < 1e-12:
            return None
        a[c], a[p] = a[p], a[c]
        a[c] = [v / a[c][c] for v in a[c]]
        for i in range(k):
            if i != c:
                f = a[i][c]
                a[i] = [v - f * w for v, w in zip(a[i], a[c])]
    return [a[i][k] for i in range(k)]


def heat_row_adjusted(s: Series, rate: bool, since: str | None, factors: list[Series], rates: list[bool], lag_market: bool = False) -> list | None:
    """Same z-scores as heat_row, but on the part of each daily move NOT explained by the global factors.

    Each daily move is regressed on the same-date moves of the factors (S&P 500 log-return, VIX change) over the trailing year;
    the window score is the summed residual over the sampled residual sd * sqrt(n). Dates missing from any factor are dropped.
    Optional lag_market adds the previous session's S&P move as a third regressor (off: it did not survive a holdout)."""
    mv = _moves(s, rate)
    if len(mv) < 120:
        return None
    fm = [dict(_moves(f, rt)) for f, rt in zip(factors, rates)]
    lag: dict = {}
    if lag_market:      # the previous market session's S&P move: European/Asian closes come before the US session, so it lands on the next day
        md = sorted(fm[0])
        lag = {d: fm[0][md[i - 1]] for i, d in enumerate(md) if i}
    al = [(d, v, [m[d] for m in fm] + ([lag[d]] if lag_market else [])) for d, v in mv if all(d in m for m in fm) and (d in lag or not lag_market)]
    train = trailing(al, 365)
    if len(train) < 120:
        return None
    beta = _ols([v for _, v, _ in train], [[x[i] for _, _, x in train] for i in range(len(train[0][2]))])
    if beta is None:
        return None
    res = [(d, v - beta[0] - sum(b * x for b, x in zip(beta[1:], xs))) for d, v, xs in al]
    sd = pstdev([e for _, e in trailing(res, 365)])
    if not sd:
        return None

    def z(n):   # last n daily moves of the instrument (calendar-matched), residuals summed over the same span
        n = max(1, n)
        start = mv[-n][0]
        sel = [e for d, e in res if d >= start]
        return sum(sel) / (sd * math.sqrt(n)) if sel else None
    n_since = sum(1 for d, _ in mv if since and d > since)
    zs = [z(1), z(5), z(21), z(n_since) if since and n_since else None]
    return [r(v, 1) if v is not None else None for v in zs]


def risk_sign(cfg: dict, ticker: str) -> int:
    """+1 if a RISE in this instrument is the risk-off / conflict-premium direction, -1 if a FALL is (see conflict.yaml)."""
    return cfg.get("heatmap_risk_sign", {}).get(ticker, 1)


def heatmap(cfg: dict, as_of: str, since: str | None, option_dates: tuple | list = ()) -> dict:
    rows, last_dates = [], []
    adj = cfg.get("heatmap_adjust") or {}
    fac = [(S(f"px_{t}", as_of), rt) for t, rt in ((adj.get("market"), False), (adj.get("vol"), True)) if t]
    fac_ok = len(fac) == 2 and all(f and (age(f, as_of) or 0) <= 7 for f, _ in fac)

    def add(label, s, rate=False, group="", tk=""):
        if not s or (age(s, as_of) or 0) > 7:
            return
        z = heat_row(s, rate, since_anchor(since) if since else None)
        if z:
            row = {"name": label, "group": group, "z": z, "risk_sign": risk_sign(cfg, tk), "z_adj": None}
            # the factors themselves (and the vol indices that are the VIX) have nothing left after removing themselves
            adjustable = fac_ok and tk not in (adj.get("market"), adj.get("vol")) and group not in adj.get("skip_groups", [])
            facs, rts, lag = [f for f, _ in fac], [rt for _, rt in fac], adj.get("lag_market", False)
            if adjustable:
                row["z_adj"] = heat_row_adjusted(s, rate, since_anchor(since) if since else None, facs, rts, lag)
            # "since" column for every logged incident date: [score, adjusted score], so the page can switch the reference incident
            opts = {}
            for d in option_dates:
                zz = heat_row(s, rate, since_anchor(d))
                za = heat_row_adjusted(s, rate, since_anchor(d), facs, rts, lag) if adjustable else None
                opts[d] = [zz[3] if zz else None, za[3] if za else None]
            row["since"] = opts
            rows.append(row)
            last_dates.append(s[-1][0])
    rates = set(cfg.get("rates", []))
    for spec in cfg.get("heatmap_rows", []):
        g = spec["group"]
        for tk in spec.get("tickers", []):
            add(label(cfg, tk), S(f"px_{tk}", as_of), rate=tk in rates, group=g, tk=tk)
        if "series" in spec:        # a stored non-price series, e.g. a volatility gauge
            add(label(cfg, spec["label"]), S(spec["series"], as_of), rate=spec.get("rate", False), group=g, tk=spec["label"])
        if "spread" in spec:        # long minus short of two stored series
            lo, sh = dict(S(spec["spread"]["long"], as_of)), dict(S(spec["spread"]["short"], as_of))
            add(label(cfg, spec["label"], "Spread"), [(d, lo[d] - sh[d]) for d in sorted(lo) if d in sh], rate=True, group=g)
    return {"columns": ["1D", "1W", "1M", "Since incident"], "since_incident": since, "rows": rows,
            "adjusted": {"available": any(x["z_adj"] for x in rows), "factors": [label(cfg, adj.get("market", "")) + " return", label(cfg, adj.get("vol", "")) + " change"] + (["prior-day " + label(cfg, adj.get("market", "")) + " return"] if adj.get("lag_market", False) else [])},
            "data_through": max(last_dates) if last_dates else None, "oldest_point": min(last_dates) if last_dates else None,
            "sources": ["prices", "vol", "bonds"]}


# ---------------------------------------------------------------- headline sentence

REACTION = {("up", "up"): "odds and markets are both rising", ("up", "flat"): "odds are rising but markets are not following",
            ("up", "down"): "odds are rising but markets are not following", ("flat", "up"): "markets are stressed while the odds are unchanged",
            ("flat", "flat"): "neither the odds nor markets are reacting", ("flat", "down"): "markets are easing while the odds are unchanged",
            ("down", "up"): "markets are more worried than the odds", ("down", "flat"): "odds are easing while markets are unchanged",
            ("down", "down"): "odds and markets are both easing"}


def bucket(x: float, flat: float) -> str:
    return "up" if x > flat else "down" if x < -flat else "flat"


def headline(tempo_pct, odds_d7_pp, basket_d7_pct, th: dict, tempo_band=(35, 65), odds_d7_logit=None) -> dict:
    """Generated only from numbers the page already shows. Never hardcoded prose beyond the fixed phrase table."""
    parts, used = [], {"tempo_percentile": tempo_pct, "odds_7d_pp": odds_d7_pp, "basket_7d_pct": basket_d7_pct}
    tempo = None
    if tempo_pct is not None:
        lo, hi = tempo_band
        tempo = ("Incident tempo is normal for the past year" if lo < tempo_pct < hi
                 else f"Incident tempo is busier than {tempo_pct}% of the past year" if tempo_pct >= hi
                 else f"Incident tempo is quieter than {100 - tempo_pct}% of the past year")
        parts.append(tempo)
    reaction = None
    if odds_d7_pp is not None and basket_d7_pct is not None:
        # Odds are classed flat/up/down on the log-odds change, so the same move counts for more near 5% than near 50%;
        # the sentence still quotes the plain percentage-point move. Falls back to pp if the log-odds change is missing.
        ob = bucket(odds_d7_logit, th["odds_flat_logit"]) if odds_d7_logit is not None else bucket(odds_d7_pp, th["odds_flat_pp"])
        bb = bucket(basket_d7_pct, th["basket_flat_pct"])
        # A move inside the flat band is quoted as "little changed (+2.1pp)" so the number and the reaction text never contradict
        verb = lambda v, u, b: (f"little changed ({v:+.1f}{u})" if b == "flat" else f"{'up' if v > 0 else 'down'} {abs(v):.1f}{u}")  # noqa: E731
        reaction = (f"Prediction-market clash odds are {verb(odds_d7_pp, 'pp', ob)} and the conflict basket is {verb(basket_d7_pct, '%', bb)} over 7 days: {REACTION[(ob, bb)]}")
        parts.append(reaction)
        used.update(odds_bucket=ob, basket_bucket=bb)
    return {"sentence": ". ".join(parts) + "." if parts else None, "tempo_clause": tempo, "reaction_clause": reaction, "inputs": used,
            "thresholds": {**th, "tempo_normal_band": list(tempo_band)}}


# ---------------------------------------------------------------- health, incidents, top-level assembly


def feed_health(health: dict, as_of: str, cfg: dict) -> dict:
    """Per-feed freshness from the stored series themselves, judged by the age of each feed's last data point."""
    first = next((f"px_{tk}" for ch in cfg["basket"].values() for tk in ch.get("tickers", [])), None)
    hp = cfg["hedging"]["primary"]
    feeds = {"Market prices": (first, 4), hp["label"]: (hp["key"], 6)}
    for ch in cfg["basket"].values():
        for k in ((ch["spread"]["long"], ch["spread"]["short"]) if "spread" in ch else ()):
            feeds[label(cfg, f"feed:{k}", k)] = (k, 6)
    feeds.update({"Media volume": ("media_vol", 4), "GPR": ("gpr", 8)})
    out = {}
    for name, (key, tol) in feeds.items():
        s = S(key, as_of)
        if key == "media_vol":
            s = clean_media(s)     # judge freshness on the days the tempo tile can actually use
        a = age(s, as_of)
        out[name] = {"status": "missing" if a is None else "live" if a <= tol else "stale", "last_point": s[-1][0] if s else None, "age_days": a}
    ev = next(e for e in cfg["odds_events"] if e.get("role") == "headline")
    p = pm_pick(ev, as_of)
    a = age(p["history"], as_of) if p else None
    out["Prediction market"] = {"status": "missing" if a is None else "live" if a <= 2 else "stale", "last_point": p["history"][-1][0] if p and p["history"] else None, "age_days": a}
    errors = {k: v["error"] for k, v in health.items() if v.get("status") == "failed"}
    live = sum(1 for v in out.values() if v["status"] == "live")
    return {"feeds": out, "live": live, "total": len(out), "errors_this_run": errors}


def load_incidents(cfg: dict) -> list:
    import json

    from .common import ROOT
    f = ROOT / cfg.get("incidents_file", "data/incidents.json")
    if not f.exists():
        return []
    doc = json.loads(f.read_text(encoding="utf-8"))
    items = doc["incidents"] if isinstance(doc, dict) else doc
    return sorted(items, key=lambda i: i["date"], reverse=True)


def compute_all(cfg: dict, as_of: str, health: dict | None = None) -> dict:
    configure(cfg)
    incidents = [i for i in load_incidents(cfg) if i["date"] <= as_of]
    since = next((i["date"] for i in incidents if i.get("reference")), None)     # the analyst's default reference incident (newest if several are flagged)
    window = cfg.get("reference_window_days", 90)
    lo = days_before(as_of, window)
    # selectable references: incidents inside the window, plus the default whatever its age
    opt_dates = sorted({i["date"] for i in incidents if i["date"] > lo} | ({since} if since else set()))
    odds, tempo, basket, hedge = odds_tile(cfg, as_of), tempo_tile(as_of, trend_flat_pct=cfg["tempo"]["trend_flat_pct"]), basket_tile(cfg, as_of, since, opt_dates), hedging_tile(cfg, as_of)
    head = headline(tempo.get("percentile") if tempo["available"] else None, odds.get("d7_pp") if odds["available"] else None,
                    basket.get("d7_pct") if basket["available"] else None, cfg["headline_thresholds"], tuple(cfg["tempo"]["normal_band"]),
                    odds.get("d7_logit") if odds["available"] else None)
    gpr = gpr_series(as_of)
    summary = {
        "schema_version": SCHEMA_VERSION, "as_of": as_of, "generated_at": store.now_iso(),
        "sources": SOURCES,
        "reference": {"window_days": window, "default": since, "selectable": opt_dates},
        "conflict": {"name": cfg.get("name"), "title": cfg.get("title"), "subtitle": cfg.get("subtitle"), "tempo_description": cfg.get("tempo_description"),
                     "incident_scope": (cfg.get("incident_log") or {}).get("scope"), "incident_actor": (cfg.get("incident_log") or {}).get("actor")},
        "score": None,   # reserved for the v2 composite (deferred); keeping the key means adding it later is not a breaking change
        "headline": head,
        "tiles": {"hedging": hedge, "odds": odds, "tempo": {k: v for k, v in tempo.items() if k not in ("series", "excluded")}, "basket": basket},
        "health": feed_health(health or {}, as_of, cfg),
        "basket_weights": {k: v["weight"] for k, v in cfg["basket"].items()},
    }
    charts = {"schema_version": SCHEMA_VERSION, "as_of": as_of, "odds_vs_basket": odds_vs_basket(cfg, as_of), "event_board": event_board(cfg, as_of),
              "tempo": {"percentile": tempo.get("series", []), "excluded": tempo.get("excluded", {}), "gpr": gpr, "odds": [[d, v] for d, v in (odds_tile_hist(cfg, as_of)[-90:])]}}
    heat = {"schema_version": SCHEMA_VERSION, "as_of": as_of, **heatmap(cfg, as_of, since, opt_dates)}
    return {"summary": summary, "charts": charts, "heatmap": heat, "incidents": {"schema_version": SCHEMA_VERSION, "incidents": incidents}}


def odds_tile_hist(cfg: dict, as_of: str) -> Series:
    ev = next(e for e in cfg["odds_events"] if e.get("role") == "headline")
    p = pm_pick(ev, as_of)
    return [(d, r(v, 1)) for d, v in p["history"]] if p else []
