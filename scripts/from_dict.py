"""Load a structured per-metric QC dictionary into an editable recipe and verify a long table."""
import argparse
from collections import Counter, defaultdict
import contextlib
import io
import json
from pathlib import Path
from flow import check,validate,run,csv_rows
from intake import read_table,put,save_csv,sha
from rules import clean,dec,compact

BOUNDS=('min','max','gt','lt','warn_min','warn_max','tolerance')
TOKENS=('missing','not_detected','not_measured','invalid')
OPTIONAL=BOUNDS+TOKENS+('numeric_missing','unit_numeric_missing','offset','basis','alias','compound','tie_break')
REQUIRED=('metric','target','unit','factor')
ALLOWED=set(REQUIRED+OPTIONAL)


def mapping(headers,rename):
    check(len(set(headers))==len(headers),'Repeated dictionary column')
    check(set(rename)<=ALLOWED,'Unknown rule in mapping')
    mapped={k:rename.get(k,k) for k in REQUIRED+OPTIONAL if k in rename or k in headers}
    check(set(mapped.values())<=set(headers),'Dictionary mapping names missing fields')
    check(set(REQUIRED)<=set(mapped),'Need metric, target, unit and factor columns')
    check(len(set(mapped.values()))==len(mapped),'A dictionary column was mapped twice')
    return mapped


def combine(existing,key,value,label):
    if key in existing and existing[key]!=value:
        raise ValueError('Contradictory '+label+' for '+repr(key))
    existing[key]=value


def compile_rules(headers,items,rename,source):
    """Exact header mapping only. No threshold, factor, sentinel or default unit is inferred."""
    m=mapping(headers,rename)
    metrics={}
    aliases={}
    basis=defaultdict(list)
    evidence=[]
    for n,row in items:
        get=lambda k: '' if k not in m or row.get(m[k]) is None else str(row[m[k]]).strip()
        name=clean(get('metric'))
        target=clean(get('target'))
        unit=clean(get('unit'))
        check(name and target and unit and get('factor'),'Incomplete dictionary row '+str(n))
        rule=metrics.setdefault(name,{'target':target,'units':{}})
        check(target==rule['target'],'Inconsistent target for '+name)
        factor,offset=dec(get('factor')),dec(get('offset') or '0')
        check(factor>0,'Nonpositive factor at '+str(n))
        if unit in rule['units']:
            check(tuple(map(dec,rule['units'][unit]))==(factor,offset),'Contradictory conversion for '+name)
        else:
            rule['units'][unit]=[str(factor),str(offset)]
        combine(aliases,name,name,'canonical metric')
        if get('alias'):
            combine(aliases,clean(get('alias')),name,'metric alias')
        for k in BOUNDS:
            if get(k):
                value=dec(get(k))
                check(k not in rule or dec(rule[k])==value,'Contradictory '+k+' for '+name)
                rule.setdefault(k,str(value))
        for state in TOKENS:
            if get(state):
                code=clean(get(state))
                check(code,'Blank special code in '+name)
                combine(rule.setdefault('tokens',{}),code,state,'code in '+name)
        if get('numeric_missing'):
            code=str(dec(get('numeric_missing')))
            rule.setdefault('numeric_tokens',{})[code]='missing'
        if get('unit_numeric_missing'):
            code=str(dec(get('unit_numeric_missing')))
            rule.setdefault('unit_numeric_tokens',{}).setdefault(unit,{})[code]='missing'
        if get('compound'):
            kinds=sorted(k.strip() for k in get('compound').split('|'))
            combine(rule,'compound',kinds,'compound rule')
        if get('tie_break'):
            combine(rule,'tie_break',get('tie_break'),'tie break')
        ref=source+'#record='+str(n)
        if get('basis'):
            ref+=' ('+get('basis')+')'
        basis[name].append(ref)
        evidence.append(dict(metric=name,record=n,unit=unit,target=target,factor=str(factor),
                             offset=str(offset),reference=ref))
    check(metrics,'No dictionary rows')
    for name,rule in metrics.items():
        rule['basis']=' | '.join(basis[name])
        for k,state in rule.get('tokens',{}).items():
            try:
                scalar=dec(k)
            except ArithmeticError:
                continue
            except ValueError:
                continue
            codes=[rule.get('numeric_tokens',{})]+list(rule.get('unit_numeric_tokens',{}).values())
            check(state=='missing' or not any(dec(x)==scalar for group in codes for x in group),
                  'Text code contradicts numeric missing code for '+name)
    return metrics,aliases,evidence,m


