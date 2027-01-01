"""Discover pre-registered research and promote a single self-testing module."""
import ast
import hashlib
import importlib.util
import re
from pathlib import Path

PATTERN = re.compile(r'protocol([0-9]{2}[a-z][0-9]*)\.md')
ID = re.compile(r'[0-9]{2}[A-Z][0-9]*')


def spec(path):
    tree = ast.parse(path.read_text())
    [assignment] = [n for n in tree.body if isinstance(n, ast.Assign) and
                    any(isinstance(t, ast.Name) and t.id=='SPEC' for t in n.targets)]
    value=ast.literal_eval(assignment.value)
    if not isinstance(value,dict) or set(value)!={'lane','dependencies'}:
        raise ValueError('need SPEC lane and dependencies')
    if value['lane'] not in ('execution','signal','risk') or not isinstance(value['dependencies'],list):
        raise ValueError('invalid study specification')
    for rel in value['dependencies']:
        if not re.fullmatch(r'(decisions/)?[A-Za-z0-9_-]+\.(md|py|json)',rel):
            raise ValueError('invalid input path')
    functions={n.name for n in tree.body if isinstance(n,ast.FunctionDef)}
    if not {'self_test','validate','run'} <= functions:
        raise ValueError('study must define run, validate and self_test')
    return value


def discover(home,state):
    """Pure queue delta on a clean checkout, repeated independently at promotion."""
    jobs={j['id']:j for j in state['jobs']}
    added=[]
    errors=[]
    for protocol in sorted(home.glob('protocol*.md')):
        match=PATTERN.fullmatch(protocol.name)
        if not match:
            continue
        slug=match[1]
        key=slug.upper()
        job=jobs.get(key)
        if job is not None and job['status']!='design':
            continue
        if protocol.is_symlink():
            raise ValueError('symlink protocol')
        fingerprint=hashlib.sha256(protocol.read_bytes().rstrip()).hexdigest()
        if job is None:
            job=dict(id=key,title=protocol.read_text().splitlines()[0].lstrip('# ')[:140],
                     status='design',protocol=protocol.name,protocol_sha=fingerprint)
            state['jobs'].append(job)
            jobs[key]=job
            added.append(key)
        script=home/f'study_{slug}.py'
        if not script.exists():
            continue
        try:
            if job.get('protocol_sha')!=fingerprint or script.is_symlink():
                raise ValueError('protocol changed, or symlink script')
            if key in added or job.get('unregistered'):
                job['unregistered']=True
                raise ValueError('submit protocol first, use a fresh ID')
            cfg=spec(script)
            deps=[protocol.name,script.name,*cfg['dependencies']]
            if len(set(deps))!=len(deps):
                raise ValueError('duplicate dependency')
        except (ValueError,TypeError,SyntaxError,KeyError,UnicodeError) as exc:
            # Preserve the failed handoff without preventing other independent jobs.
            reason=(type(exc).__name__+': '+str(exc))[:300]
            if job.get('implementation_error')!=reason:
                errors.append(key)
            job['implementation_error']=reason
            continue
        job.pop('implementation_error',None)
        job.update(status='ready',lane=cfg['lane'],script=script.name,adapter='study',
                   output=f'decisions/study_{slug}.json',dependencies=deps)
    return added,errors


def plugin(job):
    return (job.get('adapter')=='study' and ID.fullmatch(job['id']) is not None
            and job['script']=='study_'+job['id'].lower()+'.py'
            and job['output']=='decisions/study_'+job['id'].lower()+'.json')


def module(path):
    source=importlib.util.spec_from_file_location(path.stem,path)
    obj=importlib.util.module_from_spec(source)
    source.loader.exec_module(obj)
    return obj


def verify(home,job,data):
    if not plugin(job):
        raise ValueError('unexpected study path')
    path=home/job['script']
    cfg=spec(path)
    if (job['dependencies']!=[job['protocol'],path.name,*cfg['dependencies']]
        or job['lane']!=cfg['lane']
        or hashlib.sha256((home/job['protocol']).read_bytes().rstrip()).hexdigest()!=job['protocol_sha']):
        raise ValueError('manifest drift')
    if module(path).validate(data) is not True:
        raise ValueError('result did not pass study validator')
