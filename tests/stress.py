"""Seeded exhaustive unit + code variation on synthetic aggregate cells, no network."""
from pathlib import Path
import sys, time, json, contextlib, io, tempfile, random, csv
from decimal import Decimal
from collections import Counter
BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/'scripts'))
from intake import put
from flow import run, csv_rows


def exercise(n=1000):
    randomizer=random.Random(901)
    power=Decimal('1000')
    unit_def={'mg':['1'],'g':['1000'],'µg':['0.001']}
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        cfg={'sources':[{'id':'src','path':'data.csv','measures':[{'metric':'m','value':'v','unit':'u'}]}],
             'keys':{'sample':'id'},
             'metrics':{'m':{'target':'mg','units':unit_def,'tokens':{'ND':'not_detected'},
                      'numeric_tokens':{'-999':'missing'},'min':'0','max':'500'}}}
        put(root/'recipe.json',cfg)
        def emit(seed):
            rows=[]
            expected={}
            for index in range(n):
                label=f'{index:05}'
                amount=Decimal(randomizer.randrange(0,49001))/100
                pairs=[(str(amount),'mg'),(str(amount/power),'g'),(str(amount*power),'µg')]
                observed,kind=None,'valid'
                route=index % 10
                if route<5:
                    observed=amount
                elif route==5:
                    kind='conflict'
                    pairs[2]=(str(amount*power+1),'µg')
                elif route==6:
                    kind='censored'
                    pairs=[('≤0.002','g'),('<=2','mg'),('≤2000','µg')]
                elif route==7:
                    kind='missing'
                    pairs=[('-999.0','mg'),('−9.99e2','g'),('-999','µg')]
                elif route==8:
                    kind='mixed_review'
                    pairs[2]=('ND','µg')
                else:
                    kind='invalid'
                    pairs=[('-1','g'),('999','mg'),('1000','mg')]
                expected[label]=(kind,observed)
                rows.extend((label,*p) for p in pairs)
            random.Random(seed).shuffle(rows)
            return rows,expected
        rows,truth=emit(1234)
        for order in ['forward','reverse']:
            if order=='reverse':
                rows.reverse()
            with (root/'data.csv').open('w',encoding='utf8',newline='') as f:
                writer=csv.writer(f)
                writer.writerow(['id','v','u'])
                writer.writerows(rows)
            start=time.perf_counter()
            with contextlib.redirect_stdout(io.StringIO()):
                run(root,root/'recipe.json',root/order)
            elapsed=time.perf_counter()-start
            got=csv_rows(root/order/'groups.csv')
            assert len(got)==n and {r['key.sample'] for r in got}==set(truth)
            for row in got:
                expected=truth[row['key.sample']]
                actual=(row['state'], Decimal(row['value']) if row['value'] else None)
                assert actual==expected, (row['key.sample'],actual,expected)
                if expected[0]=='censored':
                    assert row['operator']=='<=' and Decimal(row['limit'])==2
            print(order,len(rows),'cells,',n,'keys, all states and values verified in',
                  round(elapsed,3),'s',dict(Counter(r['state'] for r in got)))

if __name__=='__main__':
    exercise()
