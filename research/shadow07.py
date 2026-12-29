"""Frozen OKX spot 4h paper observations. Append one new decision only, no retroactive trades."""
import json,hashlib,statistics,subprocess
from datetime import datetime,timezone
from pathlib import Path
import math,time
HERE=Path(__file__).resolve().parent
PATH=HERE/'shadow07.json'
BAR=14400
START=1798588800 # 2026-12-30 00 UTC
SYMS=['BTC','ETH','SOL']
FEE=.00105
def decide(candles,holding):
    if len(candles)!=181: raise ValueError('need 181 bars')
    closes=[x[4] for x in candles]
    if holding:
        return ('sell',1.) if closes[-1]<min(x[3] for x in candles[-61:-1]) else ('hold',0.)
    if closes[-1]<=max(x[2] for x in candles[-121:-1]): return ('hold',0.)
    vol=statistics.stdev(b/a-1 for a,b in zip(closes,closes[1:]))*math.sqrt(2190)
    return 'buy',min(1.,.4/vol) if vol else 1.
def snapshot(s,cut):
    rows=[]
    for after in [cut,cut-100*BAR]:
        url=f'https://www.okx.com/api/v5/market/history-candles?instId={s}-USDT&bar=4H&after={after*1000}&limit=100'
        data=json.loads(subprocess.check_output(['curl','-fsS','--max-time','25','--retry','1',url]))
        rows.extend([[int(x[0])//1000,*map(float,x[1:5])] for x in data['data'] if x[-1]=='1'])
    rows=sorted(rows)[-181:]
    if [x[0] for x in rows]!=list(range(cut-181*BAR,cut,BAR)): raise ValueError('stale data')
    for t,o,h,l,c in rows:
        if not 0<l<=min(o,c)<=max(o,c)<=h<math.inf: raise ValueError('invalid bar')
    return rows
def opening_quote(symbol,cut):
    # Only the open of the first completed minute is used for paper fills.
    url=f'https://www.okx.com/api/v5/market/history-candles?instId={symbol}-USDT&bar=1m&after={(cut+60)*1000}&limit=1'
    x=json.loads(subprocess.check_output(['curl','-fsS','--max-time','25','--retry','1',url]))['data'][0]
    if int(x[0])!=cut*1000 or x[-1]!='1' or not 0<float(x[1])<math.inf:
        raise ValueError('first minute not confirmed')
    return float(x[1])
def advance(s,rows,cut,quote=opening_quote):
    prev=s['observations'][-1] if s['observations'] else None
    if prev and cut<=prev['cut']: raise ValueError('duplicate')
    a={'cut':cut,'missed':(cut-(prev['cut']+BAR if prev else START))//BAR,'assets':{}}
    for symbol in SYMS:
        d=rows[symbol]
        old=prev['assets'][symbol] if prev else dict(cash=1.,qty=0.,order=['hold',0.])
        cash,qty=old['cash'],old['qty']
        side,w=old['order']
        fill=None
        if side!='hold':
            # Decision belongs to previous observed boundary. Only fill at the subsequent boundary.
            target=prev['cut']+BAR
            fill=quote(symbol,target) if target==cut else next((bar[1] for bar in d if bar[0]==target),None)
            if fill is None: raise ValueError('pending fill outside window')
            if side=='buy':
                qty=cash*w/(fill*(1+FEE))
                cash*=1-w
            elif side=='sell':
                cash+=qty*fill*(1-FEE)
                qty=0.
        order=decide(d,qty>0)
        a['assets'][symbol]=dict(cash=cash,qty=qty,close=d[-1][4],equity=cash+qty*(fill if fill is not None and target==cut else d[-1][4]),order=order,
          fill=fill,source_sha=hashlib.sha256(json.dumps(d).encode()).hexdigest())
    a['equity']=statistics.mean(x['equity'] for x in a['assets'].values())
    return a
def main():
    s=json.loads(PATH.read_text())
    if s['source_sha']!=hashlib.sha256(Path(__file__).read_bytes().rstrip()).hexdigest(): raise ValueError('frozen code changed')
    now=int(time.time())
    cut=now//BAR*BAR
    if cut<START or (s['observations'] and s['observations'][-1]['cut']>=cut):
        print('no new closed observation'); return
    rows={symbol:snapshot(symbol,cut) for symbol in SYMS}
    if time.time()>=cut+BAR: raise ValueError('missed execution boundary')
    a=advance(s,rows,cut)
    a['observed_at']=datetime.now(timezone.utc).isoformat()
    s['observations'].append(a)
    temp=PATH.with_suffix('.tmp')
    temp.write_text(json.dumps(s,indent=1)+'\n')
    temp.replace(PATH)
    print(a['cut'],a['equity'])
if __name__=='__main__': main()
