"""BTC taker flow event study. Signed base quantity, no order book inference."""
import numpy as np
import pandas as pd
from archive_cache import batch
from inputs17b import keys
from signal17b import inputs,forward,study,H
from lab import save

def features(px,rates,buy):
    if not (buy.index.equals(px.index) and (buy>=0).all() and (buy<=px.v+1e-8).all()):
        raise ValueError('invalid taker volume')
    share=buy.rolling(4).sum().shift()/px.v.rolling(4).sum().shift()
    t=px.index[(px.index.hour%4==0)&(px.index.minute==0)]
    t=t[t.year==(t+25*H).year]
    t=t[t+24*H+H/4<=px.index[-1]]
    d=pd.DataFrame(dict(move=2*share-1,rv=np.log(px.c.shift()).diff().rolling(96).std()))
    return forward(d.loc[t],px.o,rates,t)

def main():
    files=batch([k for k in keys() if '/monthly/' in k])
    px,rates=inputs(files,False)
    chunks=[]
    for f in files:
        if '-15m-' not in f.name: continue
        a=pd.read_csv(f,header=None,usecols=[0,9],dtype=str)
        if a.iloc[0,0]=='open_time': a=a.iloc[1:]
        chunks.append(pd.Series(a[9].astype(float).values,index=pd.to_datetime(a[0].astype('int64'),unit='ms')))
    result=study(features(px,rates,pd.concat(chunks)),flow=True)
    save('signal17e',result,files)
    print(result['results'][0])
if __name__=='__main__':main()
