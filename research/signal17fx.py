"""17F sensitivity only. Strict original remains blocked. Never fill missing prices."""
import pandas as pd
import numpy as np
from lab import bars
from signal17f import main
def isolated(files):
    before=bars(files[:14],'2022-01-01','2023-03-01','15min')
    after=bars(files[15:],'2023-04-01','2026-01-01','15min')
    mar=pd.read_csv(files[14],header=None,usecols=range(6))
    mar.index=pd.to_datetime(mar.pop(0),unit='ms')
    mar.columns=list('ohlcv')
    expected=pd.date_range('2023-03-01','2023-04-01',freq='15min',inclusive='left')
    gap=pd.date_range('2023-03-24 12:45',periods=5,freq='15min')
    if not mar.index.equals(expected.difference(gap)): raise ValueError('unexpected timestamps')
    if not (np.isfinite(mar.values).all() and (mar.l>0).all() and (mar.v>=0).all() and
            (mar.l<=mar[['o','c']].min(axis=1)).all() and (mar.h>=mar[['o','c']].max(axis=1)).all()):
        raise ValueError('invalid candle')
    return pd.concat([before,mar.reindex(expected),after])
if __name__=='__main__': main(isolated)
