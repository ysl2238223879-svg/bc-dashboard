"""Frozen cross-asset validation. No asset-specific tuning. Strict coverage, failures reported."""
import os,json,sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import v16 as data
import quant_v5 as engine
SYMBOL=sys.argv[1]
if SYMBOL not in ("BTCUSDT","ETHUSDT","SOLUSDT"):raise ValueError("unsupported symbol")
data.START=pd.Timestamp("2020-12-01",tz="UTC")
data.END=pd.Timestamp("2023-12-01",tz="UTC")
data.WARM=data.START-pd.Timedelta(days=40)
OUT=Path("quant-v7-output")/SYMBOL;OUT.mkdir(parents=True,exist_ok=True)
engine.OUT=OUT
# Reuse verified archive reader and checksum logic, substituting symbol only.
original_archive=data.archive
def symbol_archive(path):
    return original_archive(path.replace("BTCUSDT",SYMBOL))
data.archive=symbol_archive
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










    def agg(n):
        return a.resample(f"{n}min",label="right",closed="left").agg({"o":"first","h":"max","l":"min","c":"last","v":"sum","bv":"sum"})
    if not ((a.bv>=0)&(a.bv<=a.v)&(a.l>0)&(a.h>=a[["o","c"]].max(axis=1))&(a.l<=a[["o","c"]].min(axis=1))).all():raise RuntimeError("invalid candle values")
    q=agg(60);four=agg(240);z=data.indicators(q);fz=data.indicators(four)
    delta=change.reindex(q.index,method="ffill",tolerance=pd.Timedelta(minutes=5))
    coverage=float(delta.loc[data.START:data.END].notna().mean())
    if coverage<.98:raise RuntimeError("OI coverage below 98%")
    align=np.sign(fz.e20-fz.e50).reindex(q.index,method="ffill")
    common=(delta>0)&(z.vr>=1.2)
    long=common&(z.cvd>0)&(q.c>z.hi)&(align==1)
    short=common&(z.cvd<0)&(q.c<z.lo)&(align==-1)
    sides=pd.Series(np.where(long&~short,1,np.where(short&~long,-1,0)),index=q.index)
    signals=[]
    for t,s in sides[sides!=0].items():
        if not data.START<=t<data.END:continue
        atr=float(z.at[t,"atr"])
        if not np.isfinite(atr) or atr<=0:continue
        signals.append(dict(time=t,side=int(s),stop=float(q.at[t,"c"])-int(s)*2*atr,atr=atr))
    periods=[("full",data.START,data.END),("recent",pd.Timestamp("2022-12-01",tz="UTC"),data.END)]
    results=[]
    for name,hours in [("control",0),("time24",24)]:
        for label,start,end in periods:
            aa=a.loc[start:end-pd.Timedelta(minutes=1)]
            sel=[x for x in signals if start<=x["time"]<end]
            for cost in [1,1.5]:
                tag=name+"-"+label+("-stress" if cost>1 else "")
                r=engine.simulate(aa,mark.reindex(aa.index),f,sel,tag,3,.003,1.5,cost,.01,False,None,False,hours,None)
                r.update(symbol=SYMBOL,candidate=name,period=label,cost_multiplier=cost)
                results.append(r);print(json.dumps(r,allow_nan=False),flush=True)
    primary=next(x for x in results if x["candidate"]=="time24" and x["period"]=="full" and x["cost_multiplier"]==1)
    recent=next(x for x in results if x["candidate"]=="time24" and x["period"]=="recent" and x["cost_multiplier"]==1)
    stress=next(x for x in results if x["candidate"]=="time24" and x["period"]=="full" and x["cost_multiplier"]==1.5)
    passed=bool(primary["trades"]>=100 and primary["return_pct"]>0 and (primary["profit_factor"] or 0)>=1.3 and primary["max_drawdown_pct"]<=15 and recent["return_pct"]>0 and stress["return_pct"]>0)
    report=dict(symbol=SYMBOL,oi_coverage=coverage,passed=passed,results=results,label="Frozen V6 rules on earlier historical interval; no asset-specific tuning; no liquidation simulation")
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_ASSET",json.dumps(report,allow_nan=False),flush=True)
if __name__=="__main__":
    try:main()
    except Exception as e:
        (OUT/"error.json").write_text(json.dumps(dict(symbol=SYMBOL,error=str(e))))
        raise
    finally:
        (OUT/"manifest.json").write_text(json.dumps([dict(x,path=x["path"].replace("BTCUSDT",SYMBOL)) for x in data.manifest],indent=2))
