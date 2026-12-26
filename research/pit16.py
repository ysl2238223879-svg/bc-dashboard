"""16 Frozen Jan 2021 cohort. Public USDT-M archives, no trading interface."""
import csv,datetime as dt,io,json,statistics as st,zipfile,time,os,math
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError
from xml.etree import ElementTree as ET
from pathlib import Path
from exit_review import metrics
root=Path('.pit16')
root.mkdir(exist_ok=True)
def read(u):
    for i in range(5):
        try: return urlopen(u,timeout=30).read()
        except HTTPError as e:
            if e.code==404: return None
            if i==4: raise
        except OSError:
            if i==4: raise
        time.sleep(2**i)
def inventory(prefix, folders=False):
    marker=''
    while True:
        params=dict(prefix=prefix,marker=marker)
        if folders: params['delimiter']='/'
        raw=read('https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?'+urlencode(params))
        if raw is None: raise RuntimeError('Missing archive listing: '+prefix)
        tree=ET.fromstring(raw)
        path='./{*}CommonPrefixes/{*}Prefix' if folders else './{*}Contents/{*}Key'
        page=[x.text for x in tree.findall(path)]
        yield from page
        if tree.findtext('{*}IsTruncated')=='false': return
        nxt=tree.findtext('{*}NextMarker') or (page[-1] if page else '')
        if nxt<=marker: raise RuntimeError('Archive pagination stalled: '+prefix)
        marker=nxt

def months(folder):
    symbol=folder.rstrip('/').split('/')[-1]
    return {(symbol,x[-11:-4]) for x in inventory(folder+'1d/') if x.endswith('.zip')}

def members(kind):
    prefix='data/futures/um/monthly/'+kind+'/'
    if kind=='klines':
        folders=sorted({p for p in inventory(prefix,True) if p.endswith('USDT/')})
        with ThreadPoolExecutor(8) as pool:
            return set().union(*pool.map(months,folders))
    return {(x.split('/')[5],x[-11:-4]) for x in inventory(prefix)
            if x.endswith('.zip') and x.split('/')[5].endswith('USDT')}
def download(job):
    s,d,f=job
    name=f"{s}-{'fundingRate' if f else '1d'}-{d}.zip"
    p=root/name
    if not p.exists():
        path='fundingRate/'+s+'/' if f else 'klines/'+s+'/1d/'
        raw=read('https://data.binance.vision/data/futures/um/monthly/'+path+name)
        if raw is None: return s,f,[]
        p.write_bytes(raw)
    z=zipfile.ZipFile(p)
    out=[]
    for row in csv.reader(z.read(z.namelist()[0]).decode('utf-8-sig').splitlines()):
        if not row[0].isdigit(): continue
        t=int(row[0])//86400000
        if f: out.append((t,float(row[2])))
        elif float(row[7])>0 and float(row[4])>0:
            out.append((t,(float(row[4]),float(row[7]),float(row[2]),float(row[3]))))
    return s,f,out
def day(d): return (dt.date.fromisoformat(d)-dt.date(1970,1,1)).days
start=day('2021-02-01')
end=day('2026-12-01')
def load():
    keys=members('klines')
    funding_keys=members('fundingRate')
    cohort=sorted(s for s,d in keys if d=='2021-01')
    print('ARCHIVE',len(keys),len(cohort),cohort[:5], 'KLINE_ONLY',len(keys-funding_keys))
    assert len(cohort)>=30
    bars={s:{} for s in cohort}
    rates={s:{} for s in cohort}
    with ThreadPoolExecutor(12) as pool:
        for s,f,a in pool.map(download,[(s,'2021-01',False) for s in cohort]):
            bars[s].update(a)
        eligible=[s for s in cohort if len(bars[s])>=30]
        names=sorted(eligible,key=lambda s:-st.median(x[1] for x in bars[s].values()))[:50]
        print('COHORT',len(names),names)
        assert len(names)>=30
        jobs=[(s,d,f) for s in names for d in [f'{y}-{m:02}' for y in range(2020,2027) for m in range(1,13)] if '2020-12'<=d<'2026-12' for f in (False,True) if (s,d) in (funding_keys if f else keys)]
        for i,(s,f,a) in enumerate(pool.map(download,jobs)):
            if not i%1000: print('FETCH',i,len(jobs))
            if f:
                for t,x in a: rates[s][t]=rates[s].get(t,0.)+x
            else: bars[s].update(a)
    return names,bars,rates

