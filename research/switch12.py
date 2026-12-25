"""12 Linear perpetual replay. Monthly archives only. No orders."""
from regime05 import get,SYMS,STEP
from exit_review import metrics
from concurrent.futures import ThreadPoolExecutor
import csv,calendar,hashlib,io,zipfile,json,statistics as st,os,math

def utc(y,m):
    return calendar.timegm((y,m,1,0,0,0))

def fetch(job):
    s,y,m,k,*day=job
    fund=k=='fundingRate'
    part='' if fund else ('1h' if k=='markPriceKlines' else '4h')
    url=f'https://data.binance.vision/data/futures/um/monthly/{k}/{s}/'+(part+'/' if part else '')+s+'-'+(part+'-' if part else 'fundingRate-')+f'{y}-{m:02}.zip'
    if day:
        url=url.replace("/monthly/","/daily/").replace(".zip",f"-{day[0]:02}.zip")
    try:
        raw=get(url)
    except Exception:
        print("FAILED",url)
        raise
    h=hashlib.sha256(raw).hexdigest()
    assert h==get(url+'.CHECKSUM').decode().split()[0].lower(),url
    z=zipfile.ZipFile(io.BytesIO(raw))
    a=[]
    for row in csv.reader(z.read(z.namelist()[0]).decode('utf-8-sig').splitlines()):
        if not row[0].isdigit():
            continue
        t=int(row[0])//1000
        if fund:
            slot=round(t/3600)*3600
            assert abs(slot-t)<120 and math.isfinite(float(row[2])),(url,row)
            a.append((slot,float(row[2]),float(row[1])))
        else:
            o,hi,lo,c=map(float,row[1:5])
            assert 0<lo<=min(o,c)<=max(o,c)<=hi<math.inf
            a.append((t,o,hi,lo,c))
    assert a,url
    return s,k,a,url,h

def regime(btc,i):
    # Last completed BTC close vs 7 and 30 days earlier.
    c=btc[i-1][4]
    a,b=btc[i-43][4],btc[i-181][4]
    return 1 if c>max(a,b) else -1 if c<min(a,b) else 0

def simulate(rows,k,mode,btc=None):
    fee=.0007*k
    cash=1.
    q=entry=0.
    path=[1.]
    n=0
    funding=0.
    cushion=1.
    for i in range(181,len(rows)):
        t,o,hi,lo,c,mo,mh,ml,mc,rate,*extra=rows[i]
        # Settle previous position before any new fill. Mark open approximates settlement.
        if q:
            flow=-q*mo*rate
            funding+=flow
            cash+=flow
            assert cash+q*(mo-entry)>.02*abs(q)*mo,(t,'open maintenance')
        last=rows[i-1][4]
        if q:
            if (q>0 and last<min(x[3] for x in rows[i-61:i-1])) or (q<0 and last>max(x[2] for x in rows[i-61:i-1])):
                cash+=q*(o-entry)-abs(q)*o*fee
                q=0.
        else:
            side=0
            if mode!='short' and last>max(x[2] for x in rows[i-121:i-1]):
                side=1
            elif mode!='long' and last<min(x[3] for x in rows[i-121:i-1]):
                side=-1
            if side and mode=='switch':
                assert btc[i][0]==t
                if side!=regime(btc,i):
                    side=0
            if side:
                vol=st.stdev(rows[j][4]/rows[j-1][4]-1 for j in range(i-180,i))*math.sqrt(2190)
                entry=o
                q=side*cash*min(1.,.4/vol if vol else 1.)/o
                cash-=abs(q)*o*fee
                n+=1
        credit=0.
        if q and extra:
            for price,fr in extra[0]:
                flow=-q*price*fr
                credit+=max(0.,flow)
                funding+=flow
                cash+=flow
        if q:
            adverse=ml if q>0 else mh
            margin=cash-credit+q*(adverse-entry)-.02*abs(q)*adverse
            assert margin>0,(t,'intrabar maintenance')
            cushion=min(cushion,margin/cash)
        path.append(cash+q*(mc-entry))
    path[-1]=cash+q*(c-entry)-abs(q)*c*fee
    return path,dict(n=n,funding=round(funding,6),min_buffer=round(cushion,5))

