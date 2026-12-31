"""Separate 07N4 test. Keep raw blank seconds and require a real public print."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import re
import zipfile

from seconds07n3 import HERE, SECONDS, evaluate, read, second_key, windows

FLAG='spot/daily/klines/ETHUSDT/1m/ETHUSDT-1m-2025-09-22.zip'


def extract(rows, start):
    window=[]
    day=start//86400*86400
    last=day-1
    count=0
    for row in rows:
        clock,rest=row.split(b',',1)
        if clock==b'open_time':
            continue
        t=int(clock)
        t,frac=divmod(t,1000000 if t>=10**15 else 1000)
        if frac or not day<=t<day+86400 or t<=last:
            raise ValueError('invalid second clock')
        last=t
        count+=1
        if start<=t<start+120:
            fields=rest.split(b',')
            p,n=float(fields[0]),int(fields[7])
            if t!=start+len(window) or not 0<p<math.inf or n<0:
                raise ValueError('invalid first two minutes at '+str(start))
            window.append((p,n))
    if len(window)!=120:
        raise ValueError('missing seconds at '+str(start))
    hits=[next((i for i in range(s,(s//60+1)*60) if window[i][1]),None) for s in SECONDS]
    return dict(missing_day_seconds=86400-count,raw=[window[s][0] for s in SECONDS],
                counts=[window[s][1] for s in SECONDS],seconds=hits,
                opens=[window[i][0] if i is not None else None for i in hits])


def prints(rows,start):
    hits=[]
    last=-1
    for row in rows:
        f=row.split(b',')
        if f[0] in (b'agg_trade_id',b'a'):
            continue
        t=int(f[5])
        us=t if t>=10**15 else t*1000
        if us<last:
            raise ValueError('unordered trades')
        last=us
        delta=us-start*1000000
        if delta>=120000000:
            break
        while len(hits)<len(SECONDS) and delta>=SECONDS[len(hits)]*1000000:
            lag=SECONDS[len(hits)]
            hits.append([delta,float(f[1])] if delta<(lag//60+1)*60000000 else None)
        if len(hits)==len(SECONDS):
            break
    return hits+[None]*(len(SECONDS)-len(hits))


def archive(key,parser,start):
    from archive_cache import obtain
    path=obtain(key)
    with zipfile.ZipFile(path) as z:
        name,=z.namelist()
        with z.open(name) as rows:
            result=parser(rows,start)
    with path.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
    return result,digest


def agg_path(name):
    pair=name.split('/')[3]
    return f'spot/daily/aggTrades/{pair}/{pair}-aggTrades-{name[-14:]}'


def needed(name,r,anchors):
    return name==FLAG or r['seconds']!=list(SECONDS) or [r['raw'][0],r['raw'][-1]]!=anchors


def collect(item):
    name,start,anchors=item
    r,rhash=archive(second_key(name),extract,start)
    r['sha256']=rhash
    if needed(name,r,anchors):
        r['prints'],r['agg_sha']=archive(agg_path(name),prints,start)
    return second_key(name),r


def requests(raw,minute):
    for name,times in sorted(windows(raw).items()):
        start,=times
        yield name,start,minute['inputs'][name]['opens'][str(start)][:2]


def assess(raw,minute,inputs):
    issues={}
    req=list(requests(raw,minute))
    if set(inputs)!={second_key(n) for n,_,_ in req}:
        raise ValueError('incomplete execution coverage')
    for name,start,anchors in req:
        r=inputs[second_key(name)]
        if not re.fullmatch('[a-f0-9]{64}',r['sha256']):
            raise ValueError('invalid input hash')
        if needed(name,r,anchors):
            if not re.fullmatch('[a-f0-9]{64}',r['agg_sha']) or len(r['prints'])!=len(SECONDS):
                raise ValueError('missing trade evidence')
            for s,hit,p in zip(r['seconds'],r['prints'],r['opens'],strict=True):
                if hit is None or hit[0]//1000000!=s or hit[1]!=p:
                    issues.setdefault(name,[]).append('public trade mismatch')
                    break
        for lag,idx,p,n,first in zip(SECONDS,r['seconds'],r['raw'],r['counts'],r['opens'],strict=True):
            if idx is None or not lag<=idx<(lag//60+1)*60 or ((idx==lag)!=(n>0)) or (n and p!=first):
                issues.setdefault(name,[]).append('invalid first trade')
                break
        if [r['opens'][0],r['opens'][-1]]!=anchors:
            issues.setdefault(name,[]).append('minute anchor mismatch')
    return dict(issues=issues,results=None if issues else evaluate(raw,minute,inputs))


if __name__=='__main__':
    raw=read('recheck07')
    minute=read('delay07n2')
    with ThreadPoolExecutor(max_workers=4) as pool:
        inputs=dict(pool.map(collect,requests(raw,minute)))
    d=dict(inputs=inputs,**assess(raw,minute,inputs))
    (HERE/'decisions/prints07n4.json').write_text(json.dumps(d,allow_nan=False,separators=(',',':'))+'\n')
