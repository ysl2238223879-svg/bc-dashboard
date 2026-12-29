"""Frozen intraday and lead-lag screens, pre-registered separately."""
from signal17b import H,stats,forward,inputs
from archive_cache import batch
from inputs17b import keys
from lab import save
import numpy as np
import pandas as pd

def run(lead):
    files=batch([k for k in keys() if '/monthly/' in k])
    btc,r=inputs(files,False)
    asset=btc
    if lead:
        eth=batch([k.replace('BTCUSDT','ETHUSDT') for k in keys() if '/monthly/' in k])
        asset,r=inputs(eth,False)
        files+=eth
    move=btc.c.shift().pct_change(4,fill_method=None)
    direction=np.sign(move)
    gap=(move-asset.c.shift().pct_change(4,fill_method=None))*direction
    rv=np.log(asset.c.shift()).diff().rolling(96).std()
    ix=asset.index
    mask=(ix.hour%4==0) if lead else (ix.dayofweek<5)&ix.hour.isin([10,11,12,13,14,15,16,17,18])
    t=ix[mask&(ix.minute==0)&(ix.year==(ix+25*H).year)&rv.notna()&move.notna()&(move!=0)]
    d=forward(pd.DataFrame(index=t),asset.o,r,t)
    rows=[]
    rng=np.random.default_rng(17)
    for level in ([.005,.0025,.0075] if lead else [14,13,15]):
        cases=t[gap[t]>level] if lead else t[t.hour==level]
        pool=t[gap[t]<=level] if lead else t[t.hour.isin([10,11,12,16,17,18])]
        groups=[]; fallback=0
        for x in cases:
            a=pool[(pool.year==x.year)&(direction[pool]==direction[x])]
            if lead:
                same=a[a.hour==x.hour]
                if len(same): a=same
                else: fallback+=1
            if not len(a): raise ValueError('no controls')
            groups.append(t.get_indexer((rv[a]-rv[x]).abs().nsmallest(5).index))
        ids=t.get_indexer(cases)
        draws=[rng.integers(len(g),size=1000) for g in groups]
        for m in [240,15,30,60,1440]:
            gross=d[m].values*direction[t].values
            net=gross-14
            edge=net[ids]-[net[g].mean() for g in groups]
            row=stats(cases,net[ids],edge,rng)
            row.update(level=level,minutes=m,gross=gross[ids].mean(),hour_fallback=fallback,
                       random_net=np.mean([net[g[v]].mean() for g,v in zip(groups,draws)]),
                       net_1_5x=net[ids].mean()-7,net_2x=net[ids].mean()-14)
            rows.append(row)
    save('signal17h' if lead else 'signal17g',dict(results=rows,eligible=len(t),units='bp per event; intervals net/edge'),files)
    print(rows[0])
