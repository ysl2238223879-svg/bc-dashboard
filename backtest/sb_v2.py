"""SB V2 predeclared candidate comparison; historical holdout, not truly unseen data."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import sb
import v16 as data
OUT=Path("sb-v2-output");OUT.mkdir(exist_ok=True)
def simulate(a,mark,funding,signals,variant,reward=2,min_dist=0,net_rr=0,cost_multiplier=1):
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
                qty=min(cash*.01/loss,cash*5/en) if loss>0 and gain/loss>=net_rr else 0
                if qty>0:
                    cost=qty*en*fee;cash-=cost
                    pos=dict(s=s,en=en,st=st,r=risk,q=qty,net=-cost,funding=0.,start=t,initial_stop=st,best=en)
        if pos:
            p=pos;s=p["s"];target=p["en"]+s*reward*p["r"];price=None;reason=None
            if lo<=p["st"] if s==1 else hi>=p["st"]:
                price=min(op,p["st"]) if s==1 else max(op,p["st"]);reason="stop"
            elif (hi>=target if s==1 else lo<=target):
                price=target;reason="target"
            elif i==len(a)-1:
                price=cl;reason="end"
            if price is not None:
                fill=price*(1-s*slip);net=s*(fill-p["en"])*p["q"]-fee*fill*p["q"]
                cash+=net;p["net"]+=net
                trades.append(dict(entry_time=p["start"],exit_time=t,side=s,entry=p["en"],stop=p["initial_stop"],exit=fill,qty=p["q"],net=p["net"],funding=p["funding"],reason=reason));pos=None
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
    raw=data.load("metrics",daily=True)
    oi=pd.Series(pd.to_numeric(raw[2],errors="coerce").to_numpy(),index=pd.to_datetime(raw[0],utc=True,errors="coerce",format="mixed")).dropna()
    oi=oi[oi.index.notna()];oi=oi[~oi.index.duplicated(keep="last")].sort_index();oi=oi[oi>0]
    change=oi/oi.reindex(oi.index-pd.Timedelta(hours=1)).set_axis(oi.index)-1;change.index+=pd.Timedelta(minutes=6)
    def agg(n):
        return a.resample(f"{n}min",label="right",closed="left").agg({"o":"first","h":"max","l":"min","c":"last","v":"sum","bv":"sum"})
    q=agg(15);h=agg(60);four=agg(240)
    qi=data.indicators(q);hi=data.indicators(h)
    e=[four.c.ewm(span=n,adjust=False).mean() for n in [21,55,144]]
    ft=pd.Series(np.where((e[0]>e[1])&(e[1]>e[2]),1,np.where((e[0]<e[1])&(e[1]<e[2]),-1,0)),index=four.index)
    sig=sb.detect(a)
    # Additional zone-width variants, with confirmed hourly pivots only.
    hv=h[["o","h","l","c"]].to_numpy();ha=sb.atr(h).to_numpy()
    lows=np.flatnonzero(sb.pivots(hv[:,2],True));highs=np.flatnonzero(sb.pivots(hv[:,1],False))
    for x in sig:
        t=x["time"];s=x["side"];k=h.index.searchsorted(t,side="right")-1
        extreme=x["stop"]+s*.05*x["atr"]
        pts=[(int(p),hv[p,2],1) for p in lows[(lows>=k-119)&(lows<=k-2)]]+[(int(p),hv[p,1],-1) for p in highs[(highs>=k-119)&(highs<=k-2)]]
        width=.30*ha[k];x["wide"]=False
        for _,center,_ in pts:
            if abs(extreme-center)>width:continue
            hits=[(p,typ) for p,price,typ in pts if abs(price-center)<=width]
            if len({p for p,_ in hits})>=3 and len({typ for _,typ in hits})==2:x["wide"]=True;break
        x["adx"]=float(hi.adx.iloc[k]);x["cvd"]=float(qi.loc[t,"cvd"])
        x["vol"]=float(qi.loc[t,"vr"]);x["four"]=int(ft.iloc[four.index.searchsorted(t,side="right")-1])
        z=change.index.searchsorted(t,side="right")-1
        x["oi"]=float(change.iloc[z]) if z>=0 and t-change.index[z]<=pd.Timedelta(minutes=5) else np.nan
    # Fixed list, no iterative optimization on holdout.
    configs=[
      ("B-control",lambda x:x["zone"],2,0,0),
      ("D-ADX20",lambda x:x["zone"] and x["adx"]>=20,2,0,0),
      ("E-CVD",lambda x:x["zone"] and x["side"]*x["cvd"]>0,2,0,0),
      ("F-OI",lambda x:x["zone"] and x["oi"]>0,2,0,0),
      ("G-volume",lambda x:x["zone"] and x["vol"]>=1.2,2,0,0),
      ("H-cost",lambda x:x["zone"],2,.003,1.5),
      ("I-4h",lambda x:x["zone"] and x["four"]==x["side"],2,0,0),
      ("J-wide",lambda x:x["wide"],2,0,0),
      ("J-wide-cost",lambda x:x["wide"],2,.003,1.5),
      ("K-combined",lambda x:x["wide"] and x["adx"]>=20 and x["side"]*x["cvd"]>0,2.5,.003,1.5),
      ("K-nozone-cost",lambda x:x["side"]*x["cvd"]>0 and x["adx"]>=20,2.5,.003,1.5),
      ("J-wide-3R",lambda x:x["wide"],3,.003,1.5),
    ]
    periods=[("train",data.START,pd.Timestamp("2025-06-01",tz="UTC")),("validation",pd.Timestamp("2025-06-01",tz="UTC"),pd.Timestamp("2025-12-01",tz="UTC")),("holdout",pd.Timestamp("2025-12-01",tz="UTC"),data.END)]
    results=[]
    def run(config,period,cost=1):
        name,pred,reward,dist,rr=config;label,start,end=period
        sel=[x for x in sig if start<=x["time"]<end and pred(x)]
        aa=a.loc[start:end-pd.Timedelta(minutes=1)];mm=mark.reindex(aa.index)
        out=simulate(aa,mm,f,sel,name+"-"+label+("-stress" if cost>1 else ""),reward,dist,rr,cost)
        out.update(candidate=name,period=label,cost_multiplier=cost,min_stop_pct=dist*100,reward=reward,min_net_rr=rr)
        results.append(out);print(json.dumps(out,allow_nan=False),flush=True)
        return out
    train={}
    for c in configs:train[c[0]]=run(c,periods[0])
    # Require positive return, PF >=1.2, >=30 trades, drawdown <=15%.
    eligible=[c for c in configs if train[c[0]]["trades"]>=30 and train[c[0]]["return_pct"]>0 and (train[c[0]]["profit_factor"] or 0)>=1.2 and train[c[0]]["max_drawdown_pct"]<=15]
    eligible=sorted(eligible,key=lambda c:train[c[0]]["sharpe"] or -999,reverse=True)[:3]
    valid=[]
    for c in eligible:
        r=run(c,periods[1])
        if r["trades"]>=10 and r["return_pct"]>0 and (r["profit_factor"] or 0)>=1.1 and r["max_drawdown_pct"]<=15:valid.append((c,r))
    selected=None
    if valid:
        selected=max(valid,key=lambda z:z[1]["sharpe"] or -999)[0]
        run(selected,periods[2]);run(selected,periods[2],1.5)
    report=dict(label="SB V2 historical temporal split; previously inspected full history; not prospective validation",signals=len(sig),train_pass=[c[0] for c in eligible],selected=selected[0] if selected else None,results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_SELECTION",json.dumps({"train_pass":report["train_pass"],"selected":report["selected"]}),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
