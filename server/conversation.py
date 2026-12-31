"""Owner session routing and background work. Job prompts and results are private."""
import contextlib
import json
from pathlib import Path
import re
import sqlite3
import time
from dialog_control import new_dialog
import knowledge

DB=Path('/var/lib/yagpt/conversations/index.sqlite')
TTL=3600
CHANNELS={'telegram':'Telegram','voice':'Голосовое Telegram','station':'Станция Миди'}


@contextlib.contextmanager
def database():
    with contextlib.closing(sqlite3.connect(DB,timeout=8)) as c:
        c.row_factory=sqlite3.Row
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, ref TEXT UNIQUE, touched INTEGER, active INTEGER, channel TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS one_active ON sessions(active) WHERE active=1;
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, created INTEGER, touched INTEGER, source TEXT,
          prompt TEXT, state TEXT, result TEXT, ref TEXT, delivered INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, ts INTEGER, source TEXT,
          model TEXT, input INTEGER, cached INTEGER, output INTEGER);
        CREATE TABLE IF NOT EXISTS flags(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS lanes(name TEXT PRIMARY KEY, ref TEXT);
        CREATE TABLE IF NOT EXISTS topic(ref TEXT PRIMARY KEY, title TEXT, brief TEXT);
        CREATE TABLE IF NOT EXISTS agents(name TEXT PRIMARY KEY, ref TEXT, touched INTEGER);
        CREATE VIRTUAL TABLE IF NOT EXISTS exchanges USING fts5(ref UNINDEXED,brief UNINDEXED,terms);
        CREATE TABLE IF NOT EXISTS handoff(job INTEGER PRIMARY KEY, context TEXT);
        """)
        with c:yield c


def stamp():
    return int(time.time())


def excerpt(text,limit):
    line=' '.join(text.split())
    line=re.sub(r'(?i)\b(?:token|secret|пароль|ключ|bearer)\s*[:=]?\s*\S+|[\w-]{30,}', '…',line)
    return line if len(line)<=limit else line[:limit-1].rstrip()+'…'


def describe(c,ref,prompt,answer):
    title=excerpt(re.sub(r'^(?:джарвис[, ]+)?(?:пожалуйста[, ]+)?','',prompt.strip(),flags=re.I),64)
    brief=excerpt(prompt,85)+' → '+excerpt(answer,140)
    c.execute("""INSERT INTO topic VALUES(?,?,?) ON CONFLICT(ref) DO UPDATE SET
      title=CASE WHEN length(topic.title)<12 THEN excluded.title ELSE topic.title END,
      brief=excluded.brief""",(ref,title,brief))
    remember_exchange(c,ref,prompt,answer)


def remember_exchange(c,ref,prompt,answer):
    pair=excerpt(prompt,1000)+' → '+excerpt(answer,2000)
    c.execute("INSERT INTO exchanges VALUES(?,?,?)",(ref,pair,knowledge.flatten(pair)))


def history_hits(c,query):
    terms=list(dict.fromkeys(knowledge.terms(query)))[:18]
    if not terms:return []
    expr=' AND '.join('"'+w+'"' for w in terms)
    return c.execute("""SELECT ref,brief FROM exchanges WHERE exchanges MATCH ?
                        ORDER BY bm25(exchanges),rowid DESC LIMIT 100""",(expr,)).fetchall()


def topics(c,query=''):
    base="""SELECT s.*,t.title,t.brief FROM sessions s LEFT JOIN topic t ON t.ref=s.ref """
    if not query:return c.execute(base+"ORDER BY touched DESC,s.id DESC LIMIT 10").fetchall()
    found={}
    for row in history_hits(c,query):
        if row['ref'] in found:continue
        session=c.execute(base+"WHERE s.ref=?",(row['ref'],)).fetchone()
        if session:
            found[row['ref']]={**session,'brief':excerpt(row['brief'],240)}
            if len(found)==10:break
    return list(found.values())


def job_context(job):
    with database() as c:
        row=c.execute('SELECT context FROM handoff WHERE job=?',(job,)).fetchone()
        return row[0] if row else ''


def listing(rows,cur):
    if not rows:return 'Подходящего диалога в архиве нет.'
    return '\n\n'.join(f"№{r['id']} · {r['title'] or 'Без названия'}"+
        (' · текущий' if cur and r['id']==cur['id'] else '')+
        f"\n{time.strftime('%d.%m %H:%M UTC',time.gmtime(r['touched']))} · {CHANNELS[r['channel']]}"+
        ('\n'+r['brief'] if r['brief'] else '') for r in rows)+'\n\nВернуть диалог: /resume номер'


def activate(c,ref,channel):
    c.execute("UPDATE sessions SET active=0 WHERE active=1")
    if ref:
        c.execute("""INSERT INTO sessions(ref,touched,active,channel) VALUES(?,?,1,?)
          ON CONFLICT(ref) DO UPDATE SET active=1,touched=excluded.touched,channel=excluded.channel""",
          (ref,stamp(),channel))


def current(c):
    return c.execute('SELECT * FROM sessions WHERE active=1').fetchone()


def lane(channel):
    return 'station' if channel=='station' else 'telegram'


def selected(c,channel):
    pinned=c.execute('SELECT ref FROM lanes WHERE name=?',(lane(channel),)).fetchone()
    if pinned is None:return current(c)
    return c.execute('SELECT * FROM sessions WHERE ref=?',(pinned['ref'],)).fetchone()


def assign(c,channel,ref):
    if not c.execute('UPDATE lanes SET ref=? WHERE name=?',(ref,lane(channel))).rowcount:
        activate(c,ref,channel)
    elif ref:
        c.execute('''INSERT INTO sessions(ref,touched,active,channel) VALUES(?,?,0,?)
            ON CONFLICT(ref) DO UPDATE SET touched=excluded.touched,channel=excluded.channel''',
            (ref,stamp(),channel))


def detach(c,channel):
    c.execute('INSERT OR REPLACE INTO lanes(name,ref) VALUES(?,NULL)',(lane(channel),))


def cache_info(c):
    n,i,k,o=c.execute('SELECT count(*),sum(input),sum(cached),sum(output) FROM usage WHERE ts>=?',(stamp()-86400,)).fetchone()
    if not i:return 'За последние сутки ещё нет данных об использовании модели.'
    return f'За 24 ч · {n} ходов Codex\nВход: {i}, из кэша {k} ({100*k/i:.1f}%). Вне кэша: {i-k}. Выход: {o}. Это токены, не сумма списания.'


def age(seconds):
    return f'{seconds//60} мин {seconds%60} с' if seconds>=60 else f'{seconds} с'


def summary(row):
    state={'queued':'в очереди','running':'выполняется','done':'готово','failed':'ошибка','interrupted':'прервано'}[row['state']]
    end=stamp() if row['state'] in ('queued','running') else row['touched']
    return f"№{row['id']} · {state} · {age(max(0,end-row['created']))} · {CHANNELS[row['source']]}\n{row['prompt'][:104]}"


def task_prompt(text):
    task=re.match(r'^(?:/task\s+|(?:джарвис[, ]+)?(?:в фоне|в фоновом режиме|фоновая задача)[:, ]+)(.+)$',text.strip(),re.I|re.S)
    report=re.match(r'^(?:джарвис[, ]+)?(?:так[, ]+)?(?:сделай|подготовь|составь|собери|напиши) (?:мне )?(?:подробный )?(?:отч[её]т|доклад)\s+.{4}',text.strip(),re.I|re.S)
    return (task[1] if task else text).strip() if task or report else None


def enqueue(c,channel,prompt,context):
    if not prompt:return 'Укажите задание после /task.'
    if c.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0]>=12:
        return 'Очередь заполнена. Проверьте /tasks.'
    n=c.execute("INSERT INTO jobs(created,touched,source,prompt,state) VALUES(?,?,?,?,'queued')",(stamp(),stamp(),channel,prompt)).lastrowid
    if context:
        c.execute('INSERT INTO handoff VALUES(?,?)',(n,context))
    return f'Задача №{n} принята. Можем продолжать разговор. Статус: /tasks, ответ: /result {n}.'


def route(text,channel,previous=None):
    if channel not in CHANNELS:raise ValueError()
    q=text.strip().casefold().rstrip('?!., ')
    q=re.sub(r'^джарвис[, ]+','',q)
    with database() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("INSERT OR IGNORE INTO flags VALUES('imported','1')").rowcount and previous:
            activate(c,previous,channel)
        cur=selected(c,channel)
        if cur and stamp()-cur['touched']>=TTL:
            assign(c,channel,None)
            cur=None
        if q in ('/separate','отдельный разговор','начни отдельный разговор'):
            detach(c,channel)
            return 'Этот канал теперь ведёт отдельный разговор. /join — вернуть общий.'
        if q=='/join':
            c.execute('DELETE FROM lanes WHERE name=?',(lane(channel),))
            return 'Канал снова в общем диалоге.'
        if q in ('/context','какой сейчас диалог'):
            return ('Текущий диалог №'+str(cur['id']) if cur else 'Новый диалог')+' · '+CHANNELS[channel]
        handoff=re.fullmatch(r'/link(?: (\d{1,9}))?|(?:я )?(?:тебе )?(?:сейчас )?(?:пришлю|отправлю|скину|продолжу) (?:тебе )?в (?:телеграм(?:е|ме)?|тг|telegram)(?: .*)?|продолжим (?:на колонке|на станции|в телеграме)',q)
        if handoff and channel=='station':
            dest=c.execute('SELECT * FROM sessions WHERE id=?',(int(handoff[1]),)).fetchone() if handoff[1] else cur
            if not dest:return 'Сначала выберите диалог: /history, затем /link номер.'
            c.execute('DELETE FROM lanes')
            activate(c,dest['ref'],channel)
            return f"Диалог №{dest['id']} общий для личного Telegram и Станции до часа тишины. /separate — отделить этот канал."
        if q in ('/usage','расход токенов'):return cache_info(c)
        if q=='/new' or new_dialog(text):
            assign(c,channel,None)
            return 'Новый диалог. Предыдущие доступны через /history. Задачи продолжаются.'
        if q in ('/history','покажи историю диалогов','покажи мои диалоги'):
            return listing(topics(c),cur)
        look=re.fullmatch(r'(?:/history |(?:верни|найди|открой) (?:диалог|разговор|чат) (?:о |об |про )|вернись к разговору (?:о |об |про ))(.+)',q)
        if look:
            found=topics(c,look[1])
            if len(found)==1 and q.startswith(('верни','открой')):
                assign(c,channel,found[0]['ref'])
                return f"Вернулся к диалогу №{found[0]['id']}: {found[0]['title']}."
            return listing(found,cur)
        resume=re.fullmatch(r'/resume(?: (\d{1,9}))?|верни предыдущий (?:диалог|контекст)',q)
        if resume:
            old=c.execute('SELECT * FROM sessions WHERE id=?',(int(resume[1]),)).fetchone() if resume[1] else c.execute('SELECT * FROM sessions WHERE id!=? ORDER BY touched DESC,id DESC LIMIT 1',(cur['id'] if cur else 0,)).fetchone()
            if not old:return 'Не нашёл этот диалог. Список: /history.'
            assign(c,channel,old['ref'])
            return f"Возвращён диалог №{old['id']}."
        if q=='/tasks':
            rows=c.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 6').fetchall()
            return '\n\n'.join(map(summary,rows)) or 'Задач пока нет.'
        check=re.fullmatch(r'/result(?: (\d{1,9}))?',q)
        if check or re.search(r'^(?:сколько осталось|что (?:там )?с |как (?:там |продвигается )?|готов ли |когда будет готов|статус ).*(?:отч[её]т|задач|поручени|доклад)',q):
            if check and check[1]:
                row=c.execute('SELECT * FROM jobs WHERE id=?',(int(check[1]),)).fetchone()
            elif 'отчет' in q.replace('ё','е'):
                row=next((x for x in c.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 100') if 'отчет' in x['prompt'].lower().replace('ё','е')),None)
            else:
                row=c.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 1').fetchone()
            if not row:return 'Такой задачи нет в журнале. Список: /tasks.'
            if row['state'] in ('queued','running'):return summary(row)+'\nТочного времени до завершения пока нет.'
            if row['state']=='done' and not check:return summary(row)+f"\nРезультат: /result {row['id']}"
            return summary(row)+'\n\n'+(row['result'] or 'Задача прервана, автоматического повтора нет.')
        prompt=task_prompt(text)
        if prompt is not None:
            context=''
            if cur:
                recent=c.execute("SELECT brief FROM exchanges WHERE ref=? ORDER BY rowid DESC LIMIT 3",
                                 (cur['ref'],)).fetchall()
                context='\n'.join(r[0] for r in reversed(recent))[-2600:]
            return enqueue(c,channel,prompt,context)
    return None


def owner_turn(prompt,channel,run):
    import fcntl
    with database() as c:
        cur=selected(c,channel)
        label=str(cur['id']) if cur else (lane(channel) if c.execute('SELECT 1 FROM lanes WHERE name=?',(lane(channel),)).fetchone() else 'common')
    with DB.with_suffix('.'+label+'.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return {'error':'Основной диалог занят. Статус задач доступен через /tasks.'}
        with database() as c:
            cur=selected(c,channel)
            if cur and stamp()-cur['touched']>=TTL:
                assign(c,channel,None)
                cur=None
            ref=cur['ref'] if cur else None
        answer=run(ref)
        if answer.get('thread'):
            with database() as c:
                c.execute('BEGIN IMMEDIATE')
                describe(c,answer['thread'],prompt,answer.get('text',''))
                now=selected(c,channel)
                if (now['ref'] if now else None)==ref:
                    assign(c,channel,answer['thread'])
                else:
                    c.execute('INSERT OR IGNORE INTO sessions(ref,touched,active,channel) VALUES(?,?,0,?)',
                              (answer['thread'],stamp(),channel))
        return answer


def baseline(ref):
    if not ref:return {}
    root=Path('/var/lib/yagpt/.codex/sessions')
    file=next(root.glob('*/*/*/rollout-*-'+ref+'.jsonl'),None)
    if file is None:return None
    with file.open('rb') as f:
        end=f.seek(0,2)
        tail=b''
        while end:
            size=min(65536,end)
            end-=size
            f.seek(end)
            lines=(f.read(size)+tail).split(b'\n')
            tail=lines[0] if end else b''
            for line in reversed(lines[1:] if end else lines):
                if b'token_count' not in line:continue
                try:
                    obj=json.loads(line).get('payload',{})
                except ValueError:continue
                if obj.get('type')=='token_count' and obj.get('info'):
                    return obj['info']['total_token_usage']
    return None


def usage(source,model,event,prior=None):
    if not isinstance(event,dict) or not event.get('input_tokens'):return
    before=prior or {}
    i,k,o=[event.get(key,0)-before.get(key,0) for key in ('input_tokens','cached_input_tokens','output_tokens')]
    if i<=0 or k<0 or k>i or o<0:return
    with database() as c:
        c.execute("INSERT INTO usage(ts,source,model,input,cached,output) VALUES(?,?,?,?,?,?)",
          (stamp(),source,model,i,k,o))


def notifications(ack=None):
    with database() as c:
        if ack:c.execute('UPDATE jobs SET delivered=1 WHERE id=?',(int(ack),))
        row=c.execute("SELECT * FROM jobs WHERE state NOT IN ('running','queued') AND delivered=0 ORDER BY id LIMIT 1").fetchone()
        if not row:return {}
        return {'job':row['id'],'text':summary(row)+f"\n\n{(row['result'] or '')[:900]}\n\n/result {row['id']}"}
