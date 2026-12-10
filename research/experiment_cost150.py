"""Research only: fixed frozen candidates, no changes to paper accounts."""
import json
from pathlib import Path
from dataclasses import replace
from research.quant_v12 import BASELINE, LONG_ONLY, load_market, window_slice
from research.quant_v12_sim import COSTS, Costs, replay

def main():
    windows = {"development": ("2020-12-01", "2022-12-01"),
               "validation_1": ("2022-12-01", "2024-12-01"),
               "validation_2": ("2024-12-01", "2026-12-01"),
               "full": ("2020-12-01", "2026-12-01")}
    market, coverage = load_market(Path("cache"), windows["full"])
    if coverage["normalized_ohlc_sha256"] != "6459f4e20b65c275fb6dd58b86b07703fe3ab7650272046747cbc5b2777a42fc":
        raise RuntimeError("Historical data changed; comparison invalid")
    costs = (COSTS[0], Costs("stress150", .00075, .0003, .00045), COSTS[1])
    rows = {}
    for candidate in (BASELINE, LONG_ONLY, replace(BASELINE, signal="clearance_0.25"), replace(BASELINE, signal="clearance_0.40")):
        rows[candidate.signal] = {}
        for name, bounds in windows.items():
            rows[candidate.signal][name] = {c.name: replay(market, candidate, window_slice(market, bounds), c) for c in costs}
    print(json.dumps({"coverage": coverage, "results": rows, "live_approved": False,
                      "limitations": "Reused BTC history; fixed funding estimate; no accurate mark-price liquidation model"}, indent=2, allow_nan=False))

if __name__ == "__main__":
    main()
