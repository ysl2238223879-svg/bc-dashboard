from archive_cache import batch
def keys():
    # Four fixed dates/month sampled before evaluating any signal.
    for y in range(2022,2026):
        for m in range(1,13):
            date=f'{y}-{m:02}'
            for folder,k in [('klines/BTCUSDT/15m','15m'),('fundingRate/BTCUSDT','fundingRate')]:
                yield f'futures/um/monthly/{folder}/BTCUSDT-{k}-{date}.zip'
            for day in [4,11,18,25]:
                yield f'futures/um/daily/metrics/BTCUSDT/BTCUSDT-metrics-{date}-{day:02}.zip'
if __name__=='__main__': print(len(batch(list(keys()))))
