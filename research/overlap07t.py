"""07T: overlap at entry and realized commitment, not an intratrade drawdown model."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
PERIODS = {'2022-25':('2022-01-01','2026-01-01'), '2026JanNov':('2026-01-01','2026-12-01')}
STEP = timedelta(hours=4)


def stats(ret):
    return {'n':len(ret),'loss_count':sum(v<0 for v in ret),
            'loss_fraction':sum(v<0 for v in ret)/len(ret) if ret else None,
            'mean_pct':100*mean(ret) if ret else None,
            'worst_pct':100*min(ret) if ret else None}


def analyze(section, start, end):
    lo,hi=map(datetime.fromisoformat,(start,end))
    periods=defaultdict(list)
    events=defaultdict(list)
    for sym,buy,sell,w,g,_ in section['trades']:
        a,b=map(datetime.fromisoformat,(buy,sell))
        if not (lo<=a<b<=hi and (a-lo)%STEP==(b-lo)%STEP==timedelta()
                and 0<w<=1 and math.isfinite(g) and g>-1):
            raise ValueError('invalid trade clock, weight or return')
        periods[a].append((sym,w,g))
        events[b].append(sym)
    active={}
    capital=dict(BTC=1.,ETH=1.,SOL=1.)
    counts=defaultdict(lambda:[0]*4)
    buckets=defaultdict(lambda:[[],[],[]])
    peak=0.
    cursor=lo
    while cursor<=hi:
        for sym in events.get(cursor,[]):
            committed,g=active.pop(sym)
            capital[sym]*=1+g
        if cursor==hi:
            break
        year=str(cursor.year)
        current=periods.get(cursor,[])
        for sym,w,g in current:
            if sym in active:
                raise ValueError('overlapping trades in one sleeve')
            active[sym]=(capital[sym]*w/3,g)
        k=len(active)
        counts[year][k]+=1
        peak=max(peak,sum(v[0] for v in active.values()))
        for sym,w,g in current:
            buckets[year][k-1].append(g)
        cursor+=STEP
    net=(mean(capital.values())-1)*100
    if active or round(net,4)!=section['comparison']['base']['net']:
        raise ValueError('failed terminal reconciliation')
    totals=[sum(c[i] for c in counts.values()) for i in range(4)]
    grouped=[stats([v for b in buckets.values() for v in b[i]]) for i in range(3)]
    if sum(totals)!=(hi-lo)//STEP or sum(s['n'] for s in grouped)!=len(section['trades']):
        raise ValueError('failed count reconciliation')
    return dict(net_pct=net,peak_committed_pct=peak*100,bars_by_active=totals,
                by_others_at_entry=grouped,annual={y:dict(bars_by_active=c,
                by_others_at_entry=[stats(g) for g in buckets[y]]) for y,c in counts.items()})


def build(raw):
    return {k:analyze(raw[k],*span) for k,span in PERIODS.items()}


if __name__=='__main__':
    result=build(json.loads((HERE/'decisions/recheck07.json').read_text()))
    (HERE/'decisions/overlap07t.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
