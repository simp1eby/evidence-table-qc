"""Hand-labeled decisions, hand-authored reference and independent dictionary perturbations."""
from pathlib import Path
import contextlib,io,json,sys,tempfile,unittest
from copy import deepcopy
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from from_dict import prepare,compile_rules
from intake import read_table,put,save_csv
from flow import run,csv_rows
from changes import changes

SOURCE=ROOT/'examples/dictionary'
NAMES={'metric':'参数','target':'目标单位','unit':'原始单位','factor':'系数'}
KEYS=['paper','site','stat']


def manual():
    return dict(keys={k:k for k in KEYS},sources=[{'id':'table','path':'measurements.csv','measures':[
        {'metric_col':'meas','value':'reading','unit':'units'}]}],
        metric_ops=[{'lookup':{'L':'length','R':'ratio','T':'temperature'}}],
        metrics={
            'length':dict(target='mm',units={'cm':['10']},min='0',max='100',warn_max='95',
                          tokens={'—':'missing','ND':'not_detected'},numeric_tokens={'-777':'missing'}),
            'temperature':dict(target='°C',units={'K':['1','-273.15']},min='-30',max='75',
                               warn_max='55',tokens={'NA':'missing'}),
            'ratio':dict(target='%',units={'fraction':['100']},min='0',max='100',tokens={'NA':'missing'}),
            'mass':dict(target='mg',units={'g':['1000']},min='0')})


class DictionaryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.work=self.base/'fit'
        self.evidence=self.work/'evidence'
        self.h,self.d,_=read_table(SOURCE/'qc.tsv',{})

    def build(self,source=SOURCE,work=None):
        return prepare(source,work or self.work,'measurements.csv','qc.tsv',KEYS,
                       'meas','reading','units',NAMES)

    def test_hand_labels(self):
        info=self.build()
        audit=csv_rows(self.evidence/'audit.csv')
        expected=[
           ('valid','keep','12.00'),('valid','duplicate',''),('valid','keep','1.0'),
           ('missing','exclude',''),('not_detected','exclude',''),('censored','exclude',''),
           ('valid','keep','0.00'),('valid','keep','58.00'),('invalid','exclude',''),
           ('valid','keep','22.00'),('invalid','exclude',''),('review','exclude',''),
           ('review','exclude',''),('valid','key_review',''),('valid','conflict',''),
           ('valid','conflict',''),('missing','exclude',''),('valid','keep','1.00')]
        self.assertEqual([(r['state'],r['action'],r['value'] if r['action']=='keep' else '') for r in audit],expected)
        self.assertEqual((audit[5]['operator'],audit[5]['limit']),('<=','2.0'))
        self.assertEqual(audit[1]['duplicate_of'],'table:2:1')
        self.assertIn('soft_range',json.loads(audit[7]['flags']))
        self.assertEqual(audit[11]['reason'],'unknown_unit')
        self.assertEqual(audit[12]['reason'],'unknown_metric')
        self.assertEqual(info['review_cells'],3)
        self.assertEqual(info['total']['conflict_groups'],1)

    def test_coverage(self):
        info=self.build()
        self.assertEqual(info['unknown_metrics'],['unknown'])
        self.assertEqual(info['absent_metrics'],['mass'])
        self.assertEqual(info['unmapped_dictionary_columns'],[])
        rows={r['metric']:r for r in csv_rows(self.work/'coverage.csv')}
        self.assertEqual(rows['mass']['input_cells'],'0')
        self.assertEqual(rows['unknown']['dictionary_rows'],'0')
        self.assertEqual(rows['length']['dictionary_rows'],'2')
        self.assertEqual(sum(int(r['input_cells']) for r in rows.values()),18)
        self.assertEqual((self.work/'dictionary.tsv').read_bytes(),(SOURCE/'qc.tsv').read_bytes())
        self.assertEqual(len(csv_rows(self.work/'rules.csv')),5)
        ref=json.loads((self.work/'recipe.json').read_text(encoding='utf8'))['metrics']['length']['basis']
        self.assertIn('qc.tsv#record=2',ref)
        self.assertIn('qc.tsv#record=3',ref)
        with self.assertRaisesRegex(ValueError,'new directory'):
            self.build()

    def test_manual_equivalence(self):
        self.build()
        put(self.base/'hand.json',manual())
        ref=self.base/'manual'
        with contextlib.redirect_stdout(io.StringIO()):
            run(SOURCE,self.base/'hand.json',ref)
        for name in ('audit.csv','held.csv','clean.csv','quality.json'):
            self.assertEqual((ref/name).read_bytes(),(self.evidence/name).read_bytes(),name)

    def test_dictionary_conflicts(self):
        for idx,patch in [(0,{'系数':'0'}),(0,{'原始单位':''}),(0,{'not_detected':'-777.0'}),
                          (1,{'max':'101'}),(1,{'目标单位':'in'}),(1,{'原始单位':'cm'}),
                          (2,{'alias':'L'}),(3,{'offset':'unreadable'}),(0,{'min':'NaN'})]:
            altered=deepcopy(self.d)
            altered[idx][1].update(patch)
            with self.subTest(patch=patch),self.assertRaises((ValueError,ArithmeticError)):
                compile_rules(self.h,altered,NAMES,'qc.tsv')
        for mapping in [dict(NAMES,unit='参数'),dict(NAMES,target='bad'),dict(NAMES,fator='系数')]:
            with self.assertRaises(ValueError):
                compile_rules(self.h,self.d,mapping,'qc.tsv')

    def test_changed_bound(self):
        self.build()
        src=self.base/'data'
        src.mkdir()
        (src/'measurements.csv').write_bytes((SOURCE/'measurements.csv').read_bytes())
        txt=(SOURCE/'qc.tsv').read_text(encoding='utf8')
        (src/'qc.tsv').write_text(txt.replace('\t75\t55\t','\t50\t45\t'),encoding='utf8')
        later=self.base/'later'
        self.build(src,later)
        diff=changes(self.evidence,later/'evidence')
        self.assertEqual([(r['uid'],r['kind']) for r in diff],[('table:9:1','interpretation')])
        self.assertEqual(json.loads(diff[0]['after'])['state'],'invalid')

    def test_ignored_columns_are_listed(self):
        src=self.base/'data'
        src.mkdir()
        (src/'measurements.csv').write_bytes((SOURCE/'measurements.csv').read_bytes())
        body=(SOURCE/'qc.tsv').read_text(encoding='utf8').splitlines()
        (src/'qc.tsv').write_text('\n'.join(x+('\tnew_rule' if i==0 else '\tcheck') for i,x in enumerate(body))+'\n',encoding='utf8')
        self.assertEqual(self.build(src)['unmapped_dictionary_columns'],['new_rule'])


if __name__=='__main__':
    unittest.main(verbosity=2)
