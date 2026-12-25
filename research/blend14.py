"""14 Fixed long core plus positive trailing sleeves. Reused history only."""
from history13 import sources,test,utc,collect,data,date,build,SYMS,STEP,simulate,metrics
import statistics as st, json, math, os

def weights(score):
    active=[m for m in ('long','short','both') if score[m]>0]
    w={m:0. for m in ('long','short','both','cash')}
    w['long']=.5
    for m in active or ['cash']:
        w[m]+=.5/max(1,len(active))
    assert abs(sum(w.values())-1)<1e-10
    return w

def blend(live,w):
    return [sum(x*v for x,v in zip(row,w.values())) for row in zip(*(live[m] for m in w),strict=True)]

def main():
    test()
    months=[f'{y}-{m:02}' for y in range(2017,2027) for m in range(1,13) if (y,m)<(2026,12)]
    collect((s,k,d) for d in months for s,k in data if k!='spot' and d>='2019-01')
    repairs=set()
    for (s,k),a in data.items():
        if k in ('spot','fundingRate'): continue
        for t in range(min(a),utc(2026,12),3600 if k=='markPriceKlines' else STEP):
            if t not in a: repairs.add((s,k,date(t)[:10]))
    collect(sorted(repairs))
    books={}
    detail={}
    for s in SYMS:
        spot,perp=build(s)
        books[s]={a[0]:a for a in perp}
    common=sorted(set.intersection(*(set(x) for x in books.values())))
    windows=[]
    for d,e in zip(months,months[1:]+['2026-12']):
        start,end=[utc(*map(int,x.split('-'))) for x in (d,e)]
        begin=start-(181+540+6)*STEP
        if begin<common[0] or not all(t in books[s] for t in range(begin,end,STEP) for s in SYMS): continue
        windows.append((d,start,end,begin))
    assert windows
    print('WINDOWS',windows[0][0],windows[-1][0],len(windows))
    modes=['long','short','both']
    results={}
    for k in [1.5,2,5]:
        paths={m:[1.] for m in modes+['winner','fixed','dynamic','matched','core']}
        picks=[]
        for d,start,end,begin in windows:
            def portfolio(a,b,mode):
                p=[simulate([books[s][t] for t in range(a,b,STEP)],k,mode)[0] for s in SYMS]
                return [st.fmean(v) for v in zip(*p,strict=True)]
            score={m:portfolio(begin,start-6*STEP,m)[-1]-1 for m in modes}
            score['cash']=0.
            pick=max(score,key=score.get)
            w=weights(score)
            detail[f'{k}-{d}']=w
            live={m:portfolio(start-181*STEP,end,m) for m in modes}
            live['winner']=live.get(pick,[1.]*len(live['long']))
            live['cash']=[1.]*len(live['long'])
            live['dynamic']=blend(live,w)
            live['fixed']=blend(live,dict(long=2/3,short=1/6,both=1/6))
            live['matched']=blend(live,dict(long=1-w['cash'],cash=w['cash']))
            live['core']=blend(live,dict(long=.5,cash=.5))
            picks.append((d,pick,score,{m:v[-1]-1 for m,v in live.items()}))
            for m,p in paths.items():
                cap=p[-1]
                p.extend([cap*x for x in live[m][1:]])
        results[k]={m:metrics(p) for m,p in paths.items()}
        detail[str(k)]=picks
        if k==1.5:
            assert len(windows)==70 and results[k]['long']['net']==170.0022 and results[k]['winner']['net']==110.5872
            print('COUNTS',sum(detail[f'{k}-{d}']['cash']>0 for d,*_ in windows),sum(v['dynamic']>v['matched']+1e-10 for _,_,_,v in picks),sum(v['dynamic']<v['matched']-1e-10 for _,_,_,v in picks))
            for sym in SYMS:
                series=books[sym]
                for label,fn in [('crash',min),('surge',max)]:
                    change,t=fn((v[4]/series[t-6*STEP][4]-1,t) for t,v in series.items()
                                if t-6*STEP in series and t>=windows[0][1]+6*STEP)
                    idx=1+(t-windows[0][1])//STEP
                    stress={m:round(100*(p[idx]/p[idx-6]-1),3) for m,p in paths.items()}
                    print('EXTREME',sym,label,date(t),round(change*100,2),stress)
                    detail[sym+label]=[t,change,stress]
            for y in range(2021,2027):
                annual={m:round(100*(math.prod(1+v[m] for d,_,_,v in picks if d.startswith(str(y)))-1),2) for m in paths}
                print('YEAR',y,annual)
                detail[str(y)+'annual']=annual
        print('RESULT',k,json.dumps(results[k]))
    with open('review.json','w') as out:
        json.dump(dict(detail=detail,results=results,sources=sources),out)
if __name__=='__main__': main()
