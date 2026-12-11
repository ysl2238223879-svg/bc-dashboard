"""Isolated hypothetical stop-fill stress, not an exchange liquidation model."""
import json
from pathlib import Path
from datetime import date
from dataclasses import replace
import numpy as np
from research.quant_v12 import BASELINE, LONG_ONLY, load_market, windows_for, window_slice
from research.quant_v12_sim import Costs, size_trade, net_per_unit, metrics, replay

COST = Costs("stress150", .00075, .0003, .00045)
GAPS = (0., .005, .01, .02, .05)

def run(market, candidate, span, gap):
    curve = [1000.]
    breaches = stops = exhausted = trades = 0
    worst = 0.
    for (op, hi, lo, close), atr, side in zip(market.ohlc[span], market.atr_fraction[span], market.signals[candidate.signal][span]):
        equity = curve[-1]
        if side == 0:
            curve.append(equity)
            continue
        distance = min(.06, max(.01, atr * candidate.stop_atr))
        t = size_trade(equity, op, side, distance, candidate.leverage, COST, candidate.reward_risk)
        assert t.planned_loss <= equity*.01 + 1e-8
        assert t.margin <= equity*.1 + 1e-8 and t.max_gross_ratio <= 1+1e-8
        target = op*(1+side*distance*candidate.reward_risk)
        stopped = side*((lo if side==1 else hi)-t.stop)<=0
        reached = side*((hi if side==1 else lo)-target)>=0
        exit_price = t.stop*(1-side*gap) if stopped else target if reached else close
        pnl = t.quantity*net_per_unit(t.entry, exit_price, side, COST)
        # Uncapped hypothetical loss; margin exhaustion is a flag, not a liquidation fill.
        exhausted += int(-pnl >= t.margin)
        breaches += int(-pnl > equity*.01+1e-8)
        worst = max(worst,-pnl/equity)
        stops += int(stopped)
        trades += 1
        if equity+pnl <= 0:
            raise RuntimeError("nonpositive hypothetical equity")
        curve.append(equity+pnl)
    result = dict(metrics(curve), breaches=breaches, margin_exhaustion_flags=exhausted, stops=stops, trades=trades, worst_loss_pct=worst*100)
    if gap==0:
        control=replay(market,candidate,span,COST)
        for key in ("final_equity","max_drawdown_pct","trades","stops"):
            assert np.isclose(result[key],control[key]), key
    return result

def main():
    windows=windows_for(date(2026,12,10))
    market,coverage=load_market(Path(".v12-verified-archive"),windows["full"])
    assert coverage["normalized_ohlc_sha256"]=="6459f4e20b65c275fb6dd58b86b07703fe3ab7650272046747cbc5b2777a42fc"
    rows=[]
    for c in (BASELINE,LONG_ONLY,replace(BASELINE,signal="clearance_0.25"),replace(BASELINE,signal="clearance_0.40")):
        for name,bounds in windows.items():
            for gap in GAPS:
                row=dict(signal=c.signal,window=name,gap=gap,**run(market,c,window_slice(market,bounds),gap))
                rows.append(row)
                print(json.dumps(row,allow_nan=False),flush=True)
    Path("stop-gap-results.json").write_text(json.dumps(dict(rows=rows,coverage=coverage,limitations="Hypothetical adverse stop fills may exceed candle extremes; fixed funding; daily close drawdown only; no mark-price liquidation model; reused BTC sample; not eligible for live trading"),allow_nan=False,indent=2))
if __name__=="__main__":
    main()
