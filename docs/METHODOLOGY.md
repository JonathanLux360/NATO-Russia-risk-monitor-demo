# Methodology

> **Mock data.** The numbers on the demo page are simulated. This document explains how the analytics work and why they were designed this way; none of it depends on the inputs being real.

## The question

When a security incident involving Russia and a NATO state hits the news, a portfolio manager wants to know three things quickly: *Is the market pricing a real clash? Is that pricing proportionate to what is happening? What would it cost to hedge?* The dashboard answers with four tiles, two charts, a heatmap and an incident log, all computed by pure functions of (stored series, as-of date), so the same code drives the live view, historical checks and this demo.

## Panels and how each number is built

| Panel | What it shows | Method |
|---|---|---|
| Headline sentence | One line summarising tempo, odds and basket | Generated only from numbers already on the page, from a fixed phrase table (3 × 3 buckets of odds × basket). It says what moved, never why |
| Cost of hedging | European equity volatility level, 1d/1w change, percentile of the past year | Percentile against the series' own trailing year. Not Russia-specific, so it is kept out of the basket |
| Clash odds | Prediction-market probability of a direct clash by year-end, 1d/1w change in percentage points | Deepest-volume open contract; earlier contracts are spliced in so the series does not restart; thin-market flag |
| Incident tempo | Percentile of the daily media-article count against the past year, plus a trend marker | Weekday-adjusted (see below); "normal" is the 35th–65th percentile; trend is the 3-day mean against the prior 7 days, with a ±15% steady band |
| Conflict basket | Move since the reference incident, 1 day, 1 week, 1 week excluding energy | Five channels, equal risk (see below); a popover shows each channel's own move and contribution |
| Prediction-market odds vs. market premium | Prediction-market odds and basket as z-scores on one axis | Both standardised over the same window, so one line is not drawn on a longer history than the other |
| Event odds board | Prediction-market probabilities for clash and ceasefire over 180 days | Plain time series on a fixed 0–100% axis, not a single bar |
| Cross-asset heatmap | About 20 instruments × 1D / 1W / 1M / since the reference incident | z-score of the window move against the past year's daily moves (see below) |
| Incident tempo chart | Tempo percentile, risk-index percentile, odds, numbered incident markers | Calendar-true 90-day axis; days the feed is missing are shaded and bridged with a dashed line, never estimated |
| Incident log | Hand-curated incidents with an attribution tag | Inclusion rule and attribution convention below |

## Statistical design choices

**Percentile or z-score, by metric.** Quantities with skewed or bounded distributions (media volume, volatility, the risk index) are ranked as percentiles of their own trailing year. Price moves use z-scores because the question is "how many typical days' worth of movement is this?". The odds-vs-basket chart uses z-scores because both series need a shared scale.

**Weekday adjustment for incident tempo.** Article counts have a weekly rhythm, so a quiet Sunday would always rank low. Each day's count is divided by the mean of the same weekday over the trailing year before it is ranked. The tile is the unsmoothed percentile of that adjusted count, so tile and sentence always agree. Smoothing was rejected because it lags the news; a separate trend marker covers direction.

**Odds judged on log-odds.** A move from 5% to 7% is more informative than 50% to 52%. "Flat / up / down" is decided on the 7-day change in log-odds (flat within ±0.2), while the sentence still quotes percentage points. A move inside the flat band is worded "little changed (+2.1pp)" so the number and the wording never contradict.

**Equal-risk basket.** An equally weighted basket of raw returns is dominated by the most volatile channel (energy). Each channel's daily return is rescaled to the average channel volatility over the trailing year, with the multiplier capped at 3× so a quiet channel is never amplified without limit; channels are then weighted equally and renormalised over those with data that day. Every channel's contribution adds up to the basket's own change, which is what the popover shows. An "excluding energy" line is shown because energy often moves on supply news unrelated to this conflict.

