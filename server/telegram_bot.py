"""Personal Telegram adapter. Owner pairing is mandatory. Group replies are opt-in."""
import base64
import hashlib
import hmac
import html
import json
import os
from pathlib import Path
import re
import socket
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import family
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


def turn(text,thread,**meta):
    return relay(dict(text=text,thread=thread,**meta))


def relay(payload):
    line=json.dumps(payload).encode()+b'\n'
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


def family_answer(state,entry,text,*,group):
    if not text or len(text)>4000:
        return 'Пришлите вопрос текстом до 4000 символов.'
    ref=entry.get('thread') if time.time()-entry.get('last',0)<3600 else None
    try:
        reply=turn(text,ref,group=group,family=True)
    except Exception as exc:
        print('Family relay:',type(exc).__name__,flush=True)
        return 'Нет ответа от Джарвиса. Проверьте результат перед повтором.'
    if reply.get('error'):return reply['error']
    if reply.get('thread'):
        entry.clear()
        entry.update(thread=reply['thread'],last=time.time())
        save(state)
    return reply['text']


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
    if not msg.get('from',{}).get('is_bot'):
        control=family.private_control(msg,state,tg,lambda note:enqueue(state,note,state['owner']))
        if control is not None:
            save(state)
            return control
    if uid!=state['owner']:
        if not family.family(state,uid,tg):return
        if text in ('/start','/help'):
            return 'Я Джарвис. Могу искать в интернете, отвечать на вопросы и управлять подсветкой Миди. Это отдельный разговор. Можно писать или присылать голосовые до 45 секунд.'
        entry=state.setdefault('guest_dm',{}).setdefault(str(uid),{})
        if text=='/new':
            entry.clear()
            save(state)
            return 'Начат новый разговор.'
        if 'voice' in msg:
            entry.pop('pending',None)
            save(state)
            try: words=voice_text(msg['voice'])
            except Exception:return 'Не удалось распознать голосовое.'
            if not words or len(words)>2800:return 'Не удалось выделить короткую команду.'
            entry['pending']={'text':words,'expires':time.time()+300}
            save(state)
            return 'Распознано: '+words+'\n\n/ok — выполнить, /cancel — отменить.'
        pending=entry.pop('pending',None)
        save(state)
        if text=='/cancel':return 'Черновик отменён.'
        if text=='/ok':
            if not pending or pending['expires']<time.time():return 'Нет активного черновика.'
            text=pending['text']
        return family_answer(state,entry,text,group=False)
    if text=='/new':
        state.pop('pending',None)
    if text in ('/format','/demo'):
        return DEMO
    if text.startswith('/start') or text=='/help':
        return ('# Джарвис\n\n/status — Миди и агент · /model — модель · /light — свет\n\n'
                '/task задание — запустить в фоне · /tasks — список · /result 1 — результат\n\n'
                '/new — новый диалог · /history — архив · /resume 1 — продолжить · /usage — кэш\n\n'
                '/context — текущий диалог · /separate — отделить Telegram · /join — вернуться · /link 1 — объединить каналы на диалоге №1\n\n'
                '/groups — группы · /format — пример оформления\n\nГолосовое до 45 секунд: /ok — выполнить, /cancel — отменить.')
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
        answer=turn(text,state.get('thread'),channel='voice') if pending and msg.get('text','').strip()=='/ok' else turn(text,state.get('thread'))
    except Exception as exc:
        print('Codex relay:',type(exc).__name__,flush=True)
        return 'Ответ не получен. Не повторяйте действие, пока не проверите результат.'
    if 'error' in answer:return answer['error']
    state.pop('thread',None)  # server owns the shared personal session
    save(state)
    return answer['text']


def formatted(part):
    def wrap(m):
        if m[1] is not None:
            return '<b>'+m[1]+'</b>'
        return '<code>'+m[2]+'</code>'
    return re.sub(r'\*\*([^*\n]+)\*\*|`([^`\n]+)`',wrap,html.escape(part,quote=False))


DEMO=r"""# Математика и физика

**Энергия покоя**

$$E=mc^2$$

**Интеграл**

$$\int_0^1 x^2\,dx=\frac{1}{3}$$

**Квадратное уравнение**

$$x=\frac{-b\pm\sqrt{b^2-4ac}}{2a}$$

| Величина | Единица |
|---|---|
| Энергия | Джоуль |
| Масса | Килограмм |"""


