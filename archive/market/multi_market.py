"""Read-only dual venue snapshot. All metrics remain venue-specific."""
import json, math, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import requests
SYMBOLS=("BTCUSDT","ETHUSDT","XAUUSDT","XAGUSDT")
FRAMES={"1m":(1,"1m","1m"),"5m":(5,"5m","5m"),"15m":(15,"15m","15m"),"1h":(60,"1H","1H"),"4h":(240,"4H","4H"),"1d":(1440,"1D","1D")}
BASE={"OKX":"https://www.okx.com","Bitget":"https://api.bitget.com"}
def now():return int(time.time()*1000)
def number(v):
    v=float(v)
    if not math.isfinite(v):raise ValueError("nonfinite")
    return v
def optional(v):
    return float(v) if pd.notna(v) and math.isfinite(float(v)) else None
def fresh(t,limit):
    t=int(t)
    if not -10000<=now()-t<=limit:raise ValueError("stale or future data")
    return t
def get(e,p,**q):
    r=requests.get(BASE[e]+p,params=q,timeout=8);r.raise_for_status();j=r.json()
    if str(j.get("code")) not in ("0","00000") or not j.get("data"):raise ValueError(str(j)[:180])
    return j["data"]
def params(e,s):return {"instId":s.replace("USDT","-USDT-SWAP")} if e=="OKX" else {"symbol":s,"productType":"USDT-FUTURES"}
def check_symbol(e,s,x):
    if x.get("instId",x.get("symbol"))!=next(iter(params(e,s).values())):raise ValueError("symbol mismatch")
def positive(x):
    x=number(x)
    if x<=0:raise ValueError("nonpositive")
    return x
def ticker(e,s):
    p=params(e,s)
    if e=="OKX":
        t=get(e,"/api/v5/market/ticker",**p)[0];m=get(e,"/api/v5/public/mark-price",**p,instType="SWAP")[0];o=get(e,"/api/v5/public/open-interest",**p,instType="SWAP")[0];f=get(e,"/api/v5/public/funding-rate",**p)[0]
        for x in (t,m,o,f):check_symbol(e,s,x)
        ts=fresh(t["ts"],60000);mt=fresh(m["ts"],60000);ot=fresh(o["ts"],120000);ft=fresh(f["ts"],300000)
        return {"last":positive(t["last"]),"last_time":ts,"mark":positive(m["markPx"]),"mark_time":mt,"oi":number(o["oiCcy"]),"oi_usd":number(o["oiUsd"]),"oi_time":ot,"funding":number(f["fundingRate"]),"funding_time":ft,"next_funding_time":int(f["fundingTime"]),"change_pct":(positive(t["last"])/positive(t["open24h"])-1)*100}
    t=get(e,"/api/v2/mix/market/ticker",**p)[0];check_symbol(e,s,t);ts=fresh(t["ts"],60000)
    return {"last":positive(t["lastPr"]),"last_time":ts,"mark":positive(t["markPrice"]),"mark_time":ts,"oi":number(t["holdingAmount"]),"oi_usd":None,"oi_time":ts,"funding":number(t["fundingRate"]),"funding_time":ts,"next_funding_time":int(t["nextFundingTime"]) if t.get("nextFundingTime") else None,"change_pct":number(t["change24h"])*100 if t.get("change24h") else None}
def candles(e,s,i):
    minutes,ok,bit=FRAMES[i];dur=minutes*60000;p=params(e,s)
    if e=="OKX":raw=get(e,"/api/v5/market/candles",**p,bar=ok,limit=250)
    else:
        raw=get(e,"/api/v2/mix/market/candles",**p,granularity=bit,limit=200)
        # Daily requests can be capped at 100; fetch preceding pages, no synthetic bars.
        if i=="1d":
            merged={int(row[0]):row for row in raw}
            for _ in range(3):
                if len(merged)>=200:break
                end=min(merged)
                older=get(e,"/api/v2/mix/market/history-candles",**p,granularity=bit,limit=100,endTime=end)
                additions={int(row[0]):row for row in older if int(row[0])<end}
                if not additions:break
                merged.update(additions)
            raw=list(merged.values())
    wall=now()
    rows=sorted([r for r in raw if int(r[0])+dur<=wall and (e!="OKX" or str(r[8])=="1")],key=lambda r:int(r[0]))
    if len(rows)<145:raise ValueError("fewer than 145 closed candles")
    if wall-int(rows[-1][0])-dur>dur*2:raise ValueError("stale candles")
    if any(int(b[0])-int(a[0])!=dur for a,b in zip(rows,rows[1:])):raise ValueError("candle gap")
    # OKX volCcy is base volume for derivatives; Bitget vol is base volume.
    a=pd.DataFrame([[float(r[j]) for j in (1,2,3,4)]+[float(r[6] if e=="OKX" else r[5])] for r in rows],columns=["o","h","l","c","v"])
    if not np.isfinite(a.to_numpy()).all() or not ((a.l>0)&(a.h>=a[["o","c"]].max(axis=1))&(a.l<=a[["o","c"]].min(axis=1))&(a.v>=0)).all():raise ValueError("invalid OHLCV")
    c=a.c;ema=lambda n:c.ewm(span=n,adjust=False,min_periods=n).mean()
    w=lambda z:z.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
    d=c.diff();up=w(d.clip(lower=0));down=w(-d.clip(upper=0));rsi=(100-100/(1+up/down.replace(0,np.nan))).mask((down==0)&(up>0),100).mask((down==0)&(up==0),50)
    atr=w(pd.concat([a.h-a.l,(a.h-c.shift()).abs(),(a.l-c.shift()).abs()],axis=1).max(axis=1));plus=a.h.diff();minus=-a.l.diff()
    p=100*w(plus.where((plus>minus)&(plus>0),0))/atr;m=100*w(minus.where((minus>plus)&(minus>0),0))/atr;adx=w(100*(p-m).abs()/(p+m).replace(0,np.nan))
    mac=ema(12)-ema(26);sig=mac.ewm(span=9,adjust=False,min_periods=9).mean();mid=c.rolling(20).mean();sd=c.rolling(20).std(ddof=0)
    v={"close":c,"ema21":ema(21),"ema55":ema(55),"ema144":ema(144),"rsi14":rsi,"atr14":atr,"adx14":adx,"macd":mac,"macd_signal":sig,"macd_hist":mac-sig,"bb_mid":mid,"bb_upper":mid+2*sd,"bb_lower":mid-2*sd,"volume":a.v,"volume_ratio":a.v/a.v.shift().rolling(20).mean(),"support20":a.l.shift().rolling(20).min(),"resistance20":a.h.shift().rolling(20).max()}
    result={k:optional(z.iloc[-1]) for k,z in v.items()}
    result.update(close_time=int(rows[-1][0])+dur,count=len(rows),candles=[[int(r[0]),*map(float,z)] for r,z in zip(rows[-160:],a.to_numpy()[-160:])])
    return result
