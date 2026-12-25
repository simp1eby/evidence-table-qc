"""End-to-end evidence and fail-closed checks for mixed transcription faults."""
import sys, unittest, tempfile
from pathlib import Path
from itertools import permutations
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from intake import decode,read_table,put
from rules import parse,expand,resolve
from flow import csv_rows,validate
from from_dict import prepare
from deliver import deliver

SPEC=dict(target='°C',units={'K':['1','-273.15']},min='-20',max='60',warn_max='45',
          compound=['interval','plusminus'],unit_numeric_tokens={'K':{'0':'missing'}})


class Fidelity(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.input=self.home/'in'
        self.input.mkdir()
        self.csv=self.input/'s.csv'

    def test_byte_order(self):
        text='id,值\r\n002,34.5\r\n'
        for encoding in ['utf-16','utf-32','utf-8-sig','gb18030','utf-16-le','utf-16-be']:
            self.csv.write_bytes(text.encode(encoding))
            hint={'encoding':encoding} if encoding=='gb18030' or encoding.endswith(('le','be')) else {}
            self.assertEqual(read_table(self.csv,hint)[1][0][1],{'id':'002','值':'34.5'})

    def test_ambiguous_bytes(self):
        # GB18030 bytes for 值 are also a well-formed UTF-8 sequence for a different character.
        self.csv.write_bytes('k,m,值,u,rid\n值,T,0,K,001\n'.encode('gb18030'))
        self.assertNotEqual(decode(self.csv)[0],decode(self.csv,'gb18030')[0])
        (self.input/'d.csv').write_bytes('metric,target,unit,factor,值\nT,K,K,1,0\n'.encode('gb18030'))
        work=self.home/'clean'
        prepare(self.input,work,'s.csv','d.csv',['k'],'m','值','u',{'unit_numeric_missing':'值'},
                table_encoding='gb18030',dictionary_encoding='gb18030',stable_id='rid')
        row,=csv_rows(work/'evidence'/'audit.csv')
        self.assertEqual((row['state'],row['stable_id'],row['key']),('missing','001','{"k":"值"}'))

    def test_post_decode(self):
        for data in [b'\xff\xfe\x41',b'\xef\xbb\xbf\xff',b'A\x1a',b'id,\x00',
                     'A,\ufffd'.encode('utf8'),'id,值\x00'.encode('utf-16')]:
            self.csv.write_bytes(data)
            with self.assertRaises(ValueError):
                decode(self.csv)

    def test_only_with_permission(self):
        for raw in ['300±1 K','1–2','[2,3]']:
            self.assertEqual(parse(raw,'K',{'target':'K'}, {})['state'],'review')

    def test_numeric_guard(self):
        for raw,u,state in [('0.0 K','','missing'),('0','°C','valid'),('0','0','review'),
                            ('0','','review'),('273.15','K','valid'),('<0','K','censored'),
                            ('0 K','°C','review')]:
            r=parse(raw,u,SPEC,{})
            self.assertEqual(r['state'],state)
            self.assertEqual('true_zero' in r['flags'],state=='valid')
        r=parse('2','0',dict(SPEC,unit_ops=[{'lookup':{'0':''}}],default_unit='K'),{})
        self.assertEqual(r['state'],'review')
        self.assertEqual(parse('2 1','',dict(target='1'),{})['state'],'review')

    def test_bounds_and_units(self):
        for raw,state in [('300 K ± 2 °C','review'),('300 K ± 2','review'),
                          ('300 ± 2 K','plusminus'),('300 ± -1 K','invalid'),
                          ('302–298 K','invalid'),('298–400 K','invalid'),
                          ('298–320 K','interval'),('298–320–330 K','review'),
                          ('2±1¹ K','review'),('-999±1 K','review')]:
            r=parse(raw,'',dict(SPEC,numeric_tokens={'-999':'missing'}),{})
            self.assertEqual(r['state'],state,raw)
            self.assertEqual('soft_range' in r['flags'],raw=='298–320 K')
            self.assertFalse(r['value'])

    def test_scale_and_offset(self):
        spec=dict(target='u',units={'a':['2','-7']},compound=['interval','plusminus'],radix=',')
        r=parse('1,5 +/- 0,5 a','',spec,{})
        self.assertEqual((r['center'],r['spread']),('-4.0','1.0'))
        r=parse('[-1,5; 0,5]','a',spec,{})
        self.assertEqual((r['lower'],r['upper']),('-10.0','-6.0'))
        self.assertEqual(parse('[1,5,2,5]','a',spec,{})['state'],'review')

    def test_bad_ids_and_rules(self):
        source=dict(id='A',measures=[dict(metric='T',value='v',fixed_unit='°C')],stable_id='id')
        cfg=dict(keys={'k':'k'},metrics={'T':SPEC},sources=[source])
        for sid in ['', 'a','ａ']:
            rows=[dict(id='a',k='g',v='4'),dict(id=sid,k='g',v='4')]
            with self.assertRaises(ValueError):
                list(expand(cfg,source,list(rows[0]),enumerate(rows,2)))
        for bad in [dict(tie_break='last'),dict(compound=['unknown']),
                    dict(unit_numeric_tokens={'other':{'0':'missing'}}),
                    dict(numeric_tokens={'0':'invalid'})]:
            with self.assertRaises(ValueError):
                validate(dict(cfg,metrics={'T':dict(SPEC,**bad)}))

    def test_reorder(self):
        source=dict(id='A',measures=[dict(metric='T',value='v',fixed_unit='°C')])
        cfg=dict(keys={'k':'k'},metrics={'T':dict(SPEC,tolerance='0.05')},sources=[source])
        values={'C':'25.00','D':'25.03','B':'25.01','A':'25.04'}
        chosen=set()
        for order in permutations(values):
            rows=[dict(id=s,k='x',v=values[s]) for s in order]
            for stable in [True,False]:
                src=dict(source,stable_id='id') if stable else source
                audit=list(expand(cfg,src,list(rows[0]),enumerate(rows,2)))
                resolve(audit,cfg)
                kept,=[r for r in audit if r['action']=='keep']
                self.assertTrue(all(r['duplicate_of']==kept['uid'] for r in audit if r!=kept))
                if stable:
                    self.assertEqual(kept['value'],'25.04')
                else:
                    chosen.add(kept['fingerprint'])
        self.assertEqual(len(chosen),1)

    def test_dictionary_to_release(self):
        put(self.input/'d.csv','metric,target,unit,factor,offset,compound,unit_numeric_missing\n'
            'T,°C,K,1,-273.15,plusminus|interval,0\nT,°C,°C,1,0,,\n')
        data=('k,m,x,u\nA,T,300±2,K\nA,T,26.85±2,°C\nB,T,298–302,K\n'
              'C,T,0,K\nD,T,0,°C\nE,T,8±1,°C\nE,T,8±2,°C\nF,T,300±2,K\nF,T,27,°C\n')
        self.csv.write_bytes(data.encode('utf16'))
        work=self.home/'work'
        prepare(self.input,work,'s.csv','d.csv',['k'],'m','x','u')
        evidence=work/'evidence'
        out=self.home/'release'
        fields=['value','state','center','spread','lower','upper']
        plan=dict(tables=[
            dict(path='m.csv',source='matrix',metrics={'T':'t'},keys=['id'],
                 columns={'id':'key.k',**{x:'t.'+x for x in fields}}),
            dict(path='q.csv',source='quality',
                 columns={x:x for x in ['source_cells','interval','plusminus','missing','kept']})])
        deliver(evidence,out,plan,True)
        delivered=csv_rows(out/'m.csv')
        self.assertEqual([list(r.values()) for r in delivered],[
            ['A','','plusminus','26.85','2','',''],['B','','interval','','','24.85','28.85'],
            ['C','','missing','','','',''],['D','0','valid','','','',''],
            ['E','','compound_conflict','','','',''],['F','','mixed_review','','','','']])
        self.assertEqual(list(csv_rows(out/'q.csv')[0].values()),['9','1','5','1','1'])
        f=out/'m.csv'
        put(f,f.read_text().replace('26.85,2,','26.85,-271.15,'))
        with self.assertRaisesRegex(ValueError,'spread'):
            deliver(evidence,out,plan)
