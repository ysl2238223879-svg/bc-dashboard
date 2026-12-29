"""Reproduce archived results before running pre-registered diagnostics."""
import numpy as np
import pandas as pd
import json
from archive_cache import batch,spot
from lab import here,save,bars
from vol_entry import sized
from exit_review import metrics
symbols=['BTC','ETH','SOL']
def simulate(a,fee,up=20,down=10,delay=0):
    enter=(a.c>a.h.shift().rolling(up*6).max()).shift(1+delay)
    leave=(a.c<a.l.shift().rolling(down*6).min()).shift(1+delay)
    vol=a.c.pct_change().rolling(180).std().shift(1+delay)*np.sqrt(2190)
    o,c=a.o.to_numpy(),a.c.to_numpy()
    cash=1.
    q=0.
    trades=[]
    equity=[1.]
    for i in range(1200+delay,len(a)):
        if q and leave.iat[i]:
            cash+=q*o[i]*(1-fee)
            trades.append([entry-1200,i-1200,w,cash/before-1])
            q=0.
        elif not q and enter.iat[i]:
            w=min(1.,.4/vol.iat[i]) if vol.iat[i]>0 else 1.
            before,entry=cash,i
            q=cash*w/(o[i]*(1+fee))
            cash-=cash*w
        equity.append(cash+q*c[i])
    if q:
        equity[-1]-=q*c[-1]*fee
        trades.append([entry-1200,len(a)-1200,w,equity[-1]/before-1])
    return np.array([1.]*delay+equity),trades

def diagnostic(data,key,old):
    out={}
    ix=data[0].index[1200:]
    n=len(ix)
    for k in [1,2,1.5]:
        f=.0007*k
        runs=[simulate(a,f) for a in data]
        for a,(p,tr) in zip(data,runs):
            ref=sized(list(a.itertuples(name=None)),k,'vol')[0]
            np.testing.assert_allclose(p,ref,atol=1e-9,rtol=0)
        base=np.mean([p for p,tr in runs],axis=0)
        m=metrics(base)
        if m!=old[key][str(k)]['base'] and any(m[x]!=old[key][str(k)]['base'][x] for x in m):
            raise ValueError((key,k,m,old[key][str(k)]['base']))
        out[str(k)]=m
    hold=[np.r_[1,a.c.values[1200:]/a.o.iat[1200]/(1+f)] for a in data]
    for p in hold: p[-1]*=1-f
    curves=dict(base=base,BTC=hold[0],ETH=hold[1],basket=np.mean(hold,axis=0),
                cash=np.ones_like(base),late=np.mean([simulate(a,f,delay=1)[0] for a in data],axis=0))
    def yearly(p):
        return {str(y):metrics(p[t[0]:t[-1]+2]) for y in ix.year.unique() for t in [np.where(ix.year==y)[0]]}
    grid={f'{u}/{v}':metrics(np.mean([simulate(a,f,u,v)[0] for a in data],axis=0))
          for u in (16,20,24) for v in (8,10,12)}
    # Jointly rotate entry/exit masks over cyclic open-to-open returns, preserving lengths.
    rng=np.random.default_rng(7)
    shifts=rng.integers(1,n,1000)
    rand=np.zeros(len(shifts))
    ledger=[]
    for name,a,(p,tr) in zip(symbols,data,runs):
        prices=np.r_[a.o.values[1200:],a.c.iat[-1]]
        chain=np.r_[0,np.cumsum(np.tile(np.diff(np.log(prices)),2))]
        eq=np.ones(len(shifts))
        for i,j,w,g in tr:
            eq*=1+w*(np.exp(chain[j+shifts]-chain[i+shifts])*(1-f)/(1+f)-1)
            ledger.append([name,str(ix[i]),str(ix[j]) if j<n else 'end',w,g,p[i]*g/3])
        np.testing.assert_allclose(np.prod([1+t[3] for t in tr]),p[-1])
        rand+=eq/3
    best=max(ledger,key=lambda x:x[5])
    no_best=base[-1]-runs[symbols.index(best[0])][0][-1]/3*best[4]/(1+best[4])
    mom=data[0].c.pct_change(180).shift().iloc[1200:].values
    regime=np.where(mom>.10,'up',np.where(mom<-.10,'down','side'))
    attribution={r:{name:round(100*np.diff(p)[regime==r].sum(),4) for name,p in curves.items()} for r in ('up','down','side')}
    return dict(cost_replay=out,comparison={s:metrics(p) for s,p in curves.items()},annual={s:yearly(p) for s,p in curves.items()},
                regime_contribution_pp=attribution,grid=grid,random_net_percentiles_5_50_95=np.percentile(100*(rand-1),[5,50,95]).tolist(),
                without_largest_pnl_net_pct=100*(no_best-1),largest=best,
                trade_fields=['asset','entry_utc','exit_utc','weight','sleeve_return_fraction','initial_portfolio_pnl_fraction'],trades=ledger)
def main():
    files=batch(spot())
    data=[bars([p for p in files if p.name.startswith(s)],'2021-06-01','2026-12-01','4h') for s in symbols]
    old=json.loads((here/'decisions/trend07.json').read_text())['periods']
    out={}
    for name,start,end in [('2022-25','2022-01-01','2026-01-01'),('2026JanNov','2026-01-01','2026-12-01')]:
        out[name]=diagnostic([a[(a.index>=pd.Timestamp(start)-pd.Timedelta(days=200))&(a.index<pd.Timestamp(end))] for a in data],name,old)
        print(name,out[name]['comparison'],out[name]['random_net_percentiles_5_50_95'])
    save('recheck07',out,files)
if __name__=='__main__': main()
