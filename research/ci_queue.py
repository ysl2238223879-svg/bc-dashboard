"""Push fallback: run executable work only. Read-only checkout, no token or git push."""
from queue_v3 import STATE,HOME,status,lock,verify,tick
from pathlib import Path
import json, os, shutil
def main():
    with lock():
        s=json.loads(STATE.read_text())
        verify(s)
        nxt=status(s)['next']
        receipt=Path('receipt')
        receipt.mkdir(exist_ok=True)
        summary={'commit':os.getenv('GITHUB_SHA'),'action':nxt,'executed':[]}
        if nxt and nxt[1]=='tick':
            before={j['id'] for j in s['jobs'] if j['status']=='done'}
            tick(s)
            verify(s)
            for j in s['jobs']:
                if j['status']=='done' and j['id'] not in before:
                    summary['executed'].append(j['id'])
                    p=(HOME/j['output']).resolve()
                    if p.parent!=(HOME/'decisions').resolve() or p.suffix!='.json':
                        raise ValueError('unexpected result location')
                    shutil.copyfile(p,receipt/p.name)
        (receipt/'status.json').write_text(json.dumps(summary))
        print(summary)
        if nxt and nxt[1]=='tick' and nxt[0] not in summary['executed']:
            raise SystemExit('requested study failed; inspect queue artifact')
        if not summary['executed']: print('Audit only. No new experiment completed.')
if __name__=='__main__':main()
