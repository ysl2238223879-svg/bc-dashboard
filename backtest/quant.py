"""Q01-Q09 independent implementations of common strategy families.
No third-party strategy copied; no live trades. Predeclared 15m/1h comparison.
Historical temporal holdout is not prospective validation."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
import sb_v2 as engine
OUT=Path("quant-output");OUT.mkdir(exist_ok=True)
engine.OUT=OUT

def cross_up(a,b):
    return (a>b)&(a.shift(1)<=b.shift(1))
def cross_dn(a,b):
    return (a<b)&(a.shift(1)>=b.shift(1))
def supertrend(q,atr):
    mid=(q.h+q.l)/2
    up=(mid+3*atr).to_numpy();lo=(mid-3*atr).to_numpy();c=q.c.to_numpy()
    trend=np.zeros(len(q),dtype=int)
    for i in range(1,len(q)):
        if not np.isfinite(up[i]):continue
        if not np.isfinite(up[i-1]):
            trend[i]=1 if c[i]>=mid.iloc[i] else -1
            continue
        if not (up[i]<up[i-1] or c[i-1]>up[i-1]):up[i]=up[i-1]
        if not (lo[i]>lo[i-1] or c[i-1]<lo[i-1]):lo[i]=lo[i-1]
        prev=trend[i-1]
        trend[i]=1 if prev<=0 and c[i]>up[i] else -1 if prev>=0 and c[i]<lo[i] else prev
    return pd.Series(trend,index=q.index)
def signals(a,change,n):
    q=a.resample(f"{n}min",label="right",closed="left").agg({"o":"first","h":"max","l":"min","c":"last","v":"sum","bv":"sum"})
    z=data.indicators(q);c=q.c;atr=z.atr
    e20=z.e20;e50=z.e50;adx=z.adx;rs=z.rsi;hist=z["hist"]
    up=z.hi;lo=z.lo
    mid=c.rolling(20).mean();sd=c.rolling(20).std(ddof=0)
    bbup=mid+2*sd;bblo=mid-2*sd
    sq=(bbup<e20+1.5*atr)&(bblo>e20-1.5*atr)
    release=sq.shift(1,fill_value=False)&~sq
    st=supertrend(q,atr)
    day=(q.index-pd.Timedelta(n,unit="min")).floor("D")
    vwap=((q.h+q.l+c)/3*q.v).groupby(day).cumsum()/q.v.groupby(day).cumsum()
    vwap=vwap.where(q.v.groupby(day).cumsum()>0)
    delta=change.reindex(q.index,method="ffill",tolerance=pd.Timedelta(minutes=5))
    cvd=z.cvd
    trendup=(e20>e50)&(adx>=20);trenddn=(e20<e50)&(adx>=20)
    specs={
     "Q01-Donchian":(cross_up(c,up),cross_dn(c,lo)),
     "Q02-Supertrend":((st==1)&(st.shift()==-1),(st==-1)&(st.shift()==1)),
     "Q03-EMA-pullback":(trendup&(q.l<=e20)&(c>e20)&(c>q.o),trenddn&(q.h>=e20)&(c<e20)&(c<q.o)),
     "Q04-MACD-ADX":(trendup&(hist>0)&(hist.shift()<=0),trenddn&(hist<0)&(hist.shift()>=0)),
     "Q05-BOLL-RSI":((adx<20)&(q.l<bblo)&(c>bblo)&(rs<35),(adx<20)&(q.h>bbup)&(c<bbup)&(rs>65)),
     "Q06-Squeeze":(release&(c>bbup)&(c>q.o),release&(c<bblo)&(c<q.o)),
     "Q07-VWAP":((adx<20)&(q.l<vwap-atr)&(c>vwap-atr)&(c<vwap),(adx<20)&(q.h>vwap+atr)&(c<vwap+atr)&(c>vwap)),
     "Q08-OI-CVD":((delta>0)&(cvd>0)&(c>up)&(z.vr>=1.2),(delta>0)&(cvd<0)&(c<lo)&(z.vr>=1.2)),
     "Q09-Sweep":((q.l<lo)&(c>lo)&(c>q.o),(q.h>up)&(c<up)&(c<q.o)),
    }
    out={}
    for name,(long,short) in specs.items():
        ss=np.where(long&~short,1,np.where(short&~long,-1,0))
        records=[]
        for i in np.flatnonzero(ss):
            t=q.index[i]
            if not data.START<=t<data.END or not np.isfinite(atr.iloc[i]) or atr.iloc[i]<=0:continue
            side=int(ss[i]);price=float(c.iloc[i])
            # Same fixed ATR stop across candidates, measured from closed signal.
            stop=price-side*1.5*float(atr.iloc[i])
            records.append(dict(time=t,side=side,stop=stop,atr=float(atr.iloc[i])))
        out[name+f"-{n}m"]=records
    return out
def main():
    a=data.combined("klines");mark=data.combined("markPriceKlines",True)
    idx=pd.date_range(data.WARM,data.END-pd.Timedelta(minutes=1),freq="min")
    if not a.index.equals(idx):raise RuntimeError("trade candle gaps")
    mark=mark.reindex(idx)
    if mark.c.notna().mean()<.999:raise RuntimeError("mark coverage low")
    raw=data.load("fundingRate")
    f=pd.Series(pd.to_numeric(raw[2],errors="coerce").to_numpy(),index=data.timestamp(raw[0])).dropna()
    f=f[f.index.notna()];f.index=f.index.round("min");f=f[~f.index.duplicated(keep="last")].sort_index()
    ff=f.loc[data.START:data.END]
    if len(ff)<2 or ff.index[0]-data.START>pd.Timedelta(hours=12) or data.END-ff.index[-1]>pd.Timedelta(hours=12) or ff.index.to_series().diff().max()>pd.Timedelta(hours=12):raise RuntimeError("funding coverage incomplete")
    raw=data.load("metrics",daily=True)
    oi=pd.Series(pd.to_numeric(raw[2],errors="coerce").to_numpy(),index=pd.to_datetime(raw[0],utc=True,errors="coerce",format="mixed")).dropna()
    oi=oi[oi.index.notna()];oi=oi[~oi.index.duplicated(keep="last")].sort_index();oi=oi[oi>0]
    change=oi/oi.reindex(oi.index-pd.Timedelta(hours=1)).set_axis(oi.index)-1
    change.index+=pd.Timedelta(minutes=6)
    signalsets={}
    for n in [15,60]:signalsets.update(signals(a,change,n))
    periods=[("train",data.START,pd.Timestamp("2025-06-01",tz="UTC")),("validation",pd.Timestamp("2025-06-01",tz="UTC"),pd.Timestamp("2025-12-01",tz="UTC")),("holdout",pd.Timestamp("2025-12-01",tz="UTC"),data.END)]
    # 18 predeclared candidates; identical 2R gross target, >=0.3% stop, >=1.5 net R.
    results=[]
    def run(name,period,cost=1):
        label,start,end=period
        sel=[x for x in signalsets[name] if start<=x["time"]<end]
        aa=a.loc[start:end-pd.Timedelta(minutes=1)];mm=mark.reindex(aa.index)
        r=engine.simulate(aa,mm,f,sel,name+"-"+label+("-stress" if cost>1 else ""),2,.003,1.5,cost)
        r.update(candidate=name,period=label,cost_multiplier=cost)
        results.append(r);print(json.dumps(r,allow_nan=False),flush=True)
        return r
    train={name:run(name,periods[0]) for name in signalsets}
    def eligible(r,min_trades,pf):
        return r["trades"]>=min_trades and r["return_pct"]>0 and (r["profit_factor"] or 0)>=pf and r["max_drawdown_pct"]<=15
    passed=[name for name,r in train.items() if eligible(r,100,1.3)]
    top=sorted(passed,key=lambda name:train[name]["sharpe"] or -999,reverse=True)[:5]
    valid={}
    for name in top:
        r=run(name,periods[1])
        if eligible(r,30,1.2):valid[name]=r
    selected=max(valid,key=lambda name:valid[name]["sharpe"] or -999) if valid else None
    if selected:
        run(selected,periods[2]);run(selected,periods[2],1.5)
    report=dict(label="Common strategy family approximations; historical split; no prospective validation",train_pass=passed,validation_tested=top,selected=selected,results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_SELECTION",json.dumps({"train_pass":passed,"validation_tested":top,"selected":selected}),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
