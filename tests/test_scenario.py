"""The generated demo must always read as 'escalation yesterday', on any day of the week, and be flagged as mock data."""
import datetime as dt
import unittest

from pipeline import scenario

D = dt.date
# Mon-Sun around today's build, plus dates far from it (a year-boundary and a leap-year day)
DATES = [D(2026, 12, 1) + dt.timedelta(days=i) for i in range(8)] + [D(2027, 1, 4), D(2027, 3, 15), D(2028, 2, 29)]


class Scenario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = {d: scenario.generate(d) for d in DATES}

    def test_every_file_is_flagged_as_mock_data(self):
        for d, out in self.out.items():
            for name, doc in out.items():
                self.assertIs(doc["sample"], True, (d, name))
                self.assertIs(doc["demo"]["mock"], True, (d, name))
                self.assertEqual(doc["demo"]["event_date"], (d - dt.timedelta(days=1)).isoformat())

    def test_indicators_rise_into_yesterdays_escalation(self):
        for d, out in self.out.items():
            t = out["summary"]["tiles"]
            self.assertEqual(t["tempo"]["trend"]["label"], "rising", d)
            self.assertGreaterEqual(t["tempo"]["percentile"], 95, d)
            self.assertGreater(t["odds"]["d7_pp"], 3, d)
            self.assertGreater(t["basket"]["d7_pct"], 1.0, d)
            self.assertGreater(t["hedging"]["d7"], 0, d)
            s = out["summary"]["headline"]["sentence"]
            self.assertIn("odds and markets are both rising", s, (d, s))
            self.assertIn("busier than", s, (d, s))

    def test_heatmap_reads_risk_off(self):
        for d, out in self.out.items():
            rows = out["heatmap"]["rows"]
            signed = [r["z"][0] * r["risk_sign"] for r in rows if r["name"] not in ("US 10y yield",)]     # the haven bid is the one row allowed to be mixed
            self.assertGreater(sum(1 for x in signed if x > 1) / len(signed), 0.8, d)
            self.assertEqual(out["heatmap"]["since_incident"], (d - dt.timedelta(days=1)).isoformat())

    def test_incident_log_is_fictional_and_ends_yesterday(self):
        for d, out in self.out.items():
            inc = out["incidents"]["incidents"]
            self.assertGreaterEqual(len(inc), 10)
            self.assertEqual(inc[0]["date"], (d - dt.timedelta(days=1)).isoformat())
            self.assertTrue(inc[0]["reference"])
            self.assertEqual(sum(1 for i in inc if i["reference"]), 1)
            for i in inc:
                self.assertLessEqual(i["date"], d.isoformat())
                self.assertTrue(i["headline"].startswith("Scenario:"), i)
                self.assertIn("(fictional)", i["country"], i)
                self.assertEqual(i["url"], "#", i)

    def test_since_numbers_exist_for_every_incident_and_match_the_default(self):
        """The page switches the reference incident by looking numbers up, so every logged date must have them."""
        for d, out in self.out.items():
            lo = (d - dt.timedelta(days=90)).isoformat()
            dates = {i["date"] for i in out["incidents"]["incidents"] if i["date"] > lo}      # only the last 90 days are selectable
            basket, rows = out["summary"]["tiles"]["basket"], out["heatmap"]["rows"]
            self.assertEqual(set(basket["since_options"]), dates, d)
            default = out["heatmap"]["since_incident"]
            self.assertEqual(basket["since_options"][default]["pct"], basket["since_incident_pct"], d)
            for r in rows:
                self.assertEqual(set(r["since"]), dates, (d, r["name"]))
                self.assertEqual(r["since"][default][0], r["z"][3], (d, r["name"]))
                self.assertEqual(r["since"][default][1], r["z_adj"][3] if r["z_adj"] else None, (d, r["name"]))

    def test_incidents_older_than_the_window_are_logged_but_not_selectable(self):
        out = self.out[D(2026, 12, 2)]
        old = [i for i in out["incidents"]["incidents"] if i["date"] <= "2026-09-03"]
        self.assertTrue(old)                                                        # the log still shows them
        for i in old:
            self.assertNotIn(i["date"], out["summary"]["tiles"]["basket"]["since_options"])
            self.assertNotIn(i["date"], out["heatmap"]["rows"][0]["since"])
        self.assertEqual(out["summary"]["reference"]["window_days"], 90)

    def test_the_analyst_chooses_the_default_and_new_incidents_do_not_change_it(self):
        d = D(2026, 12, 2)
        doc = scenario.scenario_incidents(d)
        for i in doc["incidents"]:                                                  # move the flag to an incident older than the window
            i["reference"] = i["date"] == (d - dt.timedelta(days=118)).isoformat()
        out = scenario.generate(d, incidents=doc)
        old = (d - dt.timedelta(days=118)).isoformat()
        self.assertEqual(out["summary"]["reference"]["default"], old)               # the flagged one is the default, though it is the oldest entry
        self.assertEqual(out["heatmap"]["since_incident"], old)
        self.assertIn(old, out["summary"]["tiles"]["basket"]["since_options"])      # the default is selectable whatever its age
        self.assertIsNotNone(out["summary"]["tiles"]["basket"]["since_incident_pct"])
        # adding a newer, unflagged incident leaves the default alone
        doc["incidents"].insert(0, {**doc["incidents"][0], "date": d.isoformat(), "headline": "Scenario: a newer entry", "reference": False})
        again = scenario.generate(d, incidents=doc)
        self.assertEqual(again["summary"]["reference"]["default"], old)

    def test_an_older_incident_gives_a_longer_window(self):
        out = self.out[D(2026, 12, 2)]
        opts = out["summary"]["tiles"]["basket"]["since_options"]
        older = min(opts)                                   # the oldest logged incident
        self.assertTrue(opts[older]["breakdown"]["rows"])   # a real breakdown, not the empty one
        self.assertNotEqual(opts[older]["pct"], out["summary"]["tiles"]["basket"]["since_incident_pct"])

    def test_channels_and_rows_follow_the_config(self):
        """A differently shaped conflict defined only in the config: other channels, no bond spread, another volatility gauge."""
        from pipeline.common import load_config
        cfg = load_config()
        cfg["basket"] = {"chips": {"label": "Chip makers", "weight": 0.5, "sign": 1, "vs": "^GSPC", "tickers": ["TSM", "ASML.AS"]},
                         "shipping": {"label": "Shipping lanes", "weight": 0.5, "sign": 1, "tickers": ["ZIM", "MAERSK-B.CO"]}}
        cfg["breakdown_exclude"] = "shipping"
        cfg["hedging"]["primary"] = {"key": "tw_vol", "label": "Taiwan equity volatility", "caption": ""}
        cfg["heatmap_rows"] = [{"group": "chips", "tickers": ["TSM", "ASML.AS"]}, {"group": "vol", "series": "tw_vol", "label": "TWVOL"},
                               {"group": "shipping", "tickers": ["ZIM", "MAERSK-B.CO"]}]
        cfg["names"] = {**cfg["names"], "TSM": "TSMC", "TWVOL": "TW vol"}
        out = scenario.generate(D(2026, 12, 2), cfg)
        basket = out["summary"]["tiles"]["basket"]
        self.assertEqual(basket["channels"], ["chips", "shipping"])
        self.assertEqual(basket["labels"], {"chips": "Chip makers", "shipping": "Shipping lanes"})
        self.assertEqual([r["name"] for r in out["heatmap"]["rows"]], ["TSMC", "ASML.AS", "TW vol", "ZIM", "MAERSK-B.CO"])
        self.assertEqual(out["summary"]["tiles"]["hedging"]["label"], "Taiwan equity volatility")
        self.assertNotIn("Poland 10y", out["summary"]["health"]["feeds"])

    def test_output_is_deterministic(self):
        d = D(2026, 12, 2)
        a, b = scenario.generate(d), scenario.generate(d)
        for name in ("charts", "heatmap", "incidents"):
            self.assertEqual(a[name], b[name])
        self.assertEqual(a["summary"]["tiles"], b["summary"]["tiles"])


if __name__ == "__main__":
    unittest.main()
