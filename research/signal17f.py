"""Two leg basis event diagnostic. PnL in bp of initial spot notional."""
from archive_cache import batch
from inputs17b import keys
from lab import bars,save
from signal17b import inputs,stats,H
import numpy as np
import pandas as pd

def main(isolate=None):
    futures=batch([k for k in keys() if '/monthly/' in k])
    spots=batch([k.replace('futures/um/','spot/') for k in keys() if '/klines/' in k])
    spot=isolate(spots) if isolate else bars(spots,'2022-01-01','2026-01-01','15min')
    perp,r=inputs(futures,False)
    b=(perp.c/spot.c-1).shift()
    window=b.shift().rolling(2880)
    z=(b-window.mean())/window.std()
    v=np.log(spot.c.shift()).diff().rolling(96).std()
    ix=b.index
    valid=np.ones(len(ix),dtype=bool)
    for g in ix[spot.o.isna()]:
        valid &= (ix<g-24*H-H/4)|(ix>g+720*H+H/4)
    excluded=int(((ix.hour%4==0)&(ix.minute==0)&(~valid)).sum())
    t=ix[valid&(ix.hour%4==0)&(ix.minute==0)&(ix.year==(ix+25*H).year)&(b>0)&np.isfinite(z)]
    cash=(r*perp.o[r.index]).reindex(ix,fill_value=0).cumsum()
    rows=[]
    rng=np.random.default_rng(17)
    for threshold in [2,1.5,2.5]:
        cases=t[z[t]>threshold]
        pool=t[z[t]<=threshold]
        groups=[];fallback=0
        for x in cases:
            same=pool[(pool.year==x.year)&(pool.hour==x.hour)]
            if not len(same):
                same=pool[pool.year==x.year];fallback+=1
            if not len(same): raise ValueError('no same-year controls')
            groups.append(t.get_indexer((v[same]-v[x]).abs().nsmallest(5).index))
        if len(groups)<2: raise ValueError('insufficient positive basis cases')
        draws=[rng.integers(len(g),size=1000) for g in groups]
        entry=t+H/4
        s=spot.o[entry].to_numpy()
        p=perp.o[entry].to_numpy()
        for m in (240,15,30,60,1440):
            end=entry+pd.Timedelta(minutes=m)
            se=spot.o[end].to_numpy()
            pe=perp.o[end].to_numpy()
            gross=(se-s+p-pe+cash[end].to_numpy()-cash[entry].to_numpy())*10000/s
            cost=7*(s+p+se+pe)/s
            net=gross-cost
            ids=t.get_indexer(cases)
            edge=net[ids]-[net[g].mean() for g in groups]
            row=stats(cases,net[ids],edge,rng)
            row.update(z=threshold,minutes=m,gross=gross[ids].mean(),cost=cost[ids].mean(),
                random_net=np.mean([net[g[d]].mean() for g,d in zip(groups,draws)]),hour_fallback=fallback,
                net_1_5x=(gross-1.5*cost)[ids].mean(),net_2x=(gross-2*cost)[ids].mean())
            rows.append(row)
    save('signal17fx' if isolate else 'signal17f',dict(excluded_grid_points=excluded,results=rows,eligible=len(t),units='bp/event per spot notional; intervals net,edge'),futures+spots)
    print(rows[0])
if __name__=='__main__': main()
