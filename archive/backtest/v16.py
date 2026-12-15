"""V1.6 historical approximation; no exchange keys or trading actions."""
import io, json, zipfile, hashlib, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import requests

# Use three complete archive years, ending at the latest complete calendar month.
START=pd.Timestamp("2023-12-01",tz="UTC")
END=pd.Timestamp("2026-12-01",tz="UTC")
WARM=START-pd.Timedelta(days=40)
BASE="https://data.binance.vision/data/futures/um/"
OUT=Path("backtest-output"); OUT.mkdir(exist_ok=True)
CACHE=Path(".market-cache"); CACHE.mkdir(exist_ok=True)
manifest=[]
def archive(path):
    dest=CACHE/path.replace("/","_")
    for attempt in range(3):
        try:
            if not dest.exists():
                r=requests.get(BASE+path,timeout=45)
                if r.status_code==404: return None
                r.raise_for_status()
                cs=requests.get(BASE+path+".CHECKSUM",timeout=30)
                cs.raise_for_status()
                if hashlib.sha256(r.content).hexdigest()!=cs.text.split()[0]: raise ValueError("checksum")
                dest.write_bytes(r.content)
            with zipfile.ZipFile(dest) as z:
                name=next(x for x in z.namelist() if x.endswith(".csv"))
                return pd.read_csv(z.open(name),header=None,low_memory=False)
        except Exception as e:
            if attempt==2: print(path,str(e),flush=True);return None
            time.sleep(attempt+1)
def load(kind,interval=None,daily=False):
    dates=pd.date_range(WARM.floor("D") if daily else WARM.replace(day=1).floor("D"),END-pd.Timedelta(seconds=1),freq="D" if daily else "MS")
    paths=[]
    for d in dates:
        stamp=d.strftime("%Y-%m-%d" if daily else "%Y-%m")
        prefix="daily" if daily else "monthly"
        folder=f"{prefix}/{kind}/BTCUSDT"+(f"/{interval}" if interval else "")
        name="BTCUSDT-"+(interval+"-" if interval else kind+"-")+stamp+".zip"
        paths.append(folder+"/"+name)
    with ThreadPoolExecutor(max_workers=8) as ex:
        frames=list(ex.map(archive,paths))
    for p,f in zip(paths,frames):manifest.append({"path":p,"ok":f is not None})
    good=[f for f in frames if f is not None]
    if not good:raise RuntimeError("no data "+kind)
    return pd.concat(good,ignore_index=True)
def timestamp(x):
    n=pd.to_numeric(x,errors="coerce")
    return pd.to_datetime(n.where(n<1e14,n/1000),unit="ms",utc=True,errors="coerce")
def kline(raw,mark=False):
    a=pd.DataFrame({"t":timestamp(raw[0]),"o":pd.to_numeric(raw[1],errors="coerce"),"h":pd.to_numeric(raw[2],errors="coerce"),"l":pd.to_numeric(raw[3],errors="coerce"),"c":pd.to_numeric(raw[4],errors="coerce")})
    if not mark:
        a["v"]=pd.to_numeric(raw[5],errors="coerce")
        a["bv"]=pd.to_numeric(raw[9],errors="coerce")
    return a.dropna().drop_duplicates("t").set_index("t").sort_index().loc[WARM:END-pd.Timedelta(minutes=1)]
def combined(kind,mark=False):
    monthly=kline(load(kind,"1m"),mark)
    missing=monthly.index.to_series().groupby(monthly.index.normalize()).size().reindex(pd.date_range(WARM.floor("D"),END-pd.Timedelta(days=1),freq="D"),fill_value=0)
    missing=missing[missing<1440].index
    parts=[monthly]
    for day in missing:
        stamp=day.strftime("%Y-%m-%d")
        path=f"daily/{kind}/BTCUSDT/1m/BTCUSDT-1m-{stamp}.zip"
        f=archive(path);manifest.append({"path":path,"ok":f is not None})
        if f is not None:parts.append(kline(f,mark))
    a=pd.concat(parts).sort_index()
    return a[~a.index.duplicated(keep="last")]
