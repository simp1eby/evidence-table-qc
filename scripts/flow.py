"""CLI for evidence-preserving table cleaning. Run with python3 -B."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys
from intake import sha, put, save_csv, decode, read_table, load_json, inspect, contract
from rules import expand, resolve, diagnose, neighbors, compact, dec, registry, clean, BOUNDS

KEEP = ['uid', 'key', 'metric', 'value', 'target', 'flags', 'source', 'record', 'field', 'group']
FIELDS = ['uid','source','record','field','raw_key','key','raw_metric','metric','raw','raw_unit','raw_annotation',
          'priority','group','action','duplicate_of','state','reason','target','value','operator','limit',
          'candidate','factor','offset','used_unit','flags','parsed','stable_id','fingerprint',
          'center','spread','lower','upper']
NEAR = ['field','metric','block','left','right','key_a','key_b']


def check(condition, message):
    if not condition:
        raise ValueError(message)


def csv_rows(path):
    with path.open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def validate(cfg):
    check(cfg.get('sources') and cfg.get('metrics'), 'Define sources and metrics')
    ids = set()
    seen = None
    for s in cfg['sources']:
        dec(s.get('priority',0))
        if 'stable_id' in s:
            check(isinstance(s['stable_id'],str) and s['stable_id'].strip(),'Invalid stable_id column')
        check(isinstance(s['id'], str) and s['id'] and s['id'] not in ids, 'Each source needs a unique string id')
        ids.add(s['id'])
        dims = set(s.get('keys', cfg.get('keys', {})))
        check(seen is None or seen == dims, 'Canonical key dimensions differ by source')
        seen = dims
        for m in s['measures']:
            check(('metric' in m) != ('metric_col' in m), 'Set metric OR metric_col')
            check(not ('fixed_unit' in m and 'unit' in m), 'Set fixed_unit OR unit')
    check(set(cfg.get('normalize', {})) <= seen and set(cfg.get('fuzzy_fields', [])) <= seen, 'Unknown key dimension')
    for name, spec in cfg['metrics'].items():
        for flag in ('scale_only','require_limits'):
            check(type(spec.get(flag,False)) is bool and not (spec.get(flag) and spec.get('kind')=='category'),
                  'Expected numeric boolean rule: '+flag)
        placeholders=spec.get('unit_placeholders',[])
        check(isinstance(placeholders,list) and all(isinstance(v,str) and clean(v) for v in placeholders),
              'List explicit, nonempty unit placeholders')
        if 'by_stat' in spec:
            branch=spec['by_stat']
            check(spec.get('kind')!='category' and set(branch)=={'key','rules'} and branch['key'] in seen,
                  'by_stat requires a numeric metric and a dimension of the complete key')
            check(not any(k in spec for k in BOUNDS) and not spec.get('scale_only'),
                  'Specify ranges and scale_only inside each statistic rule')
            check(isinstance(branch['rules'],dict) and branch['rules'],'Define a closed set of statistics')
            if spec.get('iqr'):
                check(branch['key'] in spec['iqr']['by'],'Cannot pool statistics for IQR')
            for label,local in branch['rules'].items():
                check(label and clean(label)==label and isinstance(local,dict)
                      and set(local)<=set(BOUNDS)|{'scale_only','compound'},'Invalid statistic rule')
                metric=dict(spec,**local)
                del metric['by_stat']
                validate(dict(cfg,metrics={name:metric}))
        check(spec.get('tie_break','stable') in ('stable','first'),'Unknown tie break')
        kinds = spec.get('compound',[])
        check(isinstance(kinds,list) and all(k in ('plusminus','interval') for k in kinds)
              and not (kinds and spec.get('kind')=='category'),'Invalid compound rule')
        check(spec.get('mixed', cfg.get('mixed', 'review')) in ('review', 'keep_valid'), 'Unknown mixed policy')
        check(spec.get('kind', 'number') in ('number', 'category'), 'Unknown metric kind')
        check(dec(spec.get('tolerance', '0')) >= 0, 'Negative tolerance')
        for lo in ('gt','min'):
            for hi in ('lt','max'):
                if lo in spec and hi in spec:
                    a,b=dec(spec[lo]),dec(spec[hi])
                    check(a<b or (a==b and lo=='min' and hi=='max'), 'Contradictory bounds: '+name)
        codebook={}
        for code,meaning in spec.get('numeric_tokens',{}).items():
            n=dec(code)
            check(codebook.setdefault(n,meaning)==meaning, 'Conflicting numeric codes: '+name)
        if spec.get('kind') == 'category':
            codes={}
            for key,value in spec['codes'].items():
                check(codes.setdefault(clean(key),str(value))==str(value), 'Conflicting category codes: '+name)
            check(not codebook and not spec.get('unit_numeric_tokens'), 'Numeric sentinel in category: '+name)
            check(all(v is not None and str(v) for v in spec['codes'].values()), 'Invalid category')
        else:
            table = registry(spec)
            check(not set(map(clean,placeholders)).intersection(table),'Placeholder is a registered unit')
            by_unit = {}
            for unit,codes in spec.get('unit_numeric_tokens',{}).items():
                key=clean(unit)
                check(key in table and key not in by_unit,'Unknown or repeated sentinel unit')
                by_unit[key]=dict(codebook)
                for code,meaning in codes.items():
                    check(meaning and meaning!='valid' and by_unit[key].setdefault(dec(code),meaning)==meaning,
                          'Conflicting unit-specific code: '+name)
        if spec.get('iqr'):
            check(set(spec['iqr']['by']) <= seen, 'Unknown stratum')
    for item in [cfg] + list(cfg['metrics'].values()):
        for field in ('tokens','annotations','numeric_tokens'):
            aliases={}
            for key,state in item.get(field,{}).items():
                check(isinstance(state,str) and state.strip() and state!='valid', 'Reserved state')
                check(aliases.setdefault(clean(key),state)==state,'Contradictory normalized alias: '+key)


def summary(audit, kept):
    counts = defaultdict(list)
    for r in audit:
        counts[r['metric']].append(r)
    def stats(rows):
        values = [r for r in rows if r['action'] == 'keep']
        missing = sum(r['state'] == 'missing' for r in rows)
        return dict(cells=len(rows), kept=len(values), other=len(rows)-len(values),
                    missing_count=missing, missing_denominator=len(rows),
                    missing_fraction=round(missing / len(rows), 8) if rows else None,
                    distinct_groups=len({r['group'] for r in rows if r['group']}),
                    conflict_groups=len({r['group'] for r in rows if r['action']=='conflict'}),
                    states=dict(sorted(Counter(r['state'] for r in rows).items())),
                    actions=dict(sorted(Counter(r['action'] for r in rows).items())),
                    flags=dict(sorted(Counter(f for r in rows for f in json.loads(r['flags'])).items())),
                    kept_true_zero=sum('true_zero' in json.loads(r['flags']) for r in values))
    report = dict(total=stats(audit), metrics={k:stats(v) for k,v in sorted(counts.items())})
    check(report['total']['kept'] == len(kept), 'Clean total mismatch')
    return report


def verify(out, verbose=True):
    """Recompute from saved products, compare them, replay source coverage and check hashes."""
    out = Path(out)
    meta = load_json((out/'sources.json').read_text(encoding='utf-8'))
    cfg = load_json((out/'recipe.json').read_text(encoding='utf-8'))
    audit = csv_rows(out/'audit.csv')
    kept = csv_rows(out/'clean.csv')
    held = csv_rows(out/'held.csv')
    by_uid = {r['uid']: r for r in audit}
    check(len(by_uid) == len(audit), 'Duplicate uid')
    expected = {}
    check(len(meta)==len(cfg['sources']), 'Source inventory mismatch')
    replay=[]
    for entry, source in zip(meta, cfg['sources']):
        path = (out/entry['snapshot']).resolve()
        check(out.resolve() in path.parents and entry['source']==source['id'], 'Unmatched source')
        check(sha(path) == entry['sha256'], 'Snapshot changed')
        headers, records, encoding = read_table(path, source)
        check(len(records) == entry['rows'], 'Source count mismatch')
        replay.extend(expand(cfg,source,headers,records))
        for i, record in records:
            for j, m in enumerate(source['measures'], 1):
                value = record.get(m['value'])
                uid = f"{source['id']}:{i}:{j}"
                expected[uid] = '' if value is None else str(value)
    check(set(expected) == set(by_uid), 'Missing or excess cells')
    check(all(r['raw'] == expected[u] for u,r in by_uid.items()), 'Original value mismatch')
    check([{k:r[k] for k in KEEP} for r in audit if r['action']=='keep'] == kept, 'Clean differs from audit')
    check([r for r in audit if r['action']!='keep'] == held, 'Held differs from audit')
    check(len({(r['key'],r['metric']) for r in kept}) == len(kept), 'Nonunique output key')
    for r in audit:
        if r['state'] != 'valid':
            check(not r['value'] and r['action'] != 'keep', 'Invalid point estimate')
        elif cfg['metrics'][r['metric']].get('kind') != 'category':
            factor, offset = dec(r['factor']), dec(r['offset'])
            check(dec(r['value']) - offset == dec(r['parsed']) * factor, 'Unit roundtrip failed')
        if r['operator'] and r['limit']:
            check(dec(r['limit'])-dec(r['offset'])==dec(r['parsed'])*dec(r['factor']),'Bound roundtrip')
        if r['reason']=='documented_compound':
            x,y = map(dec,load_json(r['parsed']))
            f,b = dec(r['factor']),dec(r['offset'])
            if r['state']=='interval':
                check(x<=y and dec(r['lower'])-b==x*f and dec(r['upper'])-b==y*f,'Interval roundtrip')
            else:
                check(y>=0 and dec(r['center'])-b==x*f and dec(r['spread'])==y*f,'Uncertainty roundtrip')
        if r['action'] == 'keep':
            check(r['value'] and r['state']=='valid' and r['group'], 'Bad retained value')
        if r['duplicate_of']:
            other = by_uid[r['duplicate_of']]
            check(other['group'] == r['group'] and other['action']=='keep', 'Bad duplicate link')
    validate(cfg)
    resolve(replay,cfg)
    diagnose(replay,cfg)
    for row in replay:
        row['flags']=compact(row['flags'])
        expected_row={k:'' if row[k] is None else str(row[k]) for k in FIELDS}
        check(expected_row==by_uid[row['uid']], 'Replay mismatch for '+row['uid'])
    from views import assemble_views
    dims,groups,review,impact=assemble_views(audit,cfg)
    for filename, rows in [('groups.csv',groups),('review.csv',review)]:
        expected_view=[{k:'' if v is None else str(v) for k,v in r.items()} for r in rows]
        check(csv_rows(out/filename)==expected_view, 'Incorrect derived view: '+filename)
    check(load_json((out/'impact.json').read_text(encoding='utf-8'))==impact,'Impact counts mismatch')
    report = summary(audit, kept)
    check(report == load_json((out/'quality.json').read_text(encoding='utf-8')), 'Quality mismatch')
    hashes = load_json((out/'hashes.json').read_text(encoding='utf-8'))
    required={'audit.csv','clean.csv','held.csv','near.csv','sources.json','recipe.json','diagnostics.json','quality.json','groups.csv','review.csv','impact.json'}
    required.update(entry['snapshot'] for entry in meta)
    check(set(hashes)==required and all(sha(out/k)==v for k,v in hashes.items()), 'File digest mismatch')
    if verbose:
        print('Verified snapshots, raw coverage, actions, uniqueness, conversion, metrics and digests.')
        print(compact(report['total']))
    return report


def run(root, recipe, out):
    root, out, recipe = Path(root).resolve(), Path(out).resolve(), Path(recipe)
    cfg = load_json(decode(recipe)[0])
    validate(cfg)
    check(not out.exists() or not any(out.iterdir()), 'Please select an empty run directory')
    rawdir = out/'raw'
    rawdir.mkdir(parents=True)
    put(out/'recipe.json', cfg)
    sources, audit = [], []
    for idx, source in enumerate(cfg['sources']):
        src = (root/source['path']).resolve()
        check(root in src.parents and src.is_file(), 'Source must lie under the selected input root')
        snap = rawdir/(str(idx) + src.suffix.lower())
        snap.write_bytes(src.read_bytes())
        headers, rows, encoding = read_table(snap, source)
        sources.append(dict(source=source['id'], path=source['path'], snapshot=snap.relative_to(out).as_posix(),
                            sha256=sha(snap), encoding=encoding, rows=len(rows), headers=headers))
        audit.extend(expand(cfg, source, headers, rows))
    check(audit, 'No observed cells')
    resolve(audit, cfg)
    diagnostic = diagnose(audit, cfg)
    near = neighbors(audit, cfg)
    check(len(set(r['uid'] for r in audit)) == len(audit), 'Duplicate record id')
    for row in audit:
        row['flags'] = compact(row['flags'])
    put(out/'sources.json', sources)
    save_csv(out/'audit.csv', audit, FIELDS)
    save_csv(out/'clean.csv', [{k:r[k] for k in KEEP} for r in audit if r['action']=='keep'], KEEP)
    save_csv(out/'held.csv', [r for r in audit if r['action']!='keep'], FIELDS)
    save_csv(out/'near.csv', near, NEAR)
    put(out/'diagnostics.json', diagnostic)
    saved = csv_rows(out/'audit.csv')
    report = summary(saved, csv_rows(out/'clean.csv'))
    put(out/'quality.json', report)
    from views import build_views
    build_views(out,saved,cfg)
    put(out/'hashes.json', {p.relative_to(out).as_posix():sha(p) for p in sorted(out.rglob('*')) if p.is_file()})
    return verify(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    for name in ['inspect','seed','contract','run','verify']:
        p = sub.add_parser(name)
        if name != 'verify':
            p.add_argument('--input', type=Path, default=Path('/input'))
        if name in ['seed','contract']:
            p.add_argument('--result', type=Path, default=Path('/app/output/result.json'))
        else:
            p.add_argument('--out', type=Path, required=True)
        if name == 'run':
            p.add_argument('--recipe', type=Path, required=True)
    args = parser.parse_args()
    if args.action == 'inspect':
        inspect(args.input, args.out)
    elif args.action in ['seed','contract']:
        contract(args.input, args.result, args.action=='seed')
    elif args.action == 'run':
        run(args.input, args.recipe, args.out)
    else:
        verify(args.out)


if __name__ == '__main__':
    main()
