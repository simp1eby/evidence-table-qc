"""Preserve null groups and distinguish source-cell counts from entity counts."""
import json
from collections import Counter, defaultdict
from intake import save_csv, put
from rules import compact, dec, selection_key

COLUMNS=['group','key','metric','value','unit','state','operator','limit','center','spread','lower','upper','selected_uid',
         'members','uids','flags','rule_ref']
REVIEW=['uid','source','record','field','key','metric','raw','raw_unit','raw_annotation',
        'state','reason','action','flags','group','duplicate_of','rule_ref']


def collapse(rows, rule):
    first=min(rows,key=lambda r:selection_key(r,rule))
    selected=[r for r in rows if r['action']=='keep']
    if len(selected)>1:
        raise ValueError('Nonunique choice: '+first['group'])
    result={k:first[k] for k in ['group','key','metric']}
    result.update({'key.'+k:v for k,v in json.loads(first['key']).items()})
    result.update(value='', unit=first['target'], operator='', limit='', selected_uid='',
                  center='', spread='', lower='', upper='',
                  members=len(rows),uids=compact([r['uid'] for r in rows]),
                  flags=compact(sorted({f for r in rows for f in json.loads(r['flags'])})),
                  rule_ref=rule.get('basis',''))
    states={r['state'] for r in rows}
    if selected:
        r=selected[0]
        result.update(state='valid',value=r['value'],selected_uid=r['uid'])
    elif any(r['action']=='limit_conflict' for r in rows):
        result['state']='limit_conflict'
    elif any(r['action']=='conflict' for r in rows):
        result['state']='conflict'
    elif len(states)==1 and states <= {'interval','plusminus'}:
        fields=('lower','upper') if first['state']=='interval' else ('center','spread')
        if not all(r[k] for r in rows for k in fields):
            result['state']='review'
        elif len({tuple(dec(r[k]) for k in fields) for r in rows}) == 1:
            result.update({k:first[k] for k in fields},state=first['state'])
        else:
            result['state']='compound_conflict'
    elif states=={'censored'} and all(r['limit'] and r['operator'] for r in rows):
        limits={(r['operator'],dec(r['limit'])) for r in rows}
        if len(limits)==1:
            result.update(state='censored',operator=first['operator'],limit=first['limit'])
        else:
            result['state']='limit_conflict'
    elif len(states)==1 and 'valid' not in states:
        result['state']=first['state']
    else:
        result['state']='mixed_review'
    return result


def assemble_views(audit, cfg):
    by_group=defaultdict(list)
    by_metric=defaultdict(list)
    exceptions=[]
    for row in audit:
        if row['group']:
            by_group[row['group']].append(row)
        by_metric[row['metric']].append(row)
        if row['action']!='keep' or json.loads(row['flags']):
            item={k:row[k] for k in REVIEW if k!='rule_ref'}
            item['rule_ref']=cfg['metrics'].get(row['metric'],{}).get('basis','')
            exceptions.append(item)
    groups=[collapse(rows,cfg['metrics'].get(rows[0]['metric'],{}))
            for _,rows in sorted(by_group.items())]
    dims=sorted('key.'+k for k in json.loads(audit[0]['key']))
    units=defaultdict(list)
    for group in groups:
        units[group['metric']].append(group)
    counts={}
    for metric,rows in sorted(by_metric.items()):
        points=units[metric]
        orphans=[r for r in rows if not r['group']]
        if sum(r['members'] for r in points)+len(orphans)!=len(rows):
            raise ValueError('Conservation failure: '+metric)
        if sum(r['action']=='keep' for r in rows)!=sum(r['state']=='valid' for r in points):
            raise ValueError('Selection mismatch: '+metric)
        examples=defaultdict(list)
        for r in rows:
            for label in [r['reason'],r['action']]+json.loads(r['flags']):
                if len(examples[label])<3:
                    examples[label].append(r['uid'])
        counts[metric]=dict(
            input_cells=len(rows),incomplete_keys=len(orphans),observed_groups=len(points),
            group_states=dict(Counter(x['state'] for x in points)),
            group_blank_values=sum(not x['value'] for x in points),
            repeated_groups=sum(x['members']>1 for x in points),
            excess_cells=sum(x['members']-1 for x in points),
            source_states=dict(Counter(r['state'] for r in rows)),
            source_actions=dict(Counter(r['action'] for r in rows)),
            raw_units=dict(Counter(r['raw_unit'] for r in rows)),
            reasons=dict(Counter(r['reason'] for r in rows)),examples=dict(examples),
            rule_ref=cfg['metrics'].get(metric,{}).get('basis',''))
    impact=dict(input_cells=len(audit),observed_groups=len(groups),
        keep=sum(g['state']=='valid' for g in groups),
        incomplete_keys=sum(not r['group'] for r in audit),metrics=counts)
    return dims,groups,exceptions,impact


def build_views(out,audit,cfg):
    dims,groups,exceptions,impact=assemble_views(audit,cfg)
    save_csv(out/'groups.csv',groups,dims+COLUMNS)
    save_csv(out/'review.csv',exceptions,REVIEW)
    put(out/'impact.json',impact)
