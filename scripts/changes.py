"""Diff verified runs of the same source records. Never align changed files by position."""
import argparse
from pathlib import Path
from collections import Counter
from flow import verify, csv_rows, check
from intake import save_csv, load_json
from rules import compact

# Exclude the group ordinal. An earlier unrelated split can renumber later groups.
FIELDS=('key','metric','state','reason','parsed','used_unit','factor','offset','candidate',
        'value','target','operator','limit','center','spread','lower','upper','action','duplicate_of','flags')
IDENTITY=('source','record','field','raw_key','raw_metric','raw','raw_unit','raw_annotation')


def index(folder):
    verify(folder,False)
    meta=load_json((folder/'sources.json').read_text(encoding='utf8'))
    fingerprint={r['source']:(r['sha256'],r['path']) for r in meta}
    data={r['uid']:r for r in csv_rows(folder/'audit.csv')}
    return fingerprint,data


def changes(before, after):
    f,a=index(before)
    g,b=index(after)
    check(f==g and a.keys()==b.keys(),'Inputs differ: use a stable source identifier and an explicit join')
    result=[]
    for uid,r in a.items():
        s=b[uid]
        check(all(r[k]==s[k] for k in IDENTITY),'Different source interpretation: '+uid)
        fields=[k for k in FIELDS if r[k]!=s[k]]
        if not fields:
            continue
        # These classes describe which fields differ. They do not infer causality.
        local=any(k not in ('flags','action','duplicate_of') for k in fields)
        kind='interpretation' if local else ('selection' if 'action' in fields or 'duplicate_of' in fields else 'flags')
        result.append(dict(uid=uid,kind=kind,metric=s['metric'],record=s['record'],field=s['field'],
                           columns=compact(fields),before=compact({k:r[k] for k in fields}),
                           after=compact({k:s[k] for k in fields})))
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('before',type=Path)
    p.add_argument('after',type=Path)
    p.add_argument('--out',type=Path,required=True)
    args=p.parse_args()
    check(not args.out.exists() and not any(d.resolve() in args.out.resolve().parents for d in
          (args.before,args.after)),'Choose a new file outside both runs')
    diff=changes(args.before,args.after)
    save_csv(args.out,diff,['uid','kind','metric','record','field','columns','before','after'])
    print('Changed cells',len(diff),dict(Counter(r['kind'] for r in diff)))