# Independent adaptation of ayushk2s/crypto-momentum-survivorship-audit-CRYPTO_XSMOM-
def target(t,names,bars):
    scores=[]
    for s in names:
        a=bars[s]
        if any(j not in a for j in range(t-60,t)): continue
        vol=st.stdev(a[j][0]/a[j-1][0]-1 for j in range(t-20,t))
        adv=st.median(a[j][1] for j in range(t-30,t))
        if vol>0: scores.append((-adv,s,a[t-1][0]/a[t-29][0],1/vol))
    ranked=sorted(sorted(scores)[:30],key=lambda x:(x[2],x[1]))
    n=round(len(ranked)*.2)
    w={}
    if n>=2:
        for group,sign in [(ranked[:n],-1),(ranked[-n:],1)]:
            z=sum(x[3] for x in group)
            for _,s,_,iv in group: w[s]=sign*.5*iv/z
        assert abs(sum(w.values()))<1e-9
    return w

def book(w,bars,rates,offset,k,hair):
    h={}
    cap=1.
    p=[cap]
    missing=exits=skip=0
    cost=.0007*k
    for t in range(start,end):
        worst=cap
        for s,v in list(h.items()):
            a=bars[s]
            if t not in a:
                cap-=abs(v)*(cost+hair)
                worst-=abs(v)*(cost+hair)
                del h[s]
                exits+=1
                continue
            prev=a[t-1][0]
            price,_,hi,lo=a[t]
            if t not in rates[s]: missing+=1
            funding=v*rates[s][t] if t in rates[s] else abs(v)*.003
            worst+=v*((lo if v>0 else hi)/prev-1)-max(funding,0)-.02*abs(v)*hi/prev
            cap+=v*(price/prev-1)-funding
            h[s]=v*price/prev
        assert worst>0,(t,worst)
        if (t-start)%7==offset or t==end-1:
            target_w={} if t==end-1 else w[t]
            skip+=sum(t not in bars[s] for s in target_w)
            new={s:cap*v for s,v in target_w.items() if t in bars[s]}
            cap-=cost*sum(abs(new.get(s,0)-h.get(s,0)) for s in sorted(new.keys()|h.keys()))
            h=new
        assert cap>0
        p.append(cap)
    return p,dict(missing=missing,exits=exits,skip=skip)

def main():
    names,bars,rates=load()
    active=[s for s in names if end-1 in bars[s]]
    print('COVER',len(names),len(active),sorted(set(names)-set(active)))
    results={}
    for label,group in [('historical',names),('survivors',active)]:
        w={t:target(t,group,bars) for t in range(start,end)}
        for k,hair in [(1.5,.1),(2,.1),(1.5,0.)]:
            runs=[book(w,bars,rates,o,k,hair) for o in range(7)]
            curves=[p for p,_ in runs]
            m=metrics([st.fmean(v) for v in zip(*curves,strict=True)])
            m.update({n:sum(d[n] for _,d in runs) for n in ('missing','exits','skip')})
            m['offset_net']=[metrics(p)['net'] for p in curves]
            key=f'{label}-{k}-{hair}'
            results[key]=m
            print('RESULT',key,json.dumps(m))
    Path('review.json').write_text(json.dumps(dict(names=names,active=active,results=results,sha=os.getenv('GITHUB_SHA'))))
if __name__=='__main__': main()
