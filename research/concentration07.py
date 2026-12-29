"""07Q: descriptive attribution only. No optimisation or new signal."""
import json,math
from pathlib import Path
folder=Path(__file__).resolve().parent/'decisions'
def analyze(section,end):
    trades=section['trades']
    def replay(skip):
        funds=dict(BTC=1.,ETH=1.,SOL=1.)
        for i,(s,_,_,w,g,pnl) in enumerate(trades):
            if i not in skip: funds[s]*=1+g
        return (sum(funds.values())/3-1)*100
    if round(replay(set()),4)!=section['comparison']['base']['net']: raise ValueError('reference mismatch')
    result={}
    for name,col in [('asset',0),('exit_year',2)]:
        groups={}
        for row in trades:
            key=row[col] if col==0 else end if row[col]=='end' else row[col][:4]
            groups.setdefault(key,[]).append(row[5])
        result[name]={}
        for k,p in groups.items():
            total=sum(x for x in p if x>0)
            result[name][k]={'net_pp':100*sum(p),'wins':sum(x>0 for x in p),'losses':sum(x<0 for x in p),
                'best_fraction_of_positive':max(p)/total if total else None}
        if abs(sum(v['net_pp'] for v in result[name].values())-replay(set()))>1e-7: raise ValueError('unreconciled')
    rank=sorted([i for i,r in enumerate(trades) if r[5]>0],key=lambda i:-trades[i][5])
    result['without_top_net_pct']={n:replay(set(rank[:n])) for n in [1,2,3] if len(rank)>=n}
    if abs(result['without_top_net_pct'][1]-section['without_largest_pnl_net_pct'])>1e-7: raise ValueError('removal mismatch')
    result['cash_instead_net_pct']={s:replay({i for i,r in enumerate(trades) if r[0]==s}) for s in result['asset']}
    return result
if __name__=='__main__':
    src=json.loads((folder/'recheck07.json').read_text())
    out={k:analyze(src[k],end) for k,end in [('2022-25','2025'),('2026JanNov','2026')]}
    print([v['without_top_net_pct'] for v in out.values()])
    (folder/'concentration07.json').write_text(json.dumps(out,indent=2)+'\n')
