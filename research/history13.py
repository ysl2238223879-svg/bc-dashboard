"""13 Archive audit, independent early spot and rolling perpetual books."""
from switch12 import simulate,test,metrics,utc,SYMS,STEP
import csv,hashlib,io,zipfile,json,os,time,math,statistics as st
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen
from urllib.error import HTTPError
from datetime import datetime,timezone
cache=Path('.market13')
cache.mkdir(exist_ok=True)
sources={}
def date(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()[:13]
def read(url):
    for i in range(4):
        try:
            return urlopen(url,timeout=25).read()
        except HTTPError as e:
            if e.code==404: raise
            if i==3: raise
        except OSError:
            if i==3: raise
        time.sleep(2**i)

def fetch(job):
    s,k,d=job
    fund=k=='fundingRate'
    step='1h' if k=='markPriceKlines' else '4h'
    root='spot' if k=='spot' else 'futures/um'
    kind='klines' if k=='spot' else k
    period='monthly' if len(d)==7 else 'daily'
    part='' if fund else step+'/'
    url=f'https://data.binance.vision/data/{root}/{period}/{kind}/{s}/{part}{s}-{kind if fund else step}-{d}.zip'
    p=cache/hashlib.sha256(url.encode()).hexdigest()
    if p.exists():
        h,raw=p.read_bytes().split(b'\n',1)
        h=h.decode()
    else:
        try: raw=read(url)
        except HTTPError as e:
            if e.code==404: return s,k,[]
            raise
        h=read(url+'.CHECKSUM').decode().split()[0]
        assert hashlib.sha256(raw).hexdigest()==h,url
        p.write_bytes(h.encode()+b'\n'+raw)
    assert hashlib.sha256(raw).hexdigest()==h,url
    sources[url]=h
    z=zipfile.ZipFile(io.BytesIO(raw))
    a=[]
    for row in csv.reader(z.read(z.namelist()[0]).decode('utf-8-sig').splitlines()):
        if not row[0].isdigit(): continue
        t=int(row[0])
        t//=1000000 if t>=10**15 else 1000
        if fund:
            slot=round(t/3600)*3600
            if abs(slot-t)<120 and math.isfinite(float(row[2])):
                a.append((slot,float(row[2]),float(row[1])))
        else:
            o,hi,lo,c=map(float,row[1:5])
            if 0<lo<=min(o,c)<=max(o,c)<=hi<math.inf:
                a.append((t,o,hi,lo,c))
    return s,k,a

kinds=['spot','klines','markPriceKlines','fundingRate']
data={(s,k):{} for s in SYMS for k in kinds}
def collect(jobs):
    with ThreadPoolExecutor(9) as pool:
        for s,k,a in pool.map(fetch,jobs):
            dest=data[s,k]
            for b in a:
                assert dest.setdefault(b[0],b)==b,(s,k,b)
def blocks(rows):
    groups=[]
    for x in rows:
        if not groups or groups[-1][-1][0]+STEP!=x[0]: groups.append([])
        groups[-1].append(x)
    return groups
def build(s):
    spot,r,m,f=[data[s,k] for k in kinds]
    valid=set()
    times=sorted(f)
    for a,b in zip(times,times[1:]):
        if b-a in (3600*f[a][2],3600*f[b][2]):
            valid.update(range(a,b,3600))
    valid.update(range(times[-1],times[-1]+int(f[times[-1]][2]*3600),3600))
    bars=[]
    for t in sorted(r):
        slots=range(t,t+STEP,3600)
        if not all(x in m and x in valid for x in slots): continue
        z=[m[x] for x in slots]
        extra=[(x[1],f.get(x[0],(0,0))[1]) for x in z[1:]]
        bars.append(r[t]+(z[0][1],max(x[2] for x in z),min(x[3] for x in z),z[-1][4],f.get(t,(0,0))[1],extra))
    return [spot[t]+spot[t][1:]+(0.,) for t in sorted(spot)],bars

def main():
    test()
    months=[f'{y}-{m:02}' for y in range(2017,2027) for m in range(1,13) if (y,m)<(2026,12)]
    collect((s,k,d) for d in months for s,k in data if k=='spot' or d>='2019-01')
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
        for kind,rows in [('spot',spot),('perp',perp)]:
            groups=blocks(rows)
            records=[]
            for g in groups:
                if len(g)<=181: continue
                rec=dict(first=date(g[181][0]),last=date(g[-1][0]))
                for mode in (['long'] if kind=='spot' else ['long','short','both']):
                    p,d=simulate(g,1.5,mode)
                    rec[mode]=dict(metrics(p),**d)
                records.append(rec)
            detail[s+kind]=records
            print('COVER',s,kind,date(rows[0][0]),date(rows[-1][0]),len(groups),len(records))
            if kind=='spot':
                # Separate early sample, resets to cash after each discontinuity
                for g in groups:
                    early=[x for x in g if x[0]<utc(2022,1)]
                    if len(early)>181:
                        print('EARLY',s,date(early[181][0]),date(early[-1][0]),metrics(simulate(early,1.5,'long')[0]))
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
        paths={m:[1.] for m in modes+['winner']}
        picks=[]
        for d,start,end,begin in windows:
            def portfolio(a,b,mode):
                p=[simulate([books[s][t] for t in range(a,b,STEP)],k,mode)[0] for s in SYMS]
                return [st.fmean(v) for v in zip(*p,strict=True)]
            score={m:portfolio(begin,start-6*STEP,m)[-1]-1 for m in modes}
            score['cash']=0.
            pick=max(score,key=score.get)
            live={m:portfolio(start-181*STEP,end,m) for m in modes}
            live['winner']=live.get(pick,[1.]*len(live['long']))
            picks.append((d,pick,score,{m:v[-1]-1 for m,v in live.items()}))
            for m,p in paths.items():
                cap=p[-1]
                p.extend([cap*x for x in live[m][1:]])
        results[k]={m:metrics(p) for m,p in paths.items()}
        detail[str(k)]=picks
        if k==1.5:
            assert len(windows)==70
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