def membership(event,state):
    chat=event['chat']
    if chat.get('type') not in ('group','supergroup'):return
    groups=state.setdefault('groups',{})
    key=str(chat['id'])
    if not family.active(event['new_chat_member']):
        family.deactivate(state,key)
    else:
        sponsor=event.get('from',{}).get('id')
        if key in groups or sponsor==state.get('owner') or family.family(state,sponsor,tg):
            groups.setdefault(key,{}).update(name=family.clean_title(chat),added_by=sponsor)
    save(state)


def member_event(event,state):
    key=str(event['chat']['id'])
    g=state.get('groups',{}).get(key)
    person=event['new_chat_member']['user']
    if not g or not g.get('active') or person.get('is_bot'):return
    if family.active(event['new_chat_member']):family.remember(g,person['id'])
    else:family.remove_member(state,key,person['id'])
    save(state)


def group_reply(msg,state):
    uid=msg.get('from',{}).get('id')
    if not uid or not state.get('owner') or msg.get('sender_chat') or msg.get('from',{}).get('is_bot'):return
    owner=uid==state['owner']
    chat=msg['chat']
    gid=str(chat['id'])
    text=msg.get('text','').strip()
    username=state.get('username')
    if not username:return
    suffix='@'+username.lower()
    groups=state.setdefault('groups',{})
    g=groups.get(gid)
    if msg.get('left_chat_member'):
        family.remove_member(state,gid,msg['left_chat_member']['id'])
        save(state)
        return
    if g and g.get('active'):
        for person in msg.get('new_chat_members',[]):
            if not person.get('is_bot'):family.remember(g,person['id'])
        if uid not in g.get('blocked',[]) and not owner:family.remember(g,uid)
        save(state)
    replied=bool(state.get('bot_id') and msg.get('reply_to_message',{}).get('from',{}).get('id')==state['bot_id'])
    addressed=re.match(r'^(?:'+re.escape(suffix)+r'|джарвис|jarvis)(?:[ ,:!]+|$)',text,re.I)
    directed=bool(replied or addressed)
    if addressed:text=text[addressed.end():].strip()
    q=family.norm(text)
    if text.lower()=='/bind'+suffix or (directed and q in ('работай здесь','работай тут','подключи этот чат','подключись к чату','отвечай здесь','работай в этом чате')):
        if msg.get('forward_origin') or msg.get('forward_date'):return
        if not owner and not family.family(state,uid,tg):return
        answer=family.enable(state,chat,uid,tg,lambda note:enqueue(state,note,state['owner']))
        save(state)
        return answer
    if not g or not g.get('active'):return
    if (owner or uid==g.get('sponsor')) and (text.lower()=='/unbind'+suffix or (directed and q=='отключи этот чат')):
        family.deactivate(state,gid)
        save(state)
        return 'Ответы в группе отключены.'
    if owner and text.lower() in ('/allow'+suffix,'/revoke'+suffix):
        target=msg.get('reply_to_message',{}).get('from',{}).get('id')
        if not target or target==uid:return 'Ответьте на сообщение участника.'
        blocked=set(g.get('blocked',[]))
        if text.lower().startswith('/allow'):
            blocked.discard(target)
            family.remember(g,target)
        else:
            blocked.add(target)
            family.remove_member(state,gid,target)
        g['blocked']=sorted(blocked)
        save(state)
        return 'Права обновлены.'
    if uid in g.get('blocked',[]):return
    if text.lower()=='/format'+suffix:return DEMO
    topic=str(msg.get('message_thread_id',0)) if msg.get('is_topic_message') else '0'
    key=f'{uid}:{topic}'
    threads=g.setdefault('threads',{})
    if text.lower()=='/new'+suffix:
        threads.pop(key,None)
        save(state)
        return 'Начат новый разговор.'
    if text.lower().startswith('/ask'+suffix+' '):text=text[len(suffix)+5:].strip()
    elif not directed:return
    if not text:return 'Я здесь. Что нужно?'
    lane=threads.setdefault(key,{})
    if g.get('family'):
        return family_answer(state,lane,text,group=True)
    if not owner:
        if not g.get('family') and g.get('parent') and not family.family(state,g['sponsor'],tg):
            return
        answer=family.chat_guest(state,uid,lane,text,fetch,ROUTER)
        save(state)
        return answer
    ref=lane.get('thread') if time.time()-lane.get('last',0)<3600 else None
    reply=turn(text,ref,group=True)
    if reply.get('error'):return 'Ответ группы не получен.'
    threads[key]=dict(thread=reply['thread'],last=time.time())
    save(state)
    return reply['text']


