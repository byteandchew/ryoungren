import csv
import datetime as dt
import pathlib
import unittest

from pcs.combo import Combo, ComboRules, Leg, backtest, build, expiration_settle

ROOT = pathlib.Path(__file__).resolve().parents[1]
R = ComboRules(commission=0.0, slippage=0.0)


class ComboTests(unittest.TestCase):
    def test_condor_has_both_sides_and_sizes_to_risk(self):
        c = build(650, 0.30, 7, 10000, ComboRules())
        kinds = sorted(l.kind for l in c.legs)
        self.assertEqual(kinds, ["C", "C", "P", "P"])
        self.assertLessEqual(c.max_loss, 1000)

    def test_only_itm_side_is_bought_back(self):
        c = Combo([Leg("P", 600, -1), Leg("P", 595, 1), Leg("C", 700, -1), Leg("C", 705, 1)], 1, 1.00)
        action, pnl, note = expiration_settle(c, 703.0, 0.2, R)
        self.assertEqual(action, "BUYBACK")
        self.assertIn("700C", note)
        self.assertNotIn("600P", note)
        self.assertAlmostEqual(pnl, (1.00 - 3.0) * 100, delta=5)

    def test_otm_condor_expires_for_full_credit(self):
        c = Combo([Leg("P", 600, -1), Leg("P", 595, 1), Leg("C", 700, -1), Leg("C", 705, 1)], 2, 1.00)
        self.assertEqual(expiration_settle(c, 650.0, 0.2, R)[:2], ("EXPIRE", 200.0))

    def test_five_year_backtest_runs(self):
        rows = [{"date": dt.date.fromisoformat(r["date"]), "close": float(r["qqq_close"]),
                 "vol": float(r["vxn_close"]) / 100}
                for r in csv.DictReader(open(ROOT / "data/qqq_vxn_daily_5y.csv"))]
        trades, meta = backtest(rows, 10000, ComboRules())
        self.assertGreater(len(trades), 250)


if __name__ == "__main__":
    unittest.main()
