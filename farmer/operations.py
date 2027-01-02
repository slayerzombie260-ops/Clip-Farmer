"""Queue manifest, administrator commands and independent health checks."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from . import engine as e


def restore():
    old=e.load('queue')
    if not old.get('files'):
        return
    root=Path('restore')
    subprocess.run(['gh','run','download',str(int(old['run'])),'-n',old['name'],'-D',str(root)],check=True)
    for filename in old['files']:
        path=Path(filename)
        if not re_safe(path):
            raise ValueError('Invalid queue path')
        path.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(root/path,path)


def re_safe(path):
    return len(path.parts)==3 and path.parts[0]=='clips' and '..' not in path.parts and path.suffix=='.mp4'


def pack():
    from .cloud import _prune_uploaded
    _prune_uploaded()
    now=time.time()
    ledger=e.load('upload_state')
    state=e.load('state')
    meta={}
    for creator,items in state.items():
        for item in items.values():
            for raw in item.get('paths') or item.get('clips') or []:
                path=Path(raw[0] if isinstance(raw,list) else raw)
                meta['/'.join(path.parts[-3:])]=item
    files=[]
    for path in Path('clips').glob('*/*.mp4'):
        k=path.as_posix()
        if k not in ledger.get('_drafts',{}) and (k in ledger.get('_reject',[]) or now-meta.get(k,{}).get('staged',now)>604800):
            continue
        files.append(k)
    old=e.load('queue')
    ready=e.rank([k for k in files if e.eligible(k,ledger,now)],meta,ledger,str)
    refresh=sorted(files)!=sorted(old.get('files',[])) or now-old.get('created',0)>86400*3
    if refresh:
        old=dict(run=os.environ['GITHUB_RUN_ID'],name='queue-'+os.environ['GITHUB_RUN_ATTEMPT'],created=now,files=files)
        Path('bundle').mkdir(exist_ok=True)
        Path('bundle/manifest.txt').write_text(str(len(files)))
        for k in files:
            dest=Path('bundle')/k
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(k,dest)
    old.update(checked=now,ready=[dict(path=k,title=meta.get(k,{}).get('title',''),score=meta.get(k,{}).get('score'),source=meta.get(k,{}).get('url','')) for k in ready])
    e.store('queue',old)
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:
        print('refresh='+str(refresh).lower(),file=f)


def control():
    ledger=e.load('upload_state')
    op=os.environ['OP']
    k=os.getenv('CLIP','')
    if op in ('pause','resume'):
        ledger['_paused']=op=='pause'
    elif op in ('approve','reject','retry-draft'):
        if k not in e.load('queue').get('files',[]):
            raise ValueError('Copy the full path from the dashboard')
        if op=='retry-draft':
            ledger['_drafts'][k].update(attempts=0,retry=0)
        elif k not in ledger:
            for tag in ('approve','reject'):
                entries=ledger.setdefault('_'+tag,[])
                if k in entries:
                    entries.remove(k)
                if tag==op:
                    entries.append(k)
    else:
        raise ValueError(op)
    e.store('upload_state',ledger)


def health():
    from .notifier import notify_status
    from .config import load_config
    ledger=e.load('upload_state')
    q=e.load('queue')
    if ledger.get('_paused'):
        return
    warnings=[]
    if time.time()-q.get('checked',0)>3*3600:
        warnings.append('No queue update for 3 hours')
    if len(q.get('ready',[]))<3:
        warnings.append('Fewer than three ready clips')
    if time.time()-e.epoch(ledger.get('_last_upload') or '1970-01-01')>12*3600:
        warnings.append('No upload in 12 hours')
    if any(v['attempts']>=3 for v in ledger.get('_drafts',{}).values()):
        warnings.append('TikTok draft needs review')
    if warnings:
        notify_status(load_config()['notify'],' • '.join(warnings))
        raise SystemExit(' • '.join(warnings))


if __name__=='__main__':
    {'restore':restore,'pack':pack,'control':control,'health':health}[sys.argv[1]]()
