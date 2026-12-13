"""Independent regression test; does not change frozen accounts or trading code."""
import json
import math
import statistics
import unittest

def sample_volatility(returns):
    if len(returns) < 2:
        return None
    if not all(math.isfinite(x) for x in returns):
        raise ValueError("nonfinite returns")
    return statistics.stdev(returns) * math.sqrt(365) * 100

class ShortSampleTest(unittest.TestCase):
    def test_legacy_failure(self):
        with self.assertRaises(ValueError):
            json.dumps({"realized_vol_pct": float("nan")}, allow_nan=False)

    def test_undefined_volatility(self):
        for returns in ([], [0.01]):
            self.assertEqual(json.dumps({"realized_vol_pct": sample_volatility(returns)}, allow_nan=False), '{"realized_vol_pct": null}')

    def test_constant_returns(self):
        self.assertEqual(sample_volatility([0., 0.]), 0.)

    def test_two_returns(self):
        self.assertAlmostEqual(sample_volatility([.01, -.01]), 27.01851217221259)

    def test_invalid_returns(self):
        with self.assertRaises(ValueError):
            sample_volatility([0., float("nan")])

if __name__ == "__main__":
    unittest.main()
