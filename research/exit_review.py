"""Exit 02: does a 200-day trend regime beat channel timing after costs?
Exploratory only. Equal initial capital, no inter-asset transfers.
"""
import json, os, statistics
from spot_exit import year_data, STEP

def replay(rows, mode, factor):
    fee = .0007 * factor
    cash, units, orders = 1., 0., 0
    path = [1.]
    for i in range(1200, len(rows)):
        _, price, _, _, close = rows[i]
        last = rows[i-1][4]
        if mode == 'trend':
            target = last > statistics.fmean(r[4] for r in rows[i-1200:i])
        elif mode == 'channel':
            target = (last >= min(r[3] for r in rows[i-61:i-1]) if units
                      else last > max(r[2] for r in rows[i-121:i-1]))
        else:
            assert mode == 'hold'
            target = True
        if target and not units:
            units, cash = cash/(price*(1+fee)), 0.
            orders += 1
        elif units and not target:
            cash, units = units*price*(1-fee), 0.
            orders += 1
        path.append(cash + units*close)
    if units:
        path[-1] *= 1-fee
        orders += 1
    return path, orders

def metrics(p):
    peak, dd = p[0], 0.
    for v in p:
        assert v > 0
        peak = max(peak,v)
        dd = max(dd,1-v/peak)
    return dict(net=round(100*(p[-1]/p[0]-1),4), dd4h=round(100*dd,4))

def test():
    r = [(i,100,100,100,100) for i in range(1212)]
    for mode in ('channel','trend'):
        assert replay(r,mode,1)[1] == 0
    r[1199] = (1199,100,110,100,110)
    r[1200] = (1200,120,120,90,90)
    for mode in ('channel','trend'):
        p,n = replay(r,mode,1)
        assert abs(p[1]-90/120/1.0007)<1e-12 and n==2
        assert replay(r,mode,2)[0][-1]<p[-1]
    print('PASS flat, next open, costs')

if __name__=='__main__':
    test()
    paths = {}
    symbols = ['BTCUSDT','ETHUSDT','SOLUSDT']
    for symbol in symbols:
        rows = year_data(symbol,2021)[-1200:]
        bounds = [0]
        for y in range(2022,2026):
            rows.extend(year_data(symbol,y)[121:])
            bounds.append(len(rows)-1200)
        assert all(b[0]-a[0]==STEP for a,b in zip(rows,rows[1:]))
        for k in [1,1.5,2]:
            for m in ['channel','trend','hold']:
                p,n = replay(rows,m,k)
                paths[symbol,k,m] = p
                print('ASSET',symbol,k,m,n,metrics(p))
    report = dict(commit=os.getenv('GITHUB_SHA'), hypothesis='trend beats channel net at both stress costs', runs=[])
    for k in [1,1.5,2]:
        results = {}
        for m in ['channel','trend','hold']:
            p = [statistics.fmean(v) for v in zip(*(paths[s,k,m] for s in symbols),strict=True)]
            results[m] = dict(**metrics(p), years=[metrics(p[a:b+1])['net'] for a,b in zip(bounds,bounds[1:])])
        report['runs'].append(dict(cost=k,results=results))
    report['decision'] = 'retain for further tests' if all(x['results']['trend']['net']>max(0,x['results']['channel']['net']) for x in report['runs'][1:]) else 'reject trend hypothesis'
    out = json.dumps(report,allow_nan=False)
    print('REVIEW',out)
    with open('review.json','w') as f:
        f.write(out)
