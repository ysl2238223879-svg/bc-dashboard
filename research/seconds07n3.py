"""First-minute execution. Test coverage before evaluating the full, fixed ledger."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import re
import zipfile

from delay07n2 import FEE, PERIODS, summarize, windows

HERE=Path(__file__).resolve().parent
SECONDS=(0,1,5,15,30,60)


def second_key(path):
    return path.replace('/1m/','/1s/').replace('-1m-','-1s-')


def parse(lines, start):
    day=start//86400*86400
    last=day-1
    count=0
    prices=[]
    for line in lines:
        clock,price,_=line.split(b',',2)
        if clock==b'open_time':
            continue
        t=int(clock)
        t,rem=divmod(t,1000000 if t>=10**15 else 1000)
        if rem or not day<=t<day+86400 or t<=last:
            raise ValueError('unordered day at '+str(start))
        last=t
        count+=1
        if start<=t<=start+60:
            p=float(price)
            if not 0<p<math.inf or t!=start+len(prices):
                raise ValueError('gap in first minute at '+str(start))
            prices.append(p)
    if len(prices)!=61:
        raise ValueError('missing first minute at '+str(start))
    return dict(missing_day_seconds=86400-count,opens=[prices[t] for t in SECONDS])


def collect(item):
    from archive_cache import obtain
    name,starts=item
    start,=starts
    key=second_key(name)
    try:
        f=obtain(key)
        with zipfile.ZipFile(f) as z:
            filename,=z.namelist()
            with z.open(filename) as rows:
                info=parse(rows,start)
        info['sha256']=hashlib.sha256(f.read_bytes()).hexdigest()
        return key,info
    except Exception as exc:
        raise RuntimeError(f'{key}: {exc}') from exc


def evaluate(raw,minute,inputs):
    from datetime import datetime,timezone
    required=windows(raw)
    if set(inputs)!={second_key(f) for f in required}:
        raise ValueError('incomplete second archives')
    px={}
    for name,times in required.items():
        start,=times
        meta=inputs[second_key(name)]
        p=meta['opens']
        if (not re.fullmatch('[0-9a-f]{64}',meta['sha256']) or not 0<=meta['missing_day_seconds']<=86400-61
                or len(p)!=len(SECONDS) or not all(0<v<math.inf for v in p)
                or [p[0],p[-1]]!=minute['inputs'][name]['opens'][str(start)][:2]):
            raise ValueError('1s vs 1m data mismatch: '+name)
        px[name.split('/')[3][:-4],datetime.fromtimestamp(start,timezone.utc).strftime('%Y-%m-%d %H:%M:%S')]=p
    output={}
    for label in PERIODS:
        output[label]={}
        for i,seconds in enumerate(SECONDS):
            trades=[]
            for sym,a,b,w,g,_ in raw[label]['trades']:
                r=w*(px[sym,b][i]/px[sym,a][i]*(1-FEE)/(1+FEE)-1)
                if not i and abs(r-g)>1e-9:
                    raise ValueError('zero-delay mismatch')
                trades.append((sym,a[:4],r))
            group=summarize(trades)
            group['entry_cohorts']={y:summarize([t for t in trades if t[1]==y])
                                    for y in sorted(set(t[1] for t in trades))}
            if seconds in (0,60) and group!=minute['results'][label][str(seconds//60)]:
                raise ValueError('1m totals mismatch')
            output[label][str(seconds)]=group
    return output


def read(name):
    return json.loads((HERE/'decisions'/(name+'.json')).read_text())


if __name__=='__main__':
    raw=read('recheck07')
    with ThreadPoolExecutor(max_workers=4) as pool:
        inputs=dict(pool.map(collect,sorted(windows(raw).items())))
    report=dict(inputs=inputs,results=evaluate(raw,read('delay07n2'),inputs))
    (HERE/'decisions/seconds07n3.json').write_text(json.dumps(report,allow_nan=False,separators=(',',':'))+'\n')
