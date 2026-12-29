"""Owner session routing and background work. Job prompts and results are private."""
import contextlib
import json
from pathlib import Path
import re
import sqlite3
import time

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
        """)
        with c:yield c


def stamp():
    return int(time.time())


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
        if handoff:
            dest=c.execute('SELECT * FROM sessions WHERE id=?',(int(handoff[1]),)).fetchone() if handoff[1] else cur
            if not dest:return 'Сначала выберите диалог: /history, затем /link номер.'
            c.execute('DELETE FROM lanes')
            activate(c,dest['ref'],channel)
            return f"Диалог №{dest['id']} общий для личного Telegram и Станции до часа тишины. /separate — отделить этот канал."
        if q in ('/usage','расход токенов'):return cache_info(c)
        if q=='/new':
            assign(c,channel,None)
            return 'Новый диалог. Предыдущие доступны через /history. Задачи продолжаются.'
        if q=='/history':
            rows=c.execute('SELECT * FROM sessions ORDER BY touched DESC LIMIT 10').fetchall()
            return '\n'.join(f"№{r['id']} · {time.strftime('%d.%m %H:%M UTC',time.gmtime(r['touched']))} · {CHANNELS[r['channel']]}"+(' · текущий' if cur and r['id']==cur['id'] else '') for r in rows)+'\nВернуть диалог: /resume номер' if rows else 'Сохранённых диалогов пока нет.'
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
        task=re.match(r'^(?:/task\s+|(?:джарвис[, ]+)?(?:в фоне|в фоновом режиме|фоновая задача)[:, ]+)(.+)$',text.strip(),re.I|re.S)
        report=re.match(r'^(?:джарвис[, ]+)?(?:так[, ]+)?(?:сделай|подготовь|составь|собери|напиши) (?:мне )?(?:подробный )?(?:отч[её]т|доклад)\s+.{4}',text.strip(),re.I|re.S)
        if task or report:
            prompt=(task[1] if task else text).strip()
            if not prompt:return 'Укажите задание после /task.'
            if c.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0]>=12:
                return 'Очередь заполнена. Проверьте /tasks.'
            n=c.execute("INSERT INTO jobs(created,touched,source,prompt,state) VALUES(?,?,?,?,'queued')",(stamp(),stamp(),channel,prompt)).lastrowid
            return f'Задача №{n} принята. Можем продолжать разговор. Статус: /tasks, ответ: /result {n}.'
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
