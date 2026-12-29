"""Publish a small static directory under a separate origin per family workspace."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

FAMILY=Path('/var/lib/yagpt/work/family')
SITES=Path('/var/www/yagpt-sites')
DOMAIN=Path('/etc/yagpt-sites.domain')
EXT={'.html','.css','.js','.mjs','.json','.png','.jpg','.jpeg','.gif','.webp','.svg','.ico','.woff','.woff2','.txt','.avif','.wasm','.pdf'}


def publish(space):
    if not re.fullmatch('[a-f0-9]{32}',space):raise ValueError('workspace')
    domain=DOMAIN.read_text().strip()
    if not re.fullmatch(r'[a-z0-9.-]+',domain):raise ValueError('domain')
    source=FAMILY/space/'public'
    if source.resolve()!=source or not (source/'index.html').is_file():raise ValueError('no public/index.html')
    slug=hashlib.sha256(('site:'+space).encode()).hexdigest()[:20]
    folder=SITES/slug
    folder.mkdir(exist_ok=True,mode=0o755)
    folder.chmod(0o755)
    stage=Path(tempfile.mkdtemp(dir=folder))
    try:
        count=total=0
        for p in source.rglob('*'):
            count+=1
            rel=p.relative_to(source)
            if count>300 or len(rel.parts)>10 or any(s.startswith('.') for s in rel.parts):
                raise ValueError('hidden or too many files')
            if p.is_symlink() or p.resolve()!=p:raise ValueError('link')
            dest=stage/rel
            if p.is_dir():
                dest.mkdir(exist_ok=True)
                dest.chmod(0o755)
                continue
            st=p.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or p.suffix.lower() not in EXT:
                raise ValueError('file type')
            total+=st.st_size
            if total>16*1024*1024:raise ValueError('site size')
            with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
                data=f.read(st.st_size+1)
            if len(data)!=st.st_size:raise ValueError('modified')
            dest.write_bytes(data)
            dest.chmod(0o644)
        stage.chmod(0o755)
        current=folder/'live'
        old=current.resolve() if current.is_symlink() else None
        link=folder/(stage.name+'.link')
        link.symlink_to(stage.name)
        link.replace(current)
    except Exception:
        shutil.rmtree(stage,ignore_errors=True)
        raise
    if old and old.parent==folder and old.name.startswith('tmp') and old!=stage:
        shutil.rmtree(old,ignore_errors=True)
    return 'Статический сайт опубликован: http://'+slug+'.'+domain+'/'
