"""Independently profile final tabular deliverables, including adapted wide outputs."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
from intake import put, read_table, load_json, decode, sha
from rules import dec


def recount(root, cfg):
    root = Path(root).resolve()
    report = {}
    for table in cfg['tables']:
        path = (root/table['path']).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError('Output file missing or outside output folder: ' + table['path'])
        if table['path'] in report:
            raise ValueError('Repeated table definition')
        headers, rows, enc = read_table(path, table)
        keys = table.get('keys', [])
        declared = keys + table.get('group_by', []) + table.get('numeric', []) + table.get('counts', [])
        if set(declared) - set(headers):
            raise ValueError('Missing columns: ' + repr(set(declared)-set(headers)))
        if 'columns' in table and headers != table['columns']:
            raise ValueError('Contract column order or names differ: ' + repr(headers))
        if 'rows' in table and len(rows) != table['rows']:
            raise ValueError('Unexpected table size: ' + str(len(rows)))
        blanks = set(table.get('blank', ['', None]))
        data = dict(rows=len(rows), sha256=sha(path), headers=headers, encoding=enc)
        if keys:
            groups = defaultdict(list)
            bad = []
            for i, row in rows:
                key = tuple(row.get(k) for k in keys)
                if any(v in blanks for v in key):
                    bad.append(i)
                groups[key].append(i)
            repeats = [v for v in groups.values() if len(v)>1]
            data.update(key_fields=keys, distinct_keys=len(groups), excess_rows=len(rows)-len(groups),
                        duplicate_groups=len(repeats), duplicate_examples=repeats[:10],
                        incomplete_keys=len(bad), incomplete_examples=bad[:10])
            if table.get('unique') and (bad or repeats):
                raise ValueError('Key check failed: ' + repr(data))
        def profile(sub):
            results = {}
            for h in headers:
                cells = [r.get(h) for r in sub]
                vals = [v for v in cells if v not in blanks]
                field = dict(blank=len(sub)-len(vals), populated=len(vals), absent=sum(h not in r for r in sub))
                if h in table.get('counts', []):
                    field['counts'] = dict(sorted(Counter(str(v) for v in vals).items()))
                if h in table.get('numeric', []):
                    numbers = [dec(v) for v in vals]
                    field['zero'] = numbers.count(0)
                    if numbers:
                        field.update(min=str(min(numbers)),max=str(max(numbers)))
                results[h] = field
            return results
        data['fields'] = profile([r for i,r in rows])
        by = table.get('group_by', [])
        if by:
            sets = defaultdict(list)
            for _, row in rows:
                sets[tuple(row.get(k) for k in by)].append(row)
            data['groups'] = [dict(group=dict(zip(by,key)),rows=len(sub),fields=profile(sub)) for key,sub in sets.items()]
        report[table['path']] = data
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('/app/output'))
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    report = recount(args.root, load_json(decode(args.plan)[0]))
    put(args.out, report)
    for k,v in report.items():
        print(k, v['rows'], 'rows', v.get('excess_rows','-'), 'excess', v.get('incomplete_keys','-'), 'incomplete keys')
