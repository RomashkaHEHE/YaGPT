"""Private, local search for Jarvis. Only the owner path calls this module."""
from contextlib import contextmanager
import base64
from datetime import date
import hashlib
import heapq
import json
import math
from pathlib import Path
from dialog_control import new_dialog
import local_clock
import re
import socket
import sqlite3
import struct
import tempfile
import time

DB = Path("/var/lib/yagpt/conversations/knowledge.sqlite")
SOCKET = Path("/run/yagpt-embedding.sock")
SEED = Path(__file__).parent / "knowledge_seed/cards.json"
OWNER = ("telegram", "voice", "worker")
STOP = set("""для чтобы как или где еще мне сам сама при уже про без что кто точнее когда после
перед почему если это этот эта эти его тебя меня мой моя мою про так над чем которого
наш нашу нашему можно просто можешь узнать скажи подскажи дай расскажи нужно пожалуйста
какой каком какие какому какая какого сколько какой куда надо есть или она они был было
будет были теперь тут очень вот потом там тебе сейчас меня нас идет все раз чем при
джарвис jarvis станции станция станцию колонка колонки колонке колонку миди""".split())
# Groups are matched after Russian inflection stripping, never by fixed prefix.
ENDING = re.compile(r"(иями|ями|ыми|ами|ого|его|ому|ему|ую|юю|ая|яя|ое|ее|ий|ый|ой|ам|ях|ах|ых|их|ом|ем|ые|ие|ов|ев|ет|ут|ют|а|у|е|ы|и|я|ю|ь|о)$")
SYNONYMS = (("шумодав","шумоподавление","шумоподавления"),("голосовой","голосовая"),
            ("видеокарта","видеокартах","gpu"),("кэш","кеш","cache"),
            ("телевизор","телека","телек","тв"),("телеграм","telegram","телеграмм","тг"),
            ("бот","бота"),("звук","аудио"),("микрофон","микрофоны","микрофонный"),
            ("автозапуск","автозагрузка","автостарт"),("светодиод","led"),
            ("речь","речи"),("скрипт","скрипты"),("контекст","контекста"))


def stem(word):
    if len(word)<5 or not re.fullmatch('[а-я]+',word):
        return word
    stripped=ENDING.sub('',word)
    return stripped if len(stripped)>=4 else word


NORMAL = {stem(item):stem(group[0]) for group in SYNONYMS for item in group}
SEGMENT = re.compile(r'(?:[a-g][1-4]|[hml][12]|[pq][1-5]|deg)')


def terms(text):
    words=re.findall(r'[а-яa-z0-9]+',text.casefold().replace("ё","е"))
    return [NORMAL.get(w,w) for w in (stem(v) for v in words
            if (len(v)>=3 or SEGMENT.fullmatch(v) or v in ('тв','тг','ai','ии','ip','бд')) and v not in STOP)]


def flatten(text):
    return ' '.join(terms(text))


def embed(texts,timeout=2.5):
    if not SOCKET.is_socket() or not texts:
        return []
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout)
            s.connect(str(SOCKET))
            s.sendall(json.dumps(texts,ensure_ascii=False).encode()+b'\n')
            raw=s.makefile('rb').read(384*len(texts))
        if len(raw)==384*len(texts):
            return [raw[i:i+384] for i in range(0,len(raw),384)]
    except OSError:
        pass
    return []


def cosine(a,b):
    if not a or not b:return 0
    x,y=memoryview(a).cast('b'),memoryview(b).cast('b')
    return sum(i*j for i,j in zip(x,y))/max(1,math.sqrt(sum(i*i for i in x)*sum(i*i for i in y)))


@contextmanager
def database():
    c=sqlite3.connect(DB,timeout=4)
    c.row_factory=sqlite3.Row
    try:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='card'").fetchone():
            c.executescript("""
            PRAGMA journal_mode=WAL;
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS card(
                id TEXT PRIMARY KEY, kind TEXT, version INTEGER, data TEXT, vector BLOB, updated INTEGER);
            CREATE TABLE IF NOT EXISTS revision(id TEXT, version INTEGER, data TEXT,
                PRIMARY KEY(id,version));
            CREATE VIRTUAL TABLE IF NOT EXISTS lex USING fts5(title, aliases, summary, body);
            COMMIT;
            """)
        with c:yield c
    finally:
        c.close()


