"""Generate the MOCK-DATA dashboard JSON for the public demo.

    python -m pipeline.scenario [--out site/data] [--as-of YYYY-MM-DD]

Everything here is simulated. Series are seeded random walks with a *hypothetical* escalation placed on the day before `as_of`
("yesterday"): a fictional drone strike on a Baltic energy terminal. The real compute code (pipeline.compute) then runs over those
series, so the page shows what the analytics produce over a real escalation. Nothing is fetched, nothing is real market, news or event data,
and every output file carries `"sample": true` and a `demo` block that the page turns into a banner.

Paths are deterministic and prefix-stable: the same calendar date always gets the same underlying noise, so the history does not
reshuffle from one day to the next. Only the scenario overlay (the days around "yesterday") moves with `as_of`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import random
import tempfile
from pathlib import Path

from . import compute, store
from .common import ROOT, load_config

D = dt.date
SEED = "nato-risk-demo-v1"
START = D(2021, 1, 4)                       # fixed origin so a date always maps to the same noise
LEVELS = {"RHM.DE": 500, "BA.L": 1400, "HO.PA": 160, "LDO.MI": 25, "SAAB-B.ST": 300, "KOG.OL": 150, "^STOXX": 600, "^STOXX50E": 5600,
          "^VIX": 17, "^GSPC": 5800, "EURPLN=X": 4.3, "EURHUF=X": 390, "EURCZK=X": 24.8, "EURRUB=X": 95, "EURCHF=X": 0.95, "GC=F": 2400,
          "^TNX": 4.4, "TTF=F": 40, "BZ=F": 80}
VOL_PCT = {"RHM.DE": 1.8, "BA.L": 1.2, "HO.PA": 1.3, "LDO.MI": 1.4, "SAAB-B.ST": 1.7, "KOG.OL": 1.6, "^STOXX": 0.7, "^STOXX50E": 0.8, "^VIX": 5.0,
           "^GSPC": 0.9, "EURPLN=X": 0.25, "EURHUF=X": 0.45, "EURCZK=X": 0.2, "EURRUB=X": 1.0, "EURCHF=X": 0.25, "GC=F": 0.9, "^TNX": 1.2,
           "TTF=F": 3.0, "BZ=F": 1.8}
# Scenario shocks in units of each series' own daily volatility: (reaction session, each of the 7 sessions before it).
SHOCK = {"RHM.DE": (4.2, 0.35), "SAAB-B.ST": (3.8, 0.30), "KOG.OL": (3.4, 0.30), "BA.L": (2.8, 0.20),
         "HO.PA": (3.0, 0.25), "LDO.MI": (3.2, 0.25), "^STOXX": (-2.0, -0.15), "^STOXX50E": (-2.2, -0.15),
         "^GSPC": (-1.1, -0.10), "^VIX": (3.8, 0.30), "EURPLN=X": (2.6, 0.20), "EURHUF=X": (2.4, 0.20),
         "EURCZK=X": (1.8, 0.10), "EURRUB=X": (1.2, 0.10), "EURCHF=X": (-2.0, -0.10), "GC=F": (2.5, 0.20),
         "^TNX": (-2.0, -0.10), "TTF=F": (2.8, 0.25), "BZ=F": (1.6, 0.10)}
# Level series (not prices): (start, daily vol, mean reversion, floor, points kept), and their absolute scripted shocks.
LEVEL_PARAMS = {"vstoxx": (18, 0.9, 0.04, 9, 1300), "pl10y": (5.4, 0.04, 0.01, 3, 300), "bund10y": (2.6, 0.03, 0.005, 0.5, 1100)}
SHOCK_ABS = {"vstoxx": (5.0, 0.30), "pl10y": (0.16, 0.010), "bund10y": (-0.05, 0.0)}
VOLUME = {"demo-nato-russia-clash": 1_850_000, "demo-ukraine-ceasefire": 2_400_000}


# ---------------------------------------------------------------- calendar and scenario clock


def weekdays(start: D, end: D) -> list[D]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def calendar(start: D, end: D) -> list[D]:
    return [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]


class Clock:
    """Where the hypothetical escalation sits relative to `as_of`. The event is yesterday (news breaks late in the day), so the
    first market session after it is today's: markets react on `as_of` (on the last session so far if `as_of` is a weekend)."""

    def __init__(self, as_of: D):
        self.as_of = as_of
        self.event = as_of - dt.timedelta(days=1)
        r = as_of
        while r.weekday() >= 5:
            r -= dt.timedelta(days=1)
        self.react = r
        self.pre = set(weekdays(r - dt.timedelta(days=14), r - dt.timedelta(days=1))[-7:])

    def stage(self, d: D) -> int | None:
        """0 = reaction session, 1 = one of the 7 sessions before it (small build-up), None = nothing."""
        return 0 if d == self.react else 1 if d in self.pre else None

    def days_before_event(self, d: D) -> int:
        return (self.event - d).days


