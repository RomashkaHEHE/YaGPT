"""Read-only, owner-only diagnostics of completed station requests."""
from pathlib import Path
import datetime as dt
import json
import re
import time

REPORT=Path('/var/lib/yagpt-voice-report/events.json')
SESSIONS=Path('/var/lib/yagpt/.codex/sessions')
PREFIX='Голосовой запрос со Станции Миди. Ответь для озвучки по-русски одной-двумя короткими фразами без разметки: '
TZ=dt.timezone(dt.timedelta(hours=5))
STAGES={'received':'аудио принято','busy':'предыдущий вопрос ещё обрабатывался',
        'input':'неполный аудиопакет','stt':'ошибка распознавания','no_wake':'обращение не подтверждено',
        'agent':'ошибка получения ответа','tts':'ошибка синтеза','send':'ошибка передачи',
        'sent':'звук передан в канал связи','legacy':'ответ модели есть, старых данных об озвучке нет',
        'played':'проигрыватель завершил воспроизведение','playback_error':'ошибка проигрывателя',
        'playback_unknown':'нет подтверждения от проигрывателя'}


def history(ref):
    if not isinstance(ref,str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',ref):
        return []
    path=next(SESSIONS.glob('*/*/*/rollout-*-'+ref+'.jsonl'),None)
    if not path or path.is_symlink():return []
    pairs=[]
    pending=None
    with path.open('rb') as f:
        f.seek(max(0,path.stat().st_size-2000000))
        for line in f:
            if b'response_item' not in line:continue
            try:
                row=json.loads(line)
                msg=row['payload']
                if row['type']!='response_item' or msg.get('type')!='message':continue
                role=msg.get('role')
                ts=dt.datetime.fromisoformat(row['timestamp'].replace('Z','+00:00')).timestamp()
                text=' '.join(x.get('text','') for x in msg.get('content',[]))
            except (ValueError,TypeError,KeyError,AttributeError):continue
            if role=='user':
                pending=(ts,text[len(PREFIX):]) if text.startswith(PREFIX) else None
            if role=='assistant' and msg.get('phase')=='final_answer' and pending:
                pairs.append((pending[0],pending[1],text))
                pending=None
    return pairs


def shorten(text):
    return re.sub(r'[\w-]{30,}', '…',' '.join(text.split()))[:154]


def recent(limit=6):
    if type(limit)!=int or not 1<=limit<=10:raise ValueError()
    try:
        events=json.loads(REPORT.read_text())[-limit:]
    except (OSError,ValueError):
        return 'Голосовой журнал ещё не получен. Это не проверка доступности колонки.'
    lines=[]
    refs={}
    for event in reversed(events):
        t=event['ts']
        if t<time.time()-86400:continue
        label=dt.datetime.fromtimestamp(t,TZ).strftime('%d.%m %H:%M:%S')
        row=label+' · '+STAGES.get(event.get('stage'),'нет подтверждения')
        if event.get('control')=='new':row+=' · начат новый разговор'
        if event.get('control')=='clock':row+=' · местное время или дата без Codex'
        if event.get('error'):row+=' ('+str(event['error'])[:40]+')'
        if re.fullmatch(r'[a-zA-Z0-9_.-]{1,48}',str(event.get('reason',''))):
            row+=' · '+event['reason']
        if type(event.get('exit_code'))==int:row+=' · код '+str(event['exit_code'])
        if event.get('audio_ms'):row+=' · '+str(round(event['audio_ms']/1000,1))+' с'
        ref=event.get('ref')
        if ref and event.get('stage') in ('legacy','tts','send','sent','played','playback_error','playback_unknown'):
            if ref not in refs:refs[ref]=history(ref)
            matches=[p for p in refs[ref] if t-2<=p[0]<=event.get('end',t)+1]
            if matches:
                _,question,response=matches[-1]
                row+='\nРаспознано: '+shorten(question)+'\nОтвет: '+shorten(response)
        lines.append(row)
    if not lines:return 'За последние сутки нет событий голосового сервиса.'
    return 'Миди · время UTC+5. Подтверждение проигрывателя не измеряет слышимость в комнате.\n\n'+'\n\n'.join(lines)
