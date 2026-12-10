from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from research.quant_v12_paper import (
    PROSPECTIVE_START, WARMUP_START, BAR_COLUMNS, CANDIDATES, contiguous,
    daily_dates, encode_checkpoint, decode_checkpoint, end_limit, main, monthly_dates, simulate,
)


def candles(last):
    dates = pd.date_range(WARMUP_START, last, tz="UTC", name="date")
    return pd.DataFrame([[100., 101., 99., 100., 10., 4.]] * len(dates),
                        index=dates, columns=BAR_COLUMNS)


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
