"""Independent cost re-pricing. No raw market data or network required."""
from pathlib import Path
import json,math
base=Path(__file__).resolve().parent/'decisions'
def price(trades,extra):
    f0=.00105
    f=f0+extra/10000
    bal=dict(BTC=1.,ETH=1.,SOL=1.)
    for s,_,_,w,g,_ in trades:
        if not 0<w<=1: raise ValueError('invalid weight')
        ratio=(1+g/w)*(1+f0)/(1-f0)
        bal[s]*=1-w+w*ratio*(1-f)/(1+f)
    return 100*(sum(bal.values())/3-1)
def main():
    old=json.loads((base/'recheck07.json').read_text())
    target=json.loads((base/'stress07.json').read_text())['binance']
    result={}
    for k in ['2022-25','2026JanNov']:
        trades=old[k]['trades']
        grid={x['extra_bp']:x['net'] for x in target[k] if x['delay_hours']==0}
        if set(grid)!={0,5,10,25,50}: raise ValueError('incomplete grid')
        calc={b:round(price(trades,b),4) for b in grid}
        if calc!=grid: raise ValueError((k,calc,grid))
        lo,hi=0.,500.
        if price(trades,lo)>=0>=price(trades,hi):
            for _ in range(55):
                mid=(lo+hi)/2
                if price(trades,mid)>0: lo=mid
                else: hi=mid
            limit=round(hi,4)
        else: limit=None
        result[k]=dict(n=len(trades),net_pct=calc,extra_bp_break_even=limit)
    print(result)
    (base/'ledger07k.json').write_text(json.dumps(result,indent=2)+'\n')
if __name__=='__main__':main()
