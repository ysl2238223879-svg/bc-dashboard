"""10. Matched breakouts, frozen sizing and exits. Historical simulation only."""
from compression06 import pairs, replay_pair
import statistics as st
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
                rows.append((t//(1000000 if t>=10**15 else 1000),o,h,l,c,float(r[7])))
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
            if not 0<=y[5]<math.inf or x[0]+STEP!=y[0] or not all(math.isfinite(v) and v>0 for v in y[1:5]):
                raise ValueError("invalid bar; block simulation")
        if rows[0][0]!=data[0][0][0] or len(rows)!=len(data[0]):
            raise ValueError("unsynced")


def signals(r,i):
    # Same UTC slot on 20 earlier days, quote volume.
    volume=r[i-1][5]>st.median(r[i-1-6*d][5] for d in range(1,21))
    held=r[i][4]>max(x[2] for x in r[i-121:i-1])
    return volume,held

def run(r,k,e):
    ref,l=replay_pair(r,k,e)
    paths={m:[1.] for m in ('base','volume','hold','both')}
    logs=[]
    f=k*.0007
    for (i,j,_),(_,_,_,w,g) in zip(e,l,strict=True):
        v,h=signals(r,i)
        for m,p in paths.items():
            delay=m in ('hold','both')
            t=i+int(delay)
            if (delay and not h) or (m in ('volume','both') and not v) or t>=j:
                continue
            p.extend([p[-1]]*(t-1199-len(p)))
            assert len(p)==t-1199
            cap=p[-1]
            units=w/(r[t][1]*(1+f))
            p.extend(cap*(1-w+units*r[u][4]) for u in range(t,j))
            px=r[j][1] if j<len(r) else r[-1][4]
            gain=units*px*(1-f)-w
            if j==len(r):
                p.pop()
            p.append(cap*(1+gain))
            logs.append(dict(mode=m,signal=r[i-1][0],entry=r[t][0],volume=v,held=h,net=gain,original=g))
    for p in paths.values():
        p.extend([p[-1]]*(len(ref[0])-len(p)))
    assert max(abs(x-y) for x,y in zip(paths['base'],ref[0],strict=True))<1e-9
    return paths,logs

def test():
    r=[(j*STEP,100,100,100,100,10) for j in range(1203)]
    r[1199]=(1199*STEP,100,110,100,110,11)
    r[1200]=(1200*STEP,110,115,101,105,10)
    r[1201]=(1201*STEP,120,120,100,100,10)
    p,l=run(r,1,list(pairs(r)))
    assert p['hold'][1]==1 and p['hold'][-1]<p['base'][-1]
    assert p['both']==p['hold'] and p['volume']==p['base']
    r[1200]=(1200*STEP,110,115,100,100,10)
    assert signals(r,1200)==(True,False)
    print('PASS delayed fill, failed breakout, fees, baseline')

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
                    g=[x for x in trades if x['mode']==m]
                    a.update(n=len(g),wins=sum(x['net']>0 for x in g),orig_wins=sum(x['original']>0 for x in g))
                report[k][m]=a
        result['periods'][name]=report
    result['candidates']=[m for m in ('volume','hold','both') if all(p[k][m]['net']>max(0,p[k]['base']['net']) for p in result['periods'].values() for k in (1.5,2))]
    print('REVIEW',json.dumps(result,allow_nan=False))
    with open('review.json','w') as f:
        json.dump(dict(result,ledger=ledger),f,allow_nan=False)

if __name__=='__main__':
    main()
