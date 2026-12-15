from datetime import date
from hashlib import sha256
import unittest

import numpy as np
import pandas as pd

from research.quant_v12 import (
    BASELINE, candle_id, already_complete, omit_four_shorts, next_open_signal, queue, retry,
    rolling_plan, select_threshold, short_filter, unique, windows_for,
)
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


class RollingResearchTests(unittest.TestCase):
    def test_first_of_month_uses_only_previous_complete_months(self):
        windows = windows_for(date(2027, 1, 1))
        self.assertEqual(windows["full"], ("2021-01-01", "2027-01-01"))
        self.assertEqual(windows["development"], ("2021-01-01", "2023-01-01"))
        self.assertEqual(windows["validation_2"], ("2025-01-01", "2027-01-01"))

    def test_new_month_reopens_queue_even_with_identical_source(self):
        current = windows_for(date(2026, 12, 8))
        old = {"status": "complete", "source_id": "abc", "windows_utc_end_exclusive":
               {key: list(window) for key, window in current.items()}}
        self.assertTrue(already_complete(old, "abc", current))
        self.assertFalse(already_complete(old, "different", current))
        self.assertFalse(already_complete(old, "abc", windows_for(date(2027, 1, 8))))

    def test_persistent_condition_only_trades_at_next_open_after_each_transition(self):
        long = pd.Series([False, True, True, True, False, True, True])
        short = pd.Series([False, False, False, False, True, False, False])
        self.assertEqual(next_open_signal(long, short).tolist(), [0, 0, 1, 0, 0, -1, 1])

    def test_short_confirmation_uses_signal_day_and_leaves_longs_untouched(self):
        signals = pd.Series([0, -1, 0, -1, 1, 0])
        confirmation = pd.Series([True, False, False, True, False, True])
        self.assertEqual(short_filter(signals, confirmation).tolist(), [0, -1, 0, 0, 1, 0])

    def test_gross_and_cost_reconcile_without_changing_executed_trades(self):
        market = Market(pd.date_range("2021-01-01", periods=1),
                        np.array([[100., 104., 99., 103.]]),
                        np.array([.02]), {"test": np.array([1])})
        trades = []
        row = replay(market, Candidate("test", 1., 2., 10), slice(None), COSTS[0], trades)
        self.assertGreater(row["gross_pnl_usdt"], 0)
        self.assertGreater(row["modeled_cost_usdt"], 0)
        self.assertAlmostEqual(row["final_equity"] - 1000,
                               row["gross_pnl_usdt"] - row["modeled_cost_usdt"])
        self.assertEqual((trades[0]["date"], trades[0]["side"]), ("2021-01-01", 1))
        self.assertAlmostEqual(trades[0]["net_pnl_usdt"], row["final_equity"] - 1000)


class QueueTests(unittest.TestCase):
    def test_candle_digest_uses_canonical_lf(self):
        candles = pd.DataFrame({"o": [100.], "h": [101.], "l": [99.], "c": [100.]})
        expected = sha256(b",o,h,l,c\n0,100,101,99,100\n").hexdigest()
        self.assertEqual(candle_id(candles), expected)
    def test_fixed_queue_has_unique_thresholds_and_controls(self):
        first = queue()
        self.assertEqual(len(first), 10)
        self.assertEqual(unique(first + first), first)
        self.assertIn(BASELINE, first)

    def test_rolling_plan_has_eight_sequential_unseen_to_training_blocks(self):
        plan = rolling_plan(windows_for(date(2026, 12, 10))["full"])
        self.assertEqual(len(plan), 8)
        self.assertEqual(plan[0], (("2020-12-01", "2022-12-01"), ("2022-12-01", "2023-06-01")))
        self.assertEqual(plan[-1][1], ("2026-06-01", "2026-12-01"))
        for training, test in plan:
            self.assertEqual(training[1], test[0])
        self.assertEqual([test[1] for _, test in plan[:-1]], [test[0] for _, test in plan[1:]])

    def test_selection_uses_training_sharpe_and_minimum_count(self):
        training = {"a": {"trades": 19, "sharpe": 9.},
                    "b": {"trades": 20, "sharpe": .9},
                    "c": {"trades": 22, "sharpe": .9}}
        self.assertEqual(select_threshold(training), "b")
        self.assertEqual(select_threshold({}), BASELINE.signal)

    def test_four_date_counterfactual_never_removes_long_events(self):
        dates = pd.to_datetime(["2025-08-26", "2025-08-30", "2025-08-31"], utc=True)
        baseline = pd.Series([-1, 1, -1], index=dates)
        self.assertEqual(omit_four_shorts(baseline).tolist(), [0, 1, -1])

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
