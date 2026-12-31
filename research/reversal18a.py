"""Weekly laggard test on seen data, long or cash only. No external strategy code."""
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np

HERE=Path(__file__).resolve().parent
SYMS=('BTC','ETH','SOL')
LOOKBACKS=(7,14,28)
COST=(10.5,7,14)
PERIODS={'2022-25':(2022,2025),'2026JanNov':(2026,2026)}


def sources():
    return [f'spot/monthly/klines/{s}USDT/1d/{s}USDT-1d-{y}-{m:02}.zip'
            for y in range(2021,2027) for m in range(1,13) if 202112<=y*100+m<=202611
            for s in SYMS]


def calendar():
    from datetime import date,timedelta
    d=date(2022,1,4)
    while d+timedelta(days=7)<date(2026,12,1):
        if d.year==(d+timedelta(days=7)).year:
            yield d
        d+=timedelta(days=7)


def features(frames, d):
    from datetime import timedelta
    # Tuesday execution. Sunday (d-2) closes at Monday 00:00 UTC.
    def at(offset,field):
        return np.array([a.at[str(d+timedelta(days=offset)),field] for a in frames])
    signals=[(at(-2,'c')/at(-2-days,'c')-1).tolist() for days in LOOKBACKS]
    return dict(entry=str(d),ranks=signals,forward=(at(7,'o')/at(0,'o')-1).tolist())


def metrics(r,basket,years,blocks):
    nav=np.cumprod(np.r_[1.,1.+r])
    paired=np.column_stack([r,r-basket])
    averages=paired[blocks].mean(axis=1)*100
    alpha=.05/(3*3*2*2)
    ci=np.quantile(averages,[alpha/2,1.-alpha/2],axis=0)
    return dict(n=len(r),net_pct=100*(nav[-1]-1),basket_pct=100*(np.prod(1+basket)-1),
                worst_pct=100*r.min(),p05_pct=100*np.quantile(r,.05),
                weekly_dd_pct=100*(1-nav/np.maximum.accumulate(nav)).max(),win_rate=(r>0).mean(),
                mean_net_edge_pct=(paired.mean(axis=0)*100).tolist(),adjusted_lo_hi_pct=ci.tolist(),
                annual={str(y):dict(n=int(sum(years==y)),net_pct=100*(np.prod(1+r[years==y])-1),
                                    basket_pct=100*(np.prod(1+basket[years==y])-1))
                        for y in np.unique(years)})


def evaluate(rows):
    if [r['entry'] for r in rows]!=list(map(str,calendar())):
        raise ValueError('weekly calendar mismatch')
    signals=np.array([r['ranks'] for r in rows],dtype=float)
    future=np.array([r['forward'] for r in rows],dtype=float)
    year=np.array([int(r['entry'][:4]) for r in rows])
    if (signals.shape!=(len(rows),3,3) or future.shape!=(len(rows),3)
            or not all(np.isfinite(x).all() and x.min()>-1 for x in (signals,future))):
        raise ValueError('invalid weekly observations')
    result={}
    rng=np.random.default_rng(18)
    for label,(start,end) in PERIODS.items():
        mask=(year>=start)&(year<=end)
        n=int(mask.sum())
        starts=rng.integers(0,n,(10000,(n+3)//4))
        blocks=(starts[:,:,None]+np.arange(4)).reshape(10000,-1)[:,:n]%n
        result[label]={}
        for index,days in enumerate(LOOKBACKS):
            chosen=np.argmin(signals[mask,index,:],axis=1)
            gross=future[mask][np.arange(n),chosen]
            for bp in COST:
                multiplier=(1-bp/1e4)/(1+bp/1e4)
                r=(1+gross)*multiplier-1
                basket=(1+future[mask].mean(axis=1))*multiplier-1
                key=f'{days}d_{bp}bp'
                result[label][key]=metrics(r,basket,year[mask],blocks)
    return result


def check(data):
    if set(data['inputs'])!=set(sources()) or not all(re.fullmatch('[a-f0-9]{64}',h) for h in data['inputs'].values()):
        raise ValueError('missing archive hash')
    def compare(x,y):
        if isinstance(x,dict):
            return x.keys()==y.keys() and all(compare(x[k],y[k]) for k in x)
        return np.allclose(x,y,rtol=1e-10,atol=1e-10)
    if not compare(evaluate(data['weeks']),data['results']):
        raise ValueError('weekly replay mismatch')


if __name__=='__main__':
    from archive_cache import batch,root
    from lab import bars
    paths=batch(sources())
    frames=[bars([p for p in paths if p.name.startswith(s)],'2021-12-01','2026-12-01','1d') for s in SYMS]
    obs=[features(frames,d) for d in calendar()]
    obj=dict(inputs={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
             weeks=obs,results=evaluate(obs))
    (HERE/'decisions/reversal18a.json').write_text(json.dumps(obj,allow_nan=False,separators=(',',':'))+'\n')
