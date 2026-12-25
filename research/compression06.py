"""06. Exploratory paired deletion. All dates reused. No live interface."""
import json, os, calendar, statistics as st
from concurrent.futures import ThreadPoolExecutor
from regime05 import SYMS, history, check
from vol_entry import sized
from exit_review import metrics

def compressed(r,i):
    # Trailing 24h realized vol, before the breakout candle. Compare against
    # 180 previous observations, counting ties against the hypothesis.
    def vol(t):
        return st.stdev(r[j][4]/r[j-1][4]-1 for j in range(t-5,t+1))
    t=i-2
    x=vol(t)
    return sum(vol(j)<=x for j in range(t-180,t))<27

def pairs(r):
    start=None
    for i in range(1200,len(r)):
        last=r[i-1][4]
        if start is None:
            if last>max(x[2] for x in r[i-121:i-1]):
                start=i
        elif last<min(x[3] for x in r[i-61:i-1]):
            yield start,i,compressed(r,start)
            start=None
    if start is not None:
        yield start,len(r),compressed(r,start)

def replay_pair(r,k,events):
    ref,w=sized(r,k,'vol')
    assert len(events)==len(w)
    paths=[[1.]*len(ref) for _ in range(2)]
    ledger=[]
    for (i,j,keep),weight in zip(events,w):
        end=j==len(r)
        px=r[-1][4] if end else r[j][1]
        fee=k*.0007
        gain=weight*(px*(1-fee)/(r[i][1]*(1+fee))-1)
        a,b=i-1200,min(j+1,len(r))-1200
        assert abs(ref[b]/ref[a]-1-gain)<1e-10
        ledger.append([r[i][0],r[-1][0]+14400 if end else r[j][0],keep,weight,gain])
        for p,active in zip(paths,[True,keep]):
            for t in range(a+1,b+1):
                p[t]=p[a]*ref[t]/ref[a] if active else p[a]
            p[b+1:]=[p[b]]*(len(p)-b-1)
    assert max(abs(x-y) for x,y in zip(ref,paths[0],strict=True))<1e-9
    return paths,ledger

def test():
    r=[(j*14400,100,100,100,100) for j in range(1212)]
    assert not compressed(r,1200) and not list(pairs(r))
    for j in range(980,1193):
        r[j]=(j*14400,100,102,98,99+2*(j%2))
    r[1199]=(1199*14400,100,110,100,110)
    r[1200]=(1200*14400,110,110,80,80)
    assert compressed(r,1200)
    events=list(pairs(r))
    assert events==[(1200,1201,True)]
    p,_=replay_pair(r,1,events)
    assert p[0]==p[1]
    r[1200]=(1200*14400,110,120,100,120)
    assert compressed(r,1200)
    replay_pair(r,2,list(pairs(r)))
    print('PASS ties, signal clock, exit, terminal fees, paired equity')

def main():
    test()
    with ThreadPoolExecutor(3) as pool:
        data=list(pool.map(history,SYMS))
    check(data)
    cut=next(i for i,b in enumerate(data[0]) if b[0]==calendar.timegm((2026,1,1,0,0,0)))
    result=dict(sha=os.getenv('GITHUB_SHA'),scope='reused history only',periods={})
    ledger={}
    for name,rows in [('2022-25',[r[:cut] for r in data]),('2026JanNov',[r[cut-1200:] for r in data])]:
        events=[list(pairs(r)) for r in rows]
        report={}
        for k in [1,1.5,2]:
            books=[]
            trades=[]
            for s,r,e in zip(SYMS,rows,events):
                p,l=replay_pair(r,k,e)
                books.append(p)
                ledger[f'{name}-{s}-{k}']=l
                trades+=l
            report[k]=[metrics([st.fmean(v) for v in zip(*paths,strict=True)]) for paths in zip(*books)]
            if k==1.5:
                for flag in (True,False):
                    g=[x[-1] for x in trades if x[2]==flag]
                    print('GROUP',name,flag,len(g),sum(x>0 for x in g),round(st.fmean(g)*100,4) if g else None)
        result['periods'][name]=report
    result['retain']=all(p[k][1]['net']>max(0,p[k][0]['net']) for p in result['periods'].values() for k in (1.5,2))
    print('REVIEW',json.dumps(result,allow_nan=False))
    with open('review.json','w') as f:
        json.dump(dict(result,ledger=ledger),f,allow_nan=False)

if __name__=='__main__':
    main()
