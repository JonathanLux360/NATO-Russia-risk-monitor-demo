"""Run: python -m unittest discover tests"""
import unittest

from pipeline import compute as c

TH = {"odds_flat_pp": 1.0, "odds_flat_logit": 0.2, "basket_flat_pct": 0.5}


class Headline(unittest.TestCase):
    def test_all_nine_buckets_present(self):
        self.assertEqual(len(c.REACTION), 9)   # 3x3 grid; plan's 8 rows merge up/(flat or down)

    def test_reaction_table(self):
        cases = {(2.1, 1.9): "odds and markets are both rising", (2.0, 0.0): "odds are rising but markets are not following",
                 (2.0, -3.0): "odds are rising but markets are not following", (0.3, 2.0): "markets are stressed while the odds are unchanged",
                 (0.0, 0.1): "neither the odds nor markets are reacting", (0.0, -1.0): "markets are easing while the odds are unchanged",
                 (-2.0, 1.0): "markets are more worried than the odds", (-2.0, 0.2): "odds are easing while markets are unchanged",
                 (-2.0, -1.0): "odds and markets are both easing"}
        for (o, b), text in cases.items():
            self.assertIn(text, c.headline(60, o, b, TH)["sentence"], (o, b))

    def test_flat_boundaries_inclusive(self):
        self.assertEqual(c.bucket(1.0, 1.0), "flat")
        self.assertEqual(c.bucket(1.01, 1.0), "up")
        self.assertEqual(c.bucket(-0.5, 0.5), "flat")

    def test_tempo_wording(self):
        self.assertIn("busier than 88% of the past year", c.headline(88, None, None, TH)["sentence"])
        self.assertIn("quieter than 70% of the past year", c.headline(30, None, None, TH)["sentence"])
        self.assertIn("normal for the past year", c.headline(50, None, None, TH)["sentence"])
        self.assertIn("normal", c.headline(36, None, None, TH)["sentence"])
        self.assertIn("quieter than 65%", c.headline(35, None, None, TH)["sentence"])   # band edges are exclusive
        self.assertIn("busier than 65%", c.headline(65, None, None, TH)["sentence"])

    def test_missing_inputs_drop_clause(self):
        self.assertIsNone(c.headline(None, None, None, TH)["sentence"])
        self.assertNotIn("odds", c.headline(70, None, 1.0, TH)["sentence"].lower())

    def test_numbers_come_from_inputs(self):
        s = c.headline(72, 2.1, 1.9, TH)["sentence"]
        self.assertIn("up 2.1pp", s)
        self.assertIn("up 1.9%", s)


class OddsLogit(unittest.TestCase):
    def test_same_pp_counts_more_at_low_probability(self):
        # +2pp: 5% -> 7% is a meaningful move (logit +0.36), 50% -> 52% is not (+0.08)
        self.assertEqual(c.headline(60, 2.0, 0.0, TH, odds_d7_logit=c.logit(7) - c.logit(5))["inputs"]["odds_bucket"], "up")
        self.assertEqual(c.headline(60, 2.0, 0.0, TH, odds_d7_logit=c.logit(52) - c.logit(50))["inputs"]["odds_bucket"], "flat")

    def test_sentence_still_quotes_pp(self):
        self.assertIn("up 2.0pp", c.headline(60, 2.0, 0.0, TH, odds_d7_logit=0.36)["sentence"])


class EqualRisk(unittest.TestCase):
    def _synthetic(self, n=150):
        import datetime as dt
        cal = [(dt.date(2026, 1, 1) + dt.timedelta(days=i)).isoformat() for i in range(n)]
        wide = [0.0] + [0.03 if i % 2 else -0.03 for i in range(n - 1)]      # 3% daily vol
        narrow = [0.0] + [0.003 if i % 2 else -0.003 for i in range(n - 1)]  # 0.3% daily vol
        return cal, {"wide": wide, "narrow": narrow}

    def test_channels_contribute_equally_after_scaling(self):
        cal, ch = self._synthetic()
        out = c.combine_channels(ch, cal, {"wide": 0.5, "narrow": 0.5}, cal[-1], cap=100)
        self.assertAlmostEqual(out["scales"]["wide"] * 0.03, out["scales"]["narrow"] * 0.003, places=2)

    def test_cap_limits_amplification(self):
        cal, ch = self._synthetic()
        out = c.combine_channels(ch, cal, {"wide": 0.5, "narrow": 0.5}, cal[-1], cap=3.0)
        self.assertLessEqual(max(out["scales"].values()), 3.0)

    def test_contributions_add_up_to_basket_change(self):
        cal, ch = self._synthetic()
        ch["narrow"] = [0.0] + [0.002 + 0.001 * (i % 3) for i in range(len(cal) - 1)]
        out = c.combine_channels(ch, cal, {"wide": 0.5, "narrow": 0.5}, cal[-1])
        start, end = cal[20], cal[-1]
        total = sum(v for k in out["contrib"] for d, v in out["contrib"][k].items() if start < d <= end)
        self.assertAlmostEqual(total, out["levels"][end] - out["levels"][start], places=6)


