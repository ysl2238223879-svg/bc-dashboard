"""V8 shared-cash, unlevered long-only spot-style portfolio research on futures OHLC.
No OI required for simple price strategies. Futures price is a proxy for spot.
Daily close signals, next daily open execution; no intraday stops, no funding in spot proxy.
All historical intervals exploratory; no independent validation claim."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
OUT=Path("quant-v8-output");OUT.mkdir(exist_ok=True)
SYMS=["BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","DOGEUSDT"]
data.START=pd.Timestamp("2020-12-01",tz="UTC")
data.END=pd.Timestamp("2026-12-01",tz="UTC")
data.WARM=data.START-pd.Timedelta(days=100)
def load(symbol):
    original=data.archive
    data.archive=lambda p:original(p.replace("BTCUSDT",symbol))
    try:
        raw=data.load("klines","1d")
        a=data.kline(raw)
        idx=pd.date_range(data.WARM,data.END-pd.Timedelta(days=1),freq="D")
        a=a.reindex(idx)
        if a[["o","h","l","c","v"]].isna().any().any():raise RuntimeError("daily candle gaps "+symbol)
        if not ((a.l>0)&(a.h>=a[["o","c"]].max(axis=1))&(a.l<=a[["o","c"]].min(axis=1))&(a.v>=0)).all():raise RuntimeError("invalid daily candles "+symbol)
        return a
    finally:
        data.archive=original
def main():
    frames={s:load(s) for s in SYMS}
    c=pd.DataFrame({s:a.c for s,a in frames.items()})
    o=pd.DataFrame({s:a.o for s,a in frames.items()})
    hi=pd.DataFrame({s:a.h for s,a in frames.items()})
    lo=pd.DataFrame({s:a.l for s,a in frames.items()})
    ma=c.rolling(50).mean();longma=c.rolling(100).mean()
    vol=c.pct_change().rolling(30).std()
    momentum=c.pct_change(60)
    trend=(c>longma).astype(float)
    # Stateful Donchian: enter above past 55d high, exit below past 20d low.
    entry=c>hi.shift().rolling(55).max();exit=c<lo.shift().rolling(20).min()
    don=pd.DataFrame(np.nan,index=c.index,columns=c.columns).mask(entry,1.).mask(exit,0.).ffill().fillna(0.)
    # Mean reversion only above 100-day average; buy RSI<30, exit RSI>55 or trend fails.
    rsi=pd.DataFrame({s:data.indicators(a).rsi for s,a in frames.items()})
    mr=pd.DataFrame(np.nan,index=c.index,columns=c.columns).mask((rsi<30)&(c>longma),1.).mask((rsi>55)|(c<=longma),0.).ffill().fillna(0.)
    rank=momentum.rank(axis=1,ascending=False,method="first")
    relative=((rank<=2)&(momentum>0)&(c>longma)).astype(float)
    def equal(active,slots=5):return active/slots
    # Risk-parity weights normalized across all assets before gating; cap each at 35%.
    inv=1/vol.replace(0,np.nan);risk=inv.div(inv.sum(axis=1),axis=0).clip(upper=.35).fillna(0.)
    weights={"buy-hold":pd.DataFrame(.2,index=c.index,columns=c.columns),
             "sma100":equal(trend),"donchian":equal(don),"mean-reversion":equal(mr),
             "relative-strength":equal(relative,2),"risk-trend":risk*trend,
             "ensemble":(equal(trend)+equal(don)+equal(mr)+equal(relative,2))/4}
    periods=[("early",pd.Timestamp("2020-12-01",tz="UTC"),pd.Timestamp("2023-12-01",tz="UTC")),
             ("late",pd.Timestamp("2023-12-01",tz="UTC"),data.END),
             ("full",data.START,data.END)]
    results=[]
    for name,w in weights.items():
        # Weekly scheduled target updates reduce turnover; signals only from prior close.
        # Buy-hold buys once, no rebalancing. Others rebalance Monday UTC.
        target=w.shift().fillna(0.)
        for label,start,end in periods:
            ix=c.index[(c.index>=start)&(c.index<end)]
            for mult in [1,1.5]:
                fee=.0007*mult;cash=1000.;qty=np.zeros(len(SYMS));peak=1000.;dd=0.;curve=[];turnover=0.;orders=0;exposure=[]
                for k,t in enumerate(ix):
                    p=o.loc[t].to_numpy();cl=c.loc[t].to_numpy();eq=cash+np.dot(qty,p)
                    if k==0 or (name!="buy-hold" and t.weekday()==0):
                        desired=target.loc[t].to_numpy()*eq
                        # sell first; costs paid from shared cash, never borrow.
                        sell=np.maximum(qty-desired/p,0.)
                        gross=float(np.dot(sell,p));cash+=gross*(1-fee);qty-=sell;turnover+=gross;orders+=int((sell>1e-12).sum())
                        buy=np.maximum(desired/p-qty,0.)
                        need=float(np.dot(buy,p))*(1+fee)
                        if need>cash and need>0:buy*=max(cash,0)/need
                        gross=float(np.dot(buy,p));cash-=gross*(1+fee);qty+=buy;turnover+=gross;orders+=int((buy>1e-12).sum())
                        if cash< -1e-7:raise RuntimeError("cash constraint")
                    eq=cash+np.dot(qty,cl)
                    if k==len(ix)-1:
                        gross=float(np.dot(qty,cl));cash+=gross*(1-fee);turnover+=gross;orders+=int((qty>1e-12).sum());qty[:]=0;eq=cash
                    peak=max(peak,eq);dd=max(dd,1-eq/peak);curve.append(eq);exposure.append(float(np.dot(qty,cl)/eq))
                ret=pd.Series([1000]+curve).pct_change().dropna()
                r=dict(strategy=name,period=label,cost_multiplier=mult,return_pct=float((curve[-1]/1000-1)*100),max_drawdown_pct=float(dd*100),sharpe=float(ret.mean()/ret.std()*np.sqrt(365)) if ret.std()>0 else None,orders=orders,turnover_usdt=turnover,mean_exposure_pct=float(np.mean(exposure)*100),final_equity=float(curve[-1]))
                results.append(r);print(json.dumps(r,allow_nan=False),flush=True)
                pd.DataFrame({"equity":curve},index=ix).to_csv(OUT/f"{name}-{label}-{mult}.csv")
    report=dict(label="Shared cash daily unlevered long-only futures price proxy, weekly rebalance, no funding or spot execution verification; historical exploratory; daily-close drawdown only",symbols=SYMS,results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_PORTFOLIO",json.dumps(report,allow_nan=False),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
