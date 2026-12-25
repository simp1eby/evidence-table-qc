"""One-pass run from a reviewed work order. Keep all working records outside final output."""
import argparse
import json
import platform
from pathlib import Path
import time
from intake import put,load_json,decode,sha
from flow import check,run
from deliver import deliver,fill_draft

HERE=Path(__file__).resolve().parent


def execute(root,config,work,out,use_template=False):
    root,config,work,out=[Path(x).resolve() for x in (root,config,work,out)]
    check(root.is_dir() and config.is_dir(),'Input and configuration directories are required')
    check(not work.exists(),'Use a new working directory')
    check(not out.exists() or out.is_dir(),'Output must be a directory')
    check(out!=root and root not in out.parents and out not in root.parents,
          'Separate input from output')
    check(work!=out and work not in out.parents and out not in work.parents,
          'Separate work from output')
    check(work!=root and root not in work.parents,'Keep work outside the original materials')
    work.mkdir(parents=True)
    start=time.monotonic()
    log=dict(status='started',version='5.0',python=platform.python_version(),
             dependencies='Python standard library',randomness='none',
             scripts={s.name:sha(s) for s in sorted(HERE.glob('*.py'))},
             config={},events=[])
    def event(stage):
        log['events'].append(dict(stage=stage,elapsed_seconds=round(time.monotonic()-start,5)))
        put(work/'execution.json',log)
    try:
        event('start')
        for k in ['recipe.json','plan.json']+(['template.json'] if use_template else []):
            p=config/k
            data=p.read_bytes()
            snapshot=work/k
            snapshot.write_bytes(data)
            log['config'][k]=sha(snapshot)
        plan=load_json(decode(work/'plan.json')[0])
        event('configuration_saved')
        evidence=work/'evidence'
        stats=run(root,work/'recipe.json',evidence)
        log['verified_inputs']=load_json((evidence/'sources.json').read_text(encoding='utf8'))
        log['evidence_digest']=sha(evidence/'hashes.json')
        log['source_counts']=stats['total']
        event('source_replayed')
        facts=deliver(evidence,out,plan,True)
        put(work/'facts.json',facts)
        log['tables']={k:{'rows':v['rows'],'sha256':v['sha256']} for k,v in facts.items()}
        event('files_reread')
        if use_template:
            draft=work/'draft.json'
            fill_draft(plan,facts,work/'template.json',draft)
            check(deliver(evidence,out,plan,result=draft)==facts,'Result changed between checks')
            log['numeric_claims_checked']=len(plan['claims'])
            log['draft_sha256']=sha(draft)
            event('draft_verified')
        log['status']='tables_verified'
        event('review_final_contract_manually')
    except Exception as err:
        log.update(status='failed',error_type=type(err).__name__,error=str(err))
        event('stop')
        raise
    return log


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for k in ('input','config','work','out'):
        ap.add_argument('--'+k,type=Path,required=True)
    ap.add_argument('--template',action='store_true',help='Use template.json for a working draft')
    a=ap.parse_args()
    log=execute(a.input,a.config,a.work,a.out,a.template)
    print(json.dumps(log['tables'],ensure_ascii=False,indent=2))
    print('Saved facts and execution log. Check the final output contract and complete result.json.')
