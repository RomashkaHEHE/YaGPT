"""Personal Telegram adapter. Owner pairing is mandatory, only private chats."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import socket
import time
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
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(905)
        s.connect('/run/yagpt-dialog.sock')
        s.sendall(json.dumps(dict(text=text,thread=thread)).encode()+b'\n')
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
        return 'Текст сразу передаётся Джарвису. Голосовые — через RouterAI с подтверждением. /new — новый диалог.'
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
    except Exception:
        return 'Ответ не получен. Не повторяйте действие, пока не проверите результат.'
    if 'error' in answer:return answer['error']
    state['thread']=answer['thread']
    save(state)
    return answer['text']


def main():
    os.umask(0o077)
    state=json.loads(STATE.read_text())
    while True:
        try:
            for update in tg('getUpdates',offset=state.get('offset',0),timeout=20,limit=1,allowed_updates=['message']):
                msg=update.get('message',{})
                state['offset']=update['update_id']+1
                save(state)  # never replay a command automatically after a crash
                if time.time()-msg.get('date',0)>900:continue
                reply=handle(msg,state)
                if reply:
                    for part in range(0,len(reply),1900):
                        tg('sendMessage',chat_id=state['owner'],text=reply[part:part+1900],link_preview_options={'is_disabled':True})
        except Exception as exc:
            print('Telegram adapter:',type(exc).__name__,flush=True)
            time.sleep(3)


if __name__=='__main__':
    main()
