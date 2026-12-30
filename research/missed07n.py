"""07N: single round-trip omission, historical diagnostic only."""
import json, math, statistics
from pathlib import Path
HOME=Path(__file__).resolve().parent
def analyze(section):
    trades=section['trades']
    def replay(skip=-1):
        funds=dict(BTC=1.,ETH=1.,SOL=1.)
        for i,(asset,entry,exit,w,g,pnl) in enumerate(trades):
            if not math.isfinite(g) or g<=-1: raise ValueError('invalid factor')
            if i!=skip: funds[asset]*=1+g
        return (sum(funds.values())/3-1)*100
    base=replay()
    if round(base,4)!=section['comparison']['base']['net']: raise ValueError('baseline mismatch')
    rows=[]
    for i,(asset,entry,exit,w,g,pnl) in enumerate(trades):
        net=replay(i)
        rows.append(dict(index=i,asset=asset,entry=entry,exit=exit,net=net,delta=net-base))
    def stats(rows):
        v=[r['net'] for r in rows]
        return dict(n=len(v),minimum=min(v),median=statistics.median(v),maximum=max(v),negative_fraction=sum(x<0 for x in v)/len(v))
    groups={}
    for r in rows:
        groups.setdefault(r['asset']+'/'+str(r['entry'])[:4],[]).append(r)
    return dict(base=base,summary=stats(rows),groups={k:stats(v) for k,v in groups.items()},omissions=rows)
def check(out,src):
    for k in ('2022-25','2026JanNov'):
        r=out[k]
        if r!=analyze(src[k]): raise ValueError('replay mismatch')
        if len(r['omissions'])!=len(src[k]['trades']): raise ValueError('count mismatch')
if __name__=='__main__':
    src=json.loads((HOME/'decisions/recheck07.json').read_text())
    out={k:analyze(src[k]) for k in ('2022-25','2026JanNov')}
    check(out,src)
    (HOME/'decisions/missed07n.json').write_text(json.dumps(out,indent=2)+'\n')
