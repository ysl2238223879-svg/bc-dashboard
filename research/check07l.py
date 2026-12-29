"""Reject incomplete execution matrices before queue completion."""
import math
def check(d):
    expected={(delay,bp) for delay in (0,4,8) for bp in (0,5,10,25,50)}
    if len(d['inputs'])!=558 or d['primary']!={'delay_hours':4,'extra_bp':10}: raise ValueError('inputs or definition')
    for venue in ['binance','okx']:
        for period,years in [('2022-25',{'2022','2023','2024','2025'}),('2026JanNov',{'2026'})]:
            rows=d[venue][period]
            if len(rows)!=15 or {(r['delay_hours'],r['extra_bp']) for r in rows}!=expected:
                raise ValueError('incomplete grid')
            for r in rows:
                if set(r['annual'])!=years or r['n']<1 or r['cost_bp']!=10.5+r['extra_bp']:
                    raise ValueError('incorrect years/trades/cost')
                if set(r['capacity'])!={'1000','10000','100000'}: raise ValueError('capacity')
                if not all(math.isfinite(x) for x in [r['net'],r['without_best_pct'],r['dd4h'],r['hold']['net']]):
                    raise ValueError('nonfinite')
                if abs(100*(math.prod(1+x['net']/100 for x in r['annual'].values())-1)-r['net'])>.005:
                    raise ValueError('annual chain mismatch')
            for delay in [0,4,8]:
                v=[r['net'] for r in sorted(rows,key=lambda x:x['extra_bp']) if r['delay_hours']==delay]
                if v!=sorted(v,reverse=True): raise ValueError('nonmonotone costs')
