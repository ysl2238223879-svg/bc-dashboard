"""A single public-market observation. Never advance from an expired request."""
import hashlib
import json
import math
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEDGER = HERE / 'shadow07.json'
REQUEST = HERE / 'paper_request.json'
FROZEN = 'edb281961e95972d799b6ad0def8ad16d7dc575ed3cc22f465fb1644d5ef7c20'
BAR, START = 14400, 1798588800


def read(path):
    return json.loads(path.read_text())


def check_request(state, cut, now):
    digest = hashlib.sha256((HERE/'shadow07.py').read_bytes().rstrip()).hexdigest()
    if state['source_sha'] != FROZEN or digest != FROZEN:
        raise ValueError('07P fingerprint mismatch')
    if type(cut) is not int or cut < START or cut != int(now)//BAR*BAR:
        raise ValueError('expired or future request; never backfill')
    return not state['observations'] or state['observations'][-1]['cut'] < cut


def validate(before, after, cut, now):
    if not check_request(before, cut, now):
        raise ValueError('duplicate boundary')
    prior = before['observations']
    row = after['observations'][-1]
    if after != dict(before, observations=prior+[row]) or row['cut'] != cut:
        raise ValueError('non-append change')
    gap = (cut - (prior[-1]['cut']+BAR if prior else START))//BAR
    observed = datetime.fromisoformat(row['observed_at'])
    if (observed.tzinfo is None or not cut <= observed.timestamp() <= now
            or row['missed'] != gap or gap < 0):
        raise ValueError('invalid observation time or gap')
    if set(row['assets']) != {'BTC','ETH','SOL'}:
        raise ValueError('missing asset')
    total = 0.
    for a in row['assets'].values():
        side, weight = a['order']
        vals = [a[k] for k in ('cash','qty','close','equity')] + [weight]
        if not all(math.isfinite(v) and v >= 0 for v in vals) or a['close'] <= 0:
            raise ValueError('invalid simulated position')
        if side not in ('buy','sell','hold') or weight > 1 or len(a['source_sha']) != 64:
            raise ValueError('invalid order or source')
        if a['fill'] is not None and not 0 < a['fill'] < math.inf:
            raise ValueError('invalid fill')
        total += a['equity']
    if not math.isclose(total/3, row['equity'], abs_tol=1e-12):
        raise ValueError('equity mismatch')
    print(json.dumps(dict(cut=cut, observed_at=row['observed_at'], missed=gap,
                          equity=row['equity'], mode='paper-only')))


def due(state, requested, now):
    """Any research push can rescue THIS slot after 20min, never an expired slot."""
    current = int(now)//BAR*BAR
    if type(requested) is not int or requested % BAR or not START <= requested <= current:
        raise ValueError('invalid request clock')
    if not check_request(state, current, now):
        return None
    if requested < current and now-current < 1200:
        return None
    return current


def main(mode, path, watch=False):
    base = read(LEDGER)
    cut = read(REQUEST)['cut']
    if watch and mode=='collect':
        cut=due(base,cut,time.time())
        if cut is None:
            print('covered or within primary request window')
            return
    if watch and mode=='stage':
        cut=read(path)['observations'][-1]['cut']
        if cut!=due(base,read(REQUEST)['cut'],time.time()):
            raise ValueError('stale or unrequested receipt')
    if not check_request(base, cut, time.time()):
        print('already observed, skipped')
        return
    if mode == 'collect':
        original = LEDGER.read_bytes()
        for attempt in range(2):
            if LEDGER.read_bytes() != original or not check_request(base, cut, time.time()):
                raise ValueError('ledger changed during collection')
            try:
                subprocess.run([sys.executable, str(HERE/'shadow07.py')], check=True, timeout=230)
                break
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                if attempt:
                    raise
                time.sleep(8)
        validate(base, read(LEDGER), cut, time.time())
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(LEDGER, path)
    elif mode == 'stage':
        if path.is_symlink() or path.stat().st_size > LEDGER.stat().st_size + 8192:
            raise ValueError('unexpected receipt')
        validate(base, read(path), cut, time.time())
        shutil.copyfile(path, LEDGER)
    else:
        raise ValueError(mode)


if __name__ == '__main__':
    main(sys.argv[1], Path(sys.argv[2]), '--watch' in sys.argv[3:])
