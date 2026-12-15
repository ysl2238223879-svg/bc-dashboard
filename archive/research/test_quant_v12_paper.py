from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.quant_v12_paper import (
    PROSPECTIVE_START, WARMUP_START, BAR_COLUMNS, CANDIDATES, FROZEN_MODEL_SHA256, REPORT_SCHEMA, STRESS,
    account_blocks, contiguous, contribution_replays, filtered_shorts, preliminary_review,
    daily_dates, encode_checkpoint, decode_checkpoint, end_limit, main, monthly_dates, simulate,
    sample_ready,
)


from research.quant_v12_sim import Market, replay


def candles(last):
    dates = pd.date_range(WARMUP_START, last, tz="UTC", name="date")
    return pd.DataFrame([[100., 101., 99., 100., 10., 4.]] * len(dates),
                        index=dates, columns=BAR_COLUMNS)


def trade(day, side, net):
    return {"date": day, "side": side, "net_pnl_usdt": net,
            "gross_pnl_usdt": net + 1., "modeled_cost_usdt": 1., "exit": "close"}


class ReportDiagnosticsTests(unittest.TestCase):
    def test_omitted_shorts_keep_winners_losses_and_costs_separate(self):
        baseline = [trade("2026-12-11", -1, -5.), trade("2026-12-12", -1, 3.),
                    trade("2026-12-13", 1, 9.), trade("2026-12-14", -1, 6.)]
        filtered = [trade("2026-12-13", 1, 9.1), trade("2026-12-14", -1, 6.1)]
        audit = filtered_shorts(baseline, filtered)
        self.assertEqual([row["date"] for row in audit["trades"]], ["2026-12-11", "2026-12-12"])
        self.assertEqual(audit["avoided_losses_usdt"], 5.)
        self.assertEqual(audit["foregone_profits_usdt"], 3.)
        self.assertEqual(audit["omitted_baseline_net_usdt"], -2.)
        self.assertEqual(sum(row["modeled_cost_usdt"] for row in audit["trades"]), 2.)

    def test_drop_top_winners_replays_all_later_sizing(self):
        candidate = CANDIDATES[0]
        dates = pd.date_range("2026-12-11", periods=4, tz="UTC")
        ohlc = np.array([[100., 104., 100., 104.], [100., 102., 100., 102.],
                         [100., 101., 98., 100.], [100., 103., 100., 103.]])
        market = Market(dates, ohlc, np.full(4, .02), {candidate.signal: np.ones(4)})
        ledger = []
        replay(market, candidate, slice(None), STRESS, ledger)
        sensitivity = contribution_replays(market, candidate, slice(None), ledger)
        self.assertEqual([x["date"] for x in sensitivity["drop_1"]["excluded"]], ["2026-12-11"])
        self.assertEqual([x["date"] for x in sensitivity["drop_2"]["excluded"]],
                         ["2026-12-11", "2026-12-14"])
        control = Market(dates, ohlc, market.atr_fraction, {candidate.signal: np.array([0, 1, 1, 0])})
        expected = replay(control, candidate, slice(None), STRESS)
        self.assertAlmostEqual(sensitivity["drop_2"]["final_equity"], expected["final_equity"])
        self.assertEqual(sensitivity["drop_2"]["trades"], 2)
        self.assertIsNone(contribution_replays(market, candidate, slice(None), [ledger[0]])["drop_2"])

    def test_90_day_boundary_does_not_reset_account_equity(self):
        complete, pending = account_blocks(
            [trade("2026-12-11", 1, 100.), trade("2027-03-11", 1, 110.)], 91)
        self.assertEqual(len(complete), 1)
        self.assertEqual(complete[0]["trades"], 1)
        self.assertAlmostEqual(complete[0]["return_pct"], 10.)
        self.assertEqual(pending["days"], 1)
        self.assertAlmostEqual(pending["return_pct"], 10.)

    def test_initial_assessment_requires_both_sample_gates(self):
        counts = {candidate.signal: {"trades": 20} for candidate in CANDIDATES}
        self.assertFalse(sample_ready(179, counts))
        counts[CANDIDATES[-1].signal]["trades"] = 19
        self.assertFalse(sample_ready(180, counts))
        counts[CANDIDATES[-1].signal]["trades"] = 20
        self.assertTrue(sample_ready(180, counts))
        self.assertIsNone(preliminary_review(179, counts, {}, {}))
        for i, (name, row) in enumerate(counts.items()):
            row["closed_90_day_blocks"] = [{"return_pct": float(i)}, {"return_pct": -float(i)}]
        ahead = {"vs_bilateral_pp": 1., "vs_long_only_pp": .5}
        behind = {"vs_bilateral_pp": 1., "vs_long_only_pp": -.5}
        filtered = [candidate.signal for candidate in CANDIDATES[2:]]
        evaluations = preliminary_review(
            180, counts, {name: ahead for name in filtered},
            {name: {"drop_1": {"vs_controls": ahead}, "drop_2": {"vs_controls": behind}}
             for name in filtered},
        )
        for review in evaluations.values():
            self.assertTrue(review["ahead_of_both_controls"])
            self.assertEqual(review["closed_blocks_ahead_of_both"], 1)
            self.assertEqual(review["ahead_after_omission"], {"drop_1": True, "drop_2": False})