def rng_for(key: str) -> random.Random:
    return random.Random(f"{SEED}:{key}")


CALM = 0.25     # on the reaction session the random noise is damped to this fraction, so the scripted move always reads clearly


def walk(rng, n, start, vol, revert=0.02, mean=None, floor=None, shocks=None, calm=None):
    mean = start if mean is None else mean
    x, out = start, []
    for i in range(n):
        x += revert * (mean - x) + rng.gauss(0, vol) * (CALM if calm and calm[i] else 1.0) + (shocks[i] if shocks else 0.0)
        if floor is not None:
            x = max(floor, x)
        out.append(x)
    return out


def symbols(cfg: dict) -> list[str]:
    """Every price ticker the config refers to (basket, benchmark, heatmap rows, hedging fallback, adjustment factors)."""
    s = set()
    for ch in cfg["basket"].values():
        s.update(ch.get("tickers", []))
        if ch.get("vs"):
            s.add(ch["vs"])
    for row in cfg.get("heatmap_rows", []):
        s.update(row.get("tickers", []))
    s.add(cfg["hedging"]["fallback"]["ticker"])
    s.update(v for k, v in cfg.get("heatmap_adjust", {}).items() if k in ("market", "vol") and v)
    return sorted(s)


def level_series(cfg: dict) -> list[str]:
    """Stored non-price series the config refers to: the volatility gauge and any spread legs."""
    keys = [cfg["hedging"]["primary"]["key"]]
    for ch in cfg["basket"].values():
        if "spread" in ch:
            keys += [ch["spread"]["long"], ch["spread"]["short"]]
    return keys


# ---------------------------------------------------------------- series


