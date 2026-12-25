"""End-to-end synthetic acceptance, deliberate corruption and rejection tests."""
from pathlib import Path
from decimal import Decimal
import contextlib, io, json, tempfile, sys, unittest
from copy import deepcopy
BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/'scripts'))
from intake import put, load_json, save_csv, sha
from rules import instant, InvalidTime, parse
from flow import run, csv_rows, verify, validate
from deliver import deliver, apply_claims, fill_draft, ratio
from views import collapse
from changes import changes


def read(path):
    return load_json(path.read_text(encoding='utf8'))


class Release(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work=Path(tmp.name)
        self.run=self.work/'evidence'
        self.out=self.work/'release'
        self.ex=BASE/'examples'
        self.plan=read(self.ex/'export.json')
        self.cfg=read(self.ex/'recipe.json')
        with contextlib.redirect_stdout(io.StringIO()):
            run(self.ex,self.ex/'recipe.json',self.run)

    def test_coverage(self):
        out=read(self.run/'impact.json')
        self.assertEqual((out['input_cells'],out['observed_groups'],out['keep'],out['incomplete_keys']),
                         (30,25,13,1))
        self.assertEqual(out['metrics']['mass']['group_states']['missing'],1)
        self.assertEqual(out['metrics']['mass']['source_states']['missing'],1)
        self.assertEqual(out['metrics']['temp']['source_states']['missing'],1)
        self.assertNotIn('missing',out['metrics']['temp']['group_states'])
        groups=csv_rows(self.run/'groups.csv')
        orphans=[r for r in csv_rows(self.run/'audit.csv') if not r['group']]
        self.assertEqual(sum(int(g['members']) for g in groups)+len(orphans),30)
        g={r['key.site']:r for r in groups}
        self.assertEqual((g['A-06']['state'],g['A-06']['value']),('conflict',''))
        self.assertEqual(json.loads(g['A-06']['uids']),['tableA:8:1','tableA:9:1'])
        self.assertEqual(g['A-01']['value'],'0')
        self.assertIn('iqr_review',g['A-01']['flags'])
        self.assertEqual(g['A-04']['limit'],'5.000')
        self.assertTrue(all(r['rule_ref'] for r in groups))

    def test_report_fill(self):
        stats=deliver(self.run,self.out,self.plan,True)
        draft=self.work/'draft.json'
        fill_draft(self.plan,stats,self.ex/'template.json',draft)
        data=read(draft)
        self.assertEqual(data['totals'],dict(groups=25,usable=13,orphans=1,conflicts=1,blank_share=0.48))
        self.assertEqual(deliver(self.run,self.out,self.plan,False,draft),stats)
        for field in data['totals']:
            bad=deepcopy(data)
            bad['totals'][field]+=1
            with self.assertRaisesRegex(ValueError,'Report mismatch'):
                apply_claims(self.plan,stats,bad,True)
        data['totals']['conflicts']=True
        with self.assertRaisesRegex(ValueError,'Report mismatch'):
            apply_claims(self.plan,stats,data)
        with self.assertRaises(ValueError):
            fill_draft(self.plan,stats,self.ex/'template.json',draft)
        self.assertIsNone(read(self.ex/'template.json')['totals']['groups'])

    def test_table_corruption(self):
        deliver(self.run,self.out,self.plan,True)
        file=self.out/'readings.csv'
        clean=file.read_bytes()
        rows=csv_rows(file)
        for index,field,value in [(0,'reading','0.1'),(3,'comparison','<='),(5,'reading','125'),
                                  (7,'state','valid'),(0,'site','A-02'),(1,'unit','g')]:
            changed=deepcopy(rows)
            changed[index][field]=value
            save_csv(file,changed,rows[0].keys())
            with self.assertRaisesRegex(ValueError,field):
                deliver(self.run,self.out,self.plan)
        save_csv(file,rows[:-1],rows[0].keys())
        with self.assertRaisesRegex(ValueError,'row count'):
            deliver(self.run,self.out,self.plan)
        file.write_bytes(clean)
        with self.assertRaisesRegex(ValueError,'overwrite'):
            deliver(self.run,self.out,self.plan,True)

    def test_review_only_singletons(self):
        for row in csv_rows(self.run/'review.csv'):
            self.assertTrue(row['action']!='keep' or json.loads(row['flags']))
        limit=csv_rows(self.run/'audit.csv')[4]
        same=dict(limit,uid='other',limit='5')
        mixed=dict(same,limit='6')
        self.assertEqual(collapse([limit,same],{})['state'],'censored')
        conflict=collapse([limit,mixed],{})
        self.assertEqual((conflict['state'],conflict['limit'],conflict['value']),('limit_conflict','',''))

    def test_source_replay(self):
        # An accidentally relabelled explanation can be internally consistent with counts.
        path=self.run/'audit.csv'
        rows=csv_rows(path)
        rows[0]['reason']='wrong provenance'
        save_csv(path,rows,rows[0].keys())
        hashes=read(self.run/'hashes.json')
        hashes['audit.csv']=sha(path)
        put(self.run/'hashes.json',hashes)
        with self.assertRaisesRegex(ValueError,'Replay mismatch'):
            verify(self.run,False)

    def test_fail_closed(self):
        for patch in [{'min':'9','lt':'9'},{'tokens':{'０':'missing','0':'invalid'}},
                      {'numeric_tokens':{'-9':'missing','-9.0':'invalid'}},{'units':{'g':['1000',0,1]}}]:
            cfg=deepcopy(self.cfg)
            cfg['metrics']['mass'].update(patch)
            with self.assertRaises(ValueError):
                validate(cfg)
        self.plan['tables'][1]['path']='../outside.csv'
        with self.assertRaises(ValueError):
            deliver(self.run,self.out,self.plan,True)
        self.assertFalse((self.work/'outside.csv').exists())

    def test_no_implicit_repair(self):
        self.assertEqual(instant('2026-01-01T06:30:00+08:00'),'2025-12-31T22:30:00Z')
        for raw in ('2026-01-02','2026-02-29T09:10:00Z','2026-01-01T10:00:00-00:00',
                    '2026-01-01T10:00:00.1234567Z','2026-01-01T10:00:00+09:60'):
            with self.assertRaises(InvalidTime):
                instant(raw)
        spec={'target':'mg','units':{'g':[1000]},'numeric_tokens':{'-999':'missing'}}
        self.assertEqual(parse('-999.00','mg',spec,{})['state'],'missing')
        self.assertEqual(parse('-0.999','g',spec,{})['state'],'valid')
        self.assertEqual(parse('<-999.0','mg',spec,{})['state'],'censored')
        self.assertEqual(parse('1 2','mg',spec,{})['state'],'review')

    def test_rule_delta(self):
        self.assertFalse(changes(self.run,self.run))
        self.cfg['metrics']['mass']['units'].pop('g')
        put(self.work/'new.json',self.cfg)
        later=self.work/'later'
        with contextlib.redirect_stdout(io.StringIO()):
            run(self.ex,self.work/'new.json',later)
        result=changes(self.run,later)
        by_id={r['uid']:r for r in result}
        self.assertEqual(by_id['tableA:2:1']['kind'],'selection')
        self.assertEqual(by_id['tableA:3:1']['kind'],'interpretation')
        self.assertEqual(by_id['tableA:9:1']['kind'],'selection')
        put(self.work/'summary.csv',(self.ex/'summary.csv').read_text().replace('125','123'))
        with contextlib.redirect_stdout(io.StringIO()):
            run(self.work,self.work/'new.json',self.work/'new-source')
        with self.assertRaisesRegex(ValueError,'Inputs differ'):
            changes(later,self.work/'new-source')

    def test_empty_and_all_missing(self):
        cfg={'keys':{'site':'site'},'metrics':{'m':{'target':'mg'}},'sources':[
                {'id':'d','path':'raw.csv','measures':[{'metric':'m','value':'v','fixed_unit':'mg'}]}]}
        put(self.work/'recipe.json',cfg)
        for i,text in enumerate(['site,v\n','site,v\nA,\nB,\n']):
            put(self.work/'raw.csv',text)
            with contextlib.redirect_stdout(io.StringIO()):
                if i==0:
                    with self.assertRaisesRegex(ValueError,'No observed cells'):
                        run(self.work,self.work/'recipe.json',self.work/'empty')
                else:
                    data=run(self.work,self.work/'recipe.json',self.work/'missing')
                    self.assertEqual(data['total']['missing_fraction'],1)
                    self.assertEqual(len(csv_rows(self.work/'missing/groups.csv')),2)
                    self.assertFalse(csv_rows(self.work/'missing/clean.csv'))


    def test_domain_and_rounding(self):
        self.assertEqual(ratio(1,8,2),0.12)
        self.assertEqual(ratio(1,8,2,'half_up'),0.13)
        self.assertEqual(ratio(2675,1000,2),2.68)
        self.assertEqual(ratio(1,6,2,'half_up',100),16.67)
        with self.assertRaises(ValueError):
            ratio(1,0,2)
        spec=self.plan['tables'][0]
        spec['domains']={'measure':['mass','temp','status','pressure']}
        stats=deliver(self.run,self.out,self.plan,True)
        self.assertEqual(stats['readings.csv']['fields']['measure']['counts']['pressure'],0)
        spec['domains']['measure'].remove('mass')
        with self.assertRaisesRegex(ValueError,'Undeclared value'):
            deliver(self.run,self.out,self.plan)

    def test_group_replay(self):
        path=self.run/'groups.csv'
        groups=csv_rows(path)
        groups[0]['value']='4'
        save_csv(path,groups,groups[0].keys())
        hashes=read(self.run/'hashes.json')
        hashes['groups.csv']=sha(path)
        put(self.run/'hashes.json',hashes)
        with self.assertRaisesRegex(ValueError,'Incorrect derived view'):
            deliver(self.run,self.out,self.plan,True)
        self.assertFalse(self.out.exists())

    def test_codebook_width(self):
        spec={'kind':'category','codes':{'０':'off','１':'on'},'target':'',
              'annotations':{'ＯＫ':'pass'}}
        self.assertEqual(parse('0','',spec,{},'OK')['value'],'off')
        self.assertEqual(parse('１','',spec,{},'ＯＫ')['value'],'on')
        self.cfg['metrics']['status']['codes']['０']='on'
        with self.assertRaisesRegex(ValueError,'Conflicting category'):
            validate(self.cfg)

if __name__=='__main__':
    unittest.main(verbosity=2)
