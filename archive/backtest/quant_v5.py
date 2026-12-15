"""Quant V5 exploratory factor attribution and fixed rule tests. No untouched holdout."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
OUT=Path("quant-v5-output");OUT.mkdir(exist_ok=True)
def simulate(a,mark,funding,signals,variant,reward=2,min_dist=0,net_rr=0,cost_multiplier=1,risk_fraction=.01,trail=False,exit_times=None,adaptive=False,max_hours=0,flow_exit=None):
    cash=1000.;fee=.0005*cost_multiplier;slip=.0002*cost_multiplier;pos=None;trades=[];daily=[];peak=cash;maxdd=0.
    exit_times=exit_times or {};flow_exit=flow_exit or {};loss_streak=0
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
            if (max_hours and t-p["start"]>=pd.Timedelta(hours=max_hours)) or (t>p["start"] and t in flow_exit and flow_exit[t]==-s):
                price=op;reason="time-or-flow-exit"
            elif t in exit_times and exit_times[t]!=s:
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
    align=np.sign(fz.e20-fz.e50).reindex(q.index,method="ffill")
    # Funding is known only after settlement; delay one minute and expire after 12h.
    known=f.copy();known.index+=pd.Timedelta(minutes=1)
    rate=known.reindex(q.index,method="ffill",tolerance=pd.Timedelta(hours=12))
    price=q.c.pct_change();flow=(2*q.bv-q.v)/q.v.replace(0,np.nan)
    cvd=(2*q.bv-q.v).rolling(20).sum()
    body=(q.c-q.o).abs()/(q.h-q.l).replace(0,np.nan)
    vol=z.atr/q.c
    low=vol.shift().rolling(2160,min_periods=480).quantile(.10)
    high=vol.shift().rolling(2160,min_periods=480).quantile(.90)
    breakout=pd.Series(np.where(q.c>z.hi,1,np.where(q.c<z.lo,-1,0)),index=q.index)
    baseline=breakout.where((delta>0)&(breakout*cvd>0)&(z.vr>=1.2)&(breakout==align),0)
    # Predeclared directional event masks. Not exhaustive; no fitted thresholds.
    masks={
      "oi-up-price-up":(delta>0)&(price>0),
      "oi-up-price-down":(delta>0)&(price<0),
      "oi-down-price-up":(delta<0)&(price>0),
      "oi-down-price-down":(delta<0)&(price<0),
      "cvd-bull-div":(q.c<q.c.shift(5))&(cvd>cvd.shift(5)),
      "cvd-bear-div":(q.c>q.c.shift(5))&(cvd<cvd.shift(5)),
      "funding-positive":rate>.0003,
      "funding-negative":rate<-.0001,
      "breakout-long":breakout==1,
      "breakout-short":breakout==-1,
      "quality-long":(baseline==1)&(body>=.6)&(flow>0),
      "quality-short":(baseline==-1)&(body>=.6)&(flow<0),
      "baseline-long":baseline==1,
      "baseline-short":baseline==-1,
      "vol-compression":vol<low,
      "vol-expansion":vol>high,
    }
    bounds=pd.date_range(data.START,data.END,freq="6MS")
    periods=[(str(i+1),bounds[i],bounds[i+1]) for i in range(len(bounds)-1)]
    # Next-minute open to next open at 1/4/12/24 hours; gross directional returns,
    # funding excluded here, included in strategy simulation. Overlap allowed.
    op=a.o.reindex(q.index)
    studies=[]
    for label,start,end in periods:
        for horizon in [1,4,12,24]:
            future=op.shift(-horizon)
            ret=(future/op-1)*100
            valid=(q.index>=start)&(q.index+pd.Timedelta(hours=horizon)<end)&ret.notna()
            ref=ret[valid]
            for name,mask in masks.items():
                sample=ret[valid&mask.fillna(False)]
                studies.append(dict(period=label,horizon=horizon,factor=name,n=int(len(sample)),mean_pct=float(sample.mean()) if len(sample) else None,median_pct=float(sample.median()) if len(sample) else None,up_pct=float((sample>0).mean()*100) if len(sample) else None,excess_mean_pct=float(sample.mean()-ref.mean()) if len(sample) else None))
    pd.DataFrame(studies).to_csv(OUT/"factor-events.csv",index=False)
    # Rank IC uses Spearman correlation; no inference from overlapping samples.
    feats={"oi_change":delta,"hour_return":price,"taker_imbalance":flow,"cvd_normalized":cvd/q.v.rolling(20).sum(),"funding":rate,"body":body,"volume_ratio":z.vr,"atr_relative":vol}
    ic=[]
    for label,start,end in periods:
        for horizon in [1,4,12,24]:
            ret=op.shift(-horizon)/op-1
            valid=(q.index>=start)&(q.index+pd.Timedelta(hours=horizon)<end)
            for name,x in feats.items():
                frame=pd.concat([x,ret],axis=1).loc[valid].dropna()
                value=frame.iloc[:,0].corr(frame.iloc[:,1],method="spearman") if len(frame)>2 else np.nan
                ic.append(dict(period=label,horizon=horizon,factor=name,n=len(frame),ic=float(value) if np.isfinite(value) else None))
    pd.DataFrame(ic).to_csv(OUT/"factor-ic.csv",index=False)
    configs=[
      ("control",baseline,0,False),
      ("long-only",baseline.where(baseline==1,0),0,False),
      ("short-only",baseline.where(baseline==-1,0),0,False),
      ("quality",baseline.where((body>=.6)&(baseline*flow>0),0),0,False),
      ("funding-filter",baseline.where(((baseline==1)&(rate<=.0003))|((baseline==-1)&(rate>=-.0001)),0),0,False),
      ("normal-vol",baseline.where((vol>=low)&(vol<=high),0),0,False),
      ("time-12h",baseline,12,False),
      ("time-24h",baseline,24,False),
      ("flow-reversal",baseline,0,True),
      ("quality-time24",baseline.where((body>=.6)&(baseline*flow>0),0),24,False),
    ]
    exits={t:int(s) for t,s in np.sign(cvd).dropna().items()}
    results=[]
    for name,sides,hours,rev in configs:
        records=[]
        for t,s in sides[sides!=0].items():
            if not data.START<=t<data.END:continue
            atr=float(z.at[t,"atr"])
            if not np.isfinite(atr) or atr<=0:continue
            records.append(dict(time=t,side=int(s),stop=float(q.at[t,"c"])-int(s)*2*atr,atr=atr))
        for label,start,end in periods:
            aa=a.loc[start:end-pd.Timedelta(minutes=1)]
            sel=[x for x in records if start<=x["time"]<end]
            r=simulate(aa,mark.reindex(aa.index),f,sel,name+"-"+label,3,.003,1.5,1,.01,False,None,False,hours,exits if rev else None)
            r.update(candidate=name,period=label)
            results.append(r);print(json.dumps(r,allow_nan=False),flush=True)
    summaries=[]
    for name,_,_,_ in configs:
        rr=[x for x in results if x["candidate"]==name]
        summaries.append(dict(candidate=name,chained_return_pct=float((np.prod([1+x["return_pct"]/100 for x in rr])-1)*100),positive_periods=int(sum(x["return_pct"]>0 for x in rr)),trades=sum(x["trades"] for x in rr),worst_period_drawdown_pct=float(max(x["max_drawdown_pct"] for x in rr)),recent_two_chained_pct=float((np.prod([1+x["return_pct"]/100 for x in rr[-2:]])-1)*100)))
    report=dict(label="Exploratory factor study on previously studied history; event returns overlap, exclude funding and trading costs; simulations include costs and funding; chained half-year returns reset positions at boundaries; no independent holdout",oi_coverage=coverage,event_rows=len(studies),ic_rows=len(ic),summaries=summaries,results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_FACTORS",json.dumps({k:v for k,v in report.items() if k!="results"},allow_nan=False),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
