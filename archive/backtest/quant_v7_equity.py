"""Daily adjusted-price long-only equity benchmark. No OI/CVD proxy or leverage.
Exploratory transfer of price/volume breakout rules, not equivalent to perpetual strategy."""
import json,sys
from pathlib import Path
import numpy as np
import pandas as pd
import yfinance as yf
import v16 as data
SYMBOL=sys.argv[1]
OUT=Path("quant-v7-equity")/SYMBOL;OUT.mkdir(parents=True,exist_ok=True)
def main():
    a=yf.download(SYMBOL,start="2010-01-01",end="2026-12-01",auto_adjust=True,progress=False,threads=False)
    if isinstance(a.columns,pd.MultiIndex):a.columns=a.columns.get_level_values(0)
    a=a.rename(columns={"Open":"o","High":"h","Low":"l","Close":"c","Volume":"v"})[["o","h","l","c","v"]].dropna().sort_index()
    if len(a)<1000 or a.index[-1]<pd.Timestamp("2026-11-25"):raise RuntimeError("insufficient or stale equity history")
    if a.index.has_duplicates or not ((a.l>0)&(a.h>=a[["o","c"]].max(axis=1))&(a.l<=a[["o","c"]].min(axis=1))&(a.v>=0)).all():raise RuntimeError("invalid daily data")
    # ATR/EMA only; do not fabricate aggressive buy volume.
    c=a.c;prev=c.shift();atr=data.wilder(pd.concat([a.h-a.l,(a.h-prev).abs(),(a.l-prev).abs()],axis=1).max(axis=1))
    trend=c.ewm(span=20,adjust=False).mean()>c.ewm(span=50,adjust=False).mean()
    signal=trend&(c>a.h.shift().rolling(20).max())&(a.v>=1.2*a.v.shift().rolling(20).mean())
    results=[]
    for start,end in [("2011-01-01","2020-12-01"),("2020-12-01","2023-12-01"),("2023-12-01","2026-12-01")]:
        ix=np.flatnonzero((a.index>=start)&(a.index<end))
        if len(ix)<100:continue
        for limit in [0,5]:
            for cost in [1,1.5]:
                cash=1000.;pos=None;peak=1000.;dd=0.;trades=[];equity=[];fee=.0005*cost;slip=.0002*cost
                for i in ix:
                    row=a.iloc[i];op,hi,lo,cl=row.o,row.h,row.l,row.c
                    if pos is None and i>0 and signal.iloc[i-1] and a.index[i-1]>=pd.Timestamp(start):
                        en=op*(1+slip);st=c.iloc[i-1]-2*atr.iloc[i-1];r=en-st
                        loss=en-st*(1-slip)+fee*(en+st*(1-slip))
                        target=en+3*r
                        gain=target*(1-slip)-en-fee*(en+target*(1-slip))
                        if r/en>=.003 and r<=3*atr.iloc[i-1] and st>0 and loss>0 and gain/loss>=1.5:
                            qty=min(cash*.01/loss,cash/(en*(1+fee)))
                            if qty>0:
                                cash-=qty*en*fee;pos=(i,en,st,target,qty,-qty*en*fee)
                    if pos:
                        j,en,st,target,qty,entry_fee=pos;price=None
                        if limit and i-j>=limit:price=op
                        elif lo<=st:price=min(op,st)
                        elif hi>=target:price=target
                        elif i==ix[-1]:price=cl
                        if price is not None:
                            fill=price*(1-slip);net=qty*(fill-en)-qty*fill*fee;cash+=net;trades.append(net+entry_fee);pos=None
                    eq=cash+(pos[4]*(cl-pos[1]) if pos else 0);peak=max(peak,eq);dd=max(dd,1-eq/peak);equity.append(eq)
                tr=np.asarray(trades);loss=-tr[tr<0].sum();gain=tr[tr>0].sum();rets=pd.Series([1000]+equity).pct_change().dropna()
                bench=float((a.c.iloc[ix[-1]]/a.o.iloc[ix[0]]-1)*100)
                r=dict(symbol=SYMBOL,start=start,end=end,max_sessions=limit,cost_multiplier=cost,trades=len(tr),return_pct=float((cash/1000-1)*100),max_drawdown_pct=float(dd*100),profit_factor=float(gain/loss) if loss else None,sharpe=float(rets.mean()/rets.std()*np.sqrt(252)) if rets.std()>0 else None,buy_hold_pct=bench)
                results.append(r);print(json.dumps(r,allow_nan=False),flush=True)
    report=dict(symbol=SYMBOL,label="Daily adjusted OHLCV, long-only unlevered, no derivatives factors; adjusted price approximation, daily close drawdown; selected surviving assets; not matched intraday horizons",results=results)
    (OUT/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("FINAL_EQUITY",json.dumps(report,allow_nan=False),flush=True)
if __name__=="__main__":
    try:main()
    except Exception as e:
        (OUT/"error.json").write_text(json.dumps(dict(symbol=SYMBOL,error=str(e))))
        raise
