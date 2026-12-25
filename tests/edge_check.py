"""Paired, targeted checks. Optional argument selects an alternative source tree."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from itertools import permutations

base=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[1]
sys.path.insert(0,str(base.resolve()/'scripts'))
from rules import parse, resolve, expand
from intake import decode

spec={'target':'°C','units':{'K':['1','-273.15']},'compound':['plusminus','interval'],
      'unit_numeric_tokens':{'K':{'0':'missing'}},'tolerance':'0.05'}
checks={}

def observe(label,got,want):
    checks[label]=got==want
    if got!=want:
        print(label,'expected',want,'observed',got)


for raw,u,want in [
    ('300 ± 2 K','',('plusminus','','26.85','2','','')),
    ('298–302','K',('interval','','','','24.85','28.85')),
    ('[298,302] K','',('interval','','','','24.85','28.85')),
    ('0.0','K',('missing','','','','','')),
    ('0','°C',('valid','0','','','','')),
    ('0','',('review','','','','','')),
    ('0','0',('review','','','','','')),
    ('2 K','°C',('review','','','','','')),
    ('300 ± 2','K',('plusminus','','26.85','2','','')),
    ('300 ± -2','K',('invalid','','','','','')),
    ('302–298 K','',('invalid','','','','','')),
    ('300 ± 2 K','°C',('review','','','','','')),
    ('0–10 K','',('review','','','','','')),
    ('273.15','K',('valid','0.00','','','',''))]:
    r=parse(raw,u,spec,{})
    observe((raw,u),tuple(r.get(k,'') for k in ('state','value','center','spread','lower','upper')),want)

with TemporaryDirectory() as d:
    p=Path(d)/'data.csv'
    for label,blob,want in [
        ('bom16','id,温度\nA,3'.encode('utf-16'),True),
        ('bom16null','id,温度\nA,\x003'.encode('utf-16'),False),
        ('wrong-encoding','id,v\nA,3'.encode('utf-16-le'),False),
        ('damaged','id,v\nA,\ufffd'.encode('utf8'),False),
        ('utf8','id,v\nA,3'.encode('utf8'),True)]:
        p.write_bytes(blob)
        try:
            ok=bool(decode(p)[0])
        except ValueError:
            ok=False
        observe(label,ok,want)

for tie in ('stable','first','content'):
    src=dict(id='A',measures=[dict(metric='t',value='v',fixed_unit='°C')])
    if tie=='stable':
        src['stable_id']='id'
    rule=dict(spec,tie_break='first' if tie=='first' else 'stable')
    cfg=dict(metrics={'t':rule},keys={'site':'site'})
    vals={'b':'25.00','a':'25.04','c':'25.02'}
    chosen=[]
    orders=list(permutations(vals))
    for order in orders:
        data=[dict(id=k,v=vals[k],site='X') for k in order]
        rows=list(expand(cfg,src,list(data[0]),enumerate(data,2)))
        resolve(rows,cfg)
        kept,=[r['value'] for r in rows if r['action']=='keep']
        chosen.append(kept)
    if tie=='content':
        observe(tie,len(set(chosen)),1)
    else:
        observe(tie,chosen,[vals['a' if tie=='stable' else o[0]] for o in orders])
print('passed',sum(checks.values()),'of',len(checks),'targeted checks')
if len(sys.argv)==1 and not all(checks.values()):
    sys.exit(1)