def build_store(as_of: D, cfg: dict) -> Clock:
    clk = Clock(as_of)
    wd = weekdays(START, as_of)
    keep_w = 1300
    g = walk(rng_for("global"), len(wd), 0, 0.6, revert=0.05)            # shared "global risk" factor so series co-move a little

    def put(key, days, vals, keep=None):
        pairs = list(zip([d.isoformat() for d in days], vals))
        store.save(key, pairs[-keep:] if keep else pairs)

    for s in symbols(cfg):
        rng, vol = rng_for(f"px:{s}"), VOL_PCT.get(s, 1.0) / 100
        beta = -0.3 if s in ("^VIX", "^TNX") else 0.3
        sh = SHOCK.get(s, (0.0, 0.0))
        x, lv = LEVELS.get(s, 100), []
        for i, d in enumerate(wd):
            st = clk.stage(d)
            ret = (rng.gauss(0, vol) + beta * (g[i] - (g[i - 1] if i else 0)) * vol) * (CALM if st == 0 else 1.0)
            if st is not None:
                ret += sh[st] * vol
            x *= 1 + ret + 0.00015
            lv.append(x)
        put(f"px_{s}", wd, lv, keep_w)
    for key in level_series(cfg):
        start, vol, revert, floor, n_keep = LEVEL_PARAMS.get(key, (5.0, 0.04, 0.01, 0.5, keep_w))
        shock = SHOCK_ABS.get(key, (0.0, 0.0))
        sh = [shock[clk.stage(d)] if clk.stage(d) is not None else 0.0 for d in wd]
        put(key, wd, walk(rng_for(key), len(wd), start, vol, revert=revert, floor=floor, shocks=sh, calm=[clk.stage(d) == 0 for d in wd]), n_keep)

    # Media article volume (calendar days, through yesterday): weekly rhythm, occasional bursts, a build-up, then the spike.
    cal = calendar(START, clk.event)
    rng, counts, z = rng_for("media"), [], 0.0
    for d in cal:
        wdv = {0: 0.85, 1: 1.0, 2: 1.1, 3: 1.1, 4: 1.0, 5: 0.75, 6: 0.75}[d.weekday()]
        z = 0.85 * z + rng.gauss(0, 0.12)                                  # persistent "news cycle" component, so coverage drifts like the real thing
        base = 260 * wdv * math.exp(z + rng.gauss(0, 0.08)) * (1.5 if rng.random() < 0.03 else 1.0)
        k = clk.days_before_event(d)
        mult = 3.4 if k == 0 else 1 + 0.2 * (1 - (k - 1) / 10) if 1 <= k <= 10 else 1.0
        counts.append(max(40, base * mult))
    # A short feed outage every ~97 days (never in the last fortnight) so the page's gap styling has something to show
    keep = [i for i, d in enumerate(cal) if not (d.toordinal() % 97 < 5 and clk.days_before_event(d) > 14)]
    put("media_vol", [cal[i] for i in keep], [counts[i] for i in keep], 420)

    # Geopolitical-risk index (calendar days, through the day before yesterday: republished with a lag): drifts up into the event.
    gcal = calendar(START, as_of - dt.timedelta(days=2))
    g_vals = walk(rng_for("gpr"), len(gcal), 110, 6, revert=0.03, floor=50)
    g_vals = [v + 1.2 * max(0, 12 - clk.days_before_event(d)) for v, d in zip(g_vals, gcal)]
    put("gpr", gcal, g_vals, 1500)

    # Event-probability markets (calendar days): re-anchored every January so the history stays about a year.
    y = as_of.year
    o_start = D(y, 1, 5) if as_of >= D(y, 3, 6) else D(y - 1, 1, 5)
    ocal = calendar(o_start, as_of)
    spec = {"demo-nato-russia-clash": (f"Direct NATO–Russia military clash by December 31, {y}? [simulated]", 15, 0.7, 1, +1),
            "demo-ukraine-ceasefire": (f"Russia–Ukraine ceasefire agreement by December 31, {y}? [simulated]", 25, 1.0, 1, -1)}
    for ev in cfg["odds_events"]:
        q, base, vol, floor, direction = spec[ev["slug"]]
        path = walk(rng_for(f"odds:{ev['slug']}"), len(ocal), base, vol, revert=0.03, floor=floor)
        out = []
        for v, d in zip(path, ocal):
            k = clk.days_before_event(d)
            ov = 0.0 if k > 10 else 0.45 * (11 - k) if k >= 1 else 10.0 if k == 0 else 13.0
            out.append(min(0.95, max(0.01, (v + direction * ov * (1.0 if direction > 0 else 0.45)) / 100)))
        hk = f"oddshist_{ev['slug']}"
        store.save(hk, [(d.isoformat(), v) for d, v in zip(ocal, out)])
        store.save(f"pm_{ev['slug']}", [], {"contracts": {q: {"end": f"{y}-12-31T23:59:00Z", "price": out[-1], "volume": VOLUME[ev["slug"]], "hist_key": hk, "open": True}},
                                             "role": ev.get("role"), "direction": ev.get("direction", "escalation")})
    return clk


# ---------------------------------------------------------------- fictional incident log


