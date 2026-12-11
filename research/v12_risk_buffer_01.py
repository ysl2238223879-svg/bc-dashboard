"""Fixed 1% stop-fill buffer vs zero; hypothetical daily replay, not liquidation."""
import json
from pathlib import Path
from datetime import date
from dataclasses import replace
from math import nextafter
from research.quant_v12 import BASELINE, LONG_ONLY, load_market, windows_for, window_slice
from research.quant_v12_sim import size_trade, net_per_unit, metrics
from research.v12_stop_gap_01 import COST, run as control

def run(market,c,span,buffer,gap):
    curve=[1000.]
    breaches=flags=trades=stops=0
    worst=0.
    for (op,hi,lo,close),atr,side in zip(market.ohlc[span],market.atr_fraction[span],market.signals[c.signal][span]):
        e=curve[-1]
        if not side:
            curve.append(e)
            continue
        d=min(.06,max(.01,atr*c.stop_atr))
        t=size_trade(e,op,side,d,c.leverage,COST,c.reward_risk)
        target=op*(1+side*d*c.reward_risk)
        stress=t.stop*(1-side*buffer)
        loss=-net_per_unit(t.entry,stress,side,COST)
        mark=max(t.entry,op,t.stop,target,stress)
        q=nextafter(min(t.quantity,e*.01/loss,e*.1/(t.entry/c.leverage+.1*loss),e/(mark+loss)),0.)
        assert q*loss<=e*.01+1e-8
        assert q*t.entry/c.leverage<=.1*(e-q*loss)+1e-8
        assert q*mark<=e-q*loss+1e-8
        stopped=side*((lo if side==1 else hi)-t.stop)<=0
        reached=side*((hi if side==1 else lo)-target)>=0
        exit_price=t.stop*(1-side*gap) if stopped else target if reached else close
        pnl=q*net_per_unit(t.entry,exit_price,side,COST)
        breaches+=int(-pnl>e*.01+1e-8)
        flags+=int(-pnl>=q*t.entry/c.leverage)
        worst=max(worst,-pnl/e)
        trades+=1
        stops+=int(stopped)
        assert e+pnl>0
        curve.append(e+pnl)
    result=dict(metrics(curve),breaches=breaches,margin_exhaustion_flags=flags,trades=trades,stops=stops,worst_loss_pct=worst*100)
    if buffer==0:
        old=control(market,c,span,gap)
        for key in ("final_equity","max_drawdown_pct","trades","stops","breaches"):
            assert abs(result[key]-old[key])<1e-7,key
    if gap<=buffer:
        assert breaches==0
    return result

def main():
    windows=windows_for(date(2026,12,10))
    market,coverage=load_market(Path(".v12-verified-archive"),windows["full"])
    assert coverage["normalized_ohlc_sha256"]=="6459f4e20b65c275fb6dd58b86b07703fe3ab7650272046747cbc5b2777a42fc"
    rows=[]
    for c in (BASELINE,LONG_ONLY,replace(BASELINE,signal="clearance_0.25"),replace(BASELINE,signal="clearance_0.40")):
        for name,bounds in windows.items():
            for buffer in (0.,.01):
                for gap in (0.,.01,.05):
                    row=dict(signal=c.signal,window=name,buffer=buffer,gap=gap,**run(market,c,window_slice(market,bounds),buffer,gap))
                    rows.append(row)
                    print(json.dumps(row,allow_nan=False),flush=True)
    Path("risk-buffer-results.json").write_text(json.dumps(dict(rows=rows,coverage=coverage,limitations="Reused BTC sample; fixed funding; hypothetical stop fills; no mark-price liquidation; daily drawdown only; not live eligible"),allow_nan=False,indent=2))
if __name__=="__main__":
    main()
