"""OKX spot 4H cross-check. Public historical candles only; same fixed costs as Binance."""
from archive_cache import root
import subprocess
from lab import save
from recheck07 import simulate,symbols,metrics
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import json
from pathlib import Path
step=14400000
start=int(pd.Timestamp("2022-01-01",tz='UTC').timestamp()*1000)-1200*step
end=int(pd.Timestamp("2026-12-01",tz='UTC').timestamp()*1000)
def chunk(job):
    s,after=job
    p=root/'okx'/s/(str(after)+'.json')
    p.parent.mkdir(parents=True,exist_ok=True)
    url=f'https://www.okx.com/api/v5/market/history-candles?instId={s}-USDT&bar=4H&after={after}&limit=100'
    raw=p.read_bytes() if p.exists() else subprocess.check_output(["curl","-fsS","--max-time","25","--retry","2",url])
    d=json.loads(raw)
    if d.get('code')!='0': raise ValueError((job,d.get('msg')))
    rows=d['data']
    ts=[int(x[0]) for x in rows]
    if ts!=list(range(after-step,after-101*step,-step)) or not all(x[-1]=='1' for x in rows):
        raise ValueError((job,'unexpected timestamps or partial bars',len(ts),ts[:1]))
    if not p.exists():
        tmp=p.with_suffix('.part')
        tmp.write_bytes(raw)
        tmp.replace(p)
    return p
def collect():
    jobs=[(s,a) for a in range(end,start,-100*step) for s in symbols]
    with ThreadPoolExecutor(6) as pool: return list(pool.map(chunk,jobs))
def main():
    files=collect()
    panels=[]
    for s in symbols:
        rows=[x[:6] for p in files if p.parent.name==s for x in json.loads(p.read_bytes())['data'] if int(x[0])>=start]
        a=pd.DataFrame(rows,columns=['ts','o','h','l','c','v'])
        a.index=pd.to_datetime(a.pop('ts').astype('int64'),unit='ms')
        a=a.astype(float).sort_index()
        if not a.index.equals(pd.to_datetime(np.arange(start,end,step),unit='ms')): raise ValueError('gap')
        if not (np.isfinite(a.values).all() and (a.l>0).all() and (a.v>=0).all() and
                (a.l<=a[['o','c']].min(axis=1)).all() and (a.h>=a[['o','c']].max(axis=1)).all()):
            raise ValueError('invalid candle')
        panels.append(a)
    out={'note':'same dates, correlated assets, same assumed cost; not independent future validation'}
    for label,left,right in [('2022-25','2022-01-01','2026-01-01'),('2026JanNov','2026-01-01','2026-12-01')]:
        out[label]={}
        for k in [1,1.5,2]:
            runs=[simulate(a[(a.index>=pd.Timestamp(left)-pd.Timedelta(days=200))&(a.index<pd.Timestamp(right))],k*.0007) for a in panels]
            out[label][str(k)]={**metrics(np.mean([p for p,t in runs],axis=0)),'n':sum(len(t) for p,t in runs)}
    print(out)
    save('venue07',out,files)
if __name__=='__main__':main()
