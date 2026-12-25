"""Executable reference checks over synthetic data. No challenge answers or network."""
import contextlib
import copy
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE/'scripts'))
from intake import read_table, put, contract, load_json
from rules import parse, canon, dec, neighbors, number, diagnose
from flow import run, verify, csv_rows
from recount import recount


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = json.loads((BASE/'examples/recipe.json').read_text())
        self.output = self.root/'out'
        self.source = BASE/'examples'

    def execute(self, name='out'):
        put(self.root/'recipe.json', self.config)
        with contextlib.redirect_stdout(io.StringIO()):
            return run(self.source, self.root/'recipe.json', self.root/name)

    def test_reference(self):
        report = self.execute()
        checks = [
            ('valid','keep','0'), ('valid','duplicate','0.000'), ('missing','exclude',''),
            ('not_detected','exclude',''), ('censored','exclude',''), ('invalid','exclude',''),
            ('valid','conflict','125.000'), ('valid','conflict','130'), ('valid','keep','145'),
            ('review','exclude',''), ('valid','keep','0.010'), ('valid','keep','0.010'),
            ('valid','keep','0.0105'), ('valid','keep','0.0095'), ('valid','keep','0.0105'),
            ('valid','keep','0.011'), ('invalid','exclude',''), ('valid','key_review','3'),
            ('not_measured','exclude',''), ('review','exclude',''), ('valid','keep','0.00'),
            ('valid','keep','25'), ('valid','within_tolerance','25.04'), ('valid','keep','0'),
            ('missing','exclude',''), ('valid','keep','60'), ('invalid','exclude',''),
            ('review','exclude',''), ('valid','keep','off'), ('review','exclude','')
        ]
        rows = csv_rows(self.output/'audit.csv')
        self.assertEqual(checks, [(r['state'], r['action'], r['value']) for r in rows])
        self.assertEqual(rows[4]['limit'], '5.000')
        self.assertEqual(rows[4]['operator'], '<')
        self.assertEqual(report['total']['kept_true_zero'], 3)
        self.assertEqual(report['metrics']['mass']['missing_fraction'], 0.05)
        self.assertEqual(report['metrics']['temp']['missing_fraction'], 0.125)
        self.assertEqual(report['total']['missing_count'], 2)
        self.assertEqual(report['metrics']['mass']['flags']['iqr_review'], 2)
        self.assertEqual(report['metrics']['temp']['flags']['soft_range'], 1)

    def test_repeatability(self):
        self.execute()
        self.execute('again')
        self.assertEqual((self.output/'hashes.json').read_bytes(), (self.root/'again/hashes.json').read_bytes())
        with self.assertRaisesRegex(ValueError, 'empty run'):
            self.execute()

    def test_corruption(self):
        self.execute()
        for name, phrase, replacement, error in [
            ('clean.csv','145','144','Clean differs'),
            ('quality.json','"kept": 13','"kept": 14','Quality mismatch'),
            ('raw/0.csv','130','120','Snapshot changed'),
            ('held.csv','999','100','Held differs'),
            ('diagnostics.json','screened','suspect','digest')]:
            p = self.output/name
            raw = p.read_bytes()
            p.write_bytes(raw.replace(phrase.encode(), replacement.encode()))
            with self.assertRaisesRegex(ValueError, error):
                verify(self.output, False)
            p.write_bytes(raw)

    def test_unicode_number_and_units(self):
        self.assertEqual(number('１．２５×10^−3', {}), dec('0.00125'))
        self.assertEqual(number('1.200,250', {'thousands':'.','radix':','}), dec('1200.25'))
        spec = self.config['metrics']['mass']
        for s in ('NaN','∞','5±2','0.2 (SD)','3..1','1,234','1/2','1e9999','10 mg/mL'):
            self.assertEqual(parse(s, 'mg', spec, {})['state'], 'review', s)
        self.assertEqual(parse('10 g', 'mg', spec, {})['reason'], 'embedded_unit_disagrees')
        self.assertEqual(parse('10', 'MG', spec, {})['reason'], 'unknown_unit')
        self.assertEqual(parse('≤0.003 g','',spec,{})['limit'], '3.000')
        self.assertEqual(parse('0','mg',spec,{'tokens':{'0':'absent'}})['state'], 'absent')
        self.assertEqual(parse('0','mg',spec,{})['state'], 'valid')

    def test_ambiguous_printed_digits(self):
        spec = self.config['metrics']['mass']
        for raw in ['12¹', '10³', '①', '1₂', '3×10⁻³²⁺', '12⁰ g', '³.2', '2×10³2']:
            with self.subTest(raw=raw):
                r = parse(raw, 'mg', spec, {'tokens': {'1':'missing'}})
                self.assertEqual((r['state'], r['reason'], r['value'], r['limit']),
                                 ('review', 'ambiguous_printed_digit', '', ''))
        self.assertEqual(parse('１２', 'mg', spec, {})['value'], '12')

    def test_typeset_exponents(self):
        spec = self.config['metrics']['mass']
        for raw,unit,expected in [('3×10⁻³','mg','0.003'), ('1.2 × 10³ μg','','1.2'),
                                  ('－２．５×１０⁺¹','mg','-25'), ('3×10⁰','mg','3')]:
            r = parse(raw, unit, spec, {})
            self.assertEqual(dec(r['candidate']), dec(expected), raw)
            self.assertIn('typeset_exponent', r['flags'])
        r = parse('≤2×10⁻³ g','',spec,{})
        self.assertEqual((r['state'],r['operator'],dec(r['limit']),r['value']),
                         ('censored','<=',dec('2'),''))
        self.assertEqual(parse('2×10³ μg','mg',spec,{})['reason'],'embedded_unit_disagrees')

    def test_wide_json(self):
        put(self.root/'wide.json','{"table":[{"name":"003","t":273.150,"m":null},{"name":"004","m":3}]}')
        self.source = self.root
        self.config['keys'] = {'site':'name'}
        self.config['metrics']['mass'].pop('iqr')
        self.config['sources'] = [dict(id='wide', path='wide.json', pointer=['table'],
                                      measures=[dict(metric='temp',value='t',fixed_unit='K'),
                                                dict(metric='mass',value='m',fixed_unit='mg')])]
        self.execute()
        data = csv_rows(self.output/'audit.csv')
        self.assertEqual([r['value'] for r in data], ['0.000','','','3'])
        self.assertIn('json_null', data[1]['flags'])
        self.assertIn('absent_field', data[2]['flags'])
        self.assertIn('003', data[0]['key'])

    def test_ragged_duplicate_and_encoding(self):
        path = self.root/'table.csv'
        for raw in ('k,v\n1,2,3\n', 'k,k\n1,2\n'):
            put(path, raw)
            with self.assertRaises(ValueError):
                read_table(path, {})
        path.write_bytes('名,值\n甲,"2\n4"\n'.encode('gb18030'))
        self.assertEqual(read_table(path, {'encoding':'gb18030'})[1][0][1]['值'], '2\n4')
        with self.assertRaises(ValueError):
            load_json('{"a":1,"a":2}')

    def test_sheet(self):
        path = self.root/'sheet.xlsx'
        with ZipFile(path, 'w') as z:
            z.writestr('xl/workbook.xml','<workbook xmlns:r="r"><sheets><sheet name="x" r:id="a"/></sheets></workbook>')
            z.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="a" Target="worksheets/a.xml"/></Relationships>')
            z.writestr('xl/worksheets/a.xml','<worksheet><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>k</t></is></c><c r="B1" t="inlineStr"><is><t>v</t></is></c></row><row r="3"><c r="B3"><v>0.000</v></c></row></sheetData></worksheet>')
        self.assertEqual(read_table(path, {})[1], [(3,{'k':'','v':'0.000'})])

    def test_candidates(self):
        rows = [dict(key=json.dumps({'x':x,'panel':p}), group=str(i),metric='m')
                for i,(x,p) in enumerate([('AB',1),('AB1',1),('AX',1),('BA',1),('AC',2)])]
        self.assertEqual({(r['left'],r['right']) for r in neighbors(rows,{'fuzzy_fields':['x']})},
                         {('0','1'),('0','2')})
        self.assertEqual(canon(' ００５ ', []), '005')

    def test_iqr_refusal(self):
        rows = [dict(metric='x',key='{}',action='keep',value='5') for _ in range(8)]
        cfg = dict(metrics={'x':dict(iqr=dict(by=[],min_n=8))})
        self.assertEqual(diagnose(rows[:7],cfg)[0]['status'], 'small_n')
        self.assertEqual(diagnose(rows,cfg)[0]['status'], 'zero_iqr')

    def test_contract(self):
        put(self.root/'case.json', {'case_id':'X','output_contract':{'required':['x'],'properties':{'x':{'type':'integer'}}}})
        path = self.root/'result.json'
        with contextlib.redirect_stdout(io.StringIO()):
            contract(self.root,path,True)
            with self.assertRaises(ValueError):
                contract(self.root,path)
            put(path, {'case_id':'X', 'x':False})
            with self.assertRaises(ValueError):
                contract(self.root,path)
            put(path, {'case_id':'X', 'x':1})
            contract(self.root,path,True)
            contract(self.root,path)

    def test_nested_contract(self):
        rule={'type':'array','minItems':1,'maxItems':2,'items':{'type':'object','required':['n','file'],
              'properties':{'n':{'type':['integer','null'],'minimum':0,'maximum':9},
                            'file':{'type':'string','minLength':1},
                            'flag':{'enum':[False]}}}}
        put(self.root/'case.json', {'case_id':'t', 'output_contract':{'required':['tables'],
            'properties':{'tables':rule},'additionalProperties':True}})
        path=self.root/'result.json'
        with contextlib.redirect_stdout(io.StringIO()):
            good={'file':'qc.csv','n':4,'flag':False}
            for value in [[],[good]*3,[dict(good,n=True)],[dict(good,n=10)],[dict(good,file='')],
                          [dict(good,n=-1)], [dict(good,flag=0)], [dict(good,n='')]]:
                put(path,{'case_id':'t','tables':value})
                with self.assertRaisesRegex(ValueError,'tables'):
                    contract(self.root,path)
            put(path,{'case_id':'t','tables':[good,dict(good,n=None)]})
            contract(self.root,path)
        with self.assertRaises(ValueError):
            load_json('{"overflow":1e9999}')

    def test_string_array_contract(self):
        put(self.root/'case.json', {'case_id':'A','output_contract':['case_id','qc']})
        path = self.root/'result.json'
        put(path, {'case_id':'A'})
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'qc missing'):
                contract(self.root,path)
            put(path, {'case_id':'A','qc':{}})
            contract(self.root,path)

    def test_recount(self):
        self.execute()
        plan = load_json((BASE/'examples/recount.json').read_text())
        recounted = recount(self.output,plan)
        self.assertEqual(recounted['audit.csv']['fields']['state']['counts']['valid'],18)
        self.assertEqual(recounted['clean.csv']['rows'],13)
        self.assertEqual(recounted['held.csv']['rows'],17)
        plan['tables'][0]['keys'] = ['metric']
        with self.assertRaisesRegex(ValueError, 'Key check failed'):
            recount(self.output,plan)

    def test_recode(self):
        spec = self.config['metrics']['mass']
        spec.update(value_ops=[{'pattern':r'\*$','replacement':''}],unit_ops=[{'lookup':{'mg.':'mg'}}])
        out = parse('0.001*','mg.',spec,{})
        self.assertEqual(out['value'],'0.001')
        self.assertEqual(out['flags'],['value_recode','unit_recode'])
        with self.assertRaises(ValueError):
            load_json('{"value":NaN}')

    def test_ablation(self):
        reference = copy.deepcopy(self.config)
        def score():
            results = []
            for name in ['full','no_units','no_token_meanings','no_hard_ranges','no_tolerance','no_metric_alias']:
                self.config = copy.deepcopy(reference)
                if name == 'no_units':
                    for spec in self.config['metrics'].values():
                        spec.pop('units',None)
                elif name == 'no_token_meanings':
                    self.config.pop('tokens')
                elif name == 'no_hard_ranges':
                    for spec in self.config['metrics'].values():
                        spec.pop('min',None)
                        spec.pop('max',None)
                elif name == 'no_tolerance':
                    self.config['metrics']['temp'].pop('tolerance')
                elif name == 'no_metric_alias':
                    self.config.pop('metric_ops')
                self.execute(name)
                rows = csv_rows(self.root/name/'audit.csv')
                states = [(r['state'],r['action'],r['value'],r['limit'],r['operator']) for r in rows]
                if name == 'full':
                    base = states
                changed = [i+2 for i,(a,b) in enumerate(zip(base,states)) if a != b]
                results.append(len(changed))
                print(name, 'cells changed vs full:',len(changed), 'CSV records:',changed)
            return results
        # Five converted readings plus two peers affected by group policy.
        self.assertEqual(score(),[0,7,3,2,2,2])
        rows = csv_rows(self.root/'no_units'/'audit.csv')
        self.assertEqual((rows[0]['action'], rows[7]['action']), ('mixed_review', 'mixed_review'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