def wilder(a,n=14):
    # exact SMA initialization followed by Wilder recursion.
    a=a.copy(); valid=np.flatnonzero(a.notna().to_numpy())
    if len(valid)<n:return a*np.nan
    k=valid[n-1];a.iloc[k]=a.iloc[valid[:n]].mean();a.iloc[:k]=np.nan
    return a.ewm(alpha=1/n,adjust=False).mean()
def indicators(a):
    c=a.c; d=c.diff(); g=wilder(d.clip(lower=0)); l=wilder((-d).clip(lower=0))
    rsi=100-100/(1+g/l);rsi=rsi.mask((g==0)&(l==0),50)
    ema20=c.ewm(span=20,adjust=False).mean();ema50=c.ewm(span=50,adjust=False).mean()
    mac=c.ewm(span=12,adjust=False).mean()-c.ewm(span=26,adjust=False).mean()
    hist=mac-mac.ewm(span=9,adjust=False).mean()
    tr=pd.concat([a.h-a.l,(a.h-c.shift()).abs(),(a.l-c.shift()).abs()],axis=1).max(axis=1);tr.iloc[0]=np.nan
    u=a.h.diff();v=-a.l.diff()
    p=wilder(u.where((u>v)&(u>0),0).where(u.notna()));m=wilder(v.where((v>u)&(v>0),0).where(v.notna()))
    dx=(100*(p-m).abs()/(p+m)).mask((p+m)==0,0)
    return pd.DataFrame({"score":np.sign(ema20-ema50)+np.sign(hist)+np.sign(rsi-50),"rsi":rsi,"hist":hist,"delta":hist.diff(),"adx":wilder(dx),"atr":wilder(tr),"e20":ema20,"e50":ema50,"cvd":(2*a.bv-a.v).rolling(20).sum(),"hi":a.h.shift().rolling(20).max(),"lo":a.l.shift().rolling(20).min(),"vr":a.v/a.v.shift().rolling(20).mean(),"h":a.h,"l":a.l,"c":c})
