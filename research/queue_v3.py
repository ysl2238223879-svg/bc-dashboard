"""One writer per checkout. Persist queue.json + reports to the research branch after each tick."""
from pathlib import Path
import json, hashlib, sys, os, subprocess, tempfile, time
from contextlib import contextmanager
from datetime import datetime, timezone
HOME=Path(__file__).resolve().parent
STATE=HOME/'queue.json'
def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')
def digest(p):
    return hashlib.sha256(p.read_bytes().rstrip()).hexdigest()
def persist(s):
    tmp=STATE.with_suffix('.new')
    tmp.write_text(json.dumps(s,indent=2,ensure_ascii=False)+'\n')
    tmp.replace(STATE)
@contextmanager
def lock():
    guard=HOME/'.queue.lock'
    with guard.open('a+b') as f:
        if os.name=='nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def validate(j, output_root=None):
    p=(output_root or HOME)/j['output']
    d=json.loads(p.read_text())
    if j.get('adapter')=='study':
        import registry
        registry.verify(HOME,j,d)
    elif j['id']=='07N4':
        from prints07n4 import assess
        src=json.loads((HOME/'decisions/recheck07.json').read_text())
        mins=json.loads((HOME/'decisions/delay07n2.json').read_text())
        if d!=dict(inputs=d['inputs'],**assess(src,mins,d['inputs'])):
            raise ValueError('first trade mismatch')
    elif j['id']=='07N3':
        from seconds07n3 import evaluate
        src=json.loads((HOME/'decisions/recheck07.json').read_text())
        mins=json.loads((HOME/'decisions/delay07n2.json').read_text())
        if d['results']!=evaluate(src,mins,d['inputs']):
            raise ValueError('second-level replay mismatch')
    elif j['id']=='07U':
        from tail07u import validate as review
        review(d,json.loads((HOME/'decisions/recheck07.json').read_text()),
               json.loads((HOME/'decisions/overlap07t.json').read_text()))
    elif j['id']=='07T':
        from overlap07t import build
        if d!=build(json.loads((HOME/'decisions/recheck07.json').read_text())):
            raise ValueError('risk reconciliation failed')
    elif j['id']=='07N2':
        from delay07n2 import evaluate
        if d['results']!=evaluate(json.loads((HOME/'decisions/recheck07.json').read_text()),d['inputs']):
            raise ValueError('minute execution reconciliation failed')
    elif j['id']=='18A':
        from reversal18a import check
        check(d)
    elif j['id']=='07N':
        from missed07n import check
        check(d,json.loads((HOME/'decisions/recheck07.json').read_text()))
    elif j['id']=='07L':
        from check07l import check
        check(d)
    elif j['id'] in ('17B','17C','17E','17F','17FX','17G','17H'):
        if len(d['results'])!=15 or len(d['inputs'])!=j['files']: raise ValueError('incomplete experiment')
        for r in d['results']:
            if sum(a[0] for a in r['annual'].values())!=r['n'] or abs(r['gross']-r.get('cost',14)-r['net'])>1e-7:
                raise ValueError('bad count or cost')
    elif j['id'] in ('07R','07X'):
        for k in ['2022-25','2026JanNov']:
            costs=d[k].get('cost_replay',d[k])
            if not all('net' in costs[x] and 'dd4h' in costs[x] for x in ['1','1.5','2']):
                raise ValueError('missing venue replay')
    return digest(p)
def fingerprint(j):
    return {name:digest(HOME/name) for name in j['dependencies']}
def checked(j):
    j.update(status='done',result_sha=validate(j),source_sha=fingerprint(j))
    j.pop('error',None)
def verify(s):
    for j in s['jobs']:
        if j['status']=='done':
            if j['source_sha']!=fingerprint(j) or j['result_sha']!=validate(j):
                raise ValueError('review changed evidence before promotion: '+j['id'])
def tick(s,runner=None):
    verify(s)
    made=False
    for j in s['jobs']:
        if j['status'] not in ('ready','running'): continue
        if j.get('adapter')=='study':
            raise ValueError('new studies require ci_queue.py collect, then stage')
        j.update(status='running',started=stamp())
        persist(s)
        try:
            if runner: runner(j)
            else:
                path=(HOME/j['script']).resolve()
                if path.parent!=HOME or path.suffix!='.py': raise ValueError('invalid job')
                output=HOME/j['output']
                before=output.stat().st_mtime_ns if output.exists() else None
                cp=subprocess.run([sys.executable,str(path)],timeout=1500,stderr=subprocess.PIPE,text=True)
                if cp.returncode:
                    print(cp.stderr,file=sys.stderr)
                    raise RuntimeError(cp.stderr.strip().splitlines()[-1][:280] if cp.stderr.strip() else 'exit '+str(cp.returncode))
                if not output.exists() or output.stat().st_mtime_ns==before:
                    raise ValueError('no fresh output for '+j['id'])
            checked(j)
            made=True
            j['finished']=stamp()
        except Exception as exc:
            j.update(status='blocked',error=str(exc)[:300])
        persist(s)
        if made: break
    s['idle']=0 if made else s['idle']+1
    s['last_tick']=stamp()
    persist(s)
    return made
def status(s):
    pending=next((j for k in ('running','ready','design') for j in s['jobs'] if j['status']==k),None)
    action=None if not pending else [pending['id'],'implement' if pending['status']=='design' else 'tick']
    return {'next':action,'idle':s['idle'],'alert':s['idle']>=2,'open':[(j['id'],j['status'],j.get('error',j['title'])) for j in s['jobs'] if j['status']!='done']}
if __name__=='__main__':
    with lock():
        s=json.loads(STATE.read_text())
        if sys.argv[1:]==['tick']:
            made=tick(s)
        elif sys.argv[1:]==['check']: verify(s)
        elif sys.argv[1:]: raise SystemExit('usage: queue_v3.py [check|tick]')
        print(json.dumps(status(s),ensure_ascii=False))
        if s['idle']>=2: raise SystemExit(2)

        if sys.argv[1:]==['tick'] and not made: raise SystemExit(3)
