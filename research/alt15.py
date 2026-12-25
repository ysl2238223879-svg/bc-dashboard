from history13 import sources,test,utc,collect,data,date,build,SYMS,STEP,simulate,metrics
import statistics as st, json, math, os


def replay(legs,k,carry=False):
    # 15% notional per paired leg, 30% standalone. Separate collateral.
    fee=.0007*k
    cash=1.
    p=[cash]
    side=0
    signal=[math.log(x[0][4])-(math.log(x[1][4]) if len(x)==2 else 0.) for x in zip(*legs,strict=True)]
    for i in range(181,len(signal)):
        bars=[leg[i] for leg in legs]
        last=i==len(signal)-1
        if side:
            for j,b in enumerate(bars):
                flow=-q[j]*b[5]*b[9]
                cash+=flow
                margin[j]+=flow
                assert margin[j]+q[j]*(b[5]-entry[j])>.02*abs(q[j])*b[5]
        if carry:
            target=-1
        else:
            hist=signal[i-121:i-1]
            z=(signal[i-1]-st.fmean(hist))/(st.stdev(hist) or math.inf)
            target=(0 if side*z>=0 else side) if side else (1 if z<=-2 else -1 if z>=2 else 0)
        if side and not target:
            cash+=sum(x*(b[1]-e)-abs(x)*b[1]*fee for x,b,e in zip(q,bars,entry))
            side=0
        elif not side and target:
            side=target
            entry=[b[1] for b in bars]
            q=[side*.3*cash/len(legs)/entry[0]]
            if len(legs)==2:
                q.append(-q[0] if carry else -side*.15*cash/entry[1])
            margin=[cash/len(legs)-abs(x)*e*fee for x,e in zip(q,entry)]
            cash-=sum(abs(x)*e*fee for x,e in zip(q,entry))
            if carry: assert q[1]*entry[1]<margin[1]
        value=cash
        if side:
            for j,(x,b,e) in enumerate(zip(q,bars,entry)):
                flows=[-x*px*r for px,r in b[10]]
                worst=b[7] if x>0 else b[6]
                assert margin[j]+sum(min(f,0.) for f in flows)+x*(worst-e)>.02*abs(x)*worst
                margin[j]+=sum(flows)
                cash+=sum(flows)
                value+=sum(flows)+x*(b[8]-e)
                if last: value+=x*(b[4]-b[8])-abs(x)*b[4]*fee
        p.append(value)
    return p

def avg(paths):
    return [st.fmean(x) for x in zip(*paths,strict=True)]

def check():
    r=[(i,100,100,100,100,100,100,100,100,0.,[]) for i in range(184)]
    f=list(r)
    f[-1]=f[-1][:9]+(.001,[])
    assert abs(replay([f,r],1,True)[-1]-(1+.00015-.0014*.3))<1e-10
    assert replay([r,r],1)[-1]==1
    r[180]=(180,90,90,90,90,90,90,90,90,0.,[])
    r[179]=(179,101,101,101,101,101,101,101,101,0.,[])
    assert replay([r],1)[-1]<1

def main():
    test()
    months=[f'{y}-{m:02}' for y in range(2017,2027) for m in range(1,13) if (y,m)<(2026,12)]
    collect((s,k,d) for d in months for s,k in data if d>=('2021-01' if k=='spot' else '2019-01'))
    repairs=set()
    for (s,k),a in data.items():
        if k=='fundingRate': continue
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
    check()
    assert len(windows)==70
    results={}
    for k in (1.5,2,5):
        paths={}
        months=[]
        for d,start,end,_ in windows:
            times=range(start-181*STEP,end,STEP)
            r=[[books[s][t] for t in times] for s in SYMS]
            live={'long':avg([simulate(x,k,'long')[0] for x in r]),
                  'mean':avg([replay([x],k) for x in r]),
                  'pair':replay([r[SYMS.index(s)] for s in ['BTCUSDT','ETHUSDT']],k),
                  'carry':avg([replay([x,[data[s,'spot'][t]+data[s,'spot'][t][1:]+(0.,[]) if t>=start else x[0] for t in times]],k,True) for s,x in zip(SYMS,r)])}
            for m in ['mean','pair','carry']:
                live[m+'Mix']=[.75*x+.25*y for x,y in zip(live['long'],live[m],strict=True)]
            months.append((d,{m:v[-1]-1 for m,v in live.items()}))
            for m,v in live.items():
                p=paths.setdefault(m,[1.])
                cap=p[-1]
                p.extend(cap*x for x in v[1:])
        down=[v for _,v in months if v['long']<0]
        report={m:metrics(p) for m,p in paths.items()}
        if k==1.5:
            assert report['long']['net']==170.0022
            for m in report:
                report[m].update(loss_months=len(down),positive=sum(v[m]>0 for v in down),
                                 avg_pct=round(100*st.fmean(v[m] for v in down),3))
        results[k]=report
        detail[k]=months
        print('RESULT',k,json.dumps(report))
    with open('review.json','w') as out:
        json.dump(dict(detail=detail,results=results,sources=sources),out)

if __name__=='__main__': main()