class ExChannel(unittest.TestCase):
    def test_ex_channel_is_total_minus_that_channel(self):
        rows = [{"channel": "energy", "contribution_pct": 1.27}, {"channel": "defence", "contribution_pct": 0.61}, {"channel": "havens", "contribution_pct": 0.36}]
        out = c.excluding(rows, "energy")
        self.assertEqual(out["ex_channel_pct"], 0.97)
        self.assertIsNone(c.excluding(rows, "nope")["ex_channel_pct"])


class FlatWording(unittest.TestCase):
    def test_flat_move_is_not_called_up_or_down(self):
        out = c.headline(60, 2.1, 0.3, TH, odds_d7_logit=0.1)["sentence"]     # 2.1pp but only 0.1 log-odds: flat
        self.assertIn("little changed (+2.1pp)", out)
        self.assertNotIn("up 2.1pp", out)
        self.assertIn("little changed (+0.3%)", out)
        self.assertIn("neither the odds nor markets are reacting", out)


class HeatmapRiskDirection(unittest.TestCase):
    CFG = {"heatmap_risk_sign": {"^STOXX": -1, "EURCHF=X": -1}}

    def test_equities_and_chf_flip_everything_else_defaults_to_up_is_risk(self):
        self.assertEqual(c.risk_sign(self.CFG, "^STOXX"), -1)
        self.assertEqual(c.risk_sign(self.CFG, "EURCHF=X"), -1)
        self.assertEqual(c.risk_sign(self.CFG, "^VIX"), 1)
        self.assertEqual(c.risk_sign(self.CFG, "RHM.DE"), 1)

    def test_multi_day_z_is_scaled_by_sqrt_n(self):
        # five equal daily moves: the 1-week score must be sqrt(5) x the 1-day score, not 5x (an unscaled sum would run hot)
        import datetime as dt
        import math
        moves = [(-1.0 if i % 2 else 1.0) for i in range(300)] + [1.0] * 5
        level, series, d = 100.0, [], dt.date(2026, 1, 1)
        series.append((d.isoformat(), level))
        for m in moves:
            d += dt.timedelta(days=1)
            level += m
            series.append((d.isoformat(), level))
        z = c.heat_row(series, True, None)
        self.assertAlmostEqual(z[1] / z[0], math.sqrt(5), delta=0.15)


