"""Overlap overlay. Historical diagnostics only. All four ledgers pay costs."""
import hashlib
import json
import math
from pathlib import Path
import numpy as np
import tail07u as source

SPEC={'lane':'risk','dependencies':['tail07u.py','archive_cache.py','lab.py',
        'decisions/recheck07.json','decisions/overlap07t.json','decisions/tail07u.json']}
HOME=Path(__file__).resolve().parent
FRACTIONS={'2/3':2/3,'1/2':.5,'5/6':5/6}
FEES=(10.5,20.5)
NBOOT=5000


def read(name):
    return json.loads((HOME/'decisions'/(name+'.json')).read_text())


def orders(stamps,trades):
    # Frozen entries/exits at the open. The overlay learns the resulting state
    # only after that bar closes. The exit date is never used to size an entry.
    entries=np.zeros((len(stamps),3))
    live=np.zeros_like(entries,dtype=bool)
    lookup={t:i for i,t in enumerate(stamps)}
    if len(lookup)!=len(stamps):
        raise ValueError('duplicate bar')
    for symbol,a,b,w,_,_ in trades:
        start,end=lookup[a],lookup[b]
        j=source.SYMS.index(symbol)
        if start>=end or live[start:end,j].any() or not 0<w<=1:
            raise ValueError('invalid baseline trade')
        live[start:end,j]=True
        entries[start,j]=w
    return entries,live


def path(o,c,orders_,bp,multiplier=1.,scale=1.):
    fees=bp/10000
    entries,live=orders_
    n=len(c)
    prior=np.r_[False,live.all(axis=1)[:-1]]
    factor=np.where(prior,multiplier,1.)*scale
    changes=(np.diff(factor,prepend=factor[0])!=0) | (entries>0).any(axis=1)
    changes |= (np.diff(live,axis=0,prepend=np.zeros((1,3),bool))).any(axis=1)
    changes[0]=True
    ix=np.r_[np.flatnonzero(changes),n]
    cash=np.ones(3)/3
    qty=np.zeros(3)
    full=np.zeros(3)
    nav=np.empty(n)
    risk=np.empty(n)
    volume=np.zeros(n)
    for a,b in zip(ix[:-1],ix[1:]):
        px=o[a]
        new=entries[a]>0
        full[~live[a]]=0.
        full[new]=cash[new]*entries[a,new]/(px[new]*(1+fees))
        target=full*factor[a]
        # Restoring full notional after a rally is capped by that sleeve's cash.
        move=np.minimum(target-qty,cash/(px*(1+fees)))
        cash-=px*(move+np.abs(move)*fees)
        qty+=move
        if min(cash.min(),qty.min()) < -1e-11:
            raise ValueError('borrowed cash or short')
        np.maximum(cash,0,out=cash)
        volume[a]=np.abs(move)@px
        risk[a:b]=c[a:b]@qty
        nav[a:b]=risk[a:b]+cash.sum()
    volume[-1]+=risk[-1]
    nav[-1]-=fees*risk[-1]
    # Exposure marked just before any final liquidation.
    invested=risk/(nav+np.r_[np.zeros(n-1),fees*risk[-1]])
    return dict(nav=nav,returns=nav/np.r_[1.,nav[:-1]]-1,volume=volume,exposure=invested)


def metric(p):
    return np.std(p['returns'],ddof=1)*math.sqrt(2190)


def match(simulate, measure, target):
    lo,hi=0.,1.
    if measure(simulate(hi))<=target:
        return hi,simulate(hi)
    for _ in range(24):
        m=(lo+hi)/2
        if measure(simulate(m))<target:
            lo=m
        else:
            hi=m
    return hi,simulate(hi)


def stats(p,ref,mask):
    r=p['returns'][mask]
    v=np.r_[1.,np.cumprod(1+r)]
    a=ref['returns'][mask]
    return dict(n=len(r),net=100*(v[-1]-1),dd=100*np.max(1-v/np.maximum.accumulate(v)),
                turnover=float(p['volume'][mask].sum()),exposure=float(p['exposure'][mask].mean()),
                worst5_mean_pct=100*np.sort(r)[:math.ceil(len(r)*.05)].mean(),
                missed_positive_pp=100*np.maximum(a-r,0)[a>0].sum(),
                vol=100*np.std(r,ddof=1)*math.sqrt(2190))


def paired(p,control):
    # Paired circular 42-bar (one week) blocks. Use identical block draws.
    diff=np.log1p(p['returns'])-np.log1p(control['returns'])
    n=len(diff)
    rng=np.random.default_rng(7107)
    ix=rng.integers(0,n,size=(NBOOT,math.ceil(n/42)))
    cs=np.r_[0.,np.cumsum(np.r_[diff,diff[:42]])]
    lengths=np.full(ix.shape[1],42)
    lengths[-1]=n-(len(lengths)-1)*42
    draws=100*(cs[ix+lengths]-cs[ix]).sum(axis=1)
    alpha=.05/6
    return dict(log_net_difference_pp=100*diff.sum(),
                adjusted95_log_pp=np.quantile(draws,[alpha/2,1-alpha/2]).tolist())


