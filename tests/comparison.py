"""Small paired regression on synthetic transcriptions. Pass a code root and optionally --raw-time for the shared minimal policy."""
from pathlib import Path
import contextlib, csv, io, json, sys, tempfile
from decimal import Decimal

root = Path(sys.argv[1]).resolve() if len(sys.argv)>1 else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/'scripts'))
from flow import run, csv_rows

# A scalar is reflected only if it reaches the final selected view.
# Expectations below use independent hand arithmetic, not the engine under test.
def check():
    long_table = [
        ('001','12.50','mg','valid','keep','12.50'),
        ('002','−9.99e2','mg','missing','exclude',''),
        ('003','-999.0','g','missing','exclude',''),
        ('004','1.2 × 10^−2','g','valid','keep','12'),
        ('005','≤ 3.0 × 10 ^ -3 g','','censored','exclude',''),
        ('006','< 1.5 mg','','censored','exclude',''),
        ('007','0.1g','mg','review','exclude',''),
        ('008','-2','mg','invalid','exclude',''),
        ('009','ND','mg','not_detected','exclude',''),
        ('010','1.2 ± 0.1','mg','review','exclude',''),
        ('011','１２¹','mg','review','exclude',''),
        ('012','0','mg','valid','keep','0'),
        ('013','4.50 × 10⁻³ g','','valid','keep','4.5'),
        ('014','-999 mg','','missing','exclude',''),
        ('015','-999.5','mg','invalid','exclude',''),
        ('016','2.5','mg','valid','conflict',''),
        ('016','2.6','mg','valid','conflict',''),
    ]
    times = [
        ('A','2026-04-03T01:00:00+08:00','0.03','g','valid','keep','30'),
        ('A','2026-04-02T17:00:00Z','30','mg','valid','duplicate',''),
        ('B','2026-04-03T02:00:00+08:00','33','mg','valid','conflict',''),
        ('B','2026-04-02T18:00:00Z','34','mg','valid','conflict',''),
        ('C','2026-04-03T01:00:00','21','mg','valid','key_review',''),
        ('D','2026-02-30T01:00:00Z','22','mg','valid','key_review',''),
        ('E','2026-04-03T01:00:00.015Z','2','mg','valid','keep','2'),
        ('E','2026-04-03T01:00:00.016Z','2','mg','valid','keep','2'),
    ]
    tests = [('tokens',long_table,['site','value','unit'],{'site':'site'},{}),
             ('instants',times,['site','when','value','unit'],{'site':'site','when':'when'},{'when':['utc']})]
    total=correct=0
    with tempfile.TemporaryDirectory() as t:
        folder=Path(t)
        for name, rows, header, keys, ops in tests:
            with (folder/'data.csv').open('w',newline='',encoding='utf8') as f:
                writer=csv.writer(f)
                writer.writerow(header)
                writer.writerows(x[:-3] for x in rows)
            cfg={'sources':[{'id':'a','path':'data.csv','measures':[{'metric':'m','value':'value','unit':'unit'}]}],
                 'keys':keys,'normalize':ops,'metrics':{'m':{'target':'mg','units':{'g':['1000']},'min':'0',
                 'max':'100','tokens':{'ND':'not_detected','-999':'missing'},'numeric_tokens':{'-999':'missing'}}}}
            if '--raw-time' in sys.argv:
                cfg.pop('normalize')
                cfg['metrics']['m'].pop('numeric_tokens')
            (folder/'recipe.json').write_text(json.dumps(cfg))
            total+=len(rows)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    run(folder,folder/'recipe.json',folder/name)
            except ValueError as e:
                print(name,'unsupported in this version:',e)
                continue
            got=csv_rows(folder/name/'audit.csv')
            assert len(got)==len(rows)
            errors=[]
            for i,(a,x) in enumerate(zip(got,rows),2):
                value=a['value'] if a['action']=='keep' else ''
                ok = (a['state'],a['action'])==x[-3:-1] and (value==x[-1] or
                     (value and x[-1] and Decimal(value)==Decimal(x[-1])))
                if x[-3]=='censored':
                    sign,bound={'005':('<=','3'),'006':('<','1.5')}[x[0]]
                    ok=ok and a['operator']==sign and Decimal(a['limit'])==Decimal(bound)
                if ok: correct+=1
                else: errors.append(i)
            print(name,'matched',len(rows)-len(errors),'/',len(rows),'mismatched records',errors)
    print('matched',correct,'/',total,'including unsupported records in denominator')
    return correct,total

if __name__=='__main__':
    correct,total=check()
    if len(sys.argv)==1: assert correct==total