class HeatmapAdjusted(unittest.TestCase):
    @staticmethod
    def _build(n=400, resid_last=0.0):
        import datetime as dt
        import math
        import random
        rng = random.Random(7)
        d0, spx, vix, row = dt.date(2025, 1, 1), [100.0], [20.0], [50.0]
        days = [d0.isoformat()]
        for i in range(n):
            r_m, dv = rng.gauss(0, 0.01), rng.gauss(0, 1.0)
            idio = rng.gauss(0, 0.004) + (resid_last if i == n - 1 else 0)
            spx.append(spx[-1] * math.exp(r_m)); vix.append(vix[-1] + dv)
            row.append(row[-1] * math.exp(1.2 * r_m - 0.002 * dv + idio))
            days.append((d0 + dt.timedelta(days=i + 1)).isoformat())
        return [list(zip(days, x)) for x in (row, spx, vix)]

    def test_ols_recovers_coefficients(self):
        xs = [[float(i % 7) for i in range(60)], [float((i * 3) % 5) for i in range(60)]]
        y = [2.0 + 1.5 * a - 0.5 * b for a, b in zip(*xs)]
        for got, want in zip(c._ols(y, xs), [2.0, 1.5, -0.5]):
            self.assertAlmostEqual(got, want, places=6)

    def test_market_driven_move_is_removed_but_idiosyncratic_move_stays(self):
        row, spx, vix = self._build()
        plain = c.heat_row(row, False, None)
        adj = c.heat_row_adjusted(row, False, None, [spx, vix], [False, True])
        self.assertIsNotNone(adj)
        shock_row, s2, v2 = self._build(resid_last=0.04)       # a 4% move unrelated to the factors
        adj_shock = c.heat_row_adjusted(shock_row, False, None, [s2, v2], [False, True])
        self.assertGreater(adj_shock[0], 4)                     # ~10 sd of the residual noise
        self.assertLess(abs(adj[0]), 4)
        self.assertLess(abs(adj[2]), 4)

    def test_prior_session_factor_absorbs_a_one_day_lagged_market_effect(self):
        import datetime as dt
        import math
        import random
        rng = random.Random(3)
        n = 400
        mk = [rng.gauss(0, 0.01) for _ in range(n)]
        mk[n - 2] = -0.05                                                         # market falls 5% the day before the last observation
        d0, spx, vix, row = dt.date(2025, 1, 1), [100.0], [20.0], [50.0]
        for i in range(n):
            spx.append(spx[-1] * math.exp(mk[i])); vix.append(vix[-1] + rng.gauss(0, 1.0))
            row.append(row[-1] * math.exp((0.8 * mk[i - 1] if i else 0) + rng.gauss(0, 0.003)))   # row reacts to YESTERDAY's market move
        days = [(d0 + dt.timedelta(days=i)).isoformat() for i in range(n + 1)]
        row_s, spx_s, vix_s = (list(zip(days, x)) for x in (row, spx, vix))
        with_lag = c.heat_row_adjusted(row_s, False, None, [spx_s, vix_s], [False, True], lag_market=True)
        no_lag = c.heat_row_adjusted(row_s, False, None, [spx_s, vix_s], [False, True], lag_market=False)
        self.assertGreater(abs(no_lag[0]), 3)               # unexplained without the lag: a -4% move on a ~0.3% idiosyncratic noise
        self.assertLess(abs(with_lag[0]), 3)

    def test_lag_factor_is_off_by_default(self):
        import inspect
        self.assertFalse(inspect.signature(c.heat_row_adjusted).parameters["lag_market"].default)

    def test_eurrub_weekend_prints_are_dropped(self):
        from unittest import mock
        pts = [("2026-09-25", 96.0), ("2026-09-27", 93.0), ("2026-09-28", 96.1)]       # 27th is a Sunday
        c.configure({"weekday_only": ["EURRUB=X"]})
        self.addCleanup(c.configure, {})
        with mock.patch.object(c.store, "points", return_value=pts):
            self.assertEqual([d for d, _ in c.S("px_EURRUB=X", "2026-10-01")], ["2026-09-25", "2026-09-28"])
            self.assertEqual(len(c.S("px_EURPLN=X", "2026-10-01")), 3)

    def test_factor_with_no_overlap_returns_none(self):
        row, spx, vix = self._build()
        self.assertIsNone(c.heat_row_adjusted(row, False, None, [[(("2000-01-0%d" % i), 1.0 + i) for i in range(1, 9)], vix], [False, True]))


class ConfigLabels(unittest.TestCase):
    def test_display_names_come_from_config_with_fallbacks(self):
        cfg = {"names": {"AAA": "Alpha Corp"}}
        self.assertEqual(c.label(cfg, "AAA"), "Alpha Corp")
        self.assertEqual(c.label(cfg, "BBB"), "BBB")                 # unknown ticker: shown as its ticker
        self.assertEqual(c.label(cfg, "BBB", "Fallback"), "Fallback")
        self.assertEqual(c.label({}, "AAA"), "AAA")                  # no names section at all


class Stats(unittest.TestCase):
    def test_pct_rank(self):
        self.assertEqual(c.pct_rank(5, [1, 2, 3, 4, 5]), 100)
        self.assertEqual(c.pct_rank(3, [1, 2, 3, 4, 5]), 60)

    def test_zscore_constant_sample(self):
        self.assertEqual(c.zscore(3, [2, 2, 2]), 0.0)

    def test_change_uses_calendar_days(self):
        s = [("2026-09-20", 100.0), ("2026-09-23", 110.0), ("2026-09-30", 121.0)]
        self.assertAlmostEqual(c.change(s, 7), 11.0)            # vs 09-23
        self.assertAlmostEqual(c.change(s, 7, pct=True), 10.0)
        self.assertAlmostEqual(c.one_day(s, pct=True), 10.0)


if __name__ == "__main__":
    unittest.main()


class Tempo(unittest.TestCase):
    def test_weekday_adjust_neutralises_weekly_pattern(self):
        import datetime as dt
        base = dt.date(2026, 1, 5)   # a Monday
        s = [((base + dt.timedelta(days=i)).isoformat(), 300.0 if (base + dt.timedelta(days=i)).weekday() < 5 else 150.0) for i in range(120)]
        adj = c.weekday_adjust(s)
        self.assertTrue(all(abs(v - 1.0) < 1e-9 for _, v in adj))