def study(raw,stamps,o,c):
    entry,live=orders(stamps,raw['trades'])
    years=np.array([t[:4] for t in stamps])
    passive=np.zeros_like(o)
    passive[0]=1.
    hold=(passive,np.ones_like(live))
    out={}
    for fee in FEES:
        base=path(o,c,(entry,live),fee)
        for name,m in FRACTIONS.items():
            changed=path(o,c,(entry,live),fee,m)
            exp=lambda p:p['exposure'].mean()
            fixed,scaled=match(lambda z:path(o,c,(entry,live),fee,scale=z),exp,exp(changed))
            w,passive_ledger=match(lambda z:path(o,c,hold,fee,scale=z),metric,metric(changed))
            controls={'base':base,'fixed':scaled,'passive':passive_ledger}
            paths=dict(controls,overlay=changed)
            def panel(mask):
                return {k:stats(p,base,mask) for k,p in paths.items()}
            out[f'{fee}_{name}']=dict(fixed=fixed,passive=w,
                period=panel(np.ones(len(c),bool)),
                annual={str(y):panel(years==y) for y in np.unique(years)},
                paired={k:paired(changed,p) for k,p in controls.items()})
    return dict(grid=out,active_counts=np.bincount(live.sum(axis=1),minlength=4).tolist(),
                overlay_bars=int(live.all(axis=1)[:-1].sum()))


def run():
    from lab import bars
    from archive_cache import batch,root
    old=read('recheck07')
    verification=read('tail07u')
    source.validate(verification,old,read('overlap07t'))
    keys=source.expected(old)
    files=batch(sorted(keys))
    inputs={str(f.relative_to(root)):hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    if inputs!=keys:
        raise ValueError('changed archive')
    frames={}
    for sym in source.SYMS:
        frame=bars([f for f in files if f.name.startswith(sym)],'2022-01-01','2026-12-01','4h')
        frames[sym]={str(t):(o,c) for t,o,c in frame[['o','c']].itertuples(name=None)}
    data={}
    for key,(start,end) in source.PERIODS.items():
        if source.replay(old[key],frames,start,end)!=verification['results'][key]:
            raise ValueError('07U replay did not match')
        stamps=[t for t in frames['BTC'] if start<=t[:10]<end]
        oc=np.array([[frames[s][t] for s in source.SYMS] for t in stamps])
        data[key]=study(old[key],stamps,oc[:,:,0],oc[:,:,1])
    return dict(results=data,inputs=inputs,primary='10.5_2/3',bootstrap=NBOOT,
                scope='seen history, fixed survivors, retrospective control matching only')


def validate(d):
    old=read('recheck07')
    known=read('overlap07t')
    if d['inputs']!=source.expected(old) or d['primary']!='10.5_2/3' or d['bootstrap']!=NBOOT:
        return False
    if set(d['results'])!=set(source.PERIODS):
        return False
    for key,result in d['results'].items():
        counts=known[key]['bars_by_active']
        grid=result['grid']
        if result['active_counts']!=counts or result['overlay_bars']!=counts[3]:
            return False
        if set(grid)!={f'{bp}_{m}' for bp in FEES for m in FRACTIONS}:
            return False
        for tag,r in grid.items():
            p=r['period']
            if not 0<=r['fixed']<=1 or not 0<=r['passive']<=1:
                return False
            if set(r['annual'])!=set(known[key]['annual']) or set(p)!={'base','overlay','fixed','passive'}:
                return False
            if tag.startswith('10.5'):
                target=old[key]['comparison']['base']
                if round(p['base']['net'],4)!=target['net'] or round(p['base']['dd'],4)!=target['dd4h']:
                    return False
            if abs(p['fixed']['exposure']-p['overlay']['exposure'])>1e-5 and r['fixed']<1:
                return False
            if abs(p['passive']['vol']-p['overlay']['vol'])>1e-4 and r['passive']<1:
                return False
            for kind,v in p.items():
                yearly=[yr[kind] for yr in r['annual'].values()]
                if (v['n']!=sum(counts) or sum(x['n'] for x in yearly)!=v['n']
                    or abs(100*(math.prod(1+x['net']/100 for x in yearly)-1)-v['net'])>1e-7
                    or abs(sum(x['turnover'] for x in yearly)-v['turnover'])>1e-8):
                    return False
                for row in yearly+[v]:
                    if not all(math.isfinite(y) for y in row.values()) or not (
                        0<=row['exposure']<=1.0000001 and 0<=row['dd']<=100 and
                        row['turnover']>=0 and row['missed_positive_pp']>=0):
                        return False
            for name in ('base','fixed','passive'):
                a=r['paired'][name]
                lo,hi=a['adjusted95_log_pp']
                expected=100*math.log((100+p['overlay']['net'])/(100+p[name]['net']))
                if not -math.inf<lo<=hi<math.inf or abs(expected-a['log_net_difference_pp'])>1e-7:
                    return False
    return True


def self_test():
    o=np.ones((12,3))*10
    orders_=np.zeros_like(o)
    orders_[1]=1
    live=np.zeros_like(o,dtype=bool)
    live[1:9]=True
    base=path(o,o,(orders_,live),10.5)
    test=path(o,o,(orders_,live),10.5,2/3)
    if not np.isclose(base['nav'][-1],(1-.00105)/(1+.00105)):
        return False
    if not (np.isclose(test['exposure'][1],1) and .66<test['exposure'][2]<.67 and
            test['volume'][2]>0 and test['exposure'][9]==0):
        return False
    future=o.copy()
    future[6:]*=2
    changed=path(future,future,(orders_,live),10.5,2/3)
    if not np.allclose(test['nav'][:6],changed['nav'][:6]):
        return False
    if not np.isclose(path(o,o,(orders_,live),10.5,scale=0)['nav'][-1],1):
        return False
    return True