def cvd(e,s):
    p=params(e,s);raw=get(e,"/api/v5/market/trades" if e=="OKX" else "/api/v2/mix/market/fills",**p,limit=100)
    rows={}
    for x in raw:
        ident=x.get("tradeId");side=x.get("side")
        if ident is None or side not in ("buy","sell"):raise ValueError("invalid trade")
        q=positive(x["sz"] if e=="OKX" else x["size"]);t=int(x["ts"]);rows[str(ident)]=(t,q if side=="buy" else -q)
    if not rows:raise ValueError("no trades")
    ordered=sorted(rows.values());fresh(ordered[-1][0],120000)
    buy=sum(q for t,q in ordered if q>0);sell=-sum(q for t,q in ordered if q<0)
    return {"delta":buy-sell,"buy":buy,"sell":sell,"count":len(ordered),"from":ordered[0][0],"to":ordered[-1][0],"unit":"contracts" if e=="OKX" else "base","method":"recent distinct taker trades; not fixed-period or full-history CVD"}
def venue(e,s):
    out={"source":e,"symbol":s,"timeframes":{},"errors":{}}
    for k,fn in [("ticker",lambda:ticker(e,s)),("cvd",lambda:cvd(e,s)),*[(i,lambda i=i:candles(e,s,i)) for i in FRAMES]]:
        try:
            x=fn()
            if k in FRAMES:out["timeframes"][k]=x
            else:out[k]=x
        except Exception as ex:out["errors"][k]=str(ex)[:220]
    out["status"]="complete" if not out["errors"] else "partial" if "ticker" in out or out["timeframes"] else "unavailable"
    return out
def choose(venues):
    # Select a whole venue rather than stitching different markets.
    def rank(e):
        v=venues[e];return (v["status"]=="complete","ticker" in v,len(v["timeframes"]),"cvd" in v,e=="OKX")
    return max(venues,key=rank)
def selftest():
    complete={"status":"complete","ticker":{},"timeframes":dict.fromkeys(FRAMES),"cvd":{}}
    missing={"status":"unavailable","timeframes":{}}
    assert choose({"OKX":complete,"Bitget":complete})=="OKX"
    assert choose({"OKX":missing,"Bitget":complete})=="Bitget"
    assert choose({"OKX":complete,"Bitget":missing})=="OKX"
    print("FAILOVER_TEST pass")
def main():
    selftest()
    with ThreadPoolExecutor(max_workers=4) as pool:
        pairs=list((e,s) for e in BASE for s in SYMBOLS)
        data=dict(zip(pairs,pool.map(lambda es:venue(*es),pairs)))
    assets={}
    for s in SYMBOLS:
        venues={e:data[e,s] for e in BASE};chosen=choose(venues)
        assets[s]={"symbol":s,"selected":chosen,"status":venues[chosen]["status"],"venues":venues}
    out={"schema":2,"generated_at":now(),"source":"OKX + Bitget public REST; venue-specific","assets":assets}
    Path("multi-market.json").write_text(json.dumps(out,allow_nan=False,separators=(",",":")))
    for s,a in assets.items():
        print("MARKET_VALIDATION",s,json.dumps({"selected":a["selected"],"venues":{e:{"status":v["status"],"frames":{i:f["count"] for i,f in v["timeframes"].items()},"ticker":v.get("ticker"),"cvd":v.get("cvd"),"errors":v["errors"]} for e,v in a["venues"].items()}},separators=(",",":")),flush=True)
    if not all(a["status"]=="complete" for a in assets.values()):raise SystemExit(1)
if __name__=="__main__":main()
