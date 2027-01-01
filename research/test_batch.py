"""Network-free checks for the concurrent queue, promotion rules, and paper gate."""
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from threading import Barrier
import json
import tempfile
import unittest
import ci_queue as ci
import paper_tick as paper
import queue_v3 as q


class Batch(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.out = root/'receipt'
        home = root/'research'
        (home/'decisions').mkdir(parents=True)
        stack.enter_context(patch.object(q, 'HOME', home))
        stack.enter_context(patch.object(q, 'STATE', home/'queue.json'))
        stack.enter_context(patch.object(ci, 'VALIDATED', {'a','b','c'}))
        self.state = dict(idle=0, jobs=[])
        for key in ['a', 'b', 'c']:
            (home/(key+'.py')).write_text('pass')
            self.state['jobs'].append(dict(id=key, title=key, status='ready', script=key+'.py',
                dependencies=[key+'.py'], output='decisions/'+key+'.json'))
        q.persist(self.state)

    def test_parallel_retry_and_block(self):
        barrier = Barrier(3, timeout=5)
        calls = []
        def runner(job, dst):
            k = job['id']
            calls.append(k)
            if calls.count(k) == 1:
                barrier.wait()
            if k == 'a':
                raise ValueError('missing input')
            if k == 'b' and calls.count(k) == 1:
                raise TimeoutError('transient')
            dst.write_text('{}')
        summary = ci.collect(self.out, 'test', runner, delay=0)
        self.assertEqual(summary['executed'], ['b','c'])
        self.assertEqual(summary['blocked'], ['a'])
        self.assertEqual(calls.count('a'), 1)
        self.assertEqual(calls.count('b'), 2)
        self.assertEqual(json.loads(q.STATE.read_text()), self.state)
        ci.stage(self.out, 'test')
        saved = json.loads(q.STATE.read_text())
        self.assertEqual([j['status'] for j in saved['jobs']], ['blocked','done','done'])
        q.verify(saved)
        self.assertFalse(ci.collect(self.out.parent/'next', 'new', runner)['executed'])
        self.assertEqual(len(calls),4)

    def test_refuse_conflict_or_tamper_before_writes(self):
        ci.collect(self.out, 'test', lambda j,p: p.write_text('{}'))
        with self.assertRaises(ValueError):
            ci.stage(self.out, 'different')
        (q.HOME/'a.py').write_text('changed')
        with self.assertRaises(ValueError):
            ci.stage(self.out, 'test')
        (q.HOME/'a.py').write_text('pass')
        (self.out/'decisions/c.json').write_text('{"unexpected":true}')
        with self.assertRaises(ValueError):
            ci.stage(self.out, 'test')
        self.assertFalse((q.HOME/'decisions/a.json').exists())
        self.assertEqual(json.loads(q.STATE.read_text()),self.state)

    def test_duplicate_paths_and_stale(self):
        self.state['jobs'][1]['output'] = self.state['jobs'][0]['output']
        q.persist(self.state)
        with self.assertRaises(ValueError):
            ci.collect(self.out, 'test')
        self.state['jobs'] = self.state['jobs'][:1]
        q.persist(self.state)
        summary = ci.collect(self.out.parent/'fresh','test',lambda j,p: None)
        self.assertEqual(summary['blocked'],['a'])

    def test_legacy_and_completed_outputs_protected(self):
        (q.HOME/'decisions/a.json').write_text('{}')
        with self.assertRaises(ValueError):
            ci.collect(self.out, 'test')

    def test_blocked_no_retries_until_new_input(self):
        def bad(j,p):
            raise ValueError('deterministic')
        summary = ci.collect(self.out,'test',bad)
        self.assertEqual(len(summary['blocked']),3)
        ci.stage(self.out,'test')
        self.assertEqual(json.loads(q.STATE.read_text())['idle'],1)
        self.assertFalse(ci.collect(self.out.parent/'next','test',bad)['blocked'])

    def test_unsafe_output(self):
        self.state['jobs'][0]['output'] = '../shadow07.json'
        q.persist(self.state)
        with self.assertRaises(ValueError):
            ci.collect(self.out, 'test')


    def test_register_then_single_module_then_idempotent(self):
        import shutil
        q.persist(dict(jobs=[],idle=0))
        for f in ('launch_study.py','registry.py'):
            shutil.copyfile(Path(__file__).parent/f,q.HOME/f)
        (q.HOME/'protocol88z.md').write_text('# exercise')
        receipt=ci.collect(self.out,'spec')
        self.assertEqual(receipt['registered'],['88Z'])
        self.assertEqual(receipt['executed'],[])
        self.assertEqual(ci.stage(self.out,'spec'),['queue.json'])
        self.assertEqual(q.status(ci.load(q.STATE))['next'],['88Z','implement'])
        (q.HOME/'study_88z.py').write_text("""SPEC={'lane':'risk','dependencies':[]}
def self_test(): return True
def run(): return {'result':42}
def validate(d): return d=={'result':42}
""")
        target=self.out.parent/'jobs'
        batch=ci.collect(target,'second')
        self.assertEqual(batch['executed'],['88Z'])
        self.assertEqual(ci.stage(target,'second'),['queue.json','decisions/study_88z.json'])
        self.assertFalse(ci.collect(self.out.parent/'again','again')['executed'])
        self.assertEqual(ci.stage(self.out.parent/'again','again'),[])

    def test_reject_unregistered_or_modified_protocol(self):
        import registry
        state=dict(jobs=[])
        file=q.HOME/'protocol00t.md'
        file.write_text('plan')
        script=q.HOME/'study_00t.py'
        script.write_text("pass")
        self.assertEqual(registry.discover(q.HOME,state),(['00T'],['00T']))
        self.assertEqual(state['jobs'][0]['status'],'design')
        self.assertIn('fresh ID',state['jobs'][0]['implementation_error'])
        self.assertEqual(registry.discover(q.HOME,state),([],[]))
        script.unlink()
        state=dict(jobs=[])
        registry.discover(q.HOME,state)
        file.write_text('changed')
        script.write_text('pass')
        self.assertEqual(registry.discover(q.HOME,state),([],['00T']))
        self.assertIn('protocol changed',state['jobs'][0]['implementation_error'])

    def test_bad_module_does_not_block_siblings(self):
        import registry
        (q.HOME/'protocol91a.md').write_text('bad module fixture')
        registry.discover(q.HOME,self.state)
        q.persist(self.state)
        (q.HOME/'study_91a.py').write_text('broken(')
        report=ci.collect(self.out,'test',lambda j,p: p.write_text('{}'))
        self.assertEqual(report['implementation_errors'],['91A'])
        self.assertEqual(report['executed'],['a','b','c'])
        ci.stage(self.out,'test')
        row=ci.load(q.STATE)['jobs'][-1]
        self.assertIn('SyntaxError',row['implementation_error'])
        self.assertEqual(row['status'],'design')


class Paper(unittest.TestCase):
    def test_late_handoff_only_current_slot(self):
        t=paper.START+paper.BAR*11
        state=dict(source_sha=paper.FROZEN,observations=[dict(cut=t-paper.BAR)])
        self.assertIsNone(paper.due(state,t-paper.BAR,t+1199))
        self.assertEqual(paper.due(state,t,t+600),t)
        self.assertEqual(paper.due(state,t-paper.BAR,t+1200),t)
        self.assertEqual(paper.due(state,t-2*paper.BAR,t+1500),t)
        with self.assertRaises(ValueError):
            paper.due(state,t+paper.BAR,t+2000)
        state['observations'].append(dict(cut=t))
        self.assertIsNone(paper.due(state,t-paper.BAR,t+2200))

    def test_expiry_duplicate_and_fingerprint(self):
        cut = paper.START + 8 * paper.BAR
        state = dict(source_sha=paper.FROZEN,observations=[])
        self.assertTrue(paper.check_request(state,cut,cut+600))
        for t in (cut-1,cut+paper.BAR):
            with self.assertRaises(ValueError):
                paper.check_request(state,cut,t)
        state['observations'].append(dict(cut=cut))
        self.assertFalse(paper.check_request(state,cut,cut+600))
        state['source_sha']='x'
        with self.assertRaises(ValueError):
            paper.check_request(state,cut,cut+600)


if __name__=='__main__':
    unittest.main()
