"""Quant V2: fixed local sensitivity tests for Q04/Q08. Historical holdout only."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
import sb_v2 as engine
OUT=Path("quant-v2-output");OUT.mkdir(exist_ok=True)
engine.OUT=OUT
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


    q=a.resample("60min",label="right",closed="left").agg({"o":"first","h":"max","l":"min","c":"last","v":"sum","bv":"sum"})
    z=data.indicators(q);c=q.c;hist=z["hist"]
    delta=change.reindex(q.index,method="ffill",tolerance=pd.Timedelta(minutes=5))
    print("Hourly OI coverage",float(delta.loc[data.START:data.END].notna().mean()),flush=True)
    four=a.c.resample("240min",label="right",closed="left").last()
    ftrend=np.sign(four.ewm(span=20,adjust=False).mean()-four.ewm(span=50,adjust=False).mean()).reindex(q.index,method="ffill")
    # One-factor sensitivity rather than exhaustive combinatorial search.
    configs=[]
    def add(name,family,oi=0,cvd=20,vol=1.2,adx=20,stop=1.5,reward=2,align=False):
        configs.append(dict(name=name,family=family,oi=oi,cvd=cvd,vol=vol,adx=adx,stop=stop,reward=reward,align=align))
    add("flow-base","flow")
    for threshold in [.001,.003,.005,.01]:add("flow-oi-"+str(threshold),"flow",oi=threshold)
    for window in [5,10,40]:add("flow-cvd-"+str(window),"flow",cvd=window)
    for volume in [1,1.5,2]:add("flow-volume-"+str(volume),"flow",vol=volume)
    add("flow-4h","flow",align=True)
    add("macd-base","macd")
    for threshold in [18,25,30]:add("macd-adx-"+str(threshold),"macd",adx=threshold)
    add("macd-4h","macd",align=True)
    for family in ["flow","macd"]:
        for stop,reward in [(1,2),(2,2),(2.5,2),(1.5,1.5),(1.5,2.5),(1.5,3),(2,3)]:
            add(f"{family}-exit-{stop}-{reward}",family,stop=stop,reward=reward)
    signalsets={}
    for cfg in configs:
        if cfg["family"]=="flow":
            cvd=(2*q.bv-q.v).rolling(cfg["cvd"]).sum()
            common=(delta>cfg["oi"])&(z.vr>=cfg["vol"])
            long=common&(cvd>0)&(c>z.hi);short=common&(cvd<0)&(c<z.lo)
        else:
            long=(z.e20>z.e50)&(z.adx>=cfg["adx"])&(hist>0)&(hist.shift()<=0)
            short=(z.e20<z.e50)&(z.adx>=cfg["adx"])&(hist<0)&(hist.shift()>=0)
        if cfg["align"]:long=long&(ftrend==1);short=short&(ftrend==-1)
        ss=np.where(long&~short,1,np.where(short&~long,-1,0))
        records=[]
        for i in np.flatnonzero(ss):
            t=q.index[i];atr=float(z.atr.iloc[i]);side=int(ss[i])
            if not data.START<=t<data.END or not np.isfinite(atr) or atr<=0:continue
            records.append(dict(time=t,side=side,stop=float(c.iloc[i])-side*cfg["stop"]*atr,atr=atr))
        signalsets[cfg["name"]]=records
    periods=[("train",data.START,pd.Timestamp("2025-06-01",tz="UTC")),("validation",pd.Timestamp("2025-06-01",tz="UTC"),pd.Timestamp("2025-12-01",tz="UTC")),("holdout",pd.Timestamp("2025-12-01",tz="UTC"),data.END)]
    results=[]
    def run(cfg,period,cost=1,risk=.01):
        name=cfg["name"];label,start,end=period
        sel=[x for x in signalsets[name] if start<=x["time"]<end]
        aa=a.loc[start:end-pd.Timedelta(minutes=1)];mm=mark.reindex(aa.index)
        # Retain 0.3% minimum stop; net-R threshold 1.5 (1.5R gross
        # exit candidate uses 1.0 instead, explicitly marked).
        netrr=1 if cfg["reward"]==1.5 else 1.5
        r=engine.simulate(aa,mm,f,sel,name+"-"+label+("-stress" if cost>1 else ""),cfg["reward"],.003,netrr,cost)
        r.update(candidate=name,period=label,cost_multiplier=cost,config=cfg,min_net_rr=netrr)
        results.append(r);print(json.dumps(r,allow_nan=False),flush=True)
        return r
    train={cfg["name"]:run(cfg,periods[0]) for cfg in configs}
    def passed(r,n,pf):
        return r["trades"]>=n and r["return_pct"]>0 and (r["profit_factor"] or 0)>=pf and r["max_drawdown_pct"]<=15
    eligible=[cfg for cfg in configs if passed(train[cfg["name"]],100,1.3)]
    top=sorted(eligible,key=lambda cfg:train[cfg["name"]]["sharpe"] or -999,reverse=True)[:5]
    valid=[]
    for cfg in top:
        r=run(cfg,periods[1])
        if passed(r,30,1.2):valid.append((cfg,r))
    selected=max(valid,key=lambda x:x[1]["sharpe"] or -999)[0] if valid else None
    if selected:
        run(selected,periods[2]);run(selected,periods[2],1.5)
    report=dict(label="Quant V2 local sensitivity; previously studied history, not prospective validation",candidate_count=len(configs),train_pass=[c["name"] for c in eligible],validation_tested=[c["name"] for c in top],selected=selected["name"] if selected else None,results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_SELECTION",json.dumps({k:v for k,v in report.items() if k!="results"}),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
