"""Quant V3: predeclared multi-timeframe candidates, chronological holdout.
Previously inspected historical period; not prospective validation."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
OUT=Path("quant-v3-output");OUT.mkdir(exist_ok=True)
def simulate(a,mark,funding,signals,variant,reward=2,min_dist=0,net_rr=0,cost_multiplier=1,risk_fraction=.01,trail=False):
    cash=1000.;fee=.0005*cost_multiplier;slip=.0002*cost_multiplier;pos=None;trades=[];daily=[];peak=cash;maxdd=0.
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
                qty=min(cash*risk_fraction/loss,cash*5/en) if loss>0 and gain/loss>=net_rr else 0
                if qty>0:
                    cost=qty*en*fee;cash-=cost
                    pos=dict(s=s,en=en,st=st,r=risk,q=qty,net=-cost,funding=0.,start=t,initial_stop=st,best=en)
        if pos:
            p=pos;s=p["s"];target=p["en"]+s*reward*p["r"];price=None;reason=None
            if lo<=p["st"] if s==1 else hi>=p["st"]:
                price=min(op,p["st"]) if s==1 else max(op,p["st"]);reason="stop"
            elif not trail and (hi>=target if s==1 else lo<=target):
                price=target;reason="target"
            elif i==len(a)-1:
                price=cl;reason="end"
            if price is not None:
                fill=price*(1-s*slip);net=s*(fill-p["en"])*p["q"]-fee*fill*p["q"]
                cash+=net;p["net"]+=net
                trades.append(dict(entry_time=p["start"],exit_time=t,side=s,entry=p["en"],stop=p["initial_stop"],exit=fill,qty=p["q"],net=p["net"],funding=p["funding"],reason=reason));pos=None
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
    q=agg(60);m=agg(15);four=agg(240)
    z=data.indicators(q);mz=data.indicators(m)
    delta=change.reindex(q.index,method="ffill",tolerance=pd.Timedelta(minutes=5))
    ftrend=np.sign(four.c.ewm(span=20,adjust=False).mean()-four.c.ewm(span=50,adjust=False).mean()).reindex(q.index,method="ffill")
    mtrend=np.sign(four.c.ewm(span=20,adjust=False).mean()-four.c.ewm(span=50,adjust=False).mean()).reindex(m.index,method="ffill")
    oi_coverage=float(delta.loc[data.START:data.END].notna().mean())
    if oi_coverage<.98:raise RuntimeError("OI coverage below 98%")
    configs=[]
    def add(name,oi=0,vol=1.2,stop=2,reward=2,align=False,confirm="none",trail=False):
        configs.append(dict(name=name,oi=oi,vol=vol,stop=stop,reward=reward,align=align,confirm=confirm,trail=trail))
    add("base-2R");add("base-3R",reward=3)
    for oi in [.003,.005]:
        for reward in [2,3]:add(f"oi-{oi}-{reward}R",oi=oi,reward=reward)
    for stop in [2,2.5]:
        for reward in [2,3]:add(f"align-{stop}-{reward}",stop=stop,reward=reward,align=True)
    for oi in [.003,.005]:
        for reward in [2,3]:add(f"align-oi-{oi}-{reward}",oi=oi,reward=reward,align=True)
    add("align-oi003-vol15",oi=.003,vol=1.5,align=True)
    add("align-vol15",vol=1.5,align=True)
    for oi in [0,.003]:
        for mode in ["momentum","retest"]:
            for reward in [2,3]:
                add(f"mtf-{oi}-{mode}-{reward}",oi=oi,align=True,confirm=mode,reward=reward)
    add("align-trail",align=True,trail=True)
    add("mtf-trail",align=True,confirm="momentum",trail=True)
    signalsets={}
    for cfg in configs:
        common=(delta>cfg["oi"])&(z.vr>=cfg["vol"])
        long=common&(z.cvd>0)&(q.c>z.hi)
        short=common&(z.cvd<0)&(q.c<z.lo)
        if cfg["align"]:long=long&(ftrend==1);short=short&(ftrend==-1)
        ss=np.where(long&~short,1,np.where(short&~long,-1,0))
        records={}
        for i in np.flatnonzero(ss):
            t=q.index[i];side=int(ss[i]);atr=float(z.atr.iloc[i]);price=float(q.c.iloc[i])
            if not data.START<=t<data.END or not np.isfinite(atr) or atr<=0:continue
            level=float(z.hi.iloc[i] if side==1 else z.lo.iloc[i])
            if cfg["confirm"]!="none":
                # Only future-in-real-time confirmations strictly AFTER the hourly close.
                # No entry until that 15m candle closes; expire within 45 minutes.
                k=m.index.searchsorted(t,side="right");found=False
                for j in range(k,min(k+3,len(m))):
                    u=m.index[j]
                    if u>=data.END or mtrend.iloc[j]!=side:break
                    bar=m.iloc[j];p=float(bar.c)
                    if side*(p-level)<0:break
                    momentum=side*(bar.c-bar.o)>0 and side*mz["hist"].iloc[j]>0 and side*(bar.c-mz.e20.iloc[j])>0
                    retest=(bar.l<=level+.15*atr if side==1 else bar.h>=level-.15*atr) and side*(bar.c-bar.o)>0
                    if (cfg["confirm"]=="momentum" and momentum) or (cfg["confirm"]=="retest" and retest):
                        t=u;price=p;found=True;break
                if not found:continue
            records[t]=dict(time=t,side=side,stop=price-side*cfg["stop"]*atr,atr=atr)
        signalsets[cfg["name"]]=list(records.values())
    periods=[("train",data.START,pd.Timestamp("2025-06-01",tz="UTC")),("validation",pd.Timestamp("2025-06-01",tz="UTC"),pd.Timestamp("2025-12-01",tz="UTC")),("holdout",pd.Timestamp("2025-12-01",tz="UTC"),data.END)]
    results=[]
    def run(cfg,period,cost=1,risk=.01):
        name=cfg["name"];label,start,end=period
        sel=[x for x in signalsets[name] if start<=x["time"]<end]
        aa=a.loc[start:end-pd.Timedelta(minutes=1)];mm=mark.reindex(aa.index)
        tag=name+"-"+label+("-stress" if cost>1 else "")+("-half-risk" if risk<.01 else "")
        r=simulate(aa,mm,f,sel,tag,cfg["reward"],.003,1.5,cost,risk,cfg["trail"])
        r.update(candidate=name,period=label,cost_multiplier=cost,risk_fraction=risk,config=cfg)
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
    approved=False
    if selected:
        hold=run(selected,periods[2]);stress=run(selected,periods[2],1.5)
        run(selected,periods[2],1,.005)
        approved=passed(hold,60,1.2) and passed(stress,60,1.1)
        # Full-period curve is descriptive only, after candidate lock.
        run(selected,("full-descriptive",data.START,data.END))
    report=dict(label="Quant V3 historical temporal split; previously studied history; not prospective validation",candidate_count=len(configs),oi_coverage=oi_coverage,train_pass=[c["name"] for c in eligible],validation_tested=[c["name"] for c in top],selected=selected["name"] if selected else None,holdout_and_stress_pass=bool(approved),results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_SELECTION",json.dumps({k:v for k,v in report.items() if k!="results"}),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