def fields(card):
    return [card['title'],' '.join(card['aliases']),card['summary'],card['body']]


def passage(card):
    title,aliases,summary,_=fields(card)
    return 'passage: '+(title+'. '+summary+' '+aliases)[:1100]


def put(c,kind,card,vector=None):
    raw=json.dumps(card,ensure_ascii=False,sort_keys=True)
    old=c.execute("SELECT rowid,* FROM card WHERE id=?",(card['id'],)).fetchone()
    version=1
    if old:
        if old['kind']=='retired' and kind in ('seed','tool'):
            c.execute("UPDATE card SET kind=? WHERE id=?",(kind,card['id']))
            c.execute('INSERT INTO lex(rowid,title,aliases,summary,body) VALUES(?,?,?,?,?)',(old['rowid'],*map(flatten,fields(json.loads(old['data'])))))
        elif old['kind']!=kind:raise ValueError('scope')
        if old['data']==raw:
            if vector and not old['vector']:
                c.execute("UPDATE card SET vector=? WHERE id=?",(vector,card['id']))
            return old['version']
        version=old['version']+1
        c.execute('INSERT INTO revision VALUES(?,?,?)',(card['id'],old['version'],old['data']))
        c.execute('DELETE FROM lex WHERE rowid=?',(old['rowid'],))
        c.execute('DELETE FROM card WHERE id=?',(card['id'],))
    row=c.execute('INSERT INTO card VALUES(?,?,?,?,?,?)',
                  (card['id'],kind,version,raw,vector,int(time.time()))).lastrowid
    c.execute(
        'INSERT INTO lex(rowid,title,aliases,summary,body) VALUES(?,?,?,?,?)',(row,*map(flatten,fields(card))))
    return version


def retire(c,kind,ids):
    for row in c.execute("SELECT id,rowid FROM card WHERE kind=?",(kind,)).fetchall():
        if row['id'] not in ids:
            c.execute('DELETE FROM lex WHERE rowid=?',(row['rowid'],))
            c.execute("UPDATE card SET kind='retired' WHERE id=?",(row['id'],))


def install(cards,semantic=True):
    ids={card['id'] for card in cards}
    if not cards or len(ids)!=len(cards):raise ValueError('duplicate ids')
    for card in cards:
        if (not re.fullmatch(r'[a-z][a-z0-9_.]+',card['id']) or card['status'] not in ('verified','experimental')
                or set(card['related'])-ids or not card['sources']):raise ValueError(card['id'])
        date.fromisoformat(card['verified_at'])
    with database() as c:
        existing={r['id']:json.loads(r['data']) for r in c.execute(
            "SELECT id,data FROM card WHERE kind='seed' AND vector IS NOT NULL")}
    changed=[x for x in cards if existing.get(x['id'])!=x]
    vectors={}
    if semantic:
        for i in range(0,len(changed),4):
            chunk=changed[i:i+4]
            result=embed([passage(x) for x in chunk],timeout=9)
            vectors.update((x['id'],v) for x,v in zip(chunk,result))
    with database() as c:
        c.execute('BEGIN IMMEDIATE')
        for card in cards:put(c,'seed',card,vectors.get(card['id']))
        retire(c,'seed',ids)
        return c.execute("SELECT count(vector) FROM card WHERE kind='seed'").fetchone()[0]

