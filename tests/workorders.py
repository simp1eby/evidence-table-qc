"""Three synthetic transcription orders. Expected outputs are specified independently of the cleaner."""
import sys, tempfile, json, io, contextlib, csv
from pathlib import Path
from decimal import Decimal
ROOT=Path(__file__).resolve().parents[1]

def source(name,path,unit='unit'):
    return dict(id=name,path=path,measures=[dict(metric_col='measure',value='text',unit=unit)])

def write_table(path,rows,encoding='utf-8'):
    with path.open('w',encoding=encoding,newline='') as fout:
        writer=csv.writer(fout)
        writer.writerow(['site','stat','measure','text','unit'])
        writer.writerows(rows)

def job(root,name):
    """Columns are site, statistic, metric, original representation, original unit."""
    src=source('main','table.csv')
    cfg=dict(keys={'site':'site','stat':'stat'},sources=[src])
    if name=='thermal':
        # Only positions get the offset. SD >= 0 is a difference, the other label is undocumented.
        cfg['metrics']={'T':dict(target='°C',units={'K':['1','-273.15']},basis='thermal §2',
            compound=['interval','plusminus'],by_stat=dict(key='stat',rules={
                'mean':{'min':'-60','max':'85'},'sd':{'scale_only':True,'min':'0'},
                'range':{'min':'-60','max':'85'}}))}
        rows=[('01','mean','T','293.15','K'),('01','sd','T','3.20','K'),
              ('02','sd','T','−1','K'),('03','mean','T','273.15','K'),
              ('04','range','T','[271.15,275.15]','K'),('05','mean','T','400','K'),
              ('06','sd','T','<0.80','K'),('07','width?','T','25','K'),
              ('08','mean','T','300 ± 2','K')]
        expected=[('valid','20'),('valid','3.20'),('invalid',''),('valid','0'),
                  ('interval','','-2','2'),('invalid',''),('censored','','<','0.8'),
                  ('review',''),('plusminus','','26.85','2')]
    elif name=='print':
        # Superscript 2 belongs to a registered unit. Isolated superscripts are footnotes.
        # Invisible characters between digits cannot be removed safely. NA is a unit placeholder.
        cfg['metrics']={'A':dict(target='cm²',units={'m²':['10000']},min='0',
            numeric_tokens={'-888':'missing'},basis='print Table 3 note b',unit_placeholders=['NA'])}
        rows=[('01','mean','A','0.02 m²',''),('02','mean','A','1\u200b2','cm²'),
              ('03','mean','A','12¹','cm²'),('04','mean','A','0','NA'),
              ('05','mean','A','−888.00','m²'),('06','mean','A','2 × 10⁻³ m²',''),
              ('07','mean','A','≤ 0.003 m²',''),('08','mean','A','0','cm²'),
              ('09','mean','A','0.4 m²','cm²'),('10','mean','A','-0.2','m²')]
        expected=[('valid','200'),('review',''),('review',''),('review',''),('missing',''),
                  ('valid','20'),('censored','','<=','30'),('valid','0'),('review',''),('invalid','')]
    elif name=='limits':
        # A point must satisfy every inequality from the second transcription.
        # Absent cells do not prevent retention. Separate unkeyed observations.
        cfg['metrics']={'L':dict(target='mm',units={'cm':['10']},tokens={'ND':'not_detected'},
                                 mixed='keep_valid',require_limits=True,basis='length order §4')}
        cfg['sources'].append(dict(source('copy','copy.csv'),priority=1))
        cfg['normalize']={'site':['upper','compact']}
        rows=[(str(i).zfill(2),'mean','L',x,'mm') for i,x in enumerate(
            ['3','4','5','0','6','12','14','','ND'],1)]
        write_table(root/'copy.csv',[(str(i).zfill(2),'mean','L',x,'cm') for i,x in enumerate(
            ['<0.3','≤0.4','>0.6','>=0','<0.9','1.2','1.5','','ND'],1)]+[('','mean','L','0','mm')])
        expected=[('limit_conflict',''),('valid','4'),('limit_conflict',''),('valid','0'),
                  ('valid','6'),('valid','12'),('conflict',''),('missing',''),('not_detected','')]
    else:
        raise ValueError(name)
    write_table(root/src['path'],rows,'utf-16' if name=='print' else 'utf-8')
    (root/'recipe.json').write_text(json.dumps(cfg,ensure_ascii=False),encoding='utf8')
    return cfg,expected

def check_groups(groups,expected):
    checks=[]
    for g,want in zip(groups,expected):
        actual=[g['state'],g['value']]
        if g['state']=='interval':
            actual.extend([g['lower'],g['upper']])
        elif g['state']=='plusminus':
            actual.extend([g['center'],g['spread']])
        elif g['state']=='censored':
            actual.extend([g['operator'],g['limit']])
        def eq(a,b):
            if a==b:
                return True
            try:
                return Decimal(a)==Decimal(b)
            except ArithmeticError:
                return False
        checks.append(len(want)==len(actual) and all(eq(a,b) for a,b in zip(actual,want)))
    assert len(checks)==len(expected)==len(groups)
    return checks

if __name__=='__main__':
    engine=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else ROOT
    sys.path.insert(0,str(engine/'scripts'))
    from flow import run,csv_rows
    scores=[]
    for name in ('thermal','print','limits'):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            root=p/'in'
            root.mkdir()
            cfg,want=job(root,name)
            with contextlib.redirect_stdout(io.StringIO()):
                run(root,root/'recipe.json',p/'work')
            groups=sorted(csv_rows(p/'work'/'groups.csv'),key=lambda g:(g['key.site'],g['key.stat']))
            flags=check_groups(groups,want)
            scores.extend(flags)
            print(name,sum(flags),'of',len(flags),'failed group positions',[i for i,v in enumerate(flags,1) if not v])
    print('total',sum(scores),'of',len(scores))
    if len(sys.argv)==1 and not all(scores):
        sys.exit(1)
