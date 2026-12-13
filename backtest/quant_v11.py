"""V11: frozen V10 control plus two benchmark paper accounts; recovery experiment historical only.
Delayed archive replay, not live fills. No order API."""
import json,sys
from pathlib import Path
import numpy as np
import pandas as pd
import v16 as data
PAPER="--paper" in sys.argv
OUT=Path("quant-v11-paper" if PAPER else "quant-v11-output");OUT.mkdir(exist_ok=True)
# Separate cache: never mix perpetual and spot archive files.
data.BASE="https://data.binance.vision/data/spot/"
data.CACHE=Path(".spot-market-cache");data.CACHE.mkdir(exist_ok=True)
SYMS=["BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","DOGEUSDT"]
data.START=pd.Timestamp("2020-12-01",tz="UTC")
data.END=pd.Timestamp("2026-12-01",tz="UTC")
PAPER_START=pd.Timestamp("2026-12-11",tz="UTC")
PAPER_MODELS=["risk-trend-combined","sma-fixed-10","basket-10"]
if PAPER:
    data.START=PAPER_START
    # Conservative publication lag. End is exclusive; no current partial candle.
    data.END=pd.Timestamp.now(tz="UTC").normalize()-pd.Timedelta(days=1)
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
    if PAPER and data.END<=PAPER_START:
        accounts=[dict(strategy=n,status="not-started",cash=1000.,equity=1000.,positions={s:0. for s in SYMS},position_values={s:0. for s in SYMS},orders=0,as_of=None,drawdown_pct=0.,max_drawdown_pct=0.,guard_scale=1.,recent_orders=[]) for n in PAPER_MODELS]
        state=dict(schema=1,mode="delayed-archive-paper",start=PAPER_START.isoformat(),generated_at=pd.Timestamp.now(tz="UTC").isoformat(),accounts=accounts)
        (OUT/"state.json").write_text(json.dumps(state,indent=2,allow_nan=False))
        print("PAPER_STATE",json.dumps(state),flush=True)
        return
    frames={s:load(s) for s in SYMS}
    common_first=max(a.index[0] for a in frames.values())
    original_start=data.START
    data.START=max(original_start,common_first+pd.Timedelta(days=100))
    if (PAPER and data.START!=PAPER_START) or (not PAPER and data.START>=pd.Timestamp("2023-12-01",tz="UTC")):raise RuntimeError("required common warmup unavailable")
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
    # Four candidates frozen from V9. Benchmarks fixed before spot results.
    add("risk-trend-combined","risk-trend",cap=.4,target=.15,btc=True,guard=True,corr=True)
    if PAPER:
        weights["sma-fixed-10"]=weights["sma100"]*.10
        weights["basket-10"]=weights["buy-hold"]*.10
        add("sma-fixed-10","sma-fixed-10")
        add("basket-10","basket-10")
    if not PAPER:
        add("risk-trend-recovery","risk-trend",cap=.4,target=.15,btc=True,guard=True,corr=True)
        add("risk-trend-guard","risk-trend",cap=.4,target=.15,guard=True)
        add("sma100-combined","sma100",cap=.4,target=.15,btc=True,guard=True,corr=True)
        add("donchian-combined","donchian",cap=.4,target=.15,btc=True,guard=True,corr=True)
        for pct in [.05,.10,.20]:
            name=f"basket-{int(pct*100)}"
            weights[name]=weights["buy-hold"]*pct
            add(name,name)
            name=f"sma-fixed-{int(pct*100)}"
            weights[name]=weights["sma100"]*pct
            add(name,name)
        add("buy-hold","buy-hold")
        add("cash","buy-hold",cap=0)
    for b in []:
        add(b+"-control",b)
        for cap in [.2,.4,.6]:add(f"{b}-cap{int(cap*100)}",b,cap=cap)
        for target in [.10,.15,.20]:add(f"{b}-vol{int(target*100)}",b,cap=.6,target=target)
        add(b+"-btc",b,cap=.4,target=.15,btc=True)
        add(b+"-guard",b,cap=.4,target=.15,guard=True)
        add(b+"-combined",b,cap=.4,target=.15,btc=True,guard=True,corr=True)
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
    if PAPER:periods=[("paper",PAPER_START,data.END)]
    results=[];accounts=[]
    for cfg in configs:
        name=cfg["name"];base=cfg["base"];target=weights[base].shift().fillna(0.)
        control=name=="buy-hold" or name.startswith(("basket-","sma-fixed-"))
        for label,start,end in periods:
            ix=c.index[(c.index>=start)&(c.index<end)]
            for mult in ([1] if PAPER else [1,1.5]):
                fee=.0007*mult;cash=1000.;qty=np.zeros(len(SYMS));peak=1000.;dd=0.;curve=[];turnover=0.;orders=0;exposure=[];risk_log=[]
                held_target=np.zeros(len(SYMS));guard_scale=1.;guard_days=0;last_eq=1000.;guard_history=[];ledger=[];local_peak=1000.;last_cut=-1000;recovery_step=-1000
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
                        # Frozen V9 behavior: timer is refreshed while below lifetime peak thresholds.
                        # No peak reset. May remain reduced indefinitely.
                        if cfg["guard"]:
                            if name=="risk-trend-recovery":
                                # Local risk anchor resets only after a timed staged recovery.
                                # Lifetime peak remains untouched for reported drawdown.
                                local_peak=max(local_peak,last_eq)
                                prior_dd=1-last_eq/local_peak
                                if prior_dd>=.10 and guard_scale>.25:
                                    guard_scale=.25;last_cut=k
                                elif prior_dd>=.05 and guard_scale>.5:
                                    guard_scale=.5;last_cut=k
                                elif guard_scale<1 and k-last_cut>=30 and k-recovery_step>=14 and bool(btc_ok.loc[t]):
                                    guard_scale=min(1.,guard_scale+.25)
                                    recovery_step=k;local_peak=last_eq
                            else:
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
                        if PAPER:
                            for j,amount in enumerate(sell):
                                if amount>1e-12:ledger.append(dict(date=t.isoformat(),symbol=SYMS[j],side="SELL",qty=float(amount),reference_open=float(p[j]),cost=float(amount*p[j]*fee)))
                        if weekly:
                            buy=np.maximum(desired/p-qty,0.)
                            need=float(np.dot(buy,p))*(1+fee)
                            if need>cash and need>0:buy*=max(cash,0)/need
                            gross=float(np.dot(buy,p));cash-=gross*(1+fee);qty+=buy;turnover+=gross;orders+=int((buy>1e-12).sum())
                            if PAPER:
                                for j,amount in enumerate(buy):
                                    if amount>1e-12:ledger.append(dict(date=t.isoformat(),symbol=SYMS[j],side="BUY",qty=float(amount),reference_open=float(p[j]),cost=float(amount*p[j]*fee)))
                        if cash< -1e-7:raise RuntimeError("cash constraint")
                    eq=cash+np.dot(qty,cl)
                    if k==len(ix)-1 and not PAPER:
                        gross=float(np.dot(qty,cl));cash+=gross*(1-fee);turnover+=gross;orders+=int((qty>1e-12).sum());qty[:]=0;eq=cash
                    peak=max(peak,eq);dd=max(dd,1-eq/peak);curve.append(eq);last_eq=eq
                    exposure.append(float(np.dot(qty,cl)/eq));risk_log.append(float(w.sum()));guard_history.append(guard_scale)
                rets=pd.Series([1000]+curve).pct_change().dropna()
                result=dict(strategy=name,period=label,cost_multiplier=mult,config=cfg,return_pct=float((curve[-1]/1000-1)*100),max_drawdown_pct=float(dd*100),sharpe=float(rets.mean()/rets.std()*np.sqrt(365)) if np.isfinite(rets.std()) and rets.std()>0 else None,realized_vol_pct=float(rets.std()*np.sqrt(365)*100) if np.isfinite(rets.std()) else None,orders=orders,turnover_usdt=turnover,mean_exposure_pct=float(np.mean(exposure)*100),max_exposure_pct=float(np.max(exposure)*100),final_equity=float(curve[-1]),guard_reduced_days=int(sum(g<1 for g in guard_history)),guard_quarter_days=int(sum(g==.25 for g in guard_history)))
                results.append(result);print(json.dumps(result,allow_nan=False),flush=True)
                pd.DataFrame({"equity":curve,"exposure":exposure,"target_exposure":risk_log,"guard_scale":guard_history},index=ix).to_csv(OUT/f"{name}-{label}-{mult}.csv")
                if PAPER:
                    state=dict(strategy=name,status="active",as_of=ix[-1].isoformat(),cash=float(cash),equity=float(eq),positions={s:float(qty[j]) for j,s in enumerate(SYMS)},position_values={s:float(qty[j]*cl[j]) for j,s in enumerate(SYMS)},guard_scale=guard_scale,peak=float(peak),orders=orders,drawdown_pct=float((1-eq/peak)*100),max_drawdown_pct=float(dd*100),recent_orders=ledger[-20:])
                    accounts.append(state)
                    pd.DataFrame(ledger,columns=["date","symbol","side","qty","reference_open","cost"]).to_csv(OUT/f"{name}-orders.csv",index=False)
    if PAPER:
        state=dict(schema=1,mode="delayed-archive-paper",start=PAPER_START.isoformat(),generated_at=pd.Timestamp.now(tz="UTC").isoformat(),accounts=accounts)
        (OUT/"state.json").write_text(json.dumps(state,indent=2,allow_nan=False))
        print("PAPER_STATE",json.dumps(state,allow_nan=False),flush=True)
    # Predeclared research filter; no claim of untouched validation.
    eligible=[]
    for cfg in configs:
        rr=[x for x in results if x["strategy"]==cfg["name"]]
        if all(x["return_pct"]>0 and x["max_drawdown_pct"]<=15 and x["orders"]>=20 for x in rr):
            eligible.append(cfg["name"])
    report=dict(label="V11 spot archives; historical tests exploratory; daily close drawdown; no leverage; hypothetical fills and proportional costs; prospective replay when paper mode; frozen V9 guard may remain reduced",symbols=SYMS,actual_start=data.START.isoformat(),candidate_count=len(configs),eligible=eligible,results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_V11",json.dumps({k:v for k,v in report.items() if k!="results"},allow_nan=False),flush=True)
if __name__=="__main__":
    try:main()
    finally:(OUT/"manifest.json").write_text(json.dumps(data.manifest,indent=2))
