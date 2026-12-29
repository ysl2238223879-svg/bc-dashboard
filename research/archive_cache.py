"""Public archive cache. Only completed, checksum-verified files are retained."""
import hashlib, os, time, zipfile, io
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen
from pathlib import Path
root=Path(os.getenv("BC_RESEARCH_CACHE","cache"))
root.mkdir(parents=True,exist_ok=True)
def sha(b): return hashlib.sha256(b).hexdigest()
def read(url):
    for i in range(3):
        try:
            with urlopen(url,timeout=20) as r: return r.read()
        except OSError as e:
            if getattr(e,'code',None)==404 or i==2: raise
            time.sleep(2**i)
def obtain(key):
    url='https://data.binance.vision/data/'+key
    path=root/key
    path.parent.mkdir(parents=True,exist_ok=True)
    checksum=Path(str(path)+'.CHECKSUM')
    if path.exists() and checksum.exists() and sha(path.read_bytes())==checksum.read_text().strip():
        return path
    raw=read(url)
    expected=read(url+'.CHECKSUM').decode().split()[0].lower()
    if sha(raw)!=expected or zipfile.ZipFile(io.BytesIO(raw)).testzip() is not None:
        raise ValueError('bad archive '+key)
    tmp=path.with_suffix('.part'+str(os.getpid()))
    tmp.write_bytes(raw)
    tmp.replace(path)
    checksum.write_text(expected)
    return path
def batch(keys):
    with ThreadPoolExecutor(10) as pool:
        return list(pool.map(obtain,keys))
def spot():
    return [f'spot/monthly/klines/{s}USDT/4h/{s}USDT-4h-{y}-{m:02}.zip'
            for y in range(2021,2027) for m in range(1,13) if 202106<=100*y+m<=202611 for s in ('BTC','ETH','SOL')]
if __name__=='__main__': print(len(batch(spot())))
