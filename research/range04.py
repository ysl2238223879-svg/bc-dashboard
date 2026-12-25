"""04. Fixed exploratory overlay. Trend entry takes priority, no leverage."""
from vol_entry import sized, year_data, metrics, STEP
import statistics as st
import json, os

def signal(r,i):
    c=[x[4] for x in r[i-61:i]]
    travel=sum(abs(a-b) for a,b in zip(c,c[1:]))
    if not travel or abs(c[-1]-c[0]) > .25*travel:
        return False
    prior=c[-21:-1]
    return c[-1]<st.mean(prior)-2*st.stdev(prior)

def simulate(r,k,enabled):
    cash,q,fee=1.,0.,.0007*k
    path=[cash]
    kind=None
    next_allowed=0
    starts=[]
    extra=[]
    for i in range(1200,len(r)):
        price,close=r[i][1],r[i][4]
        last=r[i-1][4]
        breakout=last>max(x[2] for x in r[i-121:i-1])
        if kind=='trend':
            if last<min(x[3] for x in r[i-61:i-1]):
                cash+=q*price*(1-fee)
                q,kind=0.,None
        else:
            if kind=='range' and (breakout or i-entry>=6 or last>=anchor):
                cash+=q*price*(1-fee)
                q,kind=0.,None
                extra.append(cash/before-1)
            if not q and (breakout or (enabled and signal(r,i) and i>=next_allowed)):
                vol=st.stdev(r[j][4]/r[j-1][4]-1 for j in range(i-180,i))*(365*6)**.5
                w=min(1.,.40/vol) if vol else 1.
                if breakout:
                    starts.append(i)
                    kind='trend'
                else:
                    kind='range'
                    entry,before=i,cash
                    anchor=st.mean(x[4] for x in r[i-21:i-1])
                    next_allowed=i+7
                    w*=.5
                spend=cash*w
                q=spend/(price*(1+fee))
                cash-=spend
        path.append(cash+q*close)
    if q:
        path[-1]-=q*close*fee
        if kind=='range':
            extra.append(path[-1]/before-1)
    return path,starts,extra

def test():
    r=[(i,100,100,100,100) for i in range(1220)]
    assert not signal(r,1200)
    for i in range(1140,1199):
        r[i]=(i,100,101,99,99+i%2*2)
    r[1199]=(1199,100,100,95,95)
    assert signal(r,1200)
    r[1200]=(1200,95,110,95,110)
    assert signal(r,1200)
    a,s,e=simulate(r,1,True)
    assert s==[1201] and len(e)==1
    assert simulate(r,1,False)[0]==sized(r,1,'vol')[0]
    assert simulate(r,2,True)[0][-1]<a[-1]
    print('PASS flat, range, timing, priority, baseline, friction')

def main():
    test()
    groups={}
    detail={}
    for sym in ['BTCUSDT','ETHUSDT','SOLUSDT']:
        r=year_data(sym,2021)[-1200:]
        bounds=[0]
        for y in range(2022,2026):
            r.extend(year_data(sym,y)[121:])
            bounds.append(len(r)-1200)
        assert all(b[0]-a[0]==STEP for a,b in zip(r,r[1:]))
        for k in [1,1.5,2]:
            base,starts,_=simulate(r,k,False)
            assert base==sized(r,k,'vol')[0]
            mix,other,extra=simulate(r,k,True)
            assert starts==other
            groups.setdefault(k,[]).append((base,mix))
            detail[f'{sym}-{k}']=[len(extra),metrics(base),metrics(mix)]
    report={}
    for k,pairs in groups.items():
        report[k]=[]
        for paths in zip(*pairs):
            p=[st.fmean(x) for x in zip(*paths,strict=True)]
            report[k].append(dict(**metrics(p),years=[metrics(p[a:b+1])['net'] for a,b in zip(bounds,bounds[1:])]))
    def better(a,b):
        return b['net']>a['net'] and all(b['years'][i]>a['years'][i] for i in (0,3))
    result=dict(commit=os.getenv('GITHUB_SHA'),report=report,detail=detail,retain=all(better(*report[k]) for k in (1.5,2)))
    print('REVIEW',json.dumps(result,allow_nan=False))
    with open('review.json','w') as f:
        json.dump(result,f,allow_nan=False)

if __name__=='__main__':
    main()
