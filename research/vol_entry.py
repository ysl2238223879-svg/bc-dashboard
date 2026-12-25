"""03: precommitted entry sizing, not intratrade rebalancing. Cash earns zero."""
import json, os, statistics
from exit_review import metrics, replay, year_data, STEP

def sized(rows, factor, mode):
    cash, qty, fee = 1., 0., .0007*factor
    path, weights = [cash], []
    for i in range(1200,len(rows)):
        price, close = rows[i][1], rows[i][4]
        last = rows[i-1][4]
        if qty:
            if last < min(x[3] for x in rows[i-61:i-1]):
                cash += qty*price*(1-fee)
                qty = 0.
        elif last > max(x[2] for x in rows[i-121:i-1]):
            # 30 days of completed four-hour returns only
            vol = statistics.stdev(rows[j][4]/rows[j-1][4]-1 for j in range(i-180,i))*(365*6)**.5
            weight = min(1., .40/vol) if vol else 1.
            if mode != 'vol':
                weight = float(mode)
            assert 0 < weight <= 1
            weights.append(weight)
            spend = cash*weight
            qty = spend/(price*(1+fee))
            cash -= spend
        path.append(cash+qty*close)
    if qty:
        path[-1] -= qty*close*fee
    return path,weights

def test():
    rows = [(i,100,100,100,100) for i in range(1212)]
    assert sized(rows,1,'vol')[1]==[]
    rows[1199]=(1199,100,130,100,130)
    rows[1200]=(1200,120,120,80,80)
    a,w=sized(rows,1,'vol')
    assert 0<w[0]<1 and a[1]<1
    rows[1200]=(1200,120,150,120,150)
    assert sized(rows,1,'vol')[1][0]==w[0]
    assert sized(rows,1,1)[0]==replay(rows,'channel',1)[0]
    print('PASS no signal, sizing, causality, baseline')

def main():
    test()
    portfolios = {}
    detail = {}
    for symbol in ['BTCUSDT','ETHUSDT','SOLUSDT']:
        rows = year_data(symbol,2021)[-1200:]
        bounds=[0]
        for y in range(2022,2026):
            rows.extend(year_data(symbol,y)[121:])
            bounds.append(len(rows)-1200)
        assert all(y[0]-x[0]==STEP for x,y in zip(rows,rows[1:]))
        for factor in (1,1.5,2):
            base,n=replay(rows,'channel',factor)
            for mode in (1,.5,'vol'):
                path,w=sized(rows,factor,mode)
                if mode==1:
                    assert max(abs(x-y) for x,y in zip(base,path,strict=True))<1e-10
                assert len(w)*2==n
                detail[f'{symbol}-{factor}-{mode}']=dict(**metrics(path),entries=len(w),avg=statistics.mean(w))
                portfolios.setdefault((factor,mode),[]).append(path)
    summary={}
    for (factor,mode),paths in portfolios.items():
        p=[statistics.fmean(v) for v in zip(*paths,strict=True)]
        summary.setdefault(factor,{})[str(mode)]=dict(**metrics(p),years=[metrics(p[a:b+1])['net'] for a,b in zip(bounds,bounds[1:])])
    def passes(d):
        v,b=d['vol'],d['1']
        return v['net']>=b['net'] and v['years'][0]>b['years'][0] and v['dd4h']<b['dd4h']
    result=dict(commit=os.getenv('GITHUB_SHA'),summary=summary,retain=all(passes(summary[k]) for k in (1.5,2)))
    print('REVIEW',json.dumps(result,allow_nan=False))
    with open('review.json','w') as f:
        json.dump(dict(**result,detail=detail),f,allow_nan=False)

if __name__=='__main__':
    main()
