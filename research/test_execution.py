import unittest, tempfile, copy, json
from unittest.mock import patch
from pathlib import Path
import pandas as pd, numpy as np
import queue_v3 as q
from stress07 import window,scenario
from check07l import check
class TestExecution(unittest.TestCase):
    def test_stale(self):
        with tempfile.TemporaryDirectory() as td,patch.object(q,'HOME',Path(td)),patch.object(q,'STATE',Path(td)/'state'):
            (q.HOME/'dummy.py').write_text('pass')
            (q.HOME/'old.json').write_text('{}')
            job=dict(id='test',title='offline',status='ready',dependencies=[],script='dummy.py',output='old.json')
            self.assertFalse(q.tick({'idle':0,'jobs':[job]}))
            self.assertIn('no fresh output',job['error'])
    def test_design(self):
        s={'idle':0,'jobs':[dict(id='X',title='next',status='design')]}
        self.assertEqual(q.status(s)['next'],['X','implement'])
    def test_market(self):
        ix=pd.date_range('2021-06-15',periods=1206,freq='4h')
        a=pd.DataFrame(dict(o=100.,c=100.,h=100.,l=100.,v=100.,quote=10000.),index=ix)
        a.iloc[1199]=[110,110,110,110,100,11000]
        dates=['2022-01-01','2022-01-02']
        for bad in [a.drop(ix[230]),pd.concat([a,a.iloc[-1:]]),a.assign(quote=30000)]:
            with self.assertRaises(ValueError):window(bad,*dates)
        w=window(a,*dates)
        result=scenario([w]*3,0,10)
        self.assertLess(result['net'],scenario([w]*3,0,0)['net'])
        self.assertAlmostEqual(result['capacity']['1000']['p50_p95_max_pct'][0],(100/11+10)/2)
        self.assertAlmostEqual(result['without_best_pct'],result['net']*2/3,delta=.00005)
    def test_bad_grid(self):
        with self.assertRaises(ValueError):
            check({'inputs':list(range(558)),'primary':dict(delay_hours=4,extra_bp=10),
                   'binance':{'2022-25':[]}})
if __name__=='__main__':unittest.main()
