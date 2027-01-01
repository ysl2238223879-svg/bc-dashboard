"""Entry point for an isolated, declared experiment. No repository writes."""
import json
from pathlib import Path
import sys
import registry


def main(filename):
    path=Path(__file__).resolve().parent/filename
    mod=registry.module(path)
    if mod.self_test() is not True:
        raise ValueError('study self-test failed')
    result=mod.run()
    if mod.validate(result) is not True:
        raise ValueError('unverified result')
    (path.parent/'decisions'/(path.stem+'.json')).write_text(json.dumps(
        result,allow_nan=False,ensure_ascii=False,separators=(',',':'))+'\n')


if __name__=='__main__':
    main(sys.argv[1])
