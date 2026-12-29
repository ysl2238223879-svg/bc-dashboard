"""07L: fixed execution matrix. Historical diagnostics, no order routing."""
import json
import numpy as np
import pandas as pd
from archive_cache import batch,spot,root,sha
from lab import here,save
from recheck07 import symbols,simulate,metrics
import venue07

PERIODS={'2022-25':('2022-01-01','2026-01-01'),'2026JanNov':('2026-01-01','2026-12-01')}
SIZES=(1000,10000,100000) # hypothetical USDT, not user balances

def panel(files,s,venue):
    if venue=='okx':
        rows=[x[:6]+[x[7]] for f in files if f.parent.name==s for x in json.loads(f.read_bytes())['data']]
        a=pd.DataFrame(rows,dtype=float)
        a.index=pd.to_datetime(a.pop(0).astype('int64'),unit='ms')
        a=a.sort_index()
    else:
        parts=[]
        for f in files:
            if not f.name.startswith(s):continue
            d=pd.read_csv(f,header=None,usecols=[0,1,2,3,4,5,7],dtype=str)
            if d.iloc[0,0]=='open_time':d=d.iloc[1:]
            ts=d.pop(0).astype('int64')
            d.index=pd.to_datetime(ts,unit='us' if ts.iloc[0]>=10**15 else 'ms')
            parts.append(d.astype(float))
        a=pd.concat(parts)
    a.columns=['o','h','l','c','v','quote']
    return a

def window(a,left,right):
    start=pd.Timestamp(left)-pd.Timedelta(days=200)
    a=a[(a.index>=start)&(a.index<pd.Timestamp(right))]
    if not a.index.equals(pd.date_range(start,right,freq='4h',inclusive='left')):
        raise ValueError('gap, duplicate or unsorted')
    if not (np.isfinite(a.values).all() and (a.l>0).all() and (a.v>=0).all() and (a.quote>=0).all()
            and (a.l<=a[['o','c']].min(axis=1)).all() and (a.h>=a[['o','c']].max(axis=1)).all()):
        raise ValueError('invalid OHLCV')
    # Positive quote turnover must imply a volume-weighted price inside the candle.
    if ((a.quote<a.v*a.l*.9999)|(a.quote>a.v*a.h*1.0001)).any():
        raise ValueError('quote turnover inconsistent')
    return a

def scenario(data,delay,bp):
    f=(10.5+bp)/10000
    ix=data[0].index[1200:]
    runs=[simulate(a,f,delay=delay) for a in data]
    eq=np.mean([p for p,_ in runs],axis=0)
    held=np.mean([np.r_[1,a.c.values[1200:]/a.o.iat[1200]/(1+f)] for a in data],axis=0)
    held[-1]*=1-f
    ledger=[]; turnovers=[]
    for s,a,(p,tr) in zip(symbols,data,runs):
        for i,j,w,g in tr:
            # Only previous closed candle, including for forced end-of-sample liquidation.
            for pos in (i,j):
                turnovers.append(a.quote.iat[1200+min(pos,len(ix)-1)-1])
            ledger.append((p[i]*g/3,s,str(ix[i]),g,p[-1]))
        np.testing.assert_allclose(np.prod([1+t[3] for t in tr]),p[-1],rtol=1e-10)
    pnl,s,t,g,terminal=max(ledger)
    net_ex=100*(eq[-1]-terminal*g/(1+g)/3-1)
    v=np.array(turnovers)
    cap={str(size):{'p50_p95_max_pct':np.percentile(100*size/v[v>0],[50,95,100]).tolist() if (v>0).any() else None,
                    'zero_volume':int(sum(v==0))} for size in SIZES}
    annual={str(y):metrics(eq[k[0]:k[-1]+2]) for y in ix.year.unique() for k in [np.where(ix.year==y)[0]]}
    return dict(delay_hours=4*delay,extra_bp=bp,cost_bp=10.5+bp,**metrics(eq),n=len(ledger),
        hold=metrics(held),cash_pct=0,annual=annual,without_best_pct=net_ex,
        largest=[s,t,pnl],capacity=cap,worst_trade_sleeve_pct=100*min(x[3] for x in ledger))

def run(venue,files):
    ref=json.loads((here/'decisions'/('venue07.json' if venue=='okx' else 'recheck07.json')).read_text())
    changed=[str(p.relative_to(root)) for p in files if ref['inputs'].get(str(p.relative_to(root)))!=sha(p.read_bytes())]
    print(venue,'input hash differences',len(changed),flush=True)
    panels=[panel(files,s,venue) for s in symbols]
    result={'changed_inputs':changed}
    for key,dates in PERIODS.items():
        data=[window(a,*dates) for a in panels]
        rows=[scenario(data,d,b) for d in range(3) for b in [0,5,10,25,50]]
        target=ref[key]['1.5'] if venue=='okx' else ref[key]['comparison']['base']
        if any(rows[0][k]!=target[k] for k in ('net','dd4h')): raise ValueError((venue,key,'baseline mismatch'))
        if venue=='binance' and rows[5]['net']!=ref[key]['comparison']['late']['net']: raise ValueError('late mismatch')
        result[key]=rows
        print(venue,key,rows[7]['net'],rows[7]['dd4h'],rows[7]['without_best_pct'],flush=True)
    return result

def main():
    spotfiles=batch(spot())
    b=run('binance',spotfiles)
    okfiles=venue07.collect()
    o=run('okx',okfiles)
    save('stress07',dict(binance=b,okx=o,primary=dict(delay_hours=4,extra_bp=10),
         note='Percent cumulative, independent starts. Hold uses same costs at endpoints. Capacity is fixed hypothetical USDT divided by preceding 4h quote volume in percent, not L2. End exits use final close. No live orders.'),spotfiles+okfiles)
if __name__=='__main__': main()
