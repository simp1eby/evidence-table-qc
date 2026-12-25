"""Local paired process-time check. Same cleaning algorithm and rules, no model calls."""
from pathlib import Path
import tempfile
import subprocess
import statistics
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
INPUT=ROOT/'examples/panels'
SCRIPTS=ROOT/'scripts'


def trial(root,combined):
    work=root/'work'
    out=root/'out'
    run=work/'evidence'
    if combined:
        commands=[['execute.py','--input',INPUT,'--config',INPUT,'--work',work,'--out',out,'--template']]
    else:
        args=['deliver.py','--run',run,'--root',out,'--plan',INPUT/'plan.json']
        commands=[
            ['flow.py','run','--input',INPUT,'--recipe',INPUT/'recipe.json','--out',run],
            args+['--write','--template',INPUT/'template.json','--draft',work/'draft.json','--facts',work/'facts.json'],
            args+['--result',work/'draft.json','--facts',work/'checked.json']]
    start=time.perf_counter()
    for script,*args in commands:
        subprocess.run([sys.executable,'-B',SCRIPTS/script,*args],check=True,stdout=subprocess.DEVNULL)
    elapsed=time.perf_counter()-start
    files={p.name:p.read_bytes() for p in out.iterdir()}
    for name in ('facts.json','draft.json'):
        files[name]=(work/name).read_bytes()
    if len(files)!=6 or (not combined and files['facts.json']!=(work/'checked.json').read_bytes()):
        raise ValueError('Different scope or result')
    return elapsed,files


def main():
    times={True:[],False:[]}
    original=None
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(6):
            for mode in ([True,False] if i%2==0 else [False,True]):
                duration,files=trial(Path(tmp)/f'pair-{i}-{mode}',mode)
                if original is None:
                    original=files
                if original!=files:
                    raise ValueError('Changed output')
                times[mode].append(duration)
    print('Python',sys.version.split()[0], '6 alternating pairs, 4 tables + facts + draft identical')
    for mode in (False,True):
        print('combined' if mode else 'separate','median seconds',round(statistics.median(times[mode]),4),
              'observations',[round(v,4) for v in times[mode]])


if __name__=='__main__':
    main()
