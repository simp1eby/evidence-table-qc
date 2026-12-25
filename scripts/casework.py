"""Run a reviewed order, stage contract-specific files, then reread them before release."""
import argparse
import contextlib
import io
import json
import platform
import shutil
import time
from pathlib import Path
from intake import load_json, decode, put, sha, read_table, contract
from rules import compact
from flow import check, csv_rows, run
from layout import layout, metric_quality
from deliver import SOURCES, deliver, ratio, dig
from from_dict import prepare

HERE=Path(__file__).resolve().parent
DEFAULT={'readings.csv':'groups.csv','quality.csv':'quality','review.csv':'review.csv'}


def read(path):
    return load_json(decode(path)[0])


def table_plan(specs,evidence):
    entries=[]
    for name,item in specs.items():
        path=Path(name)
        check(not path.is_absolute() and '..' not in path.parts and path.as_posix()==name
              and path.suffix in ('.csv','.tsv'),'Use a local CSV or TSV name')
        spec={'source':item} if isinstance(item,str) else dict(item)
        check(spec['source'] in SOURCES and 'path' not in spec,'Unknown table source or repeated path')
        check(set(spec)<={'source','source_id','metrics','columns','where','map','keys','profile',
                            'domains','by','blank_unless'},'Unrecognized table option')
        cols=spec.get('columns')
        if cols is None:
            cols=layout(evidence,spec)[0]
        if isinstance(cols,list):
            check(len(set(cols))==len(cols),'Repeated delivery column')
            cols={k:k for k in cols}
        entries.append(dict(spec,path=name,columns=cols))
    return {'tables':entries}


def qc(evidence):
    """Count source decisions and key groups separately. Cross-check against both saved views."""
    summary=read(evidence/'quality.json')
    impact=read(evidence/'impact.json')
    _,rows=metric_quality(evidence)
    groups=csv_rows(evidence/'groups.csv')
    per={}
    for row in rows:
        k=row['metric']
        stats=summary['metrics'][k]
        group=impact['metrics'][k]
        counts={key:int(x) for key,x in row.items() if key not in ('metric','rule_ref')}
        n,m=counts['source_cells'],counts['groups']
        check(n==stats['cells']==group['input_cells'] and m==stats['distinct_groups']==group['observed_groups']
              and counts['kept']==stats['kept']==group['group_states'].get('valid',0)
              and counts['missing']==stats['missing_count'] and counts['kept_zeros']==stats['kept_true_zero'],
              'Quality totals disagree for '+k)
        per[k]=dict(counts,rule_ref=row['rule_ref'],source_missing_fraction=ratio(counts['missing'],n,8),
                    group_no_point_fraction=ratio(counts['no_point_groups'],m,8) if m else None,
                    source_actions=stats['actions'],flags=stats['flags'],reasons=group['reasons'],
                    group_states=group['group_states'],examples=group['examples'])
    total={k:sum(row[k] for row in per.values()) for k in counts}
    check(total['groups']==len(groups) and total['kept']==sum(bool(g['value']) for g in groups)
          and total['source_cells']==summary['total']['cells'],'Evidence conservation failed')
    return dict(total=total,metrics=per,
                units='Cells before grouping. Groups exclude incomplete keys. Flags may overlap.',
                review_needed=[k for k,r in per.items() if any(r[key] for key in
                    ('review','unkeyed','conflict_groups','limit_conflicts','compound_conflicts','mixed_reviews'))],
                missing_rule_references=[k for k,r in per.items() if not r['rule_ref']])


