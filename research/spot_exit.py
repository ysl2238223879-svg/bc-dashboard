"""Exploratory cash spot only. Frozen 20d channel entry, 10d exit vs one bar."""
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

def year_data(symbol, year):
    rows = []
    start = calendar.timegm((year,1,1,0,0,0))
    for y,m in [(year-1,12)] + [(year,m) for m in range(1,13)]:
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
    assert [r[0] for r in rows] == list(range(start-31*86400,calendar.timegm((year+1,1,1,0,0,0)),STEP))
    return rows[65:]  # 121 warmup bars

def run(rows, mode, factor):
    cost = .0007*factor  # illustrative one-way fee plus execution friction
    cash, units, peak, dd, trades = 1.,0.,1.,0.,0
    daily = [cash]
    for i in range(121,len(rows)):
        _,o,h,l,c = rows[i]
        prev = rows[i-1][4]
        if units and mode=="channel" and prev < min(x[3] for x in rows[i-61:i-1]):
            cash,units = units*o*(1-cost),0.
        if not units and (mode=='hold' and i==121 or mode!='hold' and i>=121 and prev>max(x[2] for x in rows[i-121:i-1])):
            units,cash = cash/(o*(1+cost)),0.
            trades += 1
        if units and (mode=='one' or i==len(rows)-1):
            cash,units = units*c*(1-cost),0.
        equity = cash+units*c
        peak = max(peak,equity)
        dd = max(dd,1-equity/peak)
        if (i-120)%6==0:
            daily.append(equity)
    assert not units and daily[-1]==cash
    returns = [b/a-1 for a,b in zip(daily,daily[1:])]
    sd = statistics.stdev(returns)
    return dict(net_pct=100*(cash-1),dd_4h_pct=100*dd,trades=trades,
                sharpe=statistics.mean(returns)*365**.5/sd if sd else None)

if __name__=='__main__':
    for symbol in ['BTCUSDT','ETHUSDT','SOLUSDT']:
        for year in [2023,2024,2025]:
            rows = year_data(symbol,year)
            for factor in [1,1.5,2]:
                result = {m:run(rows,m,factor) for m in ['one','channel','hold']}
                print('RESULT',symbol,year,factor,json.dumps(result,allow_nan=False),flush=True)
