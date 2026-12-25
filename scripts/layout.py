"""Rebuild source-grain or key-grain tables from an already verified evidence directory."""
import csv
import json
from collections import defaultdict, Counter
from intake import read_table, load_json
from flow import check, csv_rows, FIELDS
from views import COLUMNS


def records(work,spec):
    """One row per source record, or one row per designated source cell."""
    cfg=load_json((work/'recipe.json').read_text(encoding='utf8'))
    meta=load_json((work/'sources.json').read_text(encoding='utf8'))
    matches=[(a,m) for a,m in zip(cfg['sources'],meta) if a['id']==spec.get('source_id')]
    check(len(matches)==1,'Select one source_id for records or cells')
    source,entry=matches[0]
    headers,rows,_=read_table(work/entry['snapshot'],source)
    dims=source.get('keys',cfg.get('keys'))
    audit={r['uid']:r for r in csv_rows(work/'audit.csv') if r['source']==source['id']}
    cells=spec['source']=='cells'
    groups={r['group']:r for r in csv_rows(work/'groups.csv')}
    n=len(source['measures'])
    prefixes=['cell.'] if cells else [f'm{j}.' for j in range(1,n+1)]
    extra=['kept','group_state','rule_ref']
    fields=['source','record']+['input.'+h for h in headers]+['key.'+k for k in dims]
    fields.extend(prefix+k for prefix in prefixes for k in FIELDS+extra)
    result=[]
    for i,row in rows:
        base={'source':source['id'],'record':str(i)}
        base.update({'input.'+h:('' if row.get(h) is None else str(row[h])) for h in headers})
        for j in range(1,n+1):
            uid=f"{source['id']}:{i}:{j}"
            r=audit.pop(uid)
            check(r['field']==source['measures'][j-1]['value'],'Measure displaced: '+uid)
            dest=dict(base) if cells else base
            dest.update({'key.'+k:v for k,v in json.loads(r['key']).items()})
            detail=dict(r)
            detail['kept']=r['value'] if r['action']=='keep' else ''
            detail['group_state']=groups[r['group']]['state'] if r['group'] else 'key_review'
            detail['rule_ref']=cfg['metrics'].get(r['metric'],{}).get('basis','')
            prefix='cell.' if cells else f'm{j}.'
            dest.update({prefix+k:str(val) for k,val in detail.items()})
            if cells:
                result.append(dest)
        if not cells:
            result.append(base)
    check(not audit and len(result)==len(rows)*(n if cells else 1),'Record reconciliation failed')
    return fields,result


def matrix(work,spec):
    """Pivot complete natural keys without ever expanding the dimension cross product."""
    names=spec.get('metrics')
    check(isinstance(names,dict) and names and len(set(names.values()))==len(names),
          'Provide one distinct alias per metric in metrics')
    check(all(isinstance(v,str) and v and '.' not in v and v!='key' for v in names.values()),
          'Choose simple metric aliases without dots or reserved key')
    cfg=load_json((work/'recipe.json').read_text(encoding='utf8'))
    check(set(names)<=set(cfg['metrics']),'Unrecognized metric in matrix')
    dims=sorted(cfg['sources'][0].get('keys',cfg.get('keys')))
    subset=[k for k in COLUMNS if k not in ('key','metric')]
    fields=['key.'+k for k in dims]
    fields.extend(alias+'.'+k for alias in names.values() for k in subset)
    indexed=defaultdict(dict)
    for row in csv_rows(work/'groups.csv'):
        name=row['metric']
        check(name in names,'Unmapped metric in matrix: '+name)
        check(name not in indexed[row['key']],'Duplicate group in pivot')
        indexed[row['key']][name]=row
    result=[]
    for key,by_metric in sorted(indexed.items()):
        out={'key.'+k:v for k,v in json.loads(key).items()}
        for name,alias in names.items():
            obs=by_metric.get(name)
            if obs is None:
                obs=dict.fromkeys(subset,'')
                obs.update(state='not_observed',members='0',uids='[]',flags='[]')
            out.update({alias+'.'+k:obs[k] for k in subset})
        result.append(out)
    return fields,result



def metric_quality(work):
    """One metric per row. Source cells, observed keys and kept points have separate denominators."""
    columns=['metric','rule_ref','source_cells','missing','not_measured','not_detected','censored',
             'interval','plusminus','invalid','review','other_state','valid_candidates','zero_candidates','converted',
             'soft_range','iqr_review','unkeyed','groups','repeated_groups','excess_cells',
             'conflict_groups','limit_conflicts','compound_conflicts','mixed_reviews','no_point_groups','kept','kept_zeros']
    audit=defaultdict(list)
    groups=defaultdict(list)
    for r in csv_rows(work/'audit.csv'):
        audit[r['metric']].append(r)
    for g in csv_rows(work/'groups.csv'):
        groups[g['metric']].append(g)
    cfg=load_json((work/'recipe.json').read_text(encoding='utf8'))
    result=[]
    for name, rows in sorted(audit.items()):
        states=Counter(r['state'] for r in rows)
        flags=Counter(flag for r in rows for flag in json.loads(r['flags']))
        kept=[r for r in rows if r['action']=='keep']
        points=groups[name]
        counts={k:states[k] for k in ('missing','not_measured','not_detected','censored','interval','plusminus','invalid','review')}
        counts['other_state']=len(rows)-states['valid']-sum(counts.values())
        counts.update(source_cells=len(rows),valid_candidates=states['valid'],zero_candidates=flags['true_zero'],
            converted=flags['converted'],soft_range=flags['soft_range'],iqr_review=flags['iqr_review'],
            unkeyed=sum(not r['group'] for r in rows),groups=len(points),
            repeated_groups=sum(int(g['members'])>1 for g in points),
            excess_cells=sum(int(g['members'])-1 for g in points),
            conflict_groups=sum(g['state']=='conflict' for g in points),
            limit_conflicts=sum(g['state']=='limit_conflict' for g in points),
            compound_conflicts=sum(g['state']=='compound_conflict' for g in points),
            mixed_reviews=sum(g['state']=='mixed_review' for g in points),
            no_point_groups=sum(g['value']=='' for g in points),kept=len(kept),
            kept_zeros=sum('true_zero' in json.loads(r['flags']) for r in kept))
        check(counts['groups']+counts['excess_cells']+counts['unkeyed']==counts['source_cells'],
              'Group reconciliation failed: '+name)
        check(counts['kept']+counts['no_point_groups']==counts['groups'],'Point count mismatch: '+name)
        result.append(dict(metric=name,rule_ref=cfg['metrics'].get(name,{}).get('basis',''),
                           **{k:str(v) for k,v in counts.items()}))
    return columns,result


def layout(work,spec):
    if spec['source']=='quality':
        return metric_quality(work)
    if spec['source'] in ('records','cells'):
        return records(work,spec)
    if spec['source']=='matrix':
        return matrix(work,spec)
    with (work/spec['source']).open(encoding='utf-8',newline='') as inp:
        source=csv.DictReader(inp)
        return source.fieldnames or [],list(source)
