"""Public Binance USD-M market snapshot. No credentials, trades, or account calls."""
import json, math, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests
import numpy as np
import pandas as pd

SYMBOLS=("BTCUSDT","ETHUSDT","XAUUSDT","XAGUSDT")
INTERVALS={"1m":1,"5m":5,"15m":15,"1h":60,"4h":240,"1d":1440}
BASE="https://fapi.binance.com"
OUT=Path("multi-market.json")
def get(path,**params):
    r=requests.get(BASE+path,params=params,timeout=12)
    r.raise_for_status()
    j=r.json()
    if isinstance(j,dict) and j.get("code",0)<0:raise RuntimeError(str(j))
    return j
def number(v):
    v=float(v)
    return v if math.isfinite(v) else None
def candles(symbol,interval,server):
    raw=get("/fapi/v1/klines",symbol=symbol,interval=interval,limit=250)
    rows=[r for r in raw if int(r[6])<server]
    if len(rows)<145:raise RuntimeError("insufficient closed candles")
    duration=INTERVALS[interval]*60000
    if server-int(rows[-1][6])>duration*2:raise RuntimeError("stale candles")
    if any(int(b[0])-int(a[0])!=duration for a,b in zip(rows,rows[1:])):raise RuntimeError("candle gap")
    a=pd.DataFrame([[float(r[i]) for i in (1,2,3,4,5,9)] for r in rows],columns=["o","h","l","c","v","bv"])
    if not np.isfinite(a.to_numpy()).all() or not ((a.l>0)&(a.h>=a[["o","c"]].max(axis=1))&(a.l<=a[["o","c"]].min(axis=1))&(a.bv>=0)&(a.bv<=a.v+1e-9)).all():raise RuntimeError("invalid OHLCV")
    c=a.c; e=lambda n:c.ewm(span=n,adjust=False,min_periods=n).mean()
    w=lambda s:s.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
    d=c.diff();up=w(d.clip(lower=0));down=w(-d.clip(upper=0));rsi=100-100/(1+up/down.replace(0,np.nan));rsi=rsi.mask((down==0)&(up>0),100).mask((down==0)&(up==0),50)
    tr=pd.concat([a.h-a.l,(a.h-c.shift()).abs(),(a.l-c.shift()).abs()],axis=1).max(axis=1);atr=w(tr)
    plus=a.h.diff();minus=-a.l.diff()
    p=100*w(plus.where((plus>minus)&(plus>0),0))/atr;m=100*w(minus.where((minus>plus)&(minus>0),0))/atr
    adx=w(100*(p-m).abs()/(p+m).replace(0,np.nan))
    mac=e(12)-e(26);signal=mac.ewm(span=9,adjust=False,min_periods=9).mean()
    mid=c.rolling(20).mean();sd=c.rolling(20).std(ddof=0)
    delta=2*a.bv-a.v
    values={"close":c,"ema21":e(21),"ema55":e(55),"ema144":e(144),"rsi14":rsi,"atr14":atr,"adx14":adx,"macd":mac,"macd_signal":signal,"macd_hist":mac-signal,"bb_mid":mid,"bb_upper":mid+2*sd,"bb_lower":mid-2*sd,"volume":a.v,"volume_ratio":a.v/a.v.shift().rolling(20).mean(),"cvd20":delta.rolling(20).sum(),"support20":a.l.shift().rolling(20).min(),"resistance20":a.h.shift().rolling(20).max()}
    result={k:number(v.iloc[-1]) for k,v in values.items()}
    result.update(close_time=int(rows[-1][6]),count=len(rows),candles=[[int(r[0]),*[float(r[i]) for i in (1,2,3,4,5,9)],int(r[6])] for r in rows[-160:]])
    return result
def fetch_symbol(s,server):
    out={"symbol":s,"source":"Binance USD-M","errors":{},"timeframes":{}}
    tasks={"mark":lambda:get("/fapi/v1/premiumIndex",symbol=s),"ticker":lambda:get("/fapi/v1/ticker/24hr",symbol=s),"oi":lambda:get("/fapi/v1/openInterest",symbol=s),"oi_history":lambda:get("/futures/data/openInterestHist",symbol=s,period="5m",limit=13),"long_short":lambda:get("/futures/data/globalLongShortAccountRatio",symbol=s,period="5m",limit=2)}
    tasks.update({i:lambda i=i:candles(s,i,server) for i in INTERVALS})
    for k,fn in tasks.items():
        try:
            j=fn()
            if k in INTERVALS:out["timeframes"][k]=j
            elif k in ("mark","ticker","oi"):
                if j.get("symbol")!=s:raise RuntimeError("symbol mismatch")
                ts=int(j.get("time",j.get("closeTime",0)))
                if not 0<=server-ts<=180000 and not -180000<=server-ts<0:raise RuntimeError("stale or invalid timestamp")
                out[k]=j
            else:out[k]=j
        except Exception as exc:out["errors"][k]=str(exc)[:250]
    out["status"]="complete" if not out["errors"] else "partial" if out["timeframes"] or "mark" in out else "unavailable"
    return out
def main():
    local=int(time.time()*1000)
    try:
        server=int(get("/fapi/v1/time")["serverTime"])
        if abs(server-local)>120000:raise RuntimeError("exchange clock mismatch")
        with ThreadPoolExecutor(max_workers=4) as ex:assets=dict(zip(SYMBOLS,ex.map(lambda s:fetch_symbol(s,server),SYMBOLS)))
    except Exception as exc:
        server=None;assets={s:{"symbol":s,"status":"unavailable","errors":{"source":str(exc)[:250]},"timeframes":{}} for s in SYMBOLS}
    result={"schema":1,"source":"Binance USD-M public REST","generated_at":int(time.time()*1000),"server_time":server,"assets":assets}
    OUT.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(",",":")))
    print("MARKET_VALIDATION",json.dumps({s:{"status":a["status"],"errors":a["errors"],"frames":list(a["timeframes"]),"mark":a.get("mark",{}).get("markPrice")} for s,a in assets.items()},ensure_ascii=False),flush=True)
    if not any(a["status"]!="unavailable" for a in assets.values()):raise SystemExit(1)
if __name__=="__main__":main()
