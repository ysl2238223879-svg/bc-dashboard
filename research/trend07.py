"""07. Matched entries, no reentry before reference exit. Reused history."""
from compression06 import pairs, replay_pair, history, check, SYMS, metrics
import statistics as st, json, calendar, os
from concurrent.futures import ThreadPoolExecutor

def setup(r,i):
    # 20-day directional efficiency and 20-day mean daily true range
    c=[x[4] for x in r[i-121:i]]
    travel=sum(abs(a-b) for a,b in zip(c,c[1:]))
    er=(c[-1]-c[0])/travel if travel else 0
    tr=[]
    for t in range(i-120,i,6):
        day=r[t:t+6]
        prev=r[t-1][4]
        tr.append(max(prev,max(x[2] for x in day))-min(prev,min(x[3] for x in day)))
    return er,st.fmean(tr)

def stop(r,i,j,atr):
    entry=peak=r[i][1]
    for t in range(i,j-1):
        peak=max(peak,r[t][4])
        if peak-entry>=2*atr and peak>entry and r[t][4]<=entry+(peak-entry)/2:
            return t+1
    return j

def run(r,k,events):
    ref,ledger=replay_pair(r,k,events)
    fee=.0007*k
    paths={m:[1.] for m in ['base','strength','trail','both']}
    logs=[]
    for (i,j,_),(_,_,_,w,_) in zip(events,ledger,strict=True):
        er,atr=setup(r,i)
        early=stop(r,i,j,atr)
        for m,p in paths.items():
            weight=w*(.5 if m in ('strength','both') and er<.2 else 1.)
            end=early if m in ('trail','both') else j
            p.extend([p[-1]]*(i-1199-len(p)))
            assert len(p)==i-1199
            capital=p[-1]
            units=weight/(r[i][1]*(1+fee))
            best=0.
            for t in range(i,end):
                mark=units*r[t][4]
                best=max(best,mark*(1-fee)-weight)
                p.append(capital*(1-weight+mark))
            px=r[end][1] if end<len(r) else r[-1][4]
            gain=units*px*(1-fee)-weight
            if end==len(r):
                p.pop()
            p.append(capital*(1+gain))
            logs.append(dict(mode=m,entry=r[i][0],exit=r[end][0] if end<len(r) else r[-1][0]+14400,
                             er=er,atr=atr,weight=weight,early=end<j,net=gain,
                             giveback=max(0,best-gain) if best>0 else None))
    for p in paths.values():
        p.extend([p[-1]]*(len(ref[0])-len(p)))
    assert max(abs(a-b) for a,b in zip(ref[0],paths['base'],strict=True))<1e-9
    return paths,logs

def test():
    r=[(t,100,100,100,100) for t in range(1212)]
    r[1199]=(1199,100,110,100,110)
    r[1200]=(1200,110,130,110,130)
    r[1201]=(1201,130,130,119,119)
    r[1202]=(1202,105,150,105,150)
    assert setup(r,1200)==(1,.5)
    assert stop(r,1200,len(r),.5)==1202
    p,l=run(r,1,list(pairs(r)))
    assert p['trail'][3]==p['trail'][-1]<1 and p['base'][3]>1
    assert p['strength']==p['base']
    r[1202]=(1202,105,150,80,80)
    p,l=run(r,2,list(pairs(r)))
    assert p['trail'][3]==p['trail'][-1]
    print('PASS clock, gap fill, reference equity, terminal, cooldown')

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
                p,l=run(r,k,e)
                books.append(p)
                ledger[f'{name}-{s}-{k}']=l
                trades+=l
            report[k]={}
            for m in books[0]:
                a=metrics([st.fmean(v) for v in zip(*(b[m] for b in books),strict=True)])
                if k==1.5:
                    group=[x for x in trades if x['mode']==m]
                    gb=[x['giveback'] for x in group if x['giveback'] is not None]
                    a.update(early=sum(x['early'] for x in group),n=len(group),positive_peak=len(gb),
                             mean_giveback_pct=round(100*st.fmean(gb),4) if gb else None)
                report[k][m]=a
        result['periods'][name]=report
    result['candidates']=[m for m in ('strength','trail','both') if all(
        p[k][m]['net']>max(0,p[k]['base']['net']) for p in result['periods'].values() for k in (1.5,2))]
    print('REVIEW',json.dumps(result,allow_nan=False))
    with open('review.json','w') as f:
        json.dump(dict(result,ledger=ledger),f,allow_nan=False)

if __name__=='__main__':
    main()
