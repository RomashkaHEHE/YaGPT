"""Personal Telegram adapter. Owner pairing is mandatory, only private chats."""
import base64
import hashlib
import hmac
import html
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request

STATE = Path('state.json')
TOKEN = os.environ['TELEGRAM_BOT_TOKEN']
ROUTER = os.environ.get('ROUTERAI_API_KEY')
API = 'https://api.telegram.org/bot'+TOKEN+'/'


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def fetch(url,body=None,timeout=12,limit=4_000_000,headers=None):
    req=urllib.request.Request(url,data=json.dumps(body).encode() if body else None,
        headers={'Content-Type':'application/json',**(headers or {})})
    with urllib.request.build_opener(Direct).open(req,timeout=timeout) as response:
        raw=response.read(limit+1)
        if len(raw)>limit: raise ValueError('size')
        return raw


def tg(method,**params):
    result=json.loads(fetch(API+method,params,timeout=35 if method=='getUpdates' else 12))
    if not result.get('ok'):raise RuntimeError('telegram')
    return result['result']


def save(state):
    tmp=STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(state),encoding='utf8')
    tmp.replace(STATE)


def voice_text(voice):
    if not ROUTER or voice.get('duration',999)>45 or voice.get('file_size',0)>2000000:
        raise ValueError('voice')
    path=tg('getFile',file_id=voice['file_id'])['file_path']
    if not re.fullmatch(r'voice/[\w.-]+\.(ogg|oga)',path):raise ValueError('format')
    data=fetch('https://api.telegram.org/file/bot'+TOKEN+'/'+path,limit=2000000)
    if not data.startswith(b'OggS'):raise ValueError('ogg')
    return transcribe(data)


def transcribe(data):
    payload=dict(model='openai/whisper-large-v3-turbo',language='ru',
        input_audio={'format':'ogg','data':base64.b64encode(data).decode()})
    return json.loads(fetch('https://routerai.ru/api/v1/audio/transcriptions',
        payload,timeout=25,headers={'Authorization':'Bearer '+ROUTER}))['text'].strip()


def turn(text,thread):
    line=json.dumps(dict(text=text,thread=thread)).encode()+b'\n'
    remote=os.getenv('YAGPT_RELAY')
    if remote:
        args=['/usr/bin/ssh','-T','-F','/dev/null','-i','/etc/yagpt-link/identity',
              '-o','UserKnownHostsFile=/etc/yagpt-link/known_hosts','-o','IdentitiesOnly=yes',
              '-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=8',
              '-o','ServerAliveInterval=20','-o','ServerAliveCountMax=3',remote,'dialog']
        result=subprocess.run(args,input=line,capture_output=True,timeout=920,check=True)
        return json.loads(result.stdout)
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(905)
        s.connect('/run/yagpt-dialog.sock')
        s.sendall(line)
        return json.loads(s.makefile('rb').readline())


def handle(msg,state):
    chat=msg.get('chat',{})
    uid=msg.get('from',{}).get('id')
    if not uid or chat.get('type')!='private' or uid!=chat.get('id'):return
    text=msg.get('text','').strip()
    if not state.get('owner'):
        if not text.startswith('/start ') or time.time()>state.get('expires',0):return
        proof=hashlib.sha256(text[7:].encode()).hexdigest()
        if not hmac.compare_digest(proof,state.get('proof','')):return
        state.pop('proof')
        state.pop('expires')
        state['owner']=uid
        save(state)
        return 'Я подключён. Пишите или пришлите голосовое до 45 секунд. /new — новый диалог.'
    if uid!=state['owner']:return
    if text=='/new':
        state.pop('thread',None)
        state.pop('pending',None)
        save(state)
        return 'Начат новый диалог.'
    if text.startswith('/start') or text=='/help':
        return ('Я Джарвис. Спроси «Какая яркость дисплея?» или напиши «Включи свечу на колонке».\n\n'
                '/status — Миди и агент\n/model — выбранная модель\n/light — световые сцены\n'
                '/new — новый диалог\n\nГолосовое до 45 секунд: /ok — выполнить, /cancel — отменить.')
    if text=='/light':
        return 'Напиши «Включи свечу», «Включи ночник», «Включи лава-лампу» или «Выключи подсветку».'
    if 'voice' in msg:
        state.pop('pending',None)
        save(state)
        try:
            words=voice_text(msg['voice'])
        except Exception:
            return 'Не удалось распознать голосовое. Попробуйте текст или запись до 45 секунд.'
        if not words or len(words)>2800:return 'Не удалось выделить короткую команду.'
        state['pending']={'text':words,'expires':time.time()+300}
        save(state)
        return 'Распознано: '+words+'\n\n/ok — передать Джарвису, /cancel — отменить.'
    pending=state.pop('pending',None)
    save(state)
    if text=='/cancel':return 'Черновик отменён.'
    if text=='/ok':
        if not pending or pending['expires']<time.time():return 'Нет активного черновика.'
        text=pending['text']
    if not text:return 'Поддерживаются текст и голосовые.'
    try:
        answer=turn(text,state.get('thread'))
    except Exception as exc:
        print('Codex relay:',type(exc).__name__,flush=True)
        return 'Ответ не получен. Не повторяйте действие, пока не проверите результат.'
    if 'error' in answer:return answer['error']
    if answer.get('thread'):
        state['thread']=answer['thread']
    save(state)
    return answer['text']


def formatted(part):
    def wrap(m):
        if m[1] is not None:
            return '<b>'+m[1]+'</b>'
        return '<code>'+m[2]+'</code>'
    return re.sub(r'\*\*([^*\n]+)\*\*|`([^`\n]+)`',wrap,html.escape(part,quote=False))


def deliver(state):
    while state.get('outbox'):
        part=state['outbox'][0]
        tg('sendMessage',chat_id=state['owner'],text=formatted(part),parse_mode='HTML',link_preview_options={'is_disabled':True})
        state['outbox'].pop(0)
        save(state)


def main():
    os.umask(0o077)
    state=json.loads(STATE.read_text())
    ready=False
    while True:
        try:
            stage='delivery'
            deliver(state)
            stage='poll'
            updates=tg('getUpdates',offset=state.get('offset',0),timeout=20 if ready else 1,limit=1,allowed_updates=['message'])
            if not ready:
                print('Telegram polling ready',flush=True)
                ready=True
            for update in updates:
                stage='handle'
                msg=update.get('message',{})
                state['offset']=update['update_id']+1
                save(state)  # never replay a command automatically after a crash
                if time.time()-msg.get('date',0)>900:
                    if not state.get('owner') or msg.get('chat',{}).get('id')!=state['owner']:continue
                    reply='Сообщение старше 15 минут. Не выполнял. Пришлите заново, если актуально.'
                else:
                    reply=handle(msg,state)
                if reply:
                    state['outbox']=[reply[i:i+1900] for i in range(0,len(reply),1900)]
                    save(state)
        except urllib.error.HTTPError as exc:
            print('Telegram adapter:',stage,'HTTP',exc.code,flush=True)
            if stage=='delivery' and exc.code in (400,403):
                state['outbox']=[]
                save(state)
            time.sleep(5)
        except Exception as exc:
            print('Telegram adapter:',stage,type(exc).__name__,flush=True)
            time.sleep(3)


if __name__=='__main__':
    main()
