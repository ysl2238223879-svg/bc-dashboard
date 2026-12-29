"""Offline queue, signal timing and accounting tests, no account access."""
import unittest, tempfile, json
from unittest.mock import patch
from pathlib import Path
import numpy as np
import pandas as pd
import queue_v3 as q
from signal17b import forward,H
from signal17c import features
from recheck07 import simulate
from vol_entry import sized
class Checks(unittest.TestCase):
    def test_queue(self):
        with tempfile.TemporaryDirectory() as td,patch.object(q,'HOME',Path(td)),patch.object(q,'STATE',Path(td)/'queue.json'):
            s={'idle':0,'jobs':[dict(id=i,status=v,title='test',dependencies=[],output=i+'.json') for i,v in [('broken','running'),('second','ready')]]}
            def run(j):
                if j['id']=='broken':raise RuntimeError('missing')
                (q.HOME/j['output']).write_text('{}')
            self.assertTrue(q.tick(s,run))
            self.assertEqual([a['status'] for a in s['jobs']],['blocked','done'])
            self.assertFalse(q.tick(s,run))
            self.assertFalse(q.tick(s,run))
            self.assertTrue(q.status(s)['alert'])
            (q.HOME/'second.json').write_text('{"changed":1}')
            with self.assertRaises(ValueError): q.verify(s)
    def test_frozen_paper(self):
        from shadow07 import START,BAR,SYMS,advance
        def frame(last,price):
            a=[[last-i*BAR,100,100,100,100] for i in range(181,0,-1)]
            a[-1]=[last-BAR,price,price,price,price]
            return {k:a for k in SYMS}
        s={'observations':[]}
        one=advance(s,frame(START,110),START)
        self.assertEqual(one['assets']['BTC']['order'][0],'buy')
        self.assertEqual(one['assets']['BTC']['qty'],0)
        s['observations'].append(one)
        with self.assertRaises(ValueError):advance(s,frame(START,110),START)
        two=advance(s,frame(START+BAR,110),START+BAR,quote=lambda symbol,cut:130)
        self.assertEqual(two['assets']['BTC']['fill'],130)
        self.assertGreater(two['assets']['BTC']['qty'],0)
    def test_cost_and_funding(self):
        t=pd.date_range('2025-02-01',periods=200,freq='15min')
        p=pd.Series(100.,index=t)
        r=pd.Series(.0001,index=t[::32])
        out=forward(pd.DataFrame(index=t[:1]),p,r,t[:1])
        self.assertAlmostEqual(out[240].iloc[0],0)
        self.assertAlmostEqual(out[1440].iloc[0],-3)
    def test_causal(self):
        ix=pd.date_range('2025-01-01',periods=4000,freq='15min')
        y=np.exp(np.random.default_rng(7).normal(0,.003,len(ix)).cumsum())
        px=pd.DataFrame(dict(o=y,c=y,h=y,l=y,v=1.),index=ix)
        r=pd.Series(.0001,index=ix[::32])
        a=features(px,r)
        t=ix[3200]
        px.loc[t:,'c']*=2
        b=features(px,r)
        for field in ('move','width','rv',.2): self.assertEqual(a.at[t,field],b.at[t,field])
    def test_ledger(self):
        ix=pd.date_range('2023-01-01',periods=2000,freq='4h')
        x=np.exp(np.random.default_rng(1).normal(0,.01,len(ix)).cumsum())
        px=pd.DataFrame(dict(o=x,c=x,h=x,l=x,v=1.),index=ix)
        p,tr=simulate(px,.00105)
        self.assertTrue(tr)
        np.testing.assert_allclose(p,sized(list(px.itertuples(name=None)),1.5,'vol')[0])
if __name__=='__main__':unittest.main()
