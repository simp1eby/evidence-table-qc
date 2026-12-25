"""Synthetic two-table work order. Check source order, group grain and release reconciliation."""
from pathlib import Path
import contextlib, io, json, sys, tempfile, unittest
from copy import deepcopy
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from intake import save_csv, put
from flow import run, csv_rows
from execute import execute
from deliver import deliver, projection, fill_draft


class LayoutTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.src=ROOT/'examples/panels'
        self.run=self.root/'audit'
        self.out=self.root/'out'
        self.plan=json.loads((self.src/'plan.json').read_text(encoding='utf8'))
        with contextlib.redirect_stdout(io.StringIO()):
            self.stats=run(self.src,self.src/'recipe.json',self.run)
        self.facts=deliver(self.run,self.out,self.plan,True)

    def test_source_rows(self):
        a=csv_rows(self.src/'wide.csv')
        b=csv_rows(self.out/'review.csv')
        self.assertEqual(len(b),6)
        for left,right in zip(a,b):
            for k,v in [('row_id','id'),('lot','lot'),('stat','stat'),('note','note'),
                        ('thickness','t_raw'),('unit','t_original_unit'),
                        ('void','p_raw'),('scale','p_original_unit')]:
                self.assertEqual(left[k],right[v])
        self.assertEqual((b[0]['lot'],b[0]['lot_norm']),('Ａ01','A01'))
        self.assertEqual((b[4]['t_action'],b[4]['p_action']),('key_review','key_review'))
        self.assertEqual((b[4]['t_um'],b[4]['p_pct']),('',''))
        self.assertEqual((b[5]['t_state'],b[5]['p_state']),('missing','missing'))

    def test_source_cells(self):
        records=csv_rows(self.out/'supplement.csv')
        self.assertEqual([(r['id'],r['candidate'],r['approved'],r['action']) for r in records],
                         [('L01','50','','duplicate'),('L02','32','','conflict'),
                          ('L03','','','exclude'),('L04','0','0','keep')])
        self.assertEqual(records[0]['parent'],'W:2:1')
        self.assertEqual(records[1]['group_state'],'conflict')
        self.assertEqual((records[2]['op'],records[2]['bound']),('<','5.000'))
        self.assertTrue(all(r['basis'] for r in records))
        wide_cells=deepcopy(self.plan['tables'][1])
        wide_cells['source_id']='W'
        data=projection(self.run,wide_cells)
        self.assertEqual(len(data),12)
        self.assertEqual([r['uid'] for r in data[:2]],['W:2:1','W:2:2'])

    def test_all_matrix_values(self):
        wanted=[
            ('A01','mean','50.000','valid','12.00','valid'),
            ('A01','sd','4','valid','1.2','valid'),
            ('A02','mean','','missing','','not_detected'),
            ('A03','mean','','conflict','','invalid'),
            ('A04','mean','','missing','','missing'),
            ('A05','mean','','censored','','not_observed'),
            ('A06','mean','','not_observed','0','valid')]
        rows=csv_rows(self.out/'matrix.csv')
        self.assertEqual([tuple(r[k] for k in ['lot','stat','t_um','t_state','p_pct','p_state'])
                          for r in rows],wanted)
        self.assertEqual((rows[5]['t_op'],rows[5]['t_limit']),('<','5.000'))
        self.assertEqual(json.loads(rows[3]['t_sources']),['W:5:1','L:3:1'])
        self.assertEqual(json.loads(rows[6]['t_sources']),[])
        ids=[uid for r in rows for field in ('t_sources','p_sources') for uid in json.loads(r[field])]
        audit=csv_rows(self.run/'audit.csv')
        self.assertEqual(len(ids),14)
        self.assertCountEqual(ids,[r['uid'] for r in audit if r['group']])
        self.assertEqual(len(audit)-len(ids),2)
        self.assertEqual(self.stats['total']['distinct_groups'],12)
        selected={tuple(json.loads(r['key'])[k] for k in ('lot','stat')) for r in csv_rows(self.run/'clean.csv')}
        self.assertEqual(selected,{('A01','mean'),('A01','sd'),('A06','mean')})
        self.assertEqual({(r['lot'],r['stat']) for r in rows}-selected,
                         {(k,'mean') for k in ['A02','A03','A04','A05']})

    def test_strata(self):
        strata=self.facts['matrix.csv']['by']['stat']
        self.assertEqual((strata['mean']['rows'],strata['sd']['rows']),(6,1))
        self.assertEqual(strata['mean']['fields']['t_um']['populated'],1)
        self.assertEqual(strata['mean']['fields']['p_pct']['populated'],2)
        draft=self.root/'draft.json'
        fill_draft(self.plan,self.facts,self.src/'template.json',draft)
        doc=json.loads(draft.read_text(encoding='utf8'))
        self.assertEqual(doc['summary'],dict(entities=7,sd_rows=1,mean_thickness_conflicts=1,
                                             wide_missing_lot=1,supplement_duplicates=1,
                                             thickness_usable=2,void_true_zero=1))
        self.assertEqual(self.facts,deliver(self.run,self.out,self.plan,result=draft))
        doc['summary']['mean_thickness_conflicts']=2
        put(draft,doc)
        with self.assertRaisesRegex(ValueError,'Report mismatch'):
            deliver(self.run,self.out,self.plan,result=draft)

    def test_bad_plans(self):
        for idx,change in [(0,{'source_id':'Z'}),(0,{'columns':{'v':'m3.kept'}}),
                (0,{'map':{'t_raw':{}}}),(1,{'map':{'approved':{}}}),
                (2,{'metrics':{'thickness':'t'}}),(2,{'metrics':{'thickness':'t','void':'t'}}),
                (2,{'by':'unknown'}),(2,{'keys':['lot']})]:
            plan=deepcopy(self.plan)
            plan['tables'][idx].update(change)
            dest=self.root/'blocked'
            with self.subTest(change=change), self.assertRaises(ValueError):
                deliver(self.run,dest,plan,True)
            self.assertFalse(dest.exists())

    def test_readback_rejects(self):
        for name,n,k,val in [('review.csv',0,'note','dropped'),('review.csv',4,'p_pct','8'),
                ('supplement.csv',0,'parent','L:2:1'),('supplement.csv',1,'approved','32'),
                ('matrix.csv',0,'stat','sd'),('matrix.csv',2,'p_state','missing'),
                ('matrix.csv',3,'t_um','31'),('matrix.csv',5,'p_state','missing'),
                ('matrix.csv',5,'t_op','>'),('matrix.csv',6,'p_pct','')]:
            p=self.out/name
            original=p.read_bytes()
            data=csv_rows(p)
            data[n][k]=val
            save_csv(p,data,data[0].keys())
            with self.subTest(name=name,k=k),self.assertRaisesRegex(ValueError,'field '+k):
                deliver(self.run,self.out,self.plan)
            p.write_bytes(original)
        self.assertEqual(self.facts,deliver(self.run,self.out,self.plan))



    def test_single_call(self):
        work,out=self.root/'run1',self.root/'release'
        put(out/'result.json',{'case_id':'demo','status':'incomplete'})
        with contextlib.redirect_stdout(io.StringIO()):
            info=execute(self.src,self.src,work,out,True)
        self.assertEqual(info['status'],'tables_verified')
        self.assertEqual(info['numeric_claims_checked'],7)
        self.assertEqual(len(info['verified_inputs']),2)
        self.assertIn('layout.py',info['scripts'])
        self.assertEqual(json.loads((work/'facts.json').read_text()),self.facts)
        self.assertEqual(json.loads((out/'result.json').read_text())['status'],'incomplete')
        self.assertEqual(json.loads((work/'draft.json').read_text())['summary']['entities'],7)
        self.assertEqual({p.name for p in out.iterdir()},{'result.json',*self.facts})
        with self.assertRaisesRegex(ValueError,'new working'):
            execute(self.src,self.src,work,out,True)

    def test_partial_stop(self):
        work=self.root/'fail'
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError,'overwrite'):
                execute(self.src,self.src,work,self.out,True)
        status=json.loads((work/'execution.json').read_text())
        self.assertEqual(status['status'],'failed')
        self.assertEqual(status['events'][-1]['stage'],'stop')
        self.assertTrue((work/'evidence/quality.json').exists())
        self.assertFalse((work/'draft.json').exists())
        self.assertEqual(self.facts,deliver(self.run,self.out,self.plan))


    def test_metric_report(self):
        q=csv_rows(self.out/'quality.csv')
        keys='metric source_cells missing not_detected censored invalid converted unkeyed groups repeated_groups excess_cells conflict_groups no_point_groups kept kept_zeros'.split()
        expected=[['thickness',9,2,0,1,0,2,1,6,2,2,1,4,2,0],['void',7,1,1,0,1,1,1,6,0,0,0,3,3,1]]
        self.assertEqual([[r[k] for k in keys] for r in q],[[str(v) for v in row] for row in expected])
        for r in q:
            self.assertTrue(r['rule_ref'])
        q[0]['kept']='3'
        save_csv(self.out/'quality.csv',q,q[0].keys())
        with self.assertRaisesRegex(ValueError,'field kept'):
            deliver(self.run,self.out,self.plan)

if __name__=='__main__':
    unittest.main(verbosity=2)
