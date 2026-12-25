"""Independent synthetic check of a second layout: shuffled duration rules and JSONL records."""
import sys,tempfile,csv,json,random
from pathlib import Path
from decimal import Decimal
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from from_dict import prepare
from flow import csv_rows
with tempfile.TemporaryDirectory() as tmp:
    t=Path(tmp)
    d=t/'raw'
    d.mkdir()
    head=['variable','native','f','b','canonical','min','max','numeric_missing','not_measured','basis']
    rules=[]
    records=[]
    truth={}
    for j in range(32):
        metric=f'panel-{j:02}_time'
        factor=60 if j%2 else 3600
        raw_unit='min' if j%2 else 'h'
        cap=12*factor
        sentinel=-3000-j
        rules.append([metric,raw_unit,str(factor),'0','s','0',str(cap),str(sentinel),'--',str(j)])
        rules.append([metric,'s','1','0','s','0',str(cap),str(sentinel),'--',str(j)])
        for i in range(30):
            k=f'{i:03}'
            scenario=i%6
            if scenario==0:a,b='1.5',raw_unit
            if scenario==1:a,b=str(sentinel)+'.00','s'
            if scenario==2:a,b='--',raw_unit
            if scenario==3:a,b='≤ 0.5',raw_unit
            if scenario==4:a,b='12.001',raw_unit
            if scenario==5:a,b='0','s'
            state=['valid','missing','not_measured','censored','invalid','valid'][scenario]
            expected=[Decimal(factor)*Decimal('1.5'),None,None,None,None,Decimal('0')][scenario]
            bound=Decimal(factor)/2 if scenario==3 else None
            records.append(dict(study='S2',summary=k,quantity=metric,z=a,u=b))
            truth[metric,k]=state,expected,bound
    rng=random.Random(1208)
    rng.shuffle(records)
    rng.shuffle(rules)
    with (d/'dictionary.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(head)
        writer.writerows(rules)
    with (d/'aggregate.jsonl').open('w',encoding='utf8') as f:
        for r in records:print(json.dumps(r,ensure_ascii=False),file=f)
    result=prepare(d,t/'work','aggregate.jsonl','dictionary.csv',['study','summary'],
                   'quantity','z','u',{'metric':'variable','unit':'native','factor':'f','offset':'b','target':'canonical'})
    audit=csv_rows(t/'work/evidence/audit.csv')
    counted=Counter()
    for row in audit:
        key=row['metric'],json.loads(row['key'])['summary']
        st,x,limit=truth.pop(key)
        assert row['state']==st
        assert (Decimal(row['value']) if row['value'] else None)==x
        assert (Decimal(row['limit']) if row['limit'] else None)==limit
        assert row['operator']==('<=' if limit is not None else '')
        assert row['action']==('keep' if x is not None else 'exclude')
        counted[st]+=1
    assert not truth
    print('CSV with BOM, 64 shuffled rules, 32 metrics, JSONL 960 matching decisions',dict(counted))
