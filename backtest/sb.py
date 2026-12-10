"""SB video-inspired quantitative approximation; not an exact author strategy.
A: EMA + SB; B: A + confirmed support/resistance flip; C: B + trailing exit.
All thresholds fixed before running. No exchange credentials."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
OUT=Path("sb-output");OUT.mkdir(exist_ok=True)
def bars(a,n):
    return a.resample(f"{n}min",label="right",closed="left").agg({"o":"first","h":"max","l":"min","c":"last"})
def atr(a):
    tr=pd.concat([a.h-a.l,(a.h-a.c.shift()).abs(),(a.l-a.c.shift()).abs()],axis=1).max(axis=1)
    tr.iloc[0]=np.nan
    return data.wilder(tr)
def pivots(v,low):
    # A pivot at j becomes usable only after bar j+2 closes.
    z=np.zeros(len(v),dtype=bool)
    for j in range(2,len(v)-2):
        z[j]=all(v[j]<v[k] if low else v[j]>v[k] for k in (j-2,j-1,j+1,j+2))
    return z
def detect(a):
    q=bars(a,15);h=bars(a,60)
    qa=atr(q).to_numpy();ha=atr(h).to_numpy()
    e=[h.c.ewm(span=n,adjust=False).mean().to_numpy() for n in [21,55,144]]
    trend=np.where((e[0]>e[1])&(e[1]>e[2]),1,np.where((e[0]<e[1])&(e[1]<e[2]),-1,0))
    hv=h[["o","h","l","c"]].to_numpy();v=q[["o","h","l","c"]].to_numpy()
    pl=pivots(v[:,2],True);ph=pivots(v[:,1],False)
    hl=pivots(hv[:,2],True);hh=pivots(hv[:,1],False)
    hp_lo=np.flatnonzero(hl);hp_hi=np.flatnonzero(hh)
    lp=np.flatnonzero(pl);up=np.flatnonzero(ph)
    hs=h.index.searchsorted(q.index,side="right")-1
    out=[]
    for i in range(25,len(q)):
        t=q.index[i];k=hs[i];j=i-1
        if t<data.START or t>=data.END or k<144 or not np.isfinite(qa[j]) or qa[j]<=0:continue
        s=int(trend[k])
        if not s:continue
        o,hi,lo,c=v[j];co,ch,cl,cc=v[i]
        # Signal candle rejects an attempted break of a previously confirmed pivot.
        # Confirmation candle closes beyond signal candle extreme in trend direction.
        if s==1:
            if not (c>o and min(o,c)-lo>=abs(c-o)*.5 and cc>co and cc>hi):continue
            candidates=lp[(lp>=j-20)&(lp<=j-3)]
            extreme=lo
        else:
            if not (c<o and hi-max(o,c)>=abs(c-o)*.5 and cc<co and cc<lo):continue
            candidates=up[(up>=j-20)&(up<=j-3)]
            extreme=hi
        first=None
        for p in candidates[::-1]:
            old=v[p,2 if s==1 else 1]
            if abs(extreme-old)>.5*qa[j]:continue
            if not (extreme<=old and c>old if s==1 else extreme>=old and c<old):continue
            # Between tests price must have rebounded at least half ATR.
            mid=v[p+1:j,1 if s==1 else 2]
            if not len(mid) or (max(mid)-old if s==1 else old-min(mid))<.5*qa[j]:continue
            first=int(p);break
        if first is None:continue
        # Prior hourly pivots known before the entry signal; support/resistance flip
        # requires both types and >=3 distinct contacts in a +/-0.15 ATR zone.
        width=.15*ha[k]
        lows=hp_lo[(hp_lo>=k-119)&(hp_lo<=k-2)]
        highs=hp_hi[(hp_hi>=k-119)&(hp_hi<=k-2)]
        pts=[(int(p),float(hv[p,2]),1) for p in lows]+[(int(p),float(hv[p,1]),-1) for p in highs]
        zone=False
        for _,center,_ in pts:
            if abs(extreme-center)>width:continue
            hits=[(p,typ) for p,price,typ in pts if abs(price-center)<=width]
            if len({p for p,_ in hits})>=3 and len({typ for _,typ in hits})==2:
                zone=True;break
        stop=extreme-s*.05*qa[j]
        out.append(dict(time=t,side=s,stop=float(stop),atr=float(qa[j]),zone=zone,first=q.index[first],signal=q.index[j]))
    return out
def simulate(a,mark,funding,signals,variant):
    cash=1000.;fee=.0005;slip=.0002;pos=None;trades=[];daily=[];peak=cash;maxdd=0.
    chosen={x["time"]:x for x in signals if variant=="SB-A" or x["zone"]}
    arr=a[["o","h","l","c"]].to_numpy();mk=mark.c.to_numpy()
    fund=funding.to_dict();last=None
    for i,t in enumerate(a.index):
        if t<data.START:continue
        op,hi,lo,cl=arr[i];day=t.date()
        if pos and t in fund:
            if not np.isfinite(mk[i-1]):raise RuntimeError("missing settlement mark")
            val=-pos["s"]*pos["q"]*mk[i-1]*fund[t];cash+=val;pos["net"]+=val;pos["funding"]+=val
        sig=chosen.get(t)
        if pos is None and sig:
            s=sig["side"];en=op*(1+s*slip);st=sig["stop"];risk=s*(en-st)
            if risk>0 and en>0 and st>0:
                # Risk includes estimated entry/exit fees and adverse exit slippage.
                stopfill=st*(1-s*slip)
                loss=s*(en-stopfill)+fee*(en+stopfill)
                qty=min(cash*.01/loss,cash*5/en) if loss>0 else 0
                if qty>0:
                    cost=qty*en*fee;cash-=cost
                    pos=dict(s=s,en=en,st=st,r=risk,q=qty,net=-cost,funding=0.,start=t,initial_stop=st,best=en)
        if pos:
            p=pos;s=p["s"];target=p["en"]+s*2*p["r"];price=None;reason=None
            if lo<=p["st"] if s==1 else hi>=p["st"]:
                price=min(op,p["st"]) if s==1 else max(op,p["st"]);reason="stop"
            elif variant!="SB-C" and (hi>=target if s==1 else lo<=target):
                price=target;reason="2R"
            elif i==len(a)-1:
                price=cl;reason="end"
            if price is not None:
                fill=price*(1-s*slip);net=s*(fill-p["en"])*p["q"]-fee*fill*p["q"]
                cash+=net;p["net"]+=net
                trades.append(dict(entry_time=p["start"],exit_time=t,side=s,entry=p["en"],stop=p["initial_stop"],exit=fill,qty=p["q"],net=p["net"],funding=p["funding"],reason=reason));pos=None
            elif variant=="SB-C":
                # Once 2R is reached, trail by 1R from favorable extreme;
                # updated stop applies only to subsequent minutes.
                p["best"]=max(p["best"],hi) if s==1 else min(p["best"],lo)
                if s*(p["best"]-p["en"])>=2*p["r"]:
                    nxt=p["best"]-s*p["r"]
                    p["st"]=max(p["st"],nxt) if s==1 else min(p["st"],nxt)
        eq=cash+(pos["s"]*(cl-pos["en"])*pos["q"] if pos else 0.)
        peak=max(peak,eq);maxdd=max(maxdd,1-eq/peak)
        if last==day:daily[-1]=(t,eq)
        else:daily.append((t,eq));last=day
    tr=pd.DataFrame(trades,columns=["entry_time","exit_time","side","entry","stop","exit","qty","net","funding","reason"])
    eq=pd.DataFrame(daily,columns=["time","equity"]).set_index("time")
    rets=eq.equity.pct_change().dropna();gain=tr.net.clip(lower=0).sum();loss=-tr.net.clip(upper=0).sum()
    result=dict(strategy=variant,signals=len(chosen),trades=len(tr),long_trades=int((tr.side==1).sum()),short_trades=int((tr.side==-1).sum()),final_equity=cash,return_pct=(cash/1000-1)*100,max_drawdown_pct=maxdd*100,win_rate_pct=float((tr.net>0).mean()*100) if len(tr) else None,profit_factor=float(gain/loss) if loss else None,sharpe=float(rets.mean()/rets.std()*np.sqrt(365)) if rets.std()>0 else None,funding_net=float(tr.funding.sum()))
    for s,name in [(1,"long"),(-1,"short")]:
        x=tr[tr.side==s];result[name+"_win_pct"]=float((x.net>0).mean()*100) if len(x) else None
    tr.to_csv(OUT/(variant+"-trades.csv"),index=False);eq.to_csv(OUT/(variant+"-equity.csv"))
    return result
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
    sig=detect(a);pd.DataFrame(sig).to_csv(OUT/"signals.csv",index=False)
    print("Detected SB structures:",len(sig),"zone filtered:",sum(x["zone"] for x in sig),flush=True)
    results=[]
    for variant in ["SB-A","SB-B","SB-C"]:
        result=simulate(a,mark,f,sig,variant);results.append(result);print(json.dumps(result,allow_nan=False),flush=True)
    report={"label":"Video-inspired approximation; fixed thresholds; all three years in-sample; not exact author rules","start":str(data.START),"end_exclusive":str(data.END),"trade_minutes":len(a),"mark_coverage":float(mark.c.notna().mean()),"results":results}
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