class ForwardTests(unittest.TestCase):
    def test_previous_date_is_reserved_for_archive_publication(self):
        self.assertEqual(end_limit(date(2026, 12, 10)), date(2026, 12, 9))
        self.assertEqual(PROSPECTIVE_START, date(2026, 12, 11))

    def test_later_bars_do_not_bridge_a_missing_day(self):
        last = date(2026, 12, 13)
        frame = candles(last).drop(pd.Timestamp("2026-12-11", tz="UTC"))
        result = contiguous(frame, WARMUP_START, date(2026, 12, 14))
        self.assertEqual(result.index[-1].date(), date(2026, 12, 10))
        self.assertEqual(simulate(result)["observed_days"], 0)

    def test_only_post_freeze_bars_are_scored(self):
        ready = simulate(candles(date(2026, 12, 14)))
        self.assertEqual(ready["observed_days"], 4)
        self.assertEqual(ready["status"], "collecting")
        self.assertEqual(set(ready["accounts"]), {c.signal for c in CANDIDATES})
        self.assertTrue(all(row["trades"] == 0 and row["final_equity"] == 1000
                            and row["cagr_pct"] is None for row in ready["accounts"].values()))

    def test_first_new_candle_updates_report_once_with_frozen_rules(self):
        complete = candles(PROSPECTIVE_START)
        complete.loc["2026-12-10", ["h", "c"]] = [105., 104.]
        complete.loc["2026-12-11", ["o", "h", "l", "c"]] = [104., 106., 103., 105.]
        warmup = complete.iloc[:-1]
        with TemporaryDirectory() as directory:
            target = Path(directory) / "prospective.json"
            args = ["paper", "--output", directory, "--previous", str(target)]
            with patch("sys.argv", args), patch("research.quant_v12_paper.extend_checkpoint",
                                               side_effect=[warmup, complete, complete]):
                main()
                self.assertEqual(json.loads(target.read_text())["observed_days"], 0)
                main()
                published = target.read_bytes()
                result = json.loads(published)
                self.assertEqual(result["observed_days"], 1)
                self.assertTrue(all(row["trades"] == 1 and row["cagr_pct"] is None
                                    for row in result["accounts"].values()))
                main()
                self.assertEqual(target.read_bytes(), published)

    def test_existing_schema_updates_without_any_new_candles(self):
        archived = candles(date(2026, 12, 8))
        with TemporaryDirectory() as directory:
            target = Path(directory) / "prospective.json"
            checkpoint = encode_checkpoint(archived)
            target.write_text(json.dumps({"schema": 1, "model_sha256": FROZEN_MODEL_SHA256,
                                          "candle_checkpoint": checkpoint}), encoding="utf-8")
            args = ["paper", "--output", directory, "--previous", str(target)]
            with patch("sys.argv", args), patch("research.quant_v12_paper.extend_checkpoint",
                                               return_value=archived):
                main()
                updated = json.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(updated["schema"], REPORT_SCHEMA)
                self.assertEqual(updated["candle_checkpoint"], checkpoint)
                self.assertIn("short_audit", updated)
                self.assertIsNone(updated["preliminary_review"])
                snapshot = target.read_bytes()
                main()
                self.assertEqual(target.read_bytes(), snapshot)

    def test_checkpoint_round_trips_verified_bars(self):
        original = candles(date(2026, 12, 14))
        encoded = encode_checkpoint(original)
        restored = decode_checkpoint(encoded)
        pd.testing.assert_frame_equal(restored, original, check_freq=False, check_index_type=False)
        self.assertEqual(encode_checkpoint(restored), encoded)
        encoded["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            decode_checkpoint(encoded)

    def test_fetch_bounds_exclude_current_month_and_limit_daily_tail(self):
        self.assertEqual(monthly_dates(date(2026, 12, 13), date(2027, 2, 5)),
                         [date(2026, 12, 1), date(2027, 1, 1)])
        self.assertEqual(daily_dates(date(2026, 12, 13), date(2026, 12, 15)),
                         [date(2026, 12, 13), date(2026, 12, 14)])
        self.assertLessEqual(len(daily_dates(date(2026, 12, 13), date(2027, 5, 1))), 18)


if __name__ == "__main__":
    unittest.main()
