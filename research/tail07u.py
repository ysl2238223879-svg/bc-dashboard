"""Simultaneous sleeve loss at each 4h portfolio mark, conditional on live positions."""
from collections import defaultdict
from datetime import datetime,timedelta
import hashlib
import json
import math
from pathlib import Path
from statistics import mean

HERE=Path(__file__).resolve().parent
FEE=.00105
PERIODS={'2022-25':('2022-01-01','2026-01-01'),'2026JanNov':('2026-01-01','2026-12-01')}
SYMS=('BTC','ETH','SOL')


def worst(rows):
    return sorted(rows,key=lambda r:r[1])[:math.ceil(len(rows)/20)]


def stats(rows):
    tail=worst(rows)
    groups=[]
    for k in range(4):
        subset=[r for r in rows if r[2]==k]
        ret=[r[1] for r in subset]
        groups.append(dict(n=len(ret),joint_down=sum(r[3]>=2 for r in subset),
                           loss_fraction=sum(x<0 for x in ret)/len(ret) if ret else None,
                           worst_pct=100*min(ret) if ret else None,
                           tail_mean_pct=100*mean(r[1] for r in worst(subset)) if ret else None))
    return dict(n=len(rows),tail_n=len(tail),tail_three=sum(r[2]==3 for r in tail),
                tail_three_fraction=sum(r[2]==3 for r in tail)/len(tail),
                full_three_fraction=groups[3]['n']/len(rows),by_active=groups)


def replay(section, frames, start, end):
    events=defaultdict(list)
    for sym,a,b,w,g,_ in section['trades']:
        events[b].append(('sell',sym,g))
        events[a].append(('buy',sym,w))
    cash={s:1. for s in SYMS}
    qty={s:0. for s in SYMS}
    before={}
    prev=cash.copy()
    high=1.
    dd=0.
    rows=[]
    cursor=datetime.fromisoformat(start)
    stop=datetime.fromisoformat(end)
    while cursor<stop:
        stamp=str(cursor)
        for side,s,v in sorted(events.pop(stamp,[]),reverse=True):
            o=frames[s][stamp][0]
            if side=='sell':
                cash[s]+=qty[s]*o*(1-FEE)
                qty[s]=0.
                if abs(cash[s]/before.pop(s)-1-v)>1e-9:
                    raise ValueError('trade mismatch '+s+' '+stamp)
            else:
                if qty[s]:
                    raise ValueError('duplicate entry')
                before[s]=cash[s]
                qty[s]=cash[s]*v/(o*(1+FEE))
                cash[s]*=1-v
        marked={s:cash[s]+qty[s]*frames[s][stamp][1] for s in SYMS}
        nav=sum(marked.values())/3
        high=max(high,nav)
        dd=max(dd,1-nav/high)
        rows.append((stamp,sum(marked.values())/sum(prev.values())-1,
                     sum(qty[s]>0 for s in SYMS),sum(marked[s]<prev[s] for s in SYMS)))
        prev=marked
        cursor+=timedelta(hours=4)
    totals=dict(net=round(100*(nav-1),4),dd4h=round(dd*100,4))
    if before or events or totals!=section['comparison']['base']:
        raise ValueError('drawdown, calendar or terminal mismatch')
    return dict(totals=totals,all_bars=stats(rows),
                annual={y:stats([r for r in rows if r[0][:4]==y]) for y in sorted({r[0][:4] for r in rows})})


def expected(source):
    return {k:v for k,v in source['inputs'].items() if '-2021-' not in k}


def validate(d,source,exposure):
    if d['inputs']!=expected(source) or len(d['inputs'])!=177:
        raise ValueError('4h source mismatch')
    for k in PERIODS:
        results=d['results'][k]
        if results['totals']!=source[k]['comparison']['base'] or results['annual'].keys()!=exposure[k]['annual'].keys():
            raise ValueError('reconciliation mismatch')
        for year,r in [('all',results['all_bars']),*results['annual'].items()]:
            sizes=exposure[k] if year=='all' else exposure[k]['annual'][year]
            counts=[g['n'] for g in r['by_active']]
            if (counts!=sizes['bars_by_active'] or r['n']!=sum(counts) or r['tail_n']!=math.ceil(r['n']/20)
                    or not 0<=r['tail_three']<=min(r['tail_n'],counts[3])
                    or r['tail_three_fraction']!=r['tail_three']/r['tail_n']
                    or r['full_three_fraction']!=counts[3]/r['n']):
                raise ValueError('bad overlap totals')
            for g in r['by_active']:
                if not 0<=g['joint_down']<=g['n'] or (g['n'] and not
                        (0<=g['loss_fraction']<=1 and -100<=g['worst_pct']<=g['tail_mean_pct']<math.inf)):
                    raise ValueError('invalid group statistics')


if __name__=='__main__':
    from archive_cache import batch,root
    from lab import bars
    raw=json.loads((HERE/'decisions/recheck07.json').read_text())
    files=batch(sorted(expected(raw)))
    frames={}
    for s in SYMS:
        frame=bars([p for p in files if p.name.startswith(s)],'2022-01-01','2026-12-01','4h')
        frames[s]={str(t):(o,c) for t,o,c in frame[['o','c']].itertuples(name=None)}
    report=dict(inputs={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
                results={k:replay(raw[k],frames,*span) for k,span in PERIODS.items()})
    validate(report,raw,json.loads((HERE/'decisions/overlap07t.json').read_text()))
    (HERE/'decisions/tail07u.json').write_text(json.dumps(report,allow_nan=False,indent=1)+'\n')