def retrieve(c,query,vector=None,kinds=('seed','note','research','document','tool'),mode='hybrid',limit=3):
    tokens=list(dict.fromkeys(terms(query)))[:40]
    if not tokens:return []
    scope=','.join('?' for _ in kinds)
    expr=' OR '.join('"'+x+'"' for x in tokens)
    rows=c.execute(f"""SELECT card.*,bm25(lex,4,3,2,1) AS rank FROM lex JOIN card
        ON card.rowid=lex.rowid WHERE lex MATCH ? AND kind IN ({scope})
        ORDER BY rank LIMIT 50""",(expr,*kinds)).fetchall()
    ranks={r['id']:-r['rank'] for r in rows}
    by_id={r['id']:r for r in rows}
    scores={}
    if vector and mode!='lexical':
        # Do not silently drop older documents once the collection grows.
        vectors=c.execute(f"SELECT id,vector FROM card WHERE kind IN ({scope}) AND vector IS NOT NULL",kinds)
        def similarities():
            for row in vectors:
                sim=cosine(vector,row['vector'])
                if row['id'] in by_id:scores[row['id']]=sim
                yield sim,row['id']
        for sim,key in heapq.nlargest(8,similarities()):
            scores[key]=sim
        for key in sorted(scores,key=scores.get,reverse=True)[:8]:
            if key not in by_id:
                by_id[key]=c.execute("SELECT * FROM card WHERE id=?",(key,)).fetchone()
    out=[]
    asked=set(tokens)
    line=' '+' '.join(terms(query))+' '
    other_domain=re.search(r'\b(?:таймер\w*|наушник\w*|фильм\w*|кино|книг\w*|игр[ауые]|смартфон\w*|автомобил\w*|пульт\w*|резюме|рецепт\w*)\b',query,re.I)
    if re.search(r'\b(?:миди|станци[яию]|колонк\w*|алис\w*|yagpt)\b',query,re.I):other_domain=None
    unrelated=re.search(r'^(?:джарвис[, ]+)?(?:посоветуй|порекомендуй|переведи|купи|закажи|отправь|пришли|поставь таймер)\b|\b(?:купить|переведи)\b',query,re.I)
    for key,row in by_id.items():
        card=json.loads(row['data'])
        title,aliases,summary,body=fields(card)
        head=set(terms(' '.join([title,aliases,summary])))
        overlap=asked & head
        tail=(asked-overlap)&set(terms(body))
        exact=max((len(t) for a in card['aliases'] if (t:=terms(a)) and ' '+' '.join(t)+' ' in line),default=0)
        sim=scores.get(key,0)
        rank=ranks.get(key,0)
        hits=len(overlap)+len(tail)*.42
        coverage=hits/max(1,min(6,len(asked)))
        lex=min(1.,coverage)*.54+min(1.,rank/7)*.30+min(2,exact)*.09
        if key in query.split():lex=1.5
        if any(SEGMENT.fullmatch(word) for word in overlap):lex=max(lex,1.8)
        if row['kind']=='note' and overlap:lex+=.12
        if mode=='semantic':
            score=(sim-.76)*6
        elif mode=='lexical' or not sim:
            score=lex
        else:
            score=lex*.5+(sim-.76)*4.3
            if sim>=.848:score=max(score,.39+(sim-.848)*5)
        if row['kind']=='seed' and ((other_domain and not any(w in head for w in terms(other_domain.group()))) or
                (unrelated and not re.search(r'миди|станци|колонк|алис|джарвис|yagpt|микрофон|модел|агент',query,re.I))):
            score*=.32
        if row['kind']=='research' and mode=='hybrid':
            score*=.9
        out.append(dict(id=key,kind=row['kind'],version=row['version'],score=score,
                        lex=lex,sim=sim,card=card))
    out.sort(key=lambda x:x['score'],reverse=True)
    return out[:limit]


def rerank(query, results):
    if not results or not SOCKET.is_socket():return results
    pool=results[:6]
    docs=['. '.join([r['card']['title'],r['card']['summary'],' '.join(r['card']['aliases']),r['card']['body']])[:980]
          for r in pool]
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(1.7)
            s.connect(str(SOCKET))
            s.sendall(json.dumps(['rank: '+query[:900],*docs],ensure_ascii=False).encode()+b'\n')
            scores=struct.unpack('<%df'%len(docs),s.makefile('rb').read(4*len(docs)))
    except (OSError,struct.error):
        return results
    # Scores are poorly calibrated across queries. Use them only to reorder
    # plausible candidates, including direct neighbours of the first match.
    peak=max(scores)
    related=pool[0]['card']['related']
    ordered=[]
    for r,value in zip(pool,scores):
        extra=.085 if r['id'] in related and r['score']>.20 else 0
        ordered.append(dict(r,rank=value,score=r['score']+extra+.11*max(-1,1-(peak-value)/2)))
    return sorted(ordered,key=lambda x:-x['score'])


def select(results):
    if not results:return []
    top=results[0]['score']
    return [r for r in results if r['score']>=max(.30,top*.54)][:3] if top>=.45 else []


