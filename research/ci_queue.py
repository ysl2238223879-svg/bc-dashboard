"""Read-only batch computation and separate, strict promotion of the resulting files."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import queue_v3 as q
import registry


# Register only alongside an offline result validator in queue_v3.validate.
VALIDATED = {'07T','07N2','18A','07N3','07U','07N4'}


def load(path):
    return json.loads(path.read_text())


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n')


def candidates(state):
    q.verify(state)
    jobs = state['jobs']
    if len(set(j['id'] for j in jobs)) != len(jobs):
        raise ValueError('duplicate job')
    result = []
    for j in jobs:
        if j['status'] not in ('ready', 'running'):
            continue
        out = j['output']
        if (not re.fullmatch(r'decisions/[a-zA-Z0-9_-]+\.json',out)
                or sum(k.get('output') == out for k in jobs) != 1
                or (q.HOME/out).exists() or (q.HOME/out).is_symlink()):
            raise ValueError('unsafe, duplicate or already published path: '+out)
        if (not re.fullmatch(r'[a-zA-Z0-9_]+\.py', j['script'])
                or j['script'] not in j['dependencies']
                or any(Path(f).is_absolute() or '..' in Path(f).parts for f in j['dependencies'])):
            raise ValueError('invalid script/dependencies')
        result.append(j)
    return result


def execute(job, dst):
    # Each process receives only declared inputs, never another study's pending results.
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)/'research'
        output = work/job['output']
        output.parent.mkdir(parents=True)
        for rel in job['dependencies']:
            src = q.HOME/rel
            if not src.resolve().is_relative_to(q.HOME) or not src.is_file() or rel == job['output']:
                raise ValueError('invalid dependency: '+rel)
            (work/rel).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(src, work/rel)
        env = {k:os.environ[k] for k in ('PATH','HOME','LANG','OPENBLAS_NUM_THREADS') if k in os.environ}
        # Separate caches survive a retry within this run, not a new checkout.
        cache = Path(os.environ.get('BC_RESEARCH_CACHE','cache')).resolve()/job['script']
        env['BC_RESEARCH_CACHE'] = str(cache)
        command=[sys.executable,str(work/job['script'])]
        if registry.plugin(job):
            for name in ('registry.py','launch_study.py'):
                shutil.copyfile(q.HOME/name,work/name)
            command=[sys.executable,str(work/'launch_study.py'),job['script']]
        cp = subprocess.run(command,cwd=temp,
                            env=env,timeout=600,capture_output=True,text=True)
        if cp.returncode:
            reason = (cp.stderr.strip() or 'failed without stderr').splitlines()[-1][:300]
            transient = re.search(r'timed out|temporary failure|HTTP Error (429|50[0234])|connection reset',
                                  reason,re.I)
            raise (TimeoutError if transient else RuntimeError)(reason)
        if not output.is_file() or output.is_symlink():
            raise ValueError('missing fresh output')
        shutil.copyfile(output, dst)


def attempt(job, target, runner, delay):
    dst = target/job['output']
    meta = dict(started=q.stamp())
    for n in (1,2):
        meta['attempts'] = n
        try:
            if job['id'] not in VALIDATED and not registry.plugin(job):
                raise ValueError('register offline validator before scheduling')
            dst.unlink(missing_ok=True)
            source = q.fingerprint(job)
            runner(job, dst)
            if not dst.is_file() or dst.is_symlink() or source != q.fingerprint(job):
                raise ValueError('missing result or changed dependencies')
            meta.update(status='done',result_sha=q.validate(job, target),source_sha=source)
            break
        except Exception as exc:
            dst.unlink(missing_ok=True)
            if n == 1 and isinstance(exc,(TimeoutError,subprocess.TimeoutExpired)):
                time.sleep(delay)
                continue
            meta.update(status='blocked', error=(type(exc).__name__+': '+str(exc))[:300])
            break
    return dict(meta, finished=q.stamp())


def apply(state, jobs, records, at):
    for job, record in zip(jobs,records,strict=True):
        for key in ('error','result_sha','source_sha'):
            job.pop(key,None)
        job.update(record)
    if jobs:
        state['idle'] = 0 if any(j['status']=='done' for j in jobs) else state['idle']+1
        state['last_tick'] = at


def report(commit, jobs, base, added, errors):
    return dict(commit=commit, base=base, registered=added, implementation_errors=errors,
                executed=[j['id'] for j in jobs if j['status']=='done'],
                blocked=[j['id'] for j in jobs if j['status']=='blocked'])


def collect(target, commit, runner=execute, delay=3):
    base = q.digest(q.STATE)
    state = load(q.STATE)
    added,errors = registry.discover(q.HOME,state)
    jobs = candidates(state)
    (target/'decisions').mkdir(parents=True, exist_ok=False)
    with ThreadPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(lambda j: attempt(j,target,runner,delay), jobs))
    apply(state,jobs,records,q.stamp())
    summary = report(commit,jobs,base,added,errors)
    save(target/'queue.json',state)
    save(target/'status.json',summary)
    return summary


def stage(target, commit):
    # Build the expected queue from the original, not from arbitrary artifact paths.
    summary = load(target/'status.json')
    state = load(q.STATE)
    base = q.digest(q.STATE)
    if summary.get('commit') != commit or summary.get('base') != base:
        raise ValueError('unrelated receipt')
    added,errors = registry.discover(q.HOME,state)
    jobs = candidates(state)
    receipt = load(target/'queue.json')
    index = {j['id']:j for j in receipt['jobs']}
    records = []
    files = []
    for job in jobs:
        new = index[job['id']]
        meta = {k:new[k] for k in ('started','finished','status','attempts')}
        if (meta['attempts'] not in (1,2) or not
                datetime.fromisoformat(meta['started']) <= datetime.fromisoformat(meta['finished'])
                <= datetime.fromisoformat(receipt['last_tick'])):
            raise ValueError('invalid attempt record')
        if meta['status']=='done':
            path = target/job['output']
            if path.is_symlink() or not path.resolve().is_relative_to(target.resolve()):
                raise ValueError('unsafe file')
            meta.update(source_sha=q.fingerprint(job),result_sha=q.validate(job,target))
            files.append(job['output'])
        elif meta['status']=='blocked' and isinstance(new['error'],str) and 0 < len(new['error']) <= 300:
            meta['error'] = new['error']
        else:
            raise ValueError('invalid transition')
        records.append(meta)
    apply(state,jobs,records,receipt.get('last_tick'))
    if state != receipt or summary != report(commit,jobs,base,added,errors):
        raise ValueError('receipt does not match verified queue delta')
    if not jobs and not added and not errors:
        return []
    for rel in files:
        shutil.copyfile(target/rel,q.HOME/rel)
    q.verify(state)
    q.persist(state)
    return ['queue.json']+files


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action',choices=['collect','stage'],default='collect',nargs='?')
    parser.add_argument('--root',type=Path,default=Path('receipt'))
    parser.add_argument('--commit',default=os.getenv('GITHUB_SHA','local'))
    parser.add_argument('--git',action='store_true')
    args=parser.parse_args()
    with q.lock():
        if args.action=='collect':
            result=collect(args.root,args.commit)
            print(json.dumps(result))
            if (result['executed'] or result['blocked'] or result['registered'] or result['implementation_errors']) and os.getenv('GITHUB_OUTPUT'):
                with open(os.environ['GITHUB_OUTPUT'],'a') as out:
                    print('fresh=yes',file=out)
        else:
            files=stage(args.root,args.commit)
            print(json.dumps(files))
            if args.git and files:
                subprocess.run(['git','add','-f','--',*('research/'+f for f in files)],check=True)


if __name__=='__main__':
    main()
