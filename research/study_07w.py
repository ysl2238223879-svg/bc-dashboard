"""07W: descriptive fee attribution, no new trades."""
import json
import math
from pathlib import Path

SPEC={'lane':'risk','dependencies':['decisions/study_07v.json']}
HOME=Path(__file__).resolve().parent
PRIMARY='10.5_2/3'
PERIODS={'2022-25':{'2022','2023','2024','2025'},'2026JanNov':{'2026'}}
GRID={f'{b}_{m}' for b in (10.5,20.5) for m in ('2/3','1/2','5/6')}

def close(a,b):
    return math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-7)

def pair(rows,control,bp):
    a,b=rows[control],rows['overlay']
    deficit=a['net']-b['net']
    extra=(b['turnover']-a['turnover'])*bp/100
    return dict(deficit_pp=deficit,extra_fee_pp=extra,residual_pp=deficit-extra,
                fee_share=extra/deficit if deficit>0 else None,
                control_net_pct=a['net'],overlay_net_pct=b['net'],
                control_worst5_mean_pct=a['worst5_mean_pct'],
                overlay_worst5_mean_pct=b['worst5_mean_pct'],
                control_missed_positive_pp=a['missed_positive_pp'],
                overlay_missed_positive_pp=b['missed_positive_pp'])

def compute(src):
    if src['primary']!=PRIMARY or set(src['results'])!=set(PERIODS):
        raise ValueError('unexpected source periods')
    out={}
    for period,years in PERIODS.items():
        grid=src['results'][period]['grid']
        if set(grid)!=GRID:
            raise ValueError('unexpected grid')
        out[period]={}
        for tag,r in grid.items():
            bp=float(tag.split('_')[0])
            p=r['period']
            annual=r['annual']
            if set(annual)!=years:
                raise ValueError('unexpected years')
            for k in ('base','fixed','overlay'):
                rows=[v[k] for v in annual.values()]
                for row in rows+[p[k]]:
                    if not all(math.isfinite(row[f]) for f in ('net','turnover','worst5_mean_pct','missed_positive_pp')) or row['turnover']<0 or row['net']<=-100:
                        raise ValueError('invalid ledger')
                if not close(sum(v['turnover'] for v in rows),p[k]['turnover']) or not close(100*(math.prod(1+v['net']/100 for v in rows)-1),p[k]['net']):
                    raise ValueError('annual reconciliation')
            result={}
            for k in ('base','fixed'):
                x=pair(p,k,bp)
                x['annual']={y:dict(extra_fee_pp_initial_capital=(v['overlay']['turnover']-v[k]['turnover'])*bp/100,
                                    control_net_pct=v[k]['net'],overlay_net_pct=v['overlay']['net']) for y,v in annual.items()}
                if not close(sum(v['extra_fee_pp_initial_capital'] for v in x['annual'].values()),x['extra_fee_pp']) or not close(x['extra_fee_pp']+x['residual_pp'],x['deficit_pp']):
                    raise ValueError('fee reconciliation')
                result[k]=x
            out[period][tag]=result
    verdict={}
    for k in ('base','fixed'):
        shares=[out[p][PRIMARY][k]['fee_share'] for p in PERIODS]
        verdict[k]=all(s is not None and s>.5 for s in shares)
    return dict(results=out,primary=PRIMARY,fees_majority_both_periods=verdict,
                scope='seen history; residual includes exposure, price path and sizing after costs; no causal or significance claim; overlapping BTC ETH SOL survivors')

def run():
    return compute(json.loads((HOME/'decisions/study_07v.json').read_text()))

def validate(d):
    return d==run()

def self_test():
    a=dict(net=20,turnover=10,worst5_mean_pct=-2,missed_positive_pp=0)
    b=dict(net=18,turnover=20,worst5_mean_pct=-1,missed_positive_pp=3)
    r=pair(dict(base=a,overlay=b),'base',10.5)
    if not (close(r['extra_fee_pp'],1.05) and close(r['residual_pp'],.95) and close(r['fee_share'],.525)):
        return False
    b['turnover']=0
    if pair(dict(base=a,overlay=b),'base',10.5)['fee_share']>=0:
        return False
    b['net']=21
    return pair(dict(base=a,overlay=b),'base',10.5)['fee_share'] is None