def scenario_incidents(as_of: D) -> dict:
    """Entirely fictional entries, dated relative to `as_of`. No real events, places, organisations or links."""
    A = "Baltic state (fictional)"
    rows = [(1, A, "Drone", "Scenario: drones strike an energy terminal on the coast; two staff injured, air defence activated", True, "reported",
             "Scenario: officials cite radar tracks from the east; no formal attribution yet"),
            (2, A, "Airspace", "Scenario: allied jets scrambled as several unidentified drones approach the coast overnight", False, "none", "Scenario: no attribution"),
            (4, "Eastern member state (fictional)", "Cyber", "Scenario: coordinated outage at a regional grid operator; a state-linked group claims it", False, "claimed",
             "Scenario: only the group itself claims responsibility"),
            (6, "Northern member state (fictional)", "Maritime", "Scenario: vessel stops near a subsea cable; investigators examine anchor-drag marks", False, "reported",
             "Scenario: press cites investigators, unconfirmed by officials"),
            (9, "Eastern member state (fictional)", "Sabotage", "Scenario: rail signalling cables cut at two sites near a logistics hub", False, "none", "Scenario: no attribution"),
            (14, "Baltic state (fictional)", "Airspace", "Scenario: military aircraft briefly enter allied airspace with transponders off", False, "official",
             "Scenario: the government names the aircraft's origin"),
            (23, "Central member state (fictional)", "Diplomatic", "Scenario: diplomats expelled after arrest in a sabotage-plot case", False, "official",
             "Scenario: prosecutors and the foreign ministry attribute the plot"),
            (38, "Eastern member state (fictional)", "Drone", "Scenario: reconnaissance drone intercepted near a border crossing", False, "none", "Scenario: no attribution"),
            (52, "Northern member state (fictional)", "Maritime", "Scenario: tanker shadowed by a naval vessel inside the exclusive economic zone", False, "claimed",
             "Scenario: attribution comes from commentators only"),
            (71, "Central member state (fictional)", "Sabotage", "Scenario: warehouse fire at a defence supplier treated as arson", False, "official",
             "Scenario: authorities link the fire to a foreign service"),
            (84, A, "Airspace", "Scenario: single airspace violation lasting under a minute", False, "none", "Scenario: no attribution"),
            (118, "Northern member state (fictional)", "Cyber", "Scenario: denial-of-service attack on a port authority's booking system", False, "claimed",
             "Scenario: only the group itself claims responsibility")]
    return {"schema_version": compute.SCHEMA_VERSION, "sample": True, "fictional": True,
            "incidents": [{"date": (as_of - dt.timedelta(days=d)).isoformat(), "country": c, "type": t, "headline": h, "source": "Scenario (fictional)", "url": "#",
                           "reference": m, "attribution": a, "attribution_note": n} for d, c, t, h, m, a, n in rows]}


# ---------------------------------------------------------------- entry point


def generate(as_of: D, cfg: dict | None = None, incidents: dict | None = None) -> dict:
    cfg = cfg or load_config()
    real_dir = store.STORE_DIR
    with tempfile.TemporaryDirectory() as tmp:
        store.STORE_DIR = Path(tmp)                # series live in a throwaway folder: nothing is committed or reused
        try:
            clk = build_store(as_of, cfg)
            inc = Path(tmp) / "incidents.json"
            inc.write_text(json.dumps(incidents or scenario_incidents(as_of)), encoding="utf-8")
            cfg["incidents_file"] = str(inc)
            out = compute.compute_all(cfg, as_of.isoformat(), {})
        finally:
            store.STORE_DIR = real_dir
    demo = {"mock": True, "title": "DEMO — mock data", "scenario": "Hypothetical scenario: a drone strike on a Baltic energy terminal, yesterday",
            "event_date": clk.event.isoformat(), "generated_for": as_of.isoformat()}
    for name, doc in out.items():
        doc["sample"] = True
        doc["demo"] = demo
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "site" / "data"))
    ap.add_argument("--as-of", default=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"))
    a = ap.parse_args()
    out = generate(D.fromisoformat(a.as_of))
    dest = Path(a.out)
    dest.mkdir(parents=True, exist_ok=True)
    for name, doc in out.items():
        (dest / f"{name}.json").write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print("wrote", sorted(p.name for p in dest.glob("*.json")), "->", dest)
    print(out["summary"]["headline"]["sentence"])


if __name__ == "__main__":
    main()
