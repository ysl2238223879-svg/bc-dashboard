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
def members():
    keys=[]
    marker=''
    while True:
        u='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?'+urlencode(dict(prefix='data/futures/um/monthly/fundingRate/',marker=marker))
        tree=ET.fromstring(read(u))
        page=[x.text for x in tree.findall('.//{*}Key')]
        keys.extend(page)
        if tree.find('{*}IsTruncated').text=='false': break
        assert page[-1]>marker
        marker=page[-1]
    return {(x.split('/')[-2],x[-11:-4]) for x in keys if x.endswith('.zip') and x.split('/')[-2].endswith('USDT')}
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
    keys=members()
    cohort=sorted(s for s,d in keys if d=='2021-01')
    print('ARCHIVE',len(keys),len(cohort),cohort[:5])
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
        jobs=[(s,d,f) for s in names for d in [f'{y}-{m:02}' for y in range(2020,2027) for m in range(1,13)] if '2020-12'<=d<'2026-12' and (s,d) in keys for f in (False,True)]
        for i,(s,f,a) in enumerate(pool.map(download,jobs)):
            if not i%1000: print('FETCH',i,len(jobs))
            if f:
                for t,x in a: rates[s][t]=rates[s].get(t,0.)+x
            else: bars[s].update(a)
    return names,bars,rates

if __name__=='__main__':
    names,bars,rates=load()
    print('COVER',len(names),[s for s in names if end-1 not in bars[s]])
    Path('review.json').write_text(json.dumps(names))