def main():
    a=combined("klines"); mark=combined("markPriceKlines",True)
    expected=pd.date_range(WARM,END-pd.Timedelta(minutes=1),freq="min")
    coverage={"expected_minutes":len(expected),"trade_minutes":len(a.index.intersection(expected)),"mark_minutes":len(mark.index.intersection(expected))}
    coverage["start_utc"]=START.isoformat()
    coverage["end_exclusive_utc"]=END.isoformat()
    coverage["missing_trade_sample"]=[str(t) for t in expected.difference(a.index)[:20]]
    coverage["missing_mark_sample"]=[str(t) for t in expected.difference(mark.index)[:20]]
    print("Kline coverage:",json.dumps(coverage),flush=True)
    (OUT/"coverage.json").write_text(json.dumps(coverage,indent=2))
    if coverage["trade_minutes"]!=len(expected):raise RuntimeError("Trade candle gaps: "+str(coverage))
    if coverage["mark_minutes"]/len(expected)<.999:raise RuntimeError("Mark coverage below 99.9%")
    a=a.reindex(expected)
    mark=mark.reindex(expected) # missing mark candles remain NaN; no signals there
    if not ((a.bv>=0)&(a.bv<=a.v)&(a.l>0)&(a.h>=a[["o","c"]].max(axis=1))&(a.l<=a[["o","c"]].min(axis=1))).all():raise RuntimeError("Invalid trade candle values")
    raw=load("metrics",daily=True)
    oi=pd.Series(pd.to_numeric(raw[2],errors="coerce").to_numpy(),index=pd.to_datetime(raw[0],utc=True,errors="coerce",format="mixed")).dropna()
    oi=oi[oi.index.notna()];oi=oi[~oi.index.duplicated(keep="last")].sort_index()
    # Binance metrics column 2 = sum_open_interest. Conservative one-minute publication lag.
    oi=oi[oi>0]; change=oi/oi.reindex(oi.index-pd.Timedelta(hours=1)).set_axis(oi.index)-1
    fundingraw=load("fundingRate")
    funding=pd.Series(pd.to_numeric(fundingraw[2],errors="coerce").to_numpy(),index=timestamp(fundingraw[0])).dropna()
    funding=funding[funding.index.notna()];funding.index=funding.index.round("min");funding=funding[~funding.index.duplicated(keep="last")].sort_index()
    # Daily funding settlement is not assumed to be zero when absent.
    intervals=funding.loc[START:END].index.to_series().diff().dropna()
    if len(intervals)==0 or intervals.max()>pd.Timedelta(hours=12) or funding.index.max()<END-pd.Timedelta(hours=12):raise RuntimeError("funding coverage incomplete")
    idx=a.index+pd.Timedelta(minutes=1)
    joined={}
    for n in [1,5,15,60,240]:
        bars=a.resample(f"{n}min",label="right",closed="left").agg({"o":"first","h":"max","l":"min","c":"last","v":"sum","bv":"sum"})
        counts=a.c.resample(f"{n}min",label="right",closed="left").count()
        bars=bars[counts==n]
        joined[n]=indicators(bars).reindex(idx,method="ffill",tolerance=pd.Timedelta(minutes=n))
    x,b,c,h,f=[joined[n] for n in [1,5,15,60,240]]
    oi.index+=pd.Timedelta(minutes=6);change.index+=pd.Timedelta(minutes=6) # conservative lag for archive timestamp convention changes
    o=change.reindex(idx,method="ffill",tolerance=pd.Timedelta(minutes=5))
    recent=oi.reindex(idx,method="ffill",tolerance=pd.Timedelta(minutes=5))
    coverage["oi_minutes"]=int(recent.loc[START:END-pd.Timedelta(minutes=1)].notna().sum())
    coverage["oi_expected"]=int(((idx>=START)&(idx<END)).sum())
    coverage["oi_fraction"]=coverage["oi_minutes"]/coverage["oi_expected"]
    coverage["oi_change_fraction"]=float(o.loc[START:END-pd.Timedelta(minutes=1)].notna().mean())
    print("OI coverage:",json.dumps(coverage),flush=True)
    (OUT/"coverage.json").write_text(json.dumps(coverage,indent=2))
    if min(coverage["oi_fraction"],coverage["oi_change_fraction"])<.98:raise RuntimeError("OI coverage below 98%: "+str(coverage))
    common=(c.adx>=25)&(b.vr>=1.3)&(o>0)&recent.notna()
    long=common&(c.e20>c.e50)&(h.score>=1)&(f.score>=0)&(b.score>=2)&b.rsi.between(50,70)&c.rsi.between(50,70)&(b.delta>0)&(b["hist"]>0)&(b.cvd>0)&(c.cvd>0)&(x.score>=0)&(b.c>b.hi)
    short=common&(c.e20<c.e50)&(h.score<=-1)&(f.score<=0)&(b.score<=-2)&b.rsi.between(30,50)&c.rsi.between(30,50)&(b.delta<0)&(b["hist"]<0)&(b.cvd<0)&(c.cvd<0)&(x.score<=0)&(b.c<b.lo)
    side=np.where(long,1,np.where(short,-1,0));entry=x.c.to_numpy();atr=b.atr.to_numpy();level=np.where(side==1,b.hi,b.lo)
    stop=np.where(side==1,np.minimum(b.l,b.hi)-.25*atr,np.maximum(b.h,b.lo)+.25*atr)
    risk=side*(entry-stop);tp2=entry+side*2.5*risk
    rr=(2.5*risk-.0005*(entry+tp2))/(risk+.0005*(entry+stop))
    mk=mark.c.to_numpy()
    mask=(side!=0)&(side*(entry-level)>=0)&(abs(entry-level)<=.75*atr)&(risk>0)&(risk<=2*atr)&(rr>=2)&(abs(mk-entry)<=.25*atr)&(side*(mk-level)>=0)&(idx>=START)&(idx<END)
    signals=np.flatnonzero(mask)
    # One open position; 50% at 1R, remaining 50% at 2.5R, unchanged stop.
    # Funding settled on remaining quantity; minute close mark as proxy.
    cash=1000.; trades=[];equity=[];pos=None;lastsignal=None;fee=.0005;slip=.0002
    ar=a[["o","h","l","c"]].to_numpy()
    funding_map=funding.to_dict()
    sigset=set(signals.tolist())
    for i,t in enumerate(a.index):
        if t<START:continue
        op,hi,lo,cl=ar[i]
        if pos:
            r=funding_map.get(t)
            if r is not None:
                if not np.isfinite(mk[i-1]):raise RuntimeError("Missing settlement mark at "+str(t))
                amount=-pos["s"]*pos["remain"]*mk[i-1]*r;cash+=amount;pos["net"]+=amount;pos["funding"]+=amount
        if pos is None and i>0 and i-1 in sigset:
            j=i-1;s=int(side[j]);key=(s,idx[j].floor("5min"))
            if key!=lastsignal:
                lastsignal=key;en=op*(1+s*slip);st=stop[j];r=s*(en-st)
                if r>0 and r<=2*atr[j] and abs(en-entry[j])<=.25*atr[j] and s*(en-level[j])>=0 and (2.5*r-.0007*(en+en+s*2.5*r))/(r+.0007*(en+st))>=2:
                    q=min(cash*.01/(r+.0014*en),cash*5/en)
                    if q>0:
                        cost=q*en*fee;cash-=cost
                        pos={"s":s,"entry":en,"stop":st,"t1":en+s*r,"t2":en+s*2.5*r,"q":q,"remain":q,"net":-cost,"funding":0.,"start":t,"partial":False}
        if pos:
            p=pos;s=p["s"]
            stophit=lo<=p["stop"] if s==1 else hi>=p["stop"]
            def exit_qty(q,price):
                nonlocal cash
                fill=price*(1-s*slip);net=s*(fill-p["entry"])*q-fee*fill*q
                cash+=net;p["net"]+=net;p["remain"]-=q
            reason=None
            if stophit:
                exit_qty(p["remain"],min(op,p["stop"]) if s==1 else max(op,p["stop"]));reason="stop"
            else:
                if not p["partial"] and (hi>=p["t1"] if s==1 else lo<=p["t1"]):
                    exit_qty(p["q"]/2,p["t1"]);p["partial"]=True
                if hi>=p["t2"] if s==1 else lo<=p["t2"]:
                    exit_qty(p["remain"],p["t2"]);reason="target2"
            if i==len(a)-1 and p["remain"]>0:exit_qty(p["remain"],cl);reason="end"
            if reason:
                trades.append({"entry_time":p["start"],"exit_time":t,"side":s,"net":p["net"],"funding":p["funding"],"reason":reason});pos=None
        equity.append((t,cash+(pos["s"]*(cl-pos["entry"])*pos["remain"] if pos else 0)))
    eq=pd.DataFrame(equity,columns=["time","equity"]).set_index("time")
    tr=pd.DataFrame(trades,columns=["entry_time","exit_time","side","net","funding","reason"])
    dd=eq.equity/eq.equity.cummax().clip(lower=1000)-1
    gains=tr.net[tr.net>0].sum();loss=-tr.net[tr.net<0].sum()
    daily=eq.equity.resample("D").last().pct_change().dropna()
    result={"label":"V1.6 historical approximation: continuous EMA, minute mark, 5m OI with 6m publication lag, next open; not exact live parity","coverage":coverage,"signals":int(mask.sum()),"trades":len(tr),"final_equity":cash,"return_pct":(cash/1000-1)*100,"max_drawdown_pct":float(-dd.min()*100),"win_rate_pct":float((tr.net>0).mean()*100) if len(tr) else None,"profit_factor":float(gains/loss) if loss else None,"sharpe":float(daily.mean()/daily.std()*np.sqrt(365)) if daily.std()>0 else None,"funding_net":float(tr.funding.sum()),"long_trades":int((tr.side==1).sum()),"short_trades":int((tr.side==-1).sum())}
    tr.to_csv(OUT/"trades.csv",index=False);eq.resample("D").last().to_csv(OUT/"equity_daily.csv")
    (OUT/"summary.json").write_text(json.dumps(result,indent=2,allow_nan=False))
    print(json.dumps(result,indent=2,allow_nan=False))
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(manifest,indent=2))
