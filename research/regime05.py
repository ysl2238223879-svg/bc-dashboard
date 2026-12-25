"""05: does market breadth improve the choice between all and leader breakouts?
Three unlevered equal initial sleeves, no transfers. Decisions at entry only.
2022-25 exploratory; Jan-Nov 2026 single-use temporal check, reset to cash.
No live orders. 4h open fills approximate; no queue model.
"""

import calendar, csv, hashlib, io, json, statistics, time, zipfile
from urllib.request import urlopen

STEP = 14400

def get(url):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=15) as response:
                return response.read()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)

def year_data(symbol, year, end_month=12):
    rows = []
    start = calendar.timegm((year,1,1,0,0,0))
    for y,m in [(year-1,12)] + [(year,m) for m in range(1,end_month+1)]:
        url = f'https://data.binance.vision/data/spot/monthly/klines/{symbol}/4h/{symbol}-4h-{y}-{m:02}.zip'
        raw = get(url)
        digest = hashlib.sha256(raw).hexdigest()
        assert digest == get(url+'.CHECKSUM').decode().split()[0].lower(), url
        print('source', url, digest, flush=True)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for r in csv.reader(io.StringIO(z.read(z.namelist()[0]).decode())):
                t = int(r[0])
                o,h,l,c = map(float,r[1:5])
                assert 0 < l <= min(o,c) <= max(o,c) <= h < float('inf')
                rows.append((t//(1000000 if t>=10**15 else 1000),o,h,l,c))
    assert [r[0] for r in rows] == list(range(start-31*86400,calendar.timegm((year+end_month//12,end_month%12+1,1,0,0,0)),STEP))
    return rows[65:]  # 121 warmup bars


from vol_entry import sized
from exit_review import metrics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os, math

SYMS=['BTCUSDT','ETHUSDT','SOLUSDT']
MODES=['base','leader','fixed','adaptive']

def history(sym):
    r=year_data(sym,2021)[-1200:]
    for y in range(2022,2027):
        r+=year_data(sym,y,11 if y==2026 else 12)[121:]
    return r

def check(data):
    for rows in data:
        for x,y in zip(rows,rows[1:]):
            if x[0]+STEP!=y[0] or not all(math.isfinite(v) and v>0 for v in y[1:]):
                raise ValueError("invalid bar; block simulation")
        if rows[0][0]!=data[0][0][0] or len(rows)!=len(data[0]):
            raise ValueError("unsynced")

def classify(data,i):
    mom=[r[i-1][4]/r[i-181][4]-1 for r in data]
    return sum(m>0 for m in mom)>=2, max(range(3),key=mom.__getitem__) if max(mom)>0 else -1

def simulate(data,k,log):
    check(data)
    fee=.0007*k
    plans=[classify(data,i) for i in range(1200,len(data[0]))]
    books={m:[] for m in MODES if m!='fixed'}
    for j,r in enumerate(data):
        reference=sized(r,k,'vol')[0]
        for mode in ('base','leader','adaptive'):
            cash,q,path=1.,0.,[1.]
            for i,(broad,leader) in enumerate(plans,1200):
                t,price,_,_,close=r[i]
                last=r[i-1][4]
                if q:
                    if last<min(x[3] for x in r[i-61:i-1]):
                        log.append([k,mode,SYMS[j],t,'sell',price,q])
                        cash+=q*price*(1-fee)
                        q=0.
                elif last>max(x[2] for x in r[i-121:i-1]):
                    vol=statistics.stdev(r[h][4]/r[h-1][4]-1 for h in range(i-180,i))*(365*6)**.5
                    scale={'base':1,'leader':int(j==leader),'adaptive':int(broad or j==leader)}.get(mode,0)
                    w=scale*(min(1.,.4/vol) if vol else 1.)
                    spend=cash*w
                    q=spend/(price*(1+fee))
                    cash-=spend
                    log.append([k,mode,SYMS[j],t,'buy' if q else 'skip',price,q,broad,leader])
                assert cash>=0 and q>=0
                path.append(cash+q*close)
            if q:
                path[-1]-=q*close*fee
                log.append([k,mode,SYMS[j],t+STEP,'end',close,q])
            if mode=='base':
                assert path==reference
            books[mode].append(path)
    paths={m:[statistics.fmean(v) for v in zip(*p,strict=True)] for m,p in books.items()}
    paths['fixed']=[(a+b)/2 for a,b in zip(paths['base'],paths['leader'],strict=True)]
    return {m:metrics(p) for m,p in paths.items()}

def test():
    r=[(i*STEP,100,100,100,100) for i in range(1212)]
    d=[r.copy() for _ in SYMS]
    d[0][1199]=(1199*STEP,100,110,100,110)
    assert classify(d,1200)==(False,0)
    d[0][1200]=(1200*STEP,110,110,110,110)
    d[1][1200]=(1200*STEP,100,150,100,150)
    assert classify(d,1200)==(False,0) and classify(d,1201)==(True,1)
    simulate(d,1,[])
    del d[1][1200]
    try: check(d)
    except ValueError: pass
    else: raise AssertionError("gap allowed")
    print("PASS timing, breadth, baseline identity, missing data")

def main():
    test()
    with ThreadPoolExecutor(3) as pool:
        data=list(pool.map(history,SYMS))
    check(data)
    split=next(i for i,b in enumerate(data[0]) if b[0]==calendar.timegm((2026,1,1,0,0,0)))
    result={'sha':os.getenv('GITHUB_SHA'),'periods':{}}
    for name,rows in [('explore',[r[:split] for r in data]),('check',[r[split-1200:] for r in data])]:
        log=[]
        report={k:simulate(rows,k,log) for k in (1,1.5,2)}
        result['periods'][name]=report
        Path(name+'.json').write_text(json.dumps(log,allow_nan=False))
    result['retain']=all(p[k]['adaptive']['net']>max(0,p[k]['base']['net'],p[k]['fixed']['net'])
                         for p in result['periods'].values() for k in (1.5,2))
    print("REVIEW",json.dumps(result,allow_nan=False))
    Path('review.json').write_text(json.dumps(result,allow_nan=False))

if __name__=='__main__':
    main()