def render(template,root,plan,facts,quality):
    """Empty value is distinct from a row that was never present."""
    tables={}
    columns={t['path']:list(t['columns']) for t in plan['tables']}
    used=[]
    def rows(name):
        check(name in columns,'Reference to unplanned table '+repr(name))
        if name not in tables:
            _,records,_=read_table(root/name,{'encoding':'utf-8-sig'})
            tables[name]=[r for _,r in records]
            check(len(tables[name])==facts[name]['rows'],'Row count changed')
        return tables[name]
    def select(name,conditions):
        check(isinstance(conditions,dict) and set(conditions)<=set(columns[name]),'Unknown filter field')
        check(all(isinstance(v,str) for v in conditions.values()),'Compare final text exactly')
        return sum(all(row[k]==v for k,v in conditions.items()) for row in rows(name))
    def walk(node,path):
        if isinstance(node,list):
            return [walk(v,path+[i]) for i,v in enumerate(node)]
        if not isinstance(node,dict):
            return node
        if not any(k.startswith('$') for k in node):
            return {k:walk(v,path+[k]) for k,v in node.items()}
        check(len(node)==1,'Use one binding per result field')
        key,arg=next(iter(node.items()))
        if key=='$qc':
            check(isinstance(arg,list),'Use a QC path array')
            value=dig(quality,arg)
        elif key=='$data':
            value=rows(arg)
        elif key=='$rows':
            value=len(rows(arg))
        elif key=='$count':
            name,conditions=arg
            value=select(name,conditions)
        elif key=='$rate':
            name,conditions,base,places,scale=arg
            check(not any(k in base and v!=base[k] for k,v in conditions.items()),'Conflicting rate filters')
            denom=select(name,base)
            check(denom,'Undefined rate, use a documented null and explain')
            value=ratio(select(name,{**base,**conditions}),denom,places,scale=scale)
        else:
            raise ValueError('Unknown result binding '+key)
        used.append(dict(path=path,binding=node))
        return value
    return walk(template,[]),used


def build_result(order,source,out,plan,facts,quality):
    result,used=render(order['result'],out,plan,facts,quality)
    case=read(source/'case.json')
    check(isinstance(result,dict) and result and used,'Provide an actual result template with evidence bindings')
    result.setdefault('case_id',case['case_id'])
    return result,used


def reread(source,work,out):
    evidence=work/'evidence'
    runlog=read(work/'execution.json')
    check(sha(work/'job.json')==runlog['job_sha256'],'Job edited since run')
    check(sha(work/'inputs.json')==runlog['inputs_sha256'],'Reference inventory changed')
    order=read(work/'job.json')
    plan=table_plan(order.get('tables',DEFAULT),evidence)
    facts=deliver(evidence,out,plan)
    check(facts==read(work/'facts.json'),'Changed output or table projection')
    check(sha(evidence/'hashes.json')==runlog['source_manifest'],'Snapshot manifest differs')
    check(read(work/'plan.json')==plan,'Projection plan changed')
    quality=qc(evidence)
    check(quality==read(work/'qc.json'),'Changed QC counts')
    if 'result' in order:
        want,links=build_result(order,source,out,plan,facts,quality)
        saved=read(out/'result.json')
        check(compact(want)==compact(saved),'Mismatch in result.json, compare against staged result')
        check(links==read(work/'bindings.json'),'Changed report bindings')
        with contextlib.redirect_stdout(io.StringIO()):
            contract(source,out/'result.json')
    for item in read(evidence/'sources.json'):
        check(sha(source/item['path'])==item['sha256'],'Original table has changed')
    for i,(name,digest) in enumerate(read(work/'inputs.json').items()):
        check(sha(work/'references'/str(i))==digest,'Reference snapshot changed')
        check(sha(source/name)==digest,'Reference changed: '+name)
    return facts


def publish(stage,out,source):
    check(not out.exists() or out.is_dir(),'Output must be a directory')
    files=[p for p in stage.rglob('*') if p.is_file()]
    files.sort(key=lambda f:f.name=='result.json')
    pending=[]
    for path in files:
        dest=out/path.relative_to(stage)
        check(dest.resolve()==dest and out in dest.parents,'Unsafe destination')
        check(all(not p.exists() or p.is_dir() for p in dest.parents),'Non-directory in output path')
        if dest.exists():
            seed={'case_id':read(source/'case.json')['case_id'],'status':'incomplete',
                  'uncertainties':['Processing in progress']} if dest==out/'result.json' else None
            check(seed and compact(read(dest))==compact(seed),'Existing output: '+dest.name)
        pending.append((path,dest))
    for path,dest in pending:
        dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.exists() and dest==out/'result.json':
            put(dest,read(path))
        else:
            with dest.open('xb') as fd:
                fd.write(path.read_bytes())


