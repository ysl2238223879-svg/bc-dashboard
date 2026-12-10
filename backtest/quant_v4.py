"""Quant V4 exploratory regime study, all historical windows already studied.
No claim of independent out-of-sample performance."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
OUT=Path("quant-v4-output");OUT.mkdir(exist_ok=True)
def simulate(a,mark,funding,signals,variant,reward=2,min_dist=0,net_rr=0,cost_multiplier=1,risk_fraction=.01,trail=False,exit_times=None,adaptive=False):
    cash=1000.;fee=.0005*cost_multiplier;slip=.0002*cost_multiplier;pos=None;trades=[];daily=[];peak=cash;maxdd=0.
    exit_times=exit_times or {};loss_streak=0
    chosen={x["time"]:x for x in signals}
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
            if risk>0 and en>0 and st>0 and risk/en>=min_dist and risk<=3*sig['atr']:
                # Risk includes estimated entry/exit fees and adverse exit slippage.
                stopfill=st*(1-s*slip)
                loss=s*(en-stopfill)+fee*(en+stopfill)
                targetfill=(en+s*reward*risk)*(1-s*slip)
                gain=s*(targetfill-en)-fee*(en+targetfill)
                qty=min(cash*risk_fraction*(.5 if adaptive and loss_streak>=3 else 1)/loss,cash*5/en) if loss>0 and gain/loss>=net_rr else 0
                if qty>0:
                    cost=qty*en*fee;cash-=cost
                    pos=dict(s=s,en=en,st=st,r=risk,q=qty,net=-cost,funding=0.,start=t,initial_stop=st,best=en)
        if pos:
            p=pos;s=p["s"];target=p["en"]+s*reward*p["r"];price=None;reason=None
            if t in exit_times and exit_times[t]!=s:
                price=op;reason="regime-exit"
            elif lo<=p["st"] if s==1 else hi>=p["st"]:
                price=min(op,p["st"]) if s==1 else max(op,p["st"]);reason="stop"
            elif not trail and (hi>=target if s==1 else lo<=target):
                price=target;reason="target"
            elif i==len(a)-1:
                price=cl;reason="end"
            if price is not None:
                fill=price*(1-s*slip);net=s*(fill-p["en"])*p["q"]-fee*fill*p["q"]
                cash+=net;p["net"]+=net
                trades.append(dict(entry_time=p["start"],exit_time=t,side=s,entry=p["en"],stop=p["initial_stop"],exit=fill,qty=p["q"],net=p["net"],funding=p["funding"],reason=reason));loss_streak=loss_streak+1 if p["net"]<0 else 0;pos=None
            elif trail:
                p["best"]=max(p["best"],hi) if s==1 else min(p["best"],lo)
                if s*(p["best"]-p["en"])>=reward*p["r"]:
                    nxt=p["best"]-s*p["r"]
                    p["st"]=max(p["st"],nxt) if s==1 else min(p["st"],nxt)
        eq=cash+(pos["s"]*(cl-pos["en"])*pos["q"] if pos else 0.)
        peak=max(peak,eq);maxdd=max(maxdd,1-eq/peak)
        if last==day:daily[-1]=(t,eq)
        else:daily.append((t,eq));last=day
    tr=pd.DataFrame(trades,columns=["entry_time","exit_time","side","entry","stop","exit","qty","net","funding","reason"])
    eq=pd.DataFrame(daily,columns=["time","equity"]).set_index("time")
    rets=pd.concat([pd.Series([1000.]),eq.equity.reset_index(drop=True)],ignore_index=True).pct_change().dropna();gain=tr.net.clip(lower=0).sum();loss=-tr.net.clip(upper=0).sum()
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
    raw=data.load("metrics",daily=True)
    oi=pd.Series(pd.to_numeric(raw[2],errors="coerce").to_numpy(),index=pd.to_datetime(raw[0],utc=True,errors="coerce",format="mixed")).dropna()
    oi=oi[oi.index.notna()];oi=oi[~oi.index.duplicated(keep="last")].sort_index();oi=oi[oi>0]
    change=oi/oi.reindex(oi.index-pd.Timedelta(hours=1)).set_axis(oi.index)-1
    change.index+=pd.Timedelta(minutes=6)






    def agg(n):
        return a.resample(f"{n}min",label="right",closed="left").agg({"o":"first","h":"max","l":"min","c":"last","v":"sum","bv":"sum"})
    q=agg(60);four=agg(240);z=data.indicators(q);fz=data.indicators(four)
    delta=change.reindex(q.index,method="ffill",tolerance=pd.Timedelta(minutes=5))
    coverage=float(delta.loc[data.START:data.END].notna().mean())
    if coverage<.98:raise RuntimeError("OI coverage below 98%")
    trend=np.sign(fz.e20-fz.e50)
    align=trend.reindex(q.index,method="ffill")
    strength=fz.adx.reindex(q.index,method="ffill")
    slope=np.sign(fz.e20.diff(3)).reindex(q.index,method="ffill")
    # ATR relative to price, compared with past 90 days of completed hourly observations.
    vol=z.atr/q.c
    low=vol.shift().rolling(2160,min_periods=480).quantile(.10)
    high=vol.shift().rolling(2160,min_periods=480).quantile(.90)
    normal=(vol>=low)&(vol<=high)
    regime=pd.Series(np.where(strength<20,"range",np.where(align==1,"up","down")),index=q.index)
    regime=regime.mask(~normal,"vol-extreme")
    common=(delta>0)&(z.vr>=1.2)
    long=common&(z.cvd>0)&(q.c>z.hi)&(align==1)
    short=common&(z.cvd<0)&(q.c<z.lo)&(align==-1)
    side=pd.Series(np.where(long&~short,1,np.where(short&~long,-1,0)),index=q.index)
    configs=[
      ("control",pd.Series(True,index=q.index),False,False),
      ("adx20",strength>=20,False,False),
      ("adx25",strength>=25,False,False),
      ("slope",slope==side,False,False),
      ("normal-vol",normal,False,False),
      ("adx20-normal",(strength>=20)&normal,False,False),
      ("adx20-slope",(strength>=20)&(slope==side),False,False),
      ("regime-exit",pd.Series(True,index=q.index),True,False),
      ("adaptive-risk",pd.Series(True,index=q.index),False,True),
      ("combined",(strength>=20)&normal&(slope==side),True,True),
    ]
    exit_times={t:int(s) for t,s in trend.dropna().items()}
    def records(sides):
        out=[]
        for t,s in sides[sides!=0].items():
            if not data.START<=t<data.END:continue
            atr=float(z.at[t,"atr"])
            if not np.isfinite(atr) or atr<=0:continue
            out.append(dict(time=t,side=int(s),stop=float(q.at[t,"c"])-int(s)*2*atr,atr=atr))
        return out
    sigs={name:records(side.where(mask,0)) for name,mask,_,_ in configs}
    # Six consecutive half-years. Every fold starts flat at 1000.
    bounds=pd.date_range(data.START,data.END,freq="6MS")
    periods=[(str(i+1),bounds[i],bounds[i+1]) for i in range(len(bounds)-1)]
    results=[]
    def run(name,signals,period,exit=False,adaptive=False,cost=1):
        label,start,end=period;aa=a.loc[start:end-pd.Timedelta(minutes=1)]
        sel=[x for x in signals if start<=x["time"]<end]
        tag=name+"-"+label+("-stress" if cost>1 else "")
        r=simulate(aa,mark.reindex(aa.index),f,sel,tag,3,.003,1.5,cost,.01,False,exit_times if exit else None,adaptive)
        r.update(candidate=name,period=label,cost_multiplier=cost)
        results.append(r);print(json.dumps(r,allow_nan=False),flush=True)
        return r
    # Historical rolling evaluation: at each step pick using only preceding 12 months.
    # Researcher has already viewed these dates, so this is NOT genuinely unseen data.
    matrix={}
    for name,_,ex,ad in configs:
        matrix[name]=[run(name,sigs[name],p,ex,ad) for p in periods]
    walk=[]
    for i in range(2,len(periods)):
        prior=[]
        for name,_,ex,ad in configs:
            p=matrix[name][i-2:i]
            if sum(x["trades"] for x in p)<60 or any(x["return_pct"]<=0 or x["max_drawdown_pct"]>15 or (x["profit_factor"] or 0)<1.2 for x in p):continue
            prior.append((float(np.mean([x["sharpe"] or 0 for x in p])),name,ex,ad))
        if not prior:
            walk.append(dict(period=periods[i][0],selected=None,return_pct=0));continue
        _,name,ex,ad=max(prior,key=lambda x:x[0])
        actual=matrix[name][i]
        stress=run(name,sigs[name],periods[i],ex,ad,1.5)
        walk.append(dict(period=periods[i][0],selected=name,return_pct=actual["return_pct"],stress_return_pct=stress["return_pct"]))
    # Random timestamp control: within each half-year preserve signal count and direction count.
    # Sample from same 4h directional regime, not conditional on OI/CVD/breakout.
    rng=np.random.default_rng(20261210);random_results=[]
    full=("full",data.START,data.END)
    baseline=run("control",sigs["control"],full)
    for seed in range(30):
        random_side=pd.Series(0,index=q.index,dtype=int)
        for _,start,end in periods:
            for s in [1,-1]:
                count=int(((side==s)&(side.index>=start)&(side.index<end)).sum())
                pool=q.index[(q.index>=start)&(q.index<end)&(align==s)&z.atr.notna()]
                if count>len(pool):raise RuntimeError("random pool too small")
                chosen=rng.choice(len(pool),size=count,replace=False)
                random_side.loc[pool[chosen]]=s
        rr=run(f"random-{seed:02}",records(random_side),full)
        random_results.append(rr["return_pct"])
    # Circular block bootstrap of realized trade returns relative to pre-trade cash.
    tr=pd.read_csv(OUT/"control-full-trades.csv")
    net=tr.net.to_numpy();pre=1000+np.r_[0,np.cumsum(net)[:-1]]
    ret=net/pre
    boot=[]
    if len(ret):
        for _ in range(2000):
            starts=rng.integers(0,len(ret),size=int(np.ceil(len(ret)/10)))
            sample=ret[(starts[:,None]+np.arange(10)).ravel()[:len(ret)]%len(ret)]
            eq=np.r_[1,np.cumprod(1+sample)]
            boot.append([float((eq[-1]-1)*100),float((1-eq/np.maximum.accumulate(eq)).max()*100)])
    report=dict(label="Exploratory historical regime analysis; no untouched holdout; random signals match direction/regime counts not realized trades; bootstrap trade-close drawdown excludes intratrade risk",oi_coverage=coverage,periods=[dict(label=l,start=str(s),end=str(e)) for l,s,e in periods],walk=walk,walk_return_pct=float((np.prod([1+x["return_pct"]/100 for x in walk])-1)*100),random_median=float(np.median(random_results)),random_p05=float(np.quantile(random_results,.05)),random_p95=float(np.quantile(random_results,.95)),random_exceed_count=int(sum(x>=baseline["return_pct"] for x in random_results)),bootstrap_return_quantiles=np.quantile(np.asarray(boot)[:,0],[.05,.5,.95]).tolist() if boot else [],bootstrap_drawdown_quantiles=np.quantile(np.asarray(boot)[:,1],[.05,.5,.95]).tolist() if boot else [],results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_REGIME",json.dumps({k:v for k,v in report.items() if k!="results"},allow_nan=False),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
