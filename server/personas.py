"""Hot-loaded, versioned personal agents; no changes to system services."""
from pathlib import Path
import json
import re
import time
from urllib.parse import urlsplit

ROOT=Path('/var/lib/yagpt/work/dialog/agents')
NAME=re.compile(r'[а-яёa-z][а-яёa-z0-9_-]{1,34}')
RESERVED={'новый','марвин','джарвис','алиса','jarvis','marvin','alice'}


def validate(obj):
    name=obj['name'].strip().casefold()
    if not NAME.fullmatch(name) or name in RESERVED:raise ValueError('name')
    if not isinstance(obj['purpose'],str) or not 1<=len(obj['purpose'].strip())<=2400:raise ValueError('purpose')
    sites=obj.get('sites',[])
    if not isinstance(sites,list) or len(sites)>32:raise ValueError('sites')
    for s in sites:
        if not isinstance(s,str) or len(s)>400 or not s.startswith('https://') or not urlsplit(s).hostname or urlsplit(s).username:
            raise ValueError('site')
    if set(obj)-{'name','purpose','sites'}:raise ValueError('unsupported field')
    return dict(name=name,purpose=obj['purpose'].strip(),sites=sites)


def catalog():
    found={}
    for path in ROOT.glob('*.json'):
        if path.is_symlink() or not path.is_file() or path.stat().st_size>48000:continue
        try:
            obj=validate(json.loads(path.read_text(encoding='utf8')))
            if path.stem==obj['name']:found[path.stem]=obj
        except (ValueError,KeyError,AttributeError,TypeError,OSError):pass
    return found


def update(config):
    obj=validate(config)
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    name=obj['name']
    target=ROOT/(name+'.json')
    if target.is_symlink():raise ValueError('symlink')
    if target.exists():
        archive=ROOT/'versions'
        archive.mkdir(mode=0o700,exist_ok=True)
        with (archive/f'{name}-{time.time_ns()}.json').open('xb') as f:f.write(target.read_bytes())
    tmp=ROOT/f'.{name}-{time.time_ns()}.tmp'
    with tmp.open('x',encoding='utf8') as f:json.dump(obj,f,ensure_ascii=False,indent=2)
    tmp.replace(target)
    return 'Агент «'+name.capitalize()+'» доступен по обращению «'+name.capitalize()+', …». Сайтов: '+str(len(obj['sites']))+'.'


def match(text):
    m=re.match(r'^([а-яёa-z][а-яёa-z0-9_-]{1,34})[,!: ]+(.+)$',text.strip(),re.I|re.S)
    if not m:return None
    profile=catalog().get(m[1].casefold())
    if profile:return profile,m[2].strip()
    return None