def casework(source,job,work,out=None):
    source,job,work=[Path(x).resolve() for x in (source,job,work)]
    out=Path(out).resolve() if out else None
    check(source.is_dir() and job.is_file(),'Supply the input folder and an order JSON')
    check(not work.exists() and source not in work.parents,'Choose a fresh work folder outside input')
    if out:
        check(all(out!=k and k not in out.parents and out not in k.parents for k in (source,work)),
              'Separate input, work and output')
        check(out not in job.parents,'Keep order outside output')
    work.mkdir(parents=True)
    started=time.monotonic()
    log=dict(version='5.0',status='started',python=platform.python_version(),dependencies='stdlib',
             random_seed=None,scripts={p.name:sha(p) for p in sorted(HERE.glob('*.py'))},steps=[])
    def mark(event):
        log['steps'].append([event,round(time.monotonic()-started,5)])
        put(work/'execution.json',log)
    try:
        mark('start')
        shutil.copyfile(job,work/'job.json')
        log['job_sha256']=sha(work/'job.json')
        order=read(work/'job.json')
        check(isinstance(order,dict) and set(order)<={'recipe','dictionary','tables','result','references'},
              'Expected recipe or dictionary and optional tables, result and references')
        check(('recipe' in order)!=('dictionary' in order),'Choose recipe OR dictionary')
        if out:
            check('tables' in order and 'result' in order,'Explicit tables and result required to publish')
        refs=order.get('references',[])
        check(isinstance(refs,list) and all(isinstance(k,str) for k in refs),'List relative evidence paths')
        refs=refs+[n for n in ('case.json','task.md') if (source/n).is_file()]
        if 'dictionary' in order:
            refs.append(order['dictionary']['dictionary'])
        snapshots={}
        for name in dict.fromkeys(refs):
            p=(source/name).resolve()
            check(not Path(name).is_absolute() and source in p.parents and p.is_file(),'Check reference path '+name)
            dest=work/'references'/str(len(snapshots))
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(p,dest)
            snapshots[name]=sha(dest)
        put(work/'inputs.json',snapshots)
        log['inputs_sha256']=sha(work/'inputs.json')
        evidence=work/'evidence'
        if 'recipe' in order:
            cfg=order['recipe']
            if isinstance(cfg,str):
                cfg=read(job.parent/cfg)
            put(work/'recipe.json',cfg)
            with contextlib.redirect_stdout(io.StringIO()):
                run(source,work/'recipe.json',evidence)
        else:
            args=order['dictionary']
            check(set(args)<={'table','dictionary','keys','metric','value','unit','rename',
                               'table_encoding','dictionary_encoding','stable_id'},'Unexpected dictionary option')
            log['coverage']=prepare(source,work/'compiled',**args)
            shutil.move(str(work/'compiled'/'evidence'),evidence)
        log['source_manifest']=sha(evidence/'hashes.json')
        mark('replayed')
        quality=qc(evidence)
        put(work/'qc.json',quality)
        plan=table_plan(order.get('tables',DEFAULT),evidence)
        put(work/'plan.json',plan)
        stage=work/'stage'
        facts=deliver(evidence,stage,plan,True)
        put(work/'facts.json',facts)
        if 'result' in order:
            result,links=build_result(order,source,stage,plan,facts,quality)
            put(stage/'result.json',result)
            put(work/'bindings.json',links)
            log['binding_count']=len(links)
        log['tables']={name:obj['rows'] for name,obj in facts.items()}
        log['review_needed']=quality['review_needed']
        log['missing_rule_references']=quality['missing_rule_references']
        reread(source,work,stage)
        log['verified']={p.relative_to(stage).as_posix():sha(p) for p in stage.rglob('*') if p.is_file()}
        mark('stage_verified')
        if out:
            publish(stage,out,source)
            reread(source,work,out)
            mark('published_and_reread')
        log['status']='published' if out else 'staged'
        mark('check_semantics_and_uncertainty')
        return log
    except Exception as err:
        log.update(status='failed',error=type(err).__name__+' '+str(err))
        mark('stop')
        raise


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job',nargs='?',type=Path)
    parser.add_argument('--input',type=Path,default=Path('/input'))
    parser.add_argument('--work',type=Path,required=True)
    parser.add_argument('--out',type=Path,help='Publish reviewed files after staging succeeds')
    parser.add_argument('--check',action='store_true',help='Read-only comparison against a previous run')
    args=parser.parse_args()
    if args.check:
        check(not args.job,'Checks use the saved job')
        verified=reread(args.input,args.work,args.out or args.work/'stage')
        print('Verified by reread:',{k:v['rows'] for k,v in verified.items()})
    else:
        check(args.job,'Specify a reviewed job.json')
        info=casework(args.input,args.job,args.work,args.out)
        print(json.dumps({k:info[k] for k in ('status','tables','coverage','binding_count','review_needed',
              'missing_rule_references') if k in info},ensure_ascii=False,indent=2))
        print('Review qc.json, evidence/review.csv and staged outputs against the work order.')
