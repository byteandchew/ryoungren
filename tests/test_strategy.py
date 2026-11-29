import json
import pathlib
import unittest

from pcs import backtest
from pcs.strategy import Position, Rules, expiration_check, midweek_check, plan_from_chain

ROOT = pathlib.Path(__file__).resolve().parents[1]
NO_FEES = Rules(commission=0.0)


class BuybackTests(unittest.TestCase):
    def test_slide_aug4_example(self):
        # Sold 373/348 for 0.54 x10; QQQ below 373 at the end of the week.
        pos = Position(373, 348, 10, 0.54)
        d = expiration_check(pos, 372.10, short_ask=1.02, long_bid=0.01, rules=NO_FEES)
        self.assertEqual(d.action, "BUYBACK")
        self.assertAlmostEqual(d.pnl, -470.0)

    def test_above_short_strike_expires(self):
        pos = Position(346, 321, 10, 0.59)
        d = expiration_check(pos, 354.50, rules=NO_FEES)
        self.assertEqual(d.action, "LET_EXPIRE")
        self.assertAlmostEqual(d.pnl, 590.0)

    def test_buffer_triggers_buyback_just_above_strike(self):
        pos = Position(615, 610, 2, 0.49)
        d = expiration_check(pos, 616.0, short_ask=0.30, long_bid=0.0,
                             rules=Rules(commission=0.0, buyback_buffer=2.0))
        self.assertEqual(d.action, "BUYBACK")
        self.assertIn("let 610 put expire", d.reason)
        self.assertAlmostEqual(d.pnl, (0.49 - 0.30) * 200)

    def test_loss_never_exceeds_max_loss(self):
        pos = Position(615, 610, 2, 0.49)
        d = expiration_check(pos, 590.0, rules=NO_FEES, atm_vol=0.35)
        self.assertGreaterEqual(d.pnl, -pos.max_loss - 1e-6)

    def test_midweek_stop(self):
        pos = Position(615, 610, 1, 0.50)
        d = midweek_check(pos, 1.60, Rules(commission=0.0, stop_loss_mult=2.0))
        self.assertEqual(d.action, "STOP_LOSS")
        self.assertAlmostEqual(d.pnl, -110.0)


class PlanTests(unittest.TestCase):
    def test_plan_sizes_to_risk_pct(self):
        chain = json.loads((ROOT / "examples/chain_2026-12-04.json").read_text())["puts"]
        pos, info = plan_from_chain(chain, 10000, Rules())
        self.assertEqual((pos.short_strike, pos.long_strike), (615, 610))
        self.assertEqual(pos.contracts, 2)
        self.assertLessEqual(info["risk_pct_of_account"], 0.10)


class BacktestTests(unittest.TestCase):
    def test_runs_on_bundled_data(self):
        rows = backtest.load_csv(ROOT / "data/qqq_vxn_daily.csv")
        s = backtest.run(rows, 10000, Rules()).summary()
        self.assertEqual(s["weeks"], 52)
        self.assertGreater(s["buybacks"], 0)


if __name__ == "__main__":
    unittest.main()
