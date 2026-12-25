"""Map a verified run to a work order, reread actual tables and check reported numbers."""
import argparse
from collections import Counter
from pathlib import Path
import csv
import io
from intake import decode, load_json, put, sha, read_table
from flow import verify, check
from rules import dec
from layout import layout

SOURCES={'groups.csv','clean.csv','audit.csv','held.csv','review.csv','near.csv','cells','records','matrix','quality'}


def dig(data, path):
    for key in path:
        data=data[key]
    return data


def projection(work, spec):
    view=spec['source']
    check(view in SOURCES,'Unrecognized source view')
    columns=spec['columns']
    check(isinstance(columns,dict) and columns and all(columns),'Define target columns in order')
    fields,observations=layout(work,spec)
    where=spec.get('where',{})
    check(set(columns.values()).union(where)<=set(fields),'Unknown field in '+view)
    check(all(isinstance(x,list) and all(type(v) is str for v in x) for x in where.values()),
          'Filters need arrays of strings')
    maps=spec.get('map',{})
    check(set(maps)<=set(columns),'Unknown mapped output')
    allowed={'state','group_state','action','reason','metric'}
    check(all(not columns[k].startswith(('key.','input.')) and
              columns[k].split('.')[-1] in allowed for k in maps),
          'Map state, action, reason and metric labels only')
    result=[]
    for r in observations:
        if not all(r[k] in values for k,values in where.items()):
            continue
        row={}
        for k,origin in columns.items():
            val=r[origin]
            if k in maps:
                check(val in maps[k] and isinstance(maps[k][val],str),'Unmapped '+k+': '+repr(val))
                val=maps[k][val]
            row[k]=val
        result.append(row)
    return result


def field_facts(rows, field, domain=None):
    vals=[r[field] for r in rows]
    counts=Counter(v for v in vals if v!='')
    if domain is not None:
        check(isinstance(domain,list) and domain and all(type(v) is str and v for v in domain)
              and len(set(domain))==len(domain), 'Invalid domain: '+field)
        check(set(counts)<=set(domain),'Undeclared value in '+field)
        for v in domain:
            counts.setdefault(v,0)
    return dict(blank=vals.count(''),populated=len(vals)-vals.count(''),
                counts=dict(sorted(counts.items())))


def ratio(n,d,places,mode='half_even',scale=1):
    # Compare the exact remainder, including exact half ties, before formatting.
    check(type(n) is int and n>=0 and type(d) is int and d>0,'Invalid ratio')
    check(type(places) is int and 0<=places<=12, 'Choose 0 to 12 places')
    check(type(scale) is int and scale in (1,100),'Expected fraction or percent')
    check(mode in ('half_even','half_up'),'Unknown rounding rule')
    q,rem=divmod(n*scale*10**places,d)
    if 2*rem>d or (2*rem==d and (mode=='half_up' or q%2)):
        q+=1
    value=q / 10**places
    check(dec(value)*10**places==q,'Report needs a higher precision numeric adapter')
    return value


def deliver(run, root, plan, write=False, result=None):
    work=Path(run).resolve()
    root=Path(root).resolve()
    check(root!=work and work not in root.parents and root not in work.parents,
          'Keep evidence and release directories separate')
    verify(work,False)
    prepared={}
    check(plan.get('tables'),'Need tables')
    for spec in plan['tables']:
        rel=spec['path']
        path=(root/rel).resolve()
        check(root in path.parents and path.suffix in ('.csv','.tsv') and path not in prepared,
              'Path must be a distinct CSV or TSV within release directory')
        check(not write or not path.exists(),'Refusing overwrite: '+rel)
        cols=list(spec['columns'])
        keys=spec.get('keys',[])
        check(set(keys+spec.get('profile',[]))<=set(cols),'Unknown output key/profile field')
        rows=projection(work,spec)
        by=spec.get('by')
        check(by is None or isinstance(by,str) and by in cols,'Unknown reporting dimension')
        if by is not None:
            check(all(row[by].strip() for row in rows),'Empty reporting dimension: '+by)
        domains=spec.get('domains',{})
        check(isinstance(domains,dict) and set(domains)<=set(spec.get('profile',[])),
              'Domains require profiled fields')
        for k,v in domains.items():
            check(v is not None,'Domain cannot be null')
            field_facts(rows,k,v)
        if keys:
            idx=[tuple(r[k] for k in keys) for r in rows]
            check(len(set(idx))==len(rows) and all(all(k) for k in idx),'Blank or repeated release key: '+rel)
        delim='\t' if path.suffix=='.tsv' else ','
        prepared[path]=(spec,rows,cols,delim)
    report={}
    for path,(spec,rows,cols,delim) in prepared.items():
        rel=spec['path']
        if write:
            buf=io.StringIO(newline='')
            w=csv.DictWriter(buf,fieldnames=cols,delimiter=delim,lineterminator='\r\n')
            w.writeheader()
            w.writerows(rows)
            put(path,buf.getvalue())
        header,records,_=read_table(path,{'encoding':'utf-8-sig','delimiter':delim})
        check(header==cols,rel+' header/order mismatch')
        check(len(records)==len(rows),rel+' row count mismatch')
        for (logical,saved),expected in zip(records,rows):
            for k in cols:
                if saved[k]!=expected[k]:
                    raise ValueError(f'{rel} record {logical} field {k}: differs from verified projection')
        actual=[r for i,r in records]
        def measure(part):
            measured=dict(rows=len(part),fields={
                k:field_facts(part,k,spec.get('domains',{}).get(k)) for k in spec.get('profile',[])})
            if spec['source']=='quality' and len(part)==1:
                measured['counts']={k:int(part[0][k]) for k,origin in spec['columns'].items()
                                    if origin not in ('metric','rule_ref')}
            return measured
        report[rel]=dict(sha256=sha(path),source=spec['source'],**measure(actual))
        by=spec.get('by')
        if by is not None:
            strata={}
            for row in actual:
                strata.setdefault(row[by],[]).append(row)
            report[rel]['by']={by:{label:measure(part) for label,part in sorted(strata.items())}}
            check(sum(item['rows'] for item in report[rel]['by'][by].values())==len(actual),
                  'Stratum totals differ from delivered row count')
        for rule in spec.get('blank_unless',[]):
            value,label,allowed=rule['value'],rule['state'],rule['allowed']
            check(value in cols and label in cols and isinstance(allowed,list),'Bad state check')
            for i,row in records:
                check((row[value]!='')==(row[label] in allowed),
                      f'{rel} record {i}: inconsistent {label} / {value}')
    if result is not None:
        data=load_json(decode(Path(result))[0])
        apply_claims(plan,report,data,False)
    return report