def rich(text):
    return bool(re.search(r'(?m)^#{1,6} |^\s*\|.*\||^\s*~~~|^\s*\x60{3}|\$[^$\n]+\$|\$\$|^> |^[-*] ',text))


def enqueue(state,reply,chat,topic=None):
    data=state.setdefault('outbox',[])
    if isinstance(reply,tuple):
        text,markup=reply
        data.append(dict(chat=chat,text=text,markup=markup))
        save(state)
        return
    while reply:
        cut=len(reply)
        if cut>3600:
            cut=reply.rfind('\n\n',0,3600)
            if cut<1:cut=reply.rfind('\n',0,3600)
            if cut<1:cut=3600
        data.append(dict(chat=chat,text=reply[:cut],topic=topic))
        reply=reply[cut:].lstrip('\n')
    save(state)


def deliver(state):
    while state.get('outbox'):
        item=state['outbox'][0]
        if isinstance(item,str):item=dict(chat=state['owner'],text=item)
        target={'chat_id':item['chat']}
        if item.get('topic'):target['message_thread_id']=item['topic']
        if item.get('markup'):target['reply_markup']=item['markup']
        part=item['text']
        sent=False
        if rich(part):
            try:
                tg('sendRichMessage',**target,rich_message={'markdown':part})
                sent=True
            except urllib.error.HTTPError as e:
                if e.code not in (400,404):raise
        if not sent:
            try:
                tg('sendMessage',**target,text=formatted(part),parse_mode='HTML',link_preview_options={'is_disabled':True})
            except urllib.error.HTTPError as e:
                if e.code!=400:raise
                tg('sendMessage',**target,text=part,link_preview_options={'is_disabled':True})
        state['outbox'].pop(0)
        save(state)


def completed(state):
    if not state.get('owner'):return
    result=relay({'notifications':state.get('delivered')})
    if result.get('job') and result['job']!=state.get('delivered'):
        state['delivered']=result['job']
        enqueue(state,result['text'],state['owner'])
    elif state.pop('delivered',None):save(state)


def main():
    os.umask(0o077)
    state=json.loads(STATE.read_text())
    ready=False
    next_check=0
    while True:
        try:
            stage='delivery'
            deliver(state)
            if not ready:
                me=tg('getMe')
                state.update(username=me['username'],bot_id=me['id'])
                save(state)
            if time.monotonic()>=next_check:
                next_check=time.monotonic()+35
                try:completed(state)
                except Exception as e:print('Notification check:',type(e).__name__,flush=True)
                if state.get('outbox'):continue
            stage='poll'
            updates=tg('getUpdates',offset=state.get('offset',0),timeout=15 if ready else 1,limit=1,allowed_updates=['message','my_chat_member','chat_member'])
            if not ready:
                print('Telegram polling ready',flush=True)
                ready=True
            for update in updates:
                stage='handle'
                state['offset']=update['update_id']+1
                save(state)
                if 'my_chat_member' in update:
                    membership(update['my_chat_member'],state)
                    continue
                if 'chat_member' in update:
                    member_event(update['chat_member'],state)
                    continue
                msg=update.get('message',{})
                chat=msg.get('chat',{})
                group=chat.get('type') in ('group','supergroup')
                if time.time()-msg.get('date',0)>900:
                    if not state.get('owner') or chat.get('id')!=state['owner']:continue
                    reply='Сообщение старше 15 минут. Не выполнял. Пришлите заново, если актуально.'
                else:
                    reply=group_reply(msg,state) if group else handle(msg,state)
                if reply:enqueue(state,reply,chat['id'],msg.get('message_thread_id') if group and msg.get('is_topic_message') else None)
        except urllib.error.HTTPError as exc:
            print('Telegram adapter:',stage,'HTTP',exc.code,flush=True)
            if stage=='delivery' and exc.code in (400,403) and state.get('outbox'):
                state['outbox'].pop(0)
                save(state)
            time.sleep(5)
        except Exception as exc:
            print('Telegram adapter:',stage,type(exc).__name__,flush=True)
            time.sleep(3)


if __name__=='__main__':
    main()
