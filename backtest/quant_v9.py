"""V9 portfolio risk overlays. Historical exploratory, no independent holdout.
Daily signals at prior close, weekly base targets, daily risk reductions.
Unlevered futures price proxy; not executable spot or perpetual PnL."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
OUT=Path("quant-v9-output");OUT.mkdir(exist_ok=True)
SYMS=["BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","DOGEUSDT"]
data.START=pd.Timestamp("2020-12-01",tz="UTC")
data.END=pd.Timestamp("2026-12-01",tz="UTC")
data.WARM=data.START-pd.Timedelta(days=100)
def load(symbol):
    original=data.archive
    data.archive=lambda p:original(p.replace("BTCUSDT",symbol))
    try:
        manifest_start=len(data.manifest)
        raw=data.load("klines","1d")
        for entry in data.manifest[manifest_start:]:entry["path"]=entry["path"].replace("BTCUSDT",symbol)
        a=data.kline(raw)
        idx=pd.date_range(data.WARM,data.END-pd.Timedelta(days=1),freq="D")
        # Recover missing monthly records only from checksum-verified daily archives.
        missing=idx.difference(a.index)
        parts=[a]
        for day in missing:
            stamp=day.strftime("%Y-%m-%d")
            path=f"daily/klines/{symbol}/1d/{symbol}-1d-{stamp}.zip"
            rawday=original(path)
            data.manifest.append(dict(path=path,ok=rawday is not None))
            if rawday is not None:parts.append(data.kline(rawday))
        a=pd.concat(parts).sort_index()
        a=a[~a.index.duplicated(keep="last")].reindex(idx)
        valid=a[["o","h","l","c","v"]].notna().all(axis=1)
        first=valid[valid].index.min()
        if pd.isna(first):raise RuntimeError("no valid daily candles "+symbol)
        # Only leading absence is allowed; any gap after first valid day is fatal.
        a=a.loc[first:]
        bad=a.index[~valid.loc[first:]]
        audit=dict(symbol=symbol,first_valid=str(first),missing_monthly=[str(t) for t in missing],remaining_internal_gaps=[str(t) for t in bad])
        (OUT/f"{symbol}-coverage.json").write_text(json.dumps(audit,indent=2))
        print("COVERAGE",json.dumps(audit),flush=True)
        if len(bad):raise RuntimeError("internal daily gaps "+symbol+" "+str(list(bad[:10])))
        if not ((a.l>0)&(a.h>=a[["o","c"]].max(axis=1))&(a.l<=a[["o","c"]].min(axis=1))&(a.v>=0)).all():raise RuntimeError("invalid daily candles "+symbol)
        return a
    finally:
        data.archive=original

def main():
    frames={s:load(s) for s in SYMS}
    common_first=max(a.index[0] for a in frames.values())
    original_start=data.START
    data.START=max(original_start,common_first+pd.Timedelta(days=100))
    if data.START>=pd.Timestamp("2023-12-01",tz="UTC"):raise RuntimeError("early period unavailable")
    frames={s:a.loc[common_first:] for s,a in frames.items()}
    print("COMMON_START",data.START.isoformat(),flush=True)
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


    # Fixed, limited candidate grid; do not fit per period or symbol.
    configs=[]
    def add(name,base,cap=1.,target=0.,btc=False,guard=False,corr=False):
        configs.append(dict(name=name,base=base,cap=cap,target=target,btc=btc,guard=guard,corr=corr))
    for b in ["sma100","donchian","risk-trend"]:
        add(b+"-control",b)
        for cap in [.2,.4,.6]:add(f"{b}-cap{int(cap*100)}",b,cap=cap)
        for target in [.10,.15,.20]:add(f"{b}-vol{int(target*100)}",b,cap=.6,target=target)
        add(b+"-btc",b,cap=.4,target=.15,btc=True)
        add(b+"-guard",b,cap=.4,target=.15,guard=True)
        add(b+"-combined",b,cap=.4,target=.15,btc=True,guard=True,corr=True)
    add("buy-hold","buy-hold")
    add("cash","buy-hold",cap=0)
    ret=c.pct_change()
    # Each covariance uses only 30 daily returns ending at previous close.
    covs={}
    for i,t in enumerate(c.index):
        if i>=31:
            hist=ret.iloc[i-30:i].to_numpy()
            if np.isfinite(hist).all():covs[t]=np.cov(hist,rowvar=False,ddof=1)*365
    btc_ok=(c.BTCUSDT>longma.BTCUSDT).shift(1,fill_value=False)
    periods=[("early",data.START,pd.Timestamp("2023-12-01",tz="UTC")),
             ("late",pd.Timestamp("2023-12-01",tz="UTC"),data.END),
             ("full",data.START,data.END)]
    results=[]
    for cfg in configs:
        name=cfg["name"];base=cfg["base"];target=weights[base].shift().fillna(0.)
        control=name.endswith("-control") or name=="buy-hold"
        for label,start,end in periods:
            ix=c.index[(c.index>=start)&(c.index<end)]
            for mult in [1,1.5]:
                fee=.0007*mult;cash=1000.;qty=np.zeros(len(SYMS));peak=1000.;dd=0.;curve=[];turnover=0.;orders=0;exposure=[];risk_log=[]
                held_target=np.zeros(len(SYMS));guard_scale=1.;guard_days=0;last_eq=1000.
                for k,t in enumerate(ix):
                    p=o.loc[t].to_numpy();cl=c.loc[t].to_numpy();eq=cash+np.dot(qty,p)
                    weekly=k==0 or (base!="buy-hold" and t.weekday()==0)
                    if weekly:held_target=target.loc[t].to_numpy().copy()
                    w=held_target.copy()
                    if not control:
                        w=np.minimum(w,.20)
                        total=w.sum()
                        if total>cfg["cap"] and total>0:w*=cfg["cap"]/total
                        covariance=covs.get(t)
                        if cfg["target"]:
                            sigma=float(np.sqrt(max(0,w@covariance@w))) if covariance is not None else np.inf
                            if sigma>cfg["target"]:w*=cfg["target"]/sigma
                        if cfg["corr"] and covariance is not None:
                            sd=np.sqrt(np.diag(covariance));den=np.outer(sd,sd)
                            corr=np.divide(covariance,den,out=np.zeros_like(covariance),where=den>0)
                            active=np.flatnonzero(w>0)
                            if len(active)>1:
                                sub=corr[np.ix_(active,active)]
                                if sub[np.triu_indices(len(active),1)].mean()>.75:w*=.75
                        if cfg["btc"] and not btc_ok.loc[t]:w*=.5
                        # Risk guard uses prior close account equity, never current close.
                        # Reset guard peak only after 30 days and a new BTC uptrend,
                        # while reported max drawdown always uses the lifetime peak.
                        if cfg["guard"]:
                            prior_dd=1-last_eq/peak
                            if prior_dd>=.10:guard_scale=.25;guard_days=30
                            elif prior_dd>=.05:guard_scale=min(guard_scale,.5);guard_days=max(guard_days,14)
                            elif guard_days<=0 and btc_ok.loc[t]:guard_scale=1.
                            guard_days=max(0,guard_days-1)
                            w*=guard_scale
                    desired=w*eq
                    # Weekly entries/increases, daily reductions only. Daily reduction
                    # threshold 0.5 percentage points of portfolio avoids tiny churn.
                    if weekly or not control:
                        current=qty*p
                        if not weekly:desired=np.minimum(current,desired)
                        sell=np.maximum(qty-desired/p,0.)
                        if not weekly:sell=np.where(sell*p>=.005*eq,sell,0.)
                        gross=float(np.dot(sell,p));cash+=gross*(1-fee);qty-=sell;turnover+=gross;orders+=int((sell>1e-12).sum())
                        if weekly:
                            buy=np.maximum(desired/p-qty,0.)
                            need=float(np.dot(buy,p))*(1+fee)
                            if need>cash and need>0:buy*=max(cash,0)/need
                            gross=float(np.dot(buy,p));cash-=gross*(1+fee);qty+=buy;turnover+=gross;orders+=int((buy>1e-12).sum())
                        if cash< -1e-7:raise RuntimeError("cash constraint")
                    eq=cash+np.dot(qty,cl)
                    if k==len(ix)-1:
                        gross=float(np.dot(qty,cl));cash+=gross*(1-fee);turnover+=gross;orders+=int((qty>1e-12).sum());qty[:]=0;eq=cash
                    peak=max(peak,eq);dd=max(dd,1-eq/peak);curve.append(eq);last_eq=eq
                    exposure.append(float(np.dot(qty,cl)/eq));risk_log.append(float(w.sum()))
                rets=pd.Series([1000]+curve).pct_change().dropna()
                result=dict(strategy=name,period=label,cost_multiplier=mult,config=cfg,return_pct=float((curve[-1]/1000-1)*100),max_drawdown_pct=float(dd*100),sharpe=float(rets.mean()/rets.std()*np.sqrt(365)) if rets.std()>0 else None,realized_vol_pct=float(rets.std()*np.sqrt(365)*100),orders=orders,turnover_usdt=turnover,mean_exposure_pct=float(np.mean(exposure)*100),max_exposure_pct=float(np.max(exposure)*100),final_equity=float(curve[-1]))
                results.append(result);print(json.dumps(result,allow_nan=False),flush=True)
                pd.DataFrame({"equity":curve,"exposure":exposure,"target_exposure":risk_log},index=ix).to_csv(OUT/f"{name}-{label}-{mult}.csv")
    # Predeclared research filter; no claim of untouched validation.
    eligible=[]
    for cfg in configs:
        rr=[x for x in results if x["strategy"]==cfg["name"]]
        if all(x["return_pct"]>0 and x["max_drawdown_pct"]<=15 and x["orders"]>=20 for x in rr):
            eligible.append(cfg["name"])
    report=dict(label="V9 historical exploratory; daily-close drawdown; no leverage; futures prices proxy spot; weekly increases daily risk reductions; guard may remain reduced indefinitely while below peak; no independent holdout",symbols=SYMS,actual_start=data.START.isoformat(),candidate_count=len(configs),eligible=eligible,results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_RISK",json.dumps({k:v for k,v in report.items() if k!="results"},allow_nan=False),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
