"""Pre-registered OI contraction pilot. Event returns, never portfolio PnL."""
from archive_cache import batch
from inputs17b import keys
from lab import bars,save
import numpy as np
import pandas as pd
H=pd.Timedelta(hours=1)

def inputs(files,need_oi=True):
    px=bars([f for f in files if '-15m-' in f.name],'2022-01-01','2026-01-01','15min')
    funds,oi,days=[],[],[]
    for f in files:
        if 'fundingRate' in f.name:
            df=pd.read_csv(f)
            t=pd.to_datetime(df.calc_time,unit='ms')
            assert (t-t.dt.floor('8h')).max()<pd.Timedelta(minutes=1)
            funds.append(pd.Series(df.last_funding_rate.values,index=t.dt.floor('8h')))
        if 'metrics' in f.name:
            df=pd.read_csv(f)
            assert df.symbol.eq('BTCUSDT').all()
            oi.append(pd.Series(df.sum_open_interest.values,index=pd.to_datetime(df.create_time)))
            days.append(pd.Timestamp(f.stem[-10:]))
    rates=pd.concat(funds)
    assert rates.index.equals(pd.date_range('2022-01-01','2025-12-31 16:00',freq='8h'))
    assert np.isfinite(rates).all()
    if not need_oi: return px,rates
    interest=pd.concat(oi)
    interest=interest[~interest.index.duplicated(keep=False)]
    times=pd.DatetimeIndex([d+h*H for d in days for h in [4,8,12,16,20]])
    return px,rates,interest,times

def features(px,rates,oi,t):
    p=px.o
    prior=px.c.shift(1)
    vol=px.v.rolling(16).sum().shift(1)
    prev=pd.concat([vol.shift(16*j) for j in range(1,15)],axis=1)
    price=prior.pct_change(16,fill_method=None)
    d=pd.DataFrame(dict(move=price,volume=vol/prev.median(axis=1,skipna=False),
                        rv=np.log(prior).diff().rolling(96).std())).loc[t]
    d['oi']=oi.reindex(t).where(lambda s:s>0)/oi.reindex(t-4*H).where(lambda s:s>0).values-1
    return forward(d,p,rates,t)

def forward(d,p,rates,t):
    cumulative=(rates*p.loc[rates.index]).reindex(p.index,fill_value=0).cumsum()
    for m in (15,30,60,240,1440):
        # BTC settles every eight hours. No entry or exit lies on a settlement.
        entry=t+H/4
        end=entry+pd.Timedelta(minutes=m)
        assert (entry.year==end.year).all()
        d[m]=10000*(p[end].values-p[entry].values-cumulative[end].values+cumulative[entry].values)/p[entry].values
    return d

def stats(t,net,edge,rng):
    df=pd.DataFrame({'net':net,'edge':edge},index=t)
    g=df.groupby(t.to_period('M'))
    n=g.size().values
    weights=rng.multinomial(len(n),np.ones(len(n))/len(n),20000)
    sim=weights@g.sum().values/(weights@n)[:,None]
    def ci(a):return np.quantile(sim,[a/2,1-a/2],axis=0).round(4).tolist()
    result=dict(n=len(net),months=len(n),net=net.mean(),edge=edge.mean(),win=(net>0).mean(),
        q05_50_95=np.quantile(net,[.05,.5,.95]).tolist(),ci95=ci(.05),adjusted15=ci(.05/15),
        annual={str(k):[len(a),a.net.mean(),a.edge.mean()] for k,a in df.groupby(t.year)})
    return result

def study(d,compression=False,flow=False):
    if flow: compression=True
    valid=d.replace([np.inf,-np.inf],np.nan).dropna()
    a=valid[valid.move!=0] if compression else valid[(valid.volume>1)&(valid.move!=0)]
    rows=[]
    rng=np.random.default_rng(17)
    for threshold in ([.10,.05,.15] if flow else [.2,.1,.3] if compression else [.005,0,.01]):
        fired=a.move.abs()>threshold if flow else a.width<a[threshold] if compression else a.oi < -threshold
        times=[]; matches=[]; fallback=0
        for t in a.index[fired]:
            pool=a[(~fired)&(a.index.year==t.year)&(a.move*a.at[t,'move']>0)]
            if pool.empty: continue
            same=pool[pool.index.hour==t.hour]
            if not same.empty: pool=same
            else: fallback+=1
            matches.append((pool.rv-a.at[t,'rv']).abs().nsmallest(5).index)
            times.append(t)
        ix=pd.DatetimeIndex(times)
        if len(ix)<2: raise ValueError('too few events')
        sign=(1 if compression else -1)*np.sign(a.loc[ix,'move'].values)
        draws=[rng.integers(len(pool),size=1000) for pool in matches]
        for m in [240,15,30,60,1440]:
            gross=a.loc[ix,m].values*sign
            pools=[a.loc[j,m].values*s for j,s in zip(matches,sign)]
            edge=gross-np.array([x.mean() for x in pools])
            row=stats(ix,gross-14,edge,rng)
            row.update(min_oi_drop=threshold,minutes=m,unmatched=int(fired.sum())-len(ix),hour_fallback=fallback,
                       random_net=np.mean([v[k].mean() for v,k in zip(pools,draws)])-14,
                       gross=gross.mean(),net_1_5x=gross.mean()-21,net_2x=gross.mean()-28)
            if compression: row["imbalance" if flow else "width_quantile"]=row.pop("min_oi_drop")
            rows.append(row)
    return dict(scheduled=len(d),missing_oi=None if compression else int(d.oi.isna().sum()),complete=len(valid),eligible=len(a),
                units='basis points/event, win in fractions; CI columns net and edge; annual n/net/edge',
                caveats='conditional matched controls, repeated controls, overlapping windows'+('' if compression else '; four dates/month only'),
                results=rows)
def main():
    files=batch(list(keys()))
    d=features(*inputs(files))
    result=study(d)
    print({k:v for k,v in result.items() if k!='results'},result['results'][0])
    save('signal17b',result,files)
if __name__=='__main__': main()