def search(query,mode='ranked',limit=3,raw=False):
    if not DB.exists() or not terms(query) or new_dialog(query) or local_clock.answer(query):return []
    vectors=embed(['query: '+query[:1200]]) if mode!='lexical' and not SEGMENT.fullmatch(query.lower().strip()) else []
    with database() as c:
        ranked=retrieve(c,query,vectors[0] if vectors else None,mode='hybrid' if mode=='ranked' else mode,limit=max(6,limit))
    if mode=='ranked' and vectors and ranked and .335<=ranked[0]['score']<.75:
        ranked=rerank(query,ranked)
    if raw:return ranked[:limit]
    if not vectors and ranked and ranked[0]['score']>=.37:
        return [r for r in ranked if r['score']>=max(.37,ranked[0]['score']*.64)][:limit]
    return select(ranked)[:limit]


def excerpt(row):
    card=row['card']
    item={'id':row['id'],'v':row['version'],'status':card['status'],
          'date':card['verified_at'],'title':card['title'][:100],'summary':card['summary'][:220]}
    if card['related']:item['related']=card['related'][:3]
    return item


def context(query):
    if not DB.exists() or not terms(query) or len(query)>5000:return ''
    if re.fullmatch(r'(?:(?:джарвис|jarvis)[, ]+)?(?:привет|приветствую|спасибо|хорошо|ладно|да|нет|ок|понял)[.!, ]*',query,re.I):
        return ''
    try:
        results=search(query)
    except (OSError,ValueError,sqlite3.Error):
        return ''
    if not results:return ''
    return json.dumps([excerpt(x) for x in results],ensure_ascii=False,separators=(',',':'))


def read(key,version=None):
    if type(key)!=str or len(key)>128:raise ValueError()
    with database() as c:
        row=c.execute("SELECT * FROM card WHERE id=? AND kind!='retired'",(key,)).fetchone()
        if not row:raise ValueError('missing')
        data=row['data']
        if version is not None and version!=row['version']:
            prev=c.execute("SELECT data FROM revision WHERE id=? AND version=?",(key,version)).fetchone()
            if not prev:raise ValueError('missing')
            data=prev[0]
        return dict(json.loads(data),version=version or row['version'],current_version=row['version'])


def save(kind,title,body,sources=(),aliases=(),key=None,summary=None):
    if (kind not in ('note','research','document') or not isinstance(title,str) or not title.strip()
            or not isinstance(body,str) or not body.strip() or len(body)>12000):raise ValueError('content')
    if not all(isinstance(items,(tuple,list)) and len(items)<=15 and
               all(type(s)==str and 0<len(s)<=512 for s in items) for items in (aliases,sources)):raise ValueError()
    if SECRET.search(' '.join([title,body,*aliases,*sources])):raise ValueError('secret')
    if not key:key=kind+'.'+hashlib.sha256(body.strip().encode()).hexdigest()[:16]
    if not re.fullmatch(kind+r'\.[a-z0-9._-]{1,90}',key):raise ValueError('id')
    card=dict(id=key,title=title[:110],summary=(summary or ' '.join(body.split()))[:220],
              body=body,aliases=list(aliases),related=[],sources=list(sources),
              status={'note':'user','research':'unverified','document':'document'}[kind],
              verified_at=date.today().isoformat())
    vectors=embed([passage(card)])
    with database() as c:
        c.execute('BEGIN IMMEDIATE')
        version=put(c,kind,card,vectors[0] if vectors else None)
    return {'id':key,'version':version,'status':card['status']}


def remember(text,channel):
    if channel not in ('telegram','voice'):return
    match=re.fullmatch(r'(?:джарвис[, ]+)?запомни(?:,? пожалуйста)?(?:[:,. –—]+)(?:что )?(.+)',text.strip(),re.I|re.S)
    if not match:return
    body=match[1].strip()
    if not body:return
    if SECRET.search(body):
        return "Не записал секрет в поисковую память."
    if len(body)>12000:return 'Заметка длиннее 12 000 символов. Пришли её файлом.'
    result=save('note',' '.join(body.split())[:85],body,[channel])
    return f"Запомнил: {body[:135]}\nЛичная заметка {result['id']} · версия {result['version']}."


SECRET = re.compile(r'(?i)\b(?:token|secret|пароль|api.?key|bearer)\s*[:= ]|-----BEGIN .*PRIVATE KEY|(?:sk-|ghp_)[\w-]{15,}')


