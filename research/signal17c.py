"""Compression breakout event study. Same independent cost and matching rules as 17B."""
import pandas as pd
import numpy as np
from inputs17b import keys
from archive_cache import batch
from lab import save
from signal17b import inputs,forward,study,H

def features(px,rates):
    t=px.index[(px.index.hour%4==0)&(px.index.minute==0)]
    t=t[t.year==(t+25*H).year]
    t=t[t+24*H+H/4<=px.index[-1]]
    before=px.c.shift(2)
    width=before.rolling(20).std()/before.rolling(20).mean()
    last=px.c.shift()
    up=last>px.h.shift(2).rolling(20).max()
    down=last<px.l.shift(2).rolling(20).min()
    d=pd.DataFrame(dict(move=up.astype(int)-down.astype(int),width=width,
                        rv=np.log(last).diff().rolling(96).std()))
    for q in [.2,.1,.3]:
        d[q]=width.shift().rolling(2880).quantile(q)
    return forward(d.loc[t],px.o,rates,t)
def main():
    files=batch([k for k in keys() if '/monthly/' in k])
    d=features(*inputs(files,False))
    result=study(d,compression=True)
    print(result['results'][0])
    save('signal17c',result,files)
if __name__=='__main__': main()