def test():
    bars=[(0,0,0,0,100)]*182
    for x in [99,100,101]:
        bars[180]=(0,0,0,0,x)
        bars[181]=(0,0,0,0,300-x)
        assert regime(bars,181)==x-100
    bars[138]=(0,0,0,0,102)
    assert regime(bars,181)==0
    for side in (1,-1):
        r=[(i,100,100,100,100,100,100,100,100,0.) for i in range(182)]
        v=100+side
        r[180]=(180,v,v,v,v,v,v,v,v,.01)
        r.append((182,100,100,100,100,100,100,100,100,.001))
        p,d=simulate(r,1,'both')
        assert d['n']==1 and abs(p[-1]-(1-.0014-side*.001))<1e-9
    print('PASS funding signs and two fills')

def main():
    test()
    kinds=['klines','markPriceKlines','fundingRate']
    jobs=[(s,y,m,k) for s in SYMS for y in range(2021,2027) for m in range(1,13)
          if (2021,12)<=(y,m)<=(2026,11) for k in kinds if y>=2022 or k!='fundingRate']
    data={s:{k:[] for k in kinds} for s in SYMS}
    sources={}
    with ThreadPoolExecutor(8) as pool:
        for s,k,a,url,h in pool.map(fetch,jobs):
            data[s][k]+=a
            sources[url]=h
    import time
    repairs=[]
    for s in SYMS:
        for kind,step in zip(kinds,[STEP,3600]):
            missing=set(range(utc(2021,12),utc(2026,12),step))-{x[0] for x in data[s][kind]}
            for d in sorted({t//86400 for t in missing}):
                year,month,dd=time.gmtime(d*86400)[:3]
                repairs.append((s,year,month,kind,dd))
    with ThreadPoolExecutor(6) as pool:
        for s,k,a,url,h in pool.map(fetch,repairs):
            sources[url]=h
            known=set(data[s][k])
            data[s][k]=sorted(known.union(a))
    books=[]
    for s in SYMS:
        r,m,f=[data[s][k] for k in kinds]
        for x in [r,m]:
            expected=set(range(utc(2021,12),utc(2026,12),STEP if x is r else 3600))
            actual=set(b[0] for b in x)
            print('AUDIT',s,len(x),len(expected),len(expected-actual),sorted(expected-actual)[:4],sorted(actual-expected)[:4],len(x)-len(actual))
        print('GAPS',s,[(a,b) for a,b in zip(f,f[1:]) if b[0]-a[0]!=b[2]*3600][:5])
    for s in SYMS:
        r,m,f=[data[s][k] for k in kinds]
        for x in [r,m]:
            assert [b[0] for b in x]==list(range(utc(2021,12),utc(2026,12),STEP if x is r else 3600)),s
        assert f[0][0]==utc(2022,1) and utc(2026,12)-f[-1][0]<=28800
        for a,b in zip(f,f[1:]):
            assert b[0]-a[0] in (b[2]*3600,a[2]*3600),(s,a,b)
        rates={a:b for a,b,_ in f}
        bars=[]
        for i,a in enumerate(r):
            z=m[4*i:4*i+4]
            extra=[(x[1],rates.get(x[0],0.)) for x in z[1:]]
            bars.append(a+(z[0][1],max(x[2] for x in z),min(x[3] for x in z),z[-1][4],rates.get(a[0],0.),extra))
        books.append(bars)
        print('CHECK',s,len(r),len(f))
    result=dict(sha=os.getenv('GITHUB_SHA'),periods={})
    detail={}
    for name,start,end in [('2022-25',utc(2022,1),utc(2026,1)),('2026JanNov',utc(2026,1),utc(2026,12)),*[(str(y),utc(y,1),utc(y+1,1)) for y in range(2022,2026)]]:
        btc=[a for a in books[SYMS.index('BTCUSDT')] if start-181*STEP<=a[0]<end]
        report={}
        for k in (1,1.5,2):
            report[k]={}
            for mode in ('long','both','switch'):
                paths=[]
                for s,r in zip(SYMS,books):
                    # 181 warmup bars for 180 returns
                    rows=[a for a in r if start-181*STEP<=a[0]<end]
                    p,d=simulate(rows,k,mode,btc)
                    paths.append(p)
                    detail[f'{name}-{s}-{mode}-{k}']=dict(d,**metrics(p))
                report[k][mode]=metrics([st.fmean(v) for v in zip(*paths,strict=True)])
        result['periods'][name]=report
    assert result['periods']['2022-25'][1.5]['long']['net']==109.8075
    assert result['periods']['2026JanNov'][1.5]['both']['net']==75.7281
    print('REVIEW',json.dumps(result))
    with open('review.json','w') as out:
        json.dump(dict(result,detail=detail,sources=sources),out)

if __name__=='__main__':
    main()
