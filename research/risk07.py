"""Ex-post realized risk diagnostic. Cash allocation by bisection on same-period realised volatility."""
from recheck07 import symbols,simulate,metrics
from archive_cache import batch,spot
from lab import bars,save
import numpy as np
import pandas as pd
def vol(p):
    return np.std(np.diff(p)/p[:-1],ddof=1)*np.sqrt(2190)*100
def main():
    fs=batch(spot())
    panels=[bars([p for p in fs if p.name.startswith(s)],'2021-06-01','2026-12-01','4h') for s in symbols]
    out={'scope_note':'ex post same-period realized vol, fixed buy & hold plus cash. Not a forward signal.'}
    for label,left,right in [('2022-25','2022-01-01','2026-01-01'),('2026JanNov','2026-01-01','2026-12-01')]:
        a=[x[(x.index>=pd.Timestamp(left)-pd.Timedelta(days=200))&(x.index<pd.Timestamp(right))] for x in panels]
        fee=.00105
        base=np.mean([simulate(x,fee)[0] for x in a],axis=0)
        hold=np.mean([np.r_[1,x.c.values[1200:]/x.o.iat[1200]/(1+fee)] for x in a],axis=0)
        hold[-1]*=1-fee
        lo,hi=0.,1.
        target=vol(base)
        for _ in range(48):
            mid=(lo+hi)/2
            if vol(1+mid*(hold-1))<target:lo=mid
            else:hi=mid
        comp=1+hi*(hold-1)
        out[label]=dict(base=metrics(base),control=metrics(comp),base_vol=target,control_vol=vol(comp),basket_fraction=hi)
    save('risk07',out,fs)
    print(out)
if __name__=='__main__':main()