def apply_claims(plan, report, data, fill=False):
    """A binding is a declared result path and a measured source statistic."""
    check(plan.get('claims'),'No report claims provided')
    seen=set()
    for claim in plan['claims']:
        path=claim['result']
        check(path and tuple(path) not in seen,'Empty or repeated result path')
        seen.add(tuple(path))
        expected=dig(report,claim['fact'])
        if 'denominator' in claim:
            denom=dig(report,claim['denominator'])
            check(type(denom) is int and denom>0 and type(expected) is int,
                  'Undefined or invalid denominator for '+repr(path))
            expected=ratio(expected,denom,claim['places'],claim.get('rounding','half_even'),
                           claim.get('scale',1))
        actual=dig(data,path)
        check(type(expected) in (int,float),'Not a numeric measurement')
        if fill and actual is None:
            dig(data,path[:-1])[path[-1]]=expected
        else:
            check(type(actual) in (int,float) and dec(actual)==dec(expected),
                  f'Report mismatch {path}: found {actual!r}, recomputed {expected}')
    return data


def fill_draft(plan, report, template, draft):
    check(not draft.exists(),'Choose a new draft file')
    data=load_json(decode(template)[0])
    put(draft,apply_claims(plan,report,data,True))
    apply_claims(plan,report,load_json(decode(draft)[0]))


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--run',required=True,type=Path)
    ap.add_argument('--root',required=True,type=Path)
    ap.add_argument('--plan',required=True,type=Path)
    ap.add_argument('--write',action='store_true',help='Write new tables only, never overwrite')
    ap.add_argument('--result',type=Path,help='Check declared result claims against saved tables')
    ap.add_argument('--facts',type=Path,required=True,help='Working file outside the release and run')
    ap.add_argument('--template',type=Path,help='Fill only existing null leaves of declared claims')
    ap.add_argument('--draft',type=Path,help='New file for review, separate from final result')
    args=ap.parse_args()
    check(bool(args.template)==bool(args.draft),'Pass template and draft together')
    check(not (args.template and args.result),'Fill a draft or verify a result, not both')
    facts=args.facts.resolve()
    check(not any(x.resolve() in facts.parents for x in (args.run,args.root)),
          'Keep facts outside release and evidence')
    check(facts not in [x.resolve() for x in (args.plan,args.result) if x],'Separate facts from plan and result')
    if args.template:
        draft=args.draft.resolve()
        check(draft!=facts and facts!=args.template.resolve() and not draft.exists(),'Use distinct paths')
        check(not any(x.resolve() in draft.parents for x in (args.run,args.root)),
              'Keep draft outside release and evidence')
    check(not facts.exists(),'Choose a new facts file for each run')
    plan=load_json(decode(args.plan)[0])
    report=deliver(args.run,args.root,plan,args.write,args.result)
    put(facts,report)
    if args.template:
        fill_draft(plan,report,args.template,args.draft)
    print('Verified tables:',{k:v['rows'] for k,v in report.items()})
    print('Report claims checked:',len(plan.get('claims',[])) if args.result or args.template else 0)
