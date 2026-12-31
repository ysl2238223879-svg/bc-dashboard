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


class Paper(unittest.TestCase):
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
