"""Execution timing fragility. Reject missing minutes and never fabricate an open."""
import csv
import hashlib
import io
import json
import math
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import re
from statistics import mean

HERE = Path(__file__).resolve().parent
PERIODS = ('2022-25','2026JanNov')
DELAY = (0,1,5,15)
FEE = .00105


def windows(raw):
    wanted=defaultdict(set)
    for key in PERIODS:
        for sym,a,b,*_ in raw[key]['trades']:
            for when in (a,b):
                t = datetime.fromisoformat(when).replace(tzinfo=timezone.utc)
                if t.second or t.minute or t.hour%4:
                    raise ValueError('off-grid execution')
                pair=sym+'USDT'
                path=f'spot/daily/klines/{pair}/1m/{pair}-1m-{t.date()}.zip'
                wanted[path].add(int(t.timestamp()))
    return wanted


def parse(lines, starts):
    day=min(starts)//86400*86400
    ticks={}
    prev=day-60
    for line in lines:
        if line[0]=='open_time':
            continue
        num=int(line[0])
        t,rem=divmod(num,1000000 if num>=10**15 else 1000)
        price=float(line[1])
        if (rem or t%60 or not day<=t<day+86400 or t<=prev or not 0<price<math.inf):
            raise ValueError('invalid or duplicate minute')
        ticks[t]=price
        prev=t
    windows={}
    for start in sorted(starts):
        if any(start+60*m not in ticks for m in range(16)):
            raise ValueError('missing execution window at '+str(start))
        windows[str(start)]=[ticks[start+60*m] for m in DELAY]
    return {'missing_day_minutes':1440-len(ticks),'opens':windows}


def download(item):
    from archive_cache import obtain
    name,starts=item
    f=obtain(name)
    with zipfile.ZipFile(f) as z:
        if len(z.namelist())!=1:
            raise ValueError('unexpected zip layout')
        with z.open(z.namelist()[0]) as raw:
            rows=parse(csv.reader(io.TextIOWrapper(raw)),starts)
    rows['sha256']=hashlib.sha256(f.read_bytes()).hexdigest()
    return name,rows


def summarize(trades):
    def net(skip=None):
        values=dict(BTC=1.,ETH=1.,SOL=1.)
        for i,(symbol,year,g) in enumerate(trades):
            if i!=skip:
                values[symbol]*=1+g
        return 100*(mean(values.values())-1)
    return dict(n=len(trades),net_pct=net(),worst_sleeve_pct=100*min(t[2] for t in trades),
                worst_omit_winner_pct=min((net(i) for i,t in enumerate(trades) if t[2]>0),default=None))


def evaluate(raw,inputs):
    needs=windows(raw)
    if set(needs)!=set(inputs):
        raise ValueError('missing daily archives')
    px={}
    for path,times in needs.items():
        r=inputs[path]
        sym=path.split('/')[3][:-4]
        if (not re.fullmatch('[0-9a-f]{64}',r['sha256']) or
                not 0<=r['missing_day_minutes']<=1440-16*len(times)
                or set(r['opens'])!={str(t) for t in times}):
            raise ValueError('incomplete coverage')
        for t in times:
            values=r['opens'][str(t)]
            if len(values)!=len(DELAY) or not all(0<x<math.inf for x in values):
                raise ValueError('invalid open')
            px[sym,datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%d %H:%M:%S')]=values
    result={}
    for period in PERIODS:
        section=raw[period]
        result[period]={}
        for i,lag in enumerate(DELAY):
            tr=[]
            for sym,a,b,w,base,_ in section['trades']:
                g=w*(px[sym,b][i]/px[sym,a][i]*(1-FEE)/(1+FEE)-1)
                if not lag and abs(base-g)>1e-9:
                    raise ValueError('minute/4h mismatch: '+sym+' '+a+' '+b)
                tr.append((sym,a[:4],g))
            agg=summarize(tr)
            if not lag and round(agg['net_pct'],4)!=section['comparison']['base']['net']:
                raise ValueError('zero-delay terminal mismatch')
            agg['entry_cohorts']={y:summarize([t for t in tr if t[1]==y])
                                  for y in sorted(set(t[1] for t in tr))}
            result[period][str(lag)]=agg
    return result


if __name__=='__main__':
    raw=json.loads((HERE/'decisions/recheck07.json').read_text())
    with ThreadPoolExecutor(max_workers=5) as pool:
        inputs=dict(pool.map(download,sorted(windows(raw).items())))
    d={'inputs':inputs,'results':evaluate(raw,inputs)}
    (HERE/'decisions/delay07n2.json').write_text(json.dumps(d,allow_nan=False,sort_keys=True)+'\n')
