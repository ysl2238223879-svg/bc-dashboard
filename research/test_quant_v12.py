from hashlib import sha256
import unittest

import numpy as np
import pandas as pd

from research.quant_v12 import candle_id, feedback, queue, retry, unique
from research.quant_v12_sim import Candidate, COSTS, Market, metrics, replay, size_trade


class RiskTests(unittest.TestCase):
    def test_limits_hold_for_both_sides_at_adverse_stop(self):
        for side in (-1, 1):
            for costs in COSTS:
                trade = size_trade(1000, 100, side, .01, 10, costs)
                self.assertLessEqual(trade.margin, 100)
                self.assertLessEqual(trade.leverage, 10)
                self.assertLessEqual(trade.planned_loss, 10)
                self.assertLessEqual(trade.max_gross_ratio, 1)
                self.assertLess(trade.planned_loss, trade.margin)

    def test_simulation_stops_first_when_both_levels_touch(self):
        market = Market(pd.date_range("2021-01-01", periods=1),
                        np.array([[100., 120., 80., 100.]]),
                        np.array([.02]), {"test": np.array([1])})
        result = replay(market, Candidate("test", 1., 2., 10), slice(None), COSTS[0])
        self.assertEqual(result["stops"], 1)
        self.assertLess(result["return_pct"], 0)
        self.assertLessEqual(result["worst_loss_pct"], 1.000001)

    def test_initial_loss_is_counted_in_drawdown(self):
        self.assertAlmostEqual(metrics([1000, 990])["max_drawdown_pct"], 1.)


class QueueTests(unittest.TestCase):
    def test_candle_digest_uses_canonical_lf(self):
        candles = pd.DataFrame({"o": [100.], "h": [101.], "l": [99.], "c": [100.]})
        expected = sha256(b",o,h,l,c\n0,100,101,99,100\n").hexdigest()
        self.assertEqual(candle_id(candles), expected)
    def test_duplicate_candidates_do_not_reenter_followup(self):
        first = queue()
        self.assertEqual(unique(first + first), first)
        score = {"development": {"base": {"sharpe": 1., "trades": 41},
                                 "stress": {"sharpe": .8, "trades": 41}}}
        second = feedback([(candidate, score) for candidate in first])
        self.assertTrue(second)
        self.assertLessEqual(len(second), 4)
        self.assertFalse(set(first) & set(second))

    def test_transient_timeout_gets_only_one_retry(self):
        calls = []

        def failed():
            calls.append(1)
            raise TimeoutError("temporary")

        with self.assertRaises(TimeoutError):
            retry(failed)
        self.assertEqual(len(calls), 2)

    def test_programming_error_is_not_retried(self):
        calls = []

        def failed():
            calls.append(1)
            raise ValueError("invalid")

        with self.assertRaises(ValueError):
            retry(failed)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
