"""BTC funding reversal event study. Exploratory only. Run with Python, numpy and pandas."""
import hashlib, json, time, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen
import numpy as np
import pandas as pd

def fetch(job):
    month,kind=job
    sym='BTCUSDT'
    folder='fundingRate/BTCUSDT' if kind=='fundingRate' else 'klines/BTCUSDT/15m'
    p=Path(f'{sym}-{kind}-{month}.zip')
    url=f'https://data.binance.vision/data/futures/um/monthly/{folder}/{p}'
    for retry in range(4):
        try:
            if not p.exists():
                p.write_bytes(urlopen(url,timeout=28).read())
            with zipfile.ZipFile(p) as z:
                if z.testzip() is not None: raise zipfile.BadZipFile()
            return p
        except (OSError,zipfile.BadZipFile):
            if retry==3: raise
            if p.exists(): p.unlink()
            time.sleep(2**retry)

def collect():
    jobs=[(str(m),k) for m in pd.period_range('2021-12','2025-12',freq='M')
          for k in ['15m','fundingRate']]
    with ThreadPoolExecutor(8) as pool:
        for f in pool.map(fetch,jobs): print(f,flush=True)

def series(k):
    frames=[]
    for m in pd.period_range('2021-12','2025-12',freq='M'):
        f=Path(f'BTCUSDT-{k}-{m}.zip')
        d=pd.read_csv(f,header=None,usecols=[0,1 if k=='15m' else 2])
        t=pd.to_numeric(d.iloc[:,0],errors='coerce')
        assert t.isna().sum()<=1
        stamp=pd.to_datetime(t.dropna().astype('int64'),unit='ms')
        assert (stamp.dt.to_period('M')==m).all(), f
        frames.append(pd.Series(d.iloc[t.notna().to_numpy(),1].astype(float).values,index=stamp))
    a=pd.concat(frames)
    assert a.index.is_unique and a.index.is_monotonic_increasing
    return a

def study():
    p=series('15m')
    r=series('fundingRate')
    print(len(p),len(r),r.index[:3])
    assert p.gt(0).all() and np.isfinite(r).all()
    assert (r.index-r.index.floor('8h')).max()<pd.Timedelta(seconds=60)
    r.index=r.index.floor('8h')
    assert r.index.equals(pd.date_range('2021-12-01','2025-12-31 16:00',freq='8h'))
    p=p.reindex(pd.date_range('2021-12-01','2025-12-31 23:45',freq='15min'))
    z=(r-r.shift().rolling(90).mean())/r.shift().rolling(90).std()
    v=np.log(p).diff().rolling(96).std().reindex(r.index)
    trend=p.diff(96).reindex(r.index)>0
    full=p.notna().rolling(194).sum().shift(-97).reindex(r.index)==194
    good=full & z.notna() & (r.index.year==(r.index+pd.Timedelta(minutes=1455)).year) & (r.index.year>=2022)
    idx=r.index[good]
    assert len(idx)>4000
    entry=p.shift(-1)[idx]
    fee=(r*p[r.index]).rolling(3).sum().shift(-3)[idx]/entry
    results=[]
    rng=np.random.default_rng(17)
    for threshold in [2,1.5,2.5]:
        flag=(z[idx].abs()>=threshold)&(z[idx]*r[idx]>0)
        cases=idx[flag]
        controls=[]
        for t in cases:
            pool=idx[(~flag)&(idx.year==t.year)&(idx.hour==t.hour)&(trend[idx]==trend[t])]
            assert len(pool)>=10
            nearest=(v[pool]-v[t]).abs().nsmallest(10).index
            controls.append(idx.get_indexer(nearest))
        controls=np.array(controls)
        sign=-np.sign(r[cases].values)
        draws=rng.integers(0,10,(len(cases),1000))
        for h in [16,1,2,4,96]:
            y=((p.shift(-1-h)[idx]/entry-1-(fee if h==96 else 0))*10000).values
            gross=y[flag.values]*sign
            base=y[controls]*sign[:,None]
            sampled=np.take_along_axis(base,draws,axis=1)
            excess=gross-base.mean(axis=1)
            net=gross-14
            assert np.isfinite(net).all() and np.isfinite(excess).all()
            groups=pd.DataFrame(dict(net=net,edge=excess),index=cases).groupby(cases.to_period('M'))
            block=groups.sum().values
            count=groups.size().values
            weights=rng.multinomial(len(block),np.ones(len(block))/len(block),20000)
            boot=weights@block/(weights@count)[:,None]
            def interval(a):
                return np.quantile(boot,[a/2,1-a/2],axis=0).round(3).tolist()
            row=dict(z=threshold,minutes=h*15,n=len(net),months=len(block),long=int(sum(sign>0)),
                     gross=gross.mean(),net=net.mean(),stress=[net.mean()-7,net.mean()-14],
                     random_net=sampled.mean()-14,edge=excess.mean(),win=float((net>0).mean()),
                     net_q05_50_95=np.quantile(net,[.05,.5,.95]).tolist(),
                     ci95_net_edge=interval(.05),bonferroni15_net_edge=interval(.05/15),
                     annual={str(year):[int(sum(cases.year==year)),net[cases.year==year].mean(),excess[cases.year==year].mean()] for year in range(2022,2026)})
            results.append(row)
            if h==16: print(row)
    output=dict(control_note="random_net uses 1000 draws. edge uses exact 10-candidate mean. Monthly intervals approximate and conditional on matched pools.",unit='bp per event, not portfolio returns',annual_fields=['n','net','edge'],eligible=len(idx),
                missing_bars=int(p.isna().sum()),results=results,
                archive_sha256={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(Path().glob('BTCUSDT-*.zip'))})
    Path('signal17.json').write_text(json.dumps(output,indent=2,allow_nan=False,default=int)+'\n')

if __name__=='__main__':
    collect()
    study()