**Heatmap scaling.** For a window of *n* daily moves the score is (sum of moves − *n* × mean) / (sd × √*n*), with the mean and sd taken over the trailing year of daily log-returns (differences for yields and spreads). Dividing by √*n* keeps scores comparable across 1D, 1W and 1M windows if daily moves are roughly independent. **Colour is risk direction, not price direction:** red means risk-off (a conflict premium), blue means risk-on, so equity falls, falling US yields and a falling EUR/CHF show red while the printed number remains the actual move. Full colour is reached at |z| = 3.

**"Adjusted for global moves" toggle.** Most instruments move with global risk, which is not specific to this conflict. The toggle regresses each instrument's daily moves on the S&P 500 log-return and the change in VIX over the trailing year and shows the residual z-score instead. Three safeguards: the volatility rows are excluded (they would be regressed on themselves); adding regressors can raise in-sample R² for no real reason, so a candidate factor has to survive a holdout and a placebo comparison before it is switched on (a lagged-market factor did not and is off by default); and control variables are chosen so they are not themselves affected by the thing being measured (using a European equity index or the Swiss franc as controls would remove part of the signal).

**What the odds-vs-market comparison cannot show.** With only a handful of significant incidents, any estimate of "how much does the market move per point of odds" has wide error bars (standard error of roughly one daily sigma divided by √*events*). Noise in thin prediction markets also biases a regression slope towards zero (errors-in-variables). The dashboard therefore shows the two series side by side and reports what moved; a composite "mispricing" score is deliberately not shown.

**Missing and stale data are shown, not hidden.** Every tile ends with an "as of" line; stale feeds turn amber with their age; a failed feed keeps its last good data and is flagged. A weekly-published index is never interpolated: its line holds flat and is dashed after the last print.

## The incident log

Hand-curated by design: a human decides what counts. **Inclusion:** an incident on or against allied territory or assets with a named source, plus official attributions. Rhetoric, intelligence assessments, general diplomacy and incidents on Russian or Ukrainian soil are excluded. **Dates:** the date the Russia-relevant information became public; an incident and its later attribution are separate entries. **Attribution tag = current status:** *Official* (a government or official body names Russia), *Reported* (credible press citing investigators, not confirmed by officials), *Claimed* (only a party to the war or a commentator), *None*. One entry, chosen by the analyst who maintains the log, is flagged as the default **reference incident** (adding new incidents never changes it; moving the flag does); it anchors the basket's and heatmap's "since incident" numbers and is drawn red in the log and on the tempo chart. Viewers can click any incident number from the last 90 days, in the log or on the chart, to make a different incident the reference: the since numbers are precomputed for every selectable incident (the last 90 days plus the default), so the page switches instantly, the data files stay small, and the same analytics apply. In this demo every entry is fictional and labelled as such.

## How the demo data is made

`pipeline/scenario.py` builds seeded random series with the correct statistical shape (mean-reverting levels, volatility by asset class, a shared "global risk" factor so series co-move a little, a weekly rhythm and persistent "news cycle" noise in media volume, a six-day feed gap now and then) and overlays a scripted escalation: a small build-up over the prior week, a spike in media volume and odds yesterday, and a one-session market reaction expressed in multiples of each instrument's own daily volatility. The paths are deterministic per calendar date, so history does not reshuffle between daily rebuilds. Everything then passes through the real `compute.py`.

## Limitations

- The demo runs on simulated inputs only, so none of its numbers say anything about real markets or events.
- Basket weights and thresholds were set by judgement and checked on a small number of events, not fitted.
- The incident log is manual, and the "since incident" numbers rest on one reference event at a time.
- "Since incident" is measured from the close before the incident's date (only daily closes are stored, so this stands in for the open and includes the overnight gap). News that broke after that day's close therefore adds one session of ordinary noise; intraday timestamps would tighten this.

## Ideas for a next version

A composite divergence score (constant-maturity odds, a residualised and standardised basket, thresholds from the empirical distribution, an event study on the incident log); a second conflict (for example the Taiwan Strait) by editing only `conflict.yaml`; a daily analyst note drafted from the day's numbers and reviewed before publishing.
