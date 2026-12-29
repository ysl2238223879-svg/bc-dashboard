"""Coverage probe only. No surrogate liquidation signals."""
from archive_cache import read
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from lab import save
def main():
    prefix='data/futures/um/daily/liquidationSnapshot/BTCUSDT/'
    url='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?'+urlencode({'prefix':prefix,'max-keys':10})
    page=ET.fromstring(read(url))
    files=[n.text for n in page.findall('./{*}Contents/{*}Key')]
    result=dict(prefix=prefix,first_keys=files,truncated=page.findtext('{*}IsTruncated'),
                decision='coverage probe only; verify complete dated history before any test')
    save('coverage17d',result,[])
    print(result)
if __name__=='__main__': main()
