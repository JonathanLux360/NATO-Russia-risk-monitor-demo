# Russia–NATO Risk Monitor — demo (mock data)

> **DEMO — MOCK DATA.** Every number, chart and incident in this repository is simulated. Nothing here is real market, news or event data, and the scenario is hypothetical. This is a portfolio piece that shows what the product does, not a feed of anything real.

**Live demo: https://jonathanlux360.github.io/NATO-Russia-risk-monitor-demo/** (rebuilt every morning, UTC)

A one-page dashboard that answers four questions a portfolio manager asks when Russia–NATO tension flares:

1. **How likely is a direct clash?** Prediction-market odds (the probability traders put on a clash by year-end), with 1-day and 1-week changes.
2. **What is happening on the ground?** An incident-tempo gauge (how busy the news flow is against the past year) and a hand-curated incident log with attribution status.
3. **How are markets reacting?** An equal-risk conflict basket (defence vs. the broad market, CEE currencies, Poland–Bund spread, havens, energy) and a cross-asset heatmap.
4. **What does protection cost?** A hedging tile on European equity volatility.

One sentence at the top is generated only from numbers on the page (for example: *"Prediction-market clash odds are up 10.6pp and the conflict basket is up 5.2% over 7 days: odds and markets are both rising"*). It reports what moved, not why.

## The scenario you will see

The demo always plays one **hypothetical** escalation: a fictional drone strike on a Baltic energy terminal, **yesterday**. You will see incident tempo spike, clash odds step up, the basket and volatility rise, the heatmap turn red in the risk-off direction (defence, CEE currencies, gold, gas), and a fictional incident log with all four attribution states. The scenario is not based on any real event, place or organisation.

The data is rebuilt early every morning (UTC) by a scheduled workflow, so "yesterday" stays true.

## How it works

```
pipeline/scenario.py   seeded random series + the scripted escalation  ->  simulated "store"
pipeline/compute.py    the real analytics: percentiles, z-scores, equal-risk basket, headline sentence
site/data/*.json       four JSON files (summary, charts, heatmap, incidents)
site/index.html        a static page that only reads those files (no keys, no API calls, no third-party requests)
```

`compute.py` holds the analytics; here it runs over simulated inputs. See [docs/METHODOLOGY.md](docs/METHODOLOGY.md) for the statistics and the design choices behind them.

## Choose your own reference incident

The basket tile and the heatmap's last column measure the move *since a reference incident*. The analyst who maintains the incident log sets the **default** by flagging one entry (`reference: true`); adding new incidents never changes it, and moving the flag does. The default is drawn red in the incident log and on the tempo chart.

Visitors can click any incident number from the last 90 days, in the log or on the chart, to make it the reference instead: the "since incident" numbers, the red marker and the heatmap column all update. Clicking the current reference, or "reset to default", puts it back. Older incidents stay in the log but are not selectable, which keeps the precomputed data small; the analyst's default is always selectable, whatever its age.

## Built to be reused across conflicts

Everything specific to this conflict (page title, instrument names, basket channels (any number, any names) and instruments, heatmap rows, the volatility gauge, prediction-market contracts, alert thresholds, incident-log scope) lives in one config file, `conflict.yaml`. Pointing the monitor at another theatre is a configuration exercise, not a rebuild: write a new config, supply the matching series, and the same analytics and page apply unchanged.

## Run it

Requires Python 3.10+ and PyYAML (`pip install -r requirements.txt`).

```
python -m pipeline.scenario        # regenerate the mock data for today (or --as-of YYYY-MM-DD)
python site/serve.py               # no-cache local server; open the address it prints
python -m unittest discover tests  # analytics and scenario tests
```

## What is in this repository

This repository contains only the dashboard page, the analytics code and a seeded simulator. It has no code that connects to the internet, no keys or certificates, and no stored or third-party data.

## Disclaimer

Mock data for demonstration only. Not investment advice, not a forecast, and not a statement about any real event, company or government. Company, index and currency names label the simulated series so the layout reads naturally; they belong to their respective owners and no affiliation or endorsement is implied. No market data from any provider is used.

## Licence

All rights reserved. This repository is public for viewing only; see [LICENSE](LICENSE).
