import json, os, hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from archive_cache import root,sha
here=Path(__file__).resolve().parent
def save(name,data,paths):
    data['inputs']={str(p.relative_to(root)):sha(p.read_bytes()) for p in paths}
    data['scope']='reused history only; no live trading'
    data['packages']={'pandas':pd.__version__,'numpy':np.__version__}
    p=here/'decisions'/(name+'.json')
    p.parent.mkdir(exist_ok=True)
    tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=1,allow_nan=False,default=lambda x:x.item())+'\n')
    tmp.replace(p)
def bars(paths,start,end,freq):
    rows=[]
    for f in paths:
        d=pd.read_csv(f,header=None,usecols=range(6),dtype=str)
        if d.iloc[0,0]=='open_time': d=d.iloc[1:]
        ts=d[0].astype('int64')
        d=d.iloc[:,1:].astype(float)
        d.columns=['o','h','l','c','v']
        d.index=pd.to_datetime(ts,unit='us' if ts.iloc[0]>=10**15 else 'ms')
        rows.append(d)
    a=pd.concat(rows)
    if not a.index.equals(pd.date_range(start,end,freq=freq,inclusive='left')): raise ValueError('gap/duplicate')
    if not (np.isfinite(a.values).all() and (a.l>0).all() and (a.v>=0).all() and
            (a.l<=a[['o','c']].min(axis=1)).all() and (a.h>=a[['o','c']].max(axis=1)).all()):
        raise ValueError('bad OHLCV')
    return a
