import json
from datetime import date
from pathlib import Path
import unittest
import numpy as np
import pandas as pd

import delay07n2 as delay
import reversal18a as signal
import overlap07t as risk


class Studies(unittest.TestCase):
    def test_skip_empty_seconds(self):
        from prints07n4 import extract,prints
        start=1640995200
        rows=[f'{(start+i)*1000},{100+i},0,0,0,0,0,0,{int(i not in (0,60))},0'.encode() for i in range(120)]
        r=extract(rows,start)
        self.assertEqual(r['seconds'],[1,1,5,15,30,61])
        for unit in (1000,1000000):
            tr=[f'1,{100+i},1,3,4,{(start+i)*unit},1'.encode() for i in (1,5,15,30,61)]
            self.assertEqual([h[1] for h in prints(tr,start)],r['opens'])
        self.assertIsNone(prints([],start)[0])

    def test_first_minute(self):
        from seconds07n3 import parse
        ts=1640995200
        lines=[f'{(ts+i)*1000000},{100+i},0'.encode() for i in range(61)]
        self.assertEqual(parse(lines,ts)['opens'],[100,101,105,115,130,160])
        for bad in (lines[:5]+lines[6:],lines+lines[-1:],lines[1:]):
            with self.assertRaises(ValueError):
                parse(bad,ts)

    def test_four_hour_joint_tail(self):
        from tail07u import stats
        rows=[(str(i),-.10 if i==0 else 0,3 if i==0 else 0,3 if i==0 else 0) for i in range(20)]
        report=stats(rows)
        self.assertEqual(report['tail_three_fraction'],1)
        self.assertEqual(report['full_three_fraction'],.05)
        self.assertEqual(report['by_active'][3]['joint_down'],1)

    def test_grid_missing_and_duplicates(self):
        start=1640995200
        for multiplier in (1000,1000000):
            lines=[[(start+i*60)*multiplier,100+i] for i in range(16)]
            self.assertEqual(delay.parse(lines,{start})['opens'][str(start)],[100,101,105,115])
            for bad in [lines[:7]+lines[8:],lines+[lines[-1]],lines[::-1]]:
                with self.assertRaises(ValueError):
                    delay.parse(bad,{start})

    def test_archive_reconciliation(self):
        raw=json.loads((Path(__file__).parent/'decisions/recheck07.json').read_text())
        self.assertEqual(len(delay.windows(raw)),180)
        res=risk.build(raw)
        self.assertEqual(sum(res['2022-25']['bars_by_active']),1461*6)
        self.assertEqual(sum(res['2026JanNov']['bars_by_active']),334*6)
        self.assertEqual(sum(r['n'] for r in res['2026JanNov']['by_others_at_entry']),18)

    def test_exit_before_entry(self):
        def t(sym,a,b):
            return [sym,'2022-01-01 '+a+':00:00','2022-01-01 '+b+':00:00',1,0,0]
        src={'trades':[t('BTC','00','04'),t('ETH','04','08'),t('SOL','04','12')],
             'comparison':{'base':{'net':0}}}
        v=risk.analyze(src,'2022-01-01','2022-01-02')
        self.assertEqual(v['bars_by_active'],[3,2,1,0])
        self.assertEqual([r['n'] for r in v['by_others_at_entry']],[1,2,0])

    def test_causal(self):
        d=date(2022,1,4)
        data=[pd.DataFrame({'c':100.,'o':100.},index=pd.date_range('2021-12-01','2022-01-11')) for _ in range(3)]
        base=signal.features(data,d)
        data[1].loc['2022-01-03':,'c']=1
        data[1].loc['2022-01-11','o']=110
        after=signal.features(data,d)
        self.assertEqual(base['ranks'],after['ranks'])
        self.assertAlmostEqual(after['forward'][1],.10)
        self.assertTrue(all(x.weekday()==1 for x in signal.calendar()))

    def test_flat_return_pays_both_sides(self):
        rows=[dict(entry=str(d),ranks=[[0.]*3]*3,forward=[0.]*3) for d in signal.calendar()]
        results=signal.evaluate(rows)
        for label,grid in results.items():
            self.assertEqual(len(grid),9)
            primary=grid['7d_10.5bp']
            self.assertAlmostEqual(primary['mean_net_edge_pct'][0],100*(.99895/1.00105-1))
            self.assertAlmostEqual(primary['mean_net_edge_pct'][1],0)
            self.assertLess(primary['net_pct'],grid['7d_7bp']['net_pct'])
        with self.assertRaises(ValueError):
            signal.evaluate(rows[1:])


if __name__=='__main__':
    unittest.main()