def capture(prompt,reply,ref,web=False):
    """Keep fallback summaries if a research turn didn't already save its own findings."""
    if len(reply)<160 or SECRET.search(prompt+reply):return
    if not web and not re.search(r'(?i)\b(?:изучи|исследуй|исследование|разберись|диагностируй|сравни|протестируй|проверь гипотезу|проведи тест)\b',prompt):
        return
    sources=list(dict.fromkeys(re.findall(r'https?://[^\s<>()?#]+',reply)))[:8]
    sources=[url.rstrip('.,') for url in sources if '@' not in url and len(url)<400]
    sources.append('codex:'+ref)
    try:
        return save('research',' '.join(prompt.split())[:100],reply[:12000],sources)
    except (OSError,ValueError,sqlite3.Error):
        return None


def document(payload,workshop):
    name=payload['name']
    if not re.fullmatch(r'[^/\\\x00-\x1f]{1,140}\.(?:txt|md|csv|json|log)',name,re.I):
        raise ValueError('name')
    raw=base64.b64decode(payload['data'],validate=True)
    if not 0<len(raw)<=384*1024 or b'\x00' in raw:raise ValueError('size')
    text=raw.decode('utf-8-sig').strip()
    if not text or SECRET.search(text):raise ValueError('private')
    digest=hashlib.sha256(raw).hexdigest()[:20]
    root=workshop/'documents'
    root.mkdir(mode=0o700,exist_ok=True)
    if root.is_symlink() or root.resolve().parent!=workshop.resolve():raise ValueError()
    target=root/(digest+'-'+name)
    with tempfile.NamedTemporaryFile(dir=root,delete=False) as t:
        t.write(raw)
    Path(t.name).replace(target)
    cards=[]
    for i,start in enumerate(range(0,len(text),2400)):
        body=text[max(0,start-120):start+2400]
        key=f'document.{digest}.{i+1}'
        cards.append(dict(id=key,title=f'{name} · часть {i+1}',body=body,
            summary=' '.join(text[start:start+480].split())[:220],aliases=[name],related=[],
            sources=[str(target)],status='document',verified_at=date.today().isoformat()))
    with database() as c:
        c.execute('BEGIN IMMEDIATE')
        for card in cards:put(c,'document',card)
    return f'Сохранил «{name}» в личной базе. Разделов в поиске: {len(cards)}. ID {digest}.',target


def document_parts(digest, query):
    """Only score chunks of the file explicitly published to the room."""
    if not re.fullmatch(r"[a-f0-9]{20}", digest):
        raise ValueError("invalid digest")
    prefix = "document." + digest + "."
    with database() as c:
        rows = c.execute(
            "SELECT id,data FROM card WHERE kind='document' AND id GLOB ?", (prefix + "*",)
        ).fetchall()
    parts = {int(r["id"][len(prefix):]): json.loads(r["data"])["body"] for r in rows}
    if not parts:
        return {"error": "Нет доступных фрагментов"}
    # Do not expose private paths, filenames, aliases, or other search results.
    selected = sorted(parts)
    if len(parts) > 3:
        target = set(terms(query))
        scores = {n: len(target.intersection(terms(body))) for n, body in parts.items()}
        relevant = sorted((n for n in selected if scores[n]), key=lambda n: (-scores[n], n))
        numbered = re.search(r"\b(?:част[ьи]|раздел[ае]?)\s*№?\s*(\d{1,4})\b", query, re.I)
        if numbered and int(numbered[1]) in parts:
            relevant.insert(0, int(numbered[1]))
        overview = [selected[0], selected[-1], selected[len(parts)//2]]
        selected = sorted(list(dict.fromkeys(relevant + overview))[:3])
    return {"всего_частей": len(parts), "выдержки": {n: parts[n] for n in selected}}


def enrich(batch=12):
    """Fill missing vectors outside request handling, without holding the write lock."""
    with database() as c:
        pending=c.execute("""SELECT id,version,data FROM card WHERE vector IS NULL
                             AND kind != 'retired' ORDER BY updated LIMIT ?""",(batch,)).fetchall()
    count=0
    for pos in range(0,len(pending),3):
        rows=pending[pos:pos+3]
        vectors=embed([passage(json.loads(r['data'])) for r in rows],timeout=9)
        if not vectors:break
        with database() as c:
            for row,vec in zip(rows,vectors):
                count+=c.execute("UPDATE card SET vector=? WHERE id=? AND version=? AND vector IS NULL",
                                 (vec,row['id'],row['version'])).rowcount
    return count
