"""Release from reviewed rules and a synthetic contract, with independent corruption trials."""
import contextlib,io,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests')]
from casework import casework,reread,read,put
from flow import csv_rows,validate
from intake import contract
from workorders import job,check_groups
from rules import parse

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base=Path(d.name)
        self.src=self.base/'input'
        self.src.mkdir()
        self.work=self.base/'work'
        self.out=self.base/'out'
        self.order=self.base/'job.json'

    def setup_order(self,name):
        recipe,expected=job(self.src,name)
        columns=['key.site','key.stat','metric','value','state','operator','limit',
                 'lower','upper','center','spread','uids','rule_ref']
        fields=['case_id','status','source','uncertainty','observations','n','blank_pct','points','groups','missing']
        schema=dict(type='object',required=fields,additionalProperties=False,
                    properties={f:{} for f in fields})
        schema['properties'].update(n={'type':'integer'},status={'const':'reviewed'},
                                    observations={'type':'array','minItems':1})
        put(self.src/'case.json',dict(case_id=1207,output_contract=schema))
        put(self.src/'task.md','Synthetic order. Keep every keyed observation and every source ID.')
        order={'recipe':recipe,
            'tables':{'result/clean.csv':{'source':'groups.csv','keys':columns[:3],'columns':columns},
                      'quality.csv':'quality','exceptions.csv':'review.csv','audit.csv':'audit.csv'},
            'result':{'status':'reviewed','source':'table.csv and audit.csv',
                      'uncertainty':'Resolve conflicting and unknown entries against the source.',
                      'n':{'$rows':'result/clean.csv'},'points':{'$count':['result/clean.csv',{'state':'valid'}]},
                      'blank_pct':{'$rate':['result/clean.csv',{'value':''},{},2,100]},
                      'groups':{'$qc':['total','groups']},'missing':{'$qc':['total','missing']},
                      'observations':{'$data':'result/clean.csv'}}}
        put(self.order,order)
        return order,expected

    def execute(self):
        return casework(self.src,self.order,self.work,self.out)

    def test_all_releases(self):
        for name,counts in [('thermal',(9,3,66.67,0)),('print',(10,3,70,0)),('limits',(9,4,55.56,1))]:
            with self.subTest(name=name):
                self.src=self.base/name
                self.src.mkdir()
                self.work=self.base/(name+'-work')
                self.out=self.base/(name+'-out')
                _,expected=self.setup_order(name)
                with contextlib.redirect_stdout(io.StringIO()):
                    contract(self.src,self.out/'result.json',True)
                log=self.execute()
                self.assertEqual((log['status'],log['binding_count']),('published',6))
                reread(self.src,self.work,self.out)
                report=read(self.out/'result.json')
                self.assertEqual(report['case_id'],1207)
                self.assertEqual((report['n'],report['points'],report['blank_pct'],report['groups']),
                                 (*counts[:3],counts[0]))
                rows=csv_rows(self.out/'result/clean.csv')
                self.assertEqual(rows,report['observations'])
                rows.sort(key=lambda row:(row['key.site'],row['key.stat']))
                self.assertTrue(all(check_groups(rows,expected)))
                qc=read(self.work/'qc.json')['total']
                self.assertEqual(qc['unkeyed'],counts[3])
                uids=[uid for r in rows for uid in json.loads(r['uids'])]
                audit=csv_rows(self.out/'audit.csv')
                self.assertCountEqual(uids,[r['uid'] for r in audit if r['action']!='key_review'])
                self.assertEqual(len(set(uids))+counts[3],len(audit))
                if name=='limits':
                    self.assertEqual((qc['limit_conflicts'],qc['conflict_groups'],qc['kept_zeros']),(2,1,1))

    def test_independent_changes(self):
        self.setup_order('limits')
        self.execute()
        # Restore each mutation before the next one. A row change must be noticed even
        # when all marginal counts and source IDs remain unchanged.
        for p in [self.out/'result/clean.csv',self.out/'exceptions.csv',self.out/'quality.csv',
                  self.out/'audit.csv',self.work/'evidence/raw/0.csv',self.src/'copy.csv',
                  self.src/'task.md',self.work/'references/0',self.work/'job.json']:
            with self.subTest(file=p.name):
                original=p.read_bytes()
                if p.name=='clean.csv':
                    self.assertIn(b',12,valid,',original)
                    p.write_bytes(original.replace(b',12,valid,',b',13,valid,'))
                else:
                    p.write_bytes(original+b'X')
                with self.assertRaises(ValueError):
                    reread(self.src,self.work,self.out)
                p.write_bytes(original)
        for name in ['n','points','blank_pct','groups','missing','case_id']:
            p=self.out/'result.json'
            original=p.read_bytes()
            obj=read(p)
            obj[name]+=1
            put(p,obj)
            with self.assertRaisesRegex(ValueError,'Mismatch'):
                reread(self.src,self.work,self.out)
            p.write_bytes(original)
        reread(self.src,self.work,self.out)

    def test_stage_and_dictionary(self):
        src=ROOT/'examples/dictionary'
        put(self.order,{'dictionary':dict(table='measurements.csv',dictionary='qc.tsv',keys=['paper','site','stat'],
            metric='meas',value='reading',unit='units',
            rename={'metric':'参数','target':'目标单位','unit':'原始单位','factor':'系数'})})
        result=casework(src,self.order,self.work)
        self.assertEqual(result['tables']['readings.csv'],15)
        self.assertEqual(result['coverage']['unknown_metrics'],['unknown'])
        self.assertIn('unknown',result['missing_rule_references'])
        reread(src,self.work,self.work/'stage')
        self.assertFalse(self.out.exists())

    def test_empty_denominator(self):
        order,_=self.setup_order('print')
        order['result']['blank_pct']['$rate'][2]={'metric':'absent'}
        put(self.order,order)
        with self.assertRaisesRegex(ValueError,'Undefined rate'):
            self.execute()
        self.assertFalse(self.out.exists())
        self.assertEqual(read(self.work/'execution.json')['status'],'failed')

    def test_block_bad_contract(self):
        order,_=self.setup_order('print')
        order['result']['status']='pending'
        order['result']['extra']='not permitted'
        put(self.order,order)
        with self.assertRaisesRegex(ValueError,'unexpected.*const'):
            self.execute()
        self.assertFalse(self.out.exists())

    def test_existing_output(self):
        self.setup_order('thermal')
        put(self.out/'result.json',{'case_id':1207,'status':'manual'})
        with self.assertRaisesRegex(ValueError,'Existing output'):
            self.execute()
        self.assertEqual(list(self.out.iterdir()),[self.out/'result.json'])
        self.assertEqual(read(self.out/'result.json')['status'],'manual')

    def test_unknown_stat_rules(self):
        order,_=self.setup_order('thermal')
        cfg=order['recipe']
        for patch in [dict(by_stat={'key':'unlisted','rules':{'sd':{}}}),dict(min='0'),
                      dict(iqr=dict(by=['site'],min_n=7)),dict(scale_only='true'),
                      dict(by_stat={'key':'stat','rules':{'sd':{'min':'5','max':'2'}}})]:
            invalid=dict(cfg,metrics={'T':dict(cfg['metrics']['T'],**patch)})
            with self.assertRaises(ValueError):
                validate(invalid)

    def test_print_safety(self):
        order,_=self.setup_order('print')
        spec=order['recipe']['metrics']['A']
        for x in ['1² m²','2¹cm²','2③','2\u200b3 m²','2 cm³','2²','5 × 10²¹¹¹¹ m²']:
            self.assertEqual(parse(x,'',spec,{})['state'],'review',x)
        self.assertEqual(parse('0','NA',dict(spec,default_unit='cm²'),{})['reason'],'unit_placeholder')
        self.assertEqual(parse('2×10⁻²m²','',spec,{})['state'],'valid')

    def test_alias_and_fresh_directory(self):
        order,_=self.setup_order('print')
        order['tables']['quality.csv']={'source':'quality','columns':{'name':'metric','n':'source_cells'}}
        put(self.order,order)
        self.execute()
        self.assertEqual(csv_rows(self.out/'quality.csv'),[dict(name='A',n='10')])
        with self.assertRaises(ValueError):
            self.execute()