def relative(root,name):
    p=(root/name).resolve()
    check(not Path(name).is_absolute() and root in p.parents and p.is_file(),
          'Specify a relative file under input')
    return p


def prepare(root,work,table,dictionary,keys,metric,value,unit,rename=None,table_encoding=None,dictionary_encoding=None,stable_id=None):
    root,work=Path(root).resolve(),Path(work).resolve()
    check(not work.exists() and root not in work.parents,'Choose a new directory outside input')
    path=relative(root,dictionary)
    raw=relative(root,table)
    check(path!=raw,'Do not use data as a dictionary')
    digest=sha(path)
    original=sha(raw)
    headers,items,encoding=read_table(path,{'encoding':dictionary_encoding})
    metrics,aliases,evidence,mapped=compile_rules(headers,items,rename or {},dictionary)
    fields,records,data_encoding=read_table(raw,{'encoding':table_encoding})
    wanted=list(keys)+[metric,value,unit]
    check(keys and len(set(wanted))==len(wanted) and set(wanted)<=set(fields),
          'Expected distinct key, metric, value, unit columns in the input')
    cfg={'sources':[{'id':'table','path':table,'measures':[
             {'metric_col':metric,'value':value,'unit':unit}]}],
         'keys':{k:k for k in keys},'metrics':metrics,'metric_ops':[{'lookup':aliases}]}
    if table_encoding:
        cfg['sources'][0]['encoding']=table_encoding
    if stable_id:
        cfg['sources'][0]['stable_id']=stable_id
    validate(cfg)
    check(records,'Empty data table')
    work.mkdir(parents=True)
    snapshot=work/('dictionary'+path.suffix)
    snapshot.write_bytes(path.read_bytes())
    check(sha(snapshot)==digest,'Dictionary changed during read')
    put(work/'recipe.json',cfg)
    save_csv(work/'rules.csv',evidence,['metric','record','unit','target','factor','offset','reference'])
    unused=sorted(set(headers)-set(mapped.values()))
    put(work/'mapping.json',dict(dictionary=dictionary,sha256=sha(snapshot),encoding=encoding,
        data_encoding=data_encoding,mapped=mapped,unmapped_dictionary_columns=unused,input_columns=fields,
        settings=dict(keys=list(keys),metric=metric,value=value,unit=unit)))
    with contextlib.redirect_stdout(io.StringIO()):
        summary=run(root,work/'recipe.json',work/'evidence')
    check(sha(work/'evidence'/'raw'/('0'+raw.suffix.lower()))==original,'Table changed during read')
    audit=csv_rows(work/'evidence'/'audit.csv')
    check(len(audit)==len(records),'Incomplete source coverage')
    by=defaultdict(list)
    for r in audit:
        by[r['metric']].append(r)
    coverage=[]
    for name in sorted(set(by)|set(metrics)):
        rows=by.get(name,[])
        coverage.append(dict(metric=name,dictionary_rows=(
            sum(1 for e in evidence if e['metric']==name)),input_cells=len(rows),
            raw_units=compact(dict(Counter(r['raw_unit'] for r in rows))),
            states=compact(dict(Counter(r['state'] for r in rows))),
            review=compact(dict(Counter(r['reason'] for r in rows if r['state']=='review'))),
            key_review=sum(r['action']=='key_review' for r in rows)))
    save_csv(work/'coverage.csv',coverage,['metric','dictionary_rows','input_cells','raw_units','states','review','key_review'])
    return dict(total=summary['total'],unmapped_dictionary_columns=unused,
                unknown_metrics=sorted(set(by)-set(metrics)),absent_metrics=sorted(set(metrics)-set(by)),
                review_cells=sum(r['state']=='review' or r['action']=='key_review' for r in audit))


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ['input','work','table','dictionary','metric','value','unit']:
        ap.add_argument('--'+name,required=True)
    ap.add_argument('--keys',nargs='+',required=True)
    ap.add_argument('--table-encoding')
    ap.add_argument('--dictionary-encoding')
    ap.add_argument('--stable-id')
    ap.add_argument('--map',action='append',default=[],metavar='ROLE=HEADER')
    a=ap.parse_args()
    rename={}
    for raw in a.map:
        name,sep,header=raw.partition('=')
        check(sep and name and header and name not in rename,'Use one --map ROLE=HEADER per field')
        rename[name]=header
    data=prepare(a.input,a.work,a.table,a.dictionary,a.keys,a.metric,a.value,a.unit,rename,
                 a.table_encoding,a.dictionary_encoding,a.stable_id)
    print(json.dumps(data,ensure_ascii=False,indent=2))
    print('Review dictionary coverage, unmapped rules, flags and conflicts before release.')
