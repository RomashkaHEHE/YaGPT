"""Telegram access decisions. Only trusted update metadata establishes membership."""
import re
import secrets
import time

MAX_DELEGATED = 1


def active(info):
    return info.get("status") in ("member","administrator","creator") or (
        info.get("status")=="restricted" and info.get("is_member") is True)


def member(tg,chat,uid):
    try:
        return active(tg("getChatMember",chat_id=int(chat),user_id=uid))
    except Exception:
        return False


def norm(s):
    return ' '.join(re.findall(r'[а-яa-z0-9]+',s.casefold().replace('ё','е')))


def family(state,uid,tg):
    if not uid or uid==state.get("owner"):return None
    groups=state.get('groups',{})
    eligible=[(k,g) for k,g in groups.items() if g.get('active') and g.get('family') and uid not in g.get('blocked',[])]
    eligible.sort(key=lambda t:uid not in t[1].get('members',[]))
    for k,g in eligible[:12]:
        if member(tg,k,uid):
            remember(g,uid)
            return k
    return None


def remember(g,uid):
    ids=g.setdefault('members',[])
    if uid not in ids:ids.append(uid)


def remove_member(state,key,uid):
    g=state.get('groups',{}).get(key)
    if not g:return
    g['members']=[u for u in g.get('members',[]) if u!=uid]
    g['threads']={k:t for k,t in g.get('threads',{}).items() if not k.startswith(str(uid)+':')}
    state.get('guest_dm',{}).pop(str(uid),None)
    for child in state['groups'].values():
        if child.get('parent')==key and child.get('sponsor')==uid:
            child.update(active=False,threads={},members=[])


def deactivate(state,key):
    g=state['groups'].get(key,{})
    for uid in list(g.get('members',[])):remove_member(state,key,uid)
    for child in state['groups'].values():
        if child.get('parent')==key:child.update(active=False,threads={},members=[])
    state['groups'].pop(key,None)


def clean_title(chat):
    return re.sub(r'[\r\n\x00-\x1f]',' ',chat.get('title') or 'Группа')[:90]


def status_question(text):
    q=norm(text)
    if text.strip()=='/groups':return True
    if not re.search(r'\b(групп\w*|чат\w*|семь[яею])\b',q):return False
    if re.search(r'\b(напиши|перешли|удали|отправь|пригласи|создай|работай|отвечай|подключи|зарегистрируй)\b',q):
        return False
    return bool(re.search(
        r'\b(подключен\w*|подключил\w*|видишь|виден|видно|состоишь|добавлен\w*|отобража\w*|зарегистрирован\w*|присоединился|присутствуешь)\b'
        r'|в каких (?:группах|чатах)|список (?:чатов|групп)|(?:какие|покажи|проверь|статус) .*(?:чат|групп)'
        r'|ты (?:уже )?(?:есть )?в (?:наш\w+ )?(?:семейн\w+ )?(?:чате|группе)',q))


def group_status(state,tg,text):
    q=norm(text)
    family_only='семейн' in q or 'семь' in q
    lines=[]
    verified=0
    for k,g in list(state.get('groups',{}).items()):
        if family_only and not (g.get('family') or 'сем' in norm(g['name'])):continue
        try:
            record=tg('getChatMember',chat_id=int(k),user_id=state['bot_id'])
        except Exception:
            label='в YaGPT подключён' if g.get('active') else 'есть в списке YaGPT'
            lines.append(f"«{g['name']}»: {label}, Telegram сейчас не подтвердил членство.")
            continue
        if not active(record):
            lines.append(f"«{g['name']}»: Telegram подтвердил, что я больше не участник.")
            deactivate(state,k)
        elif not g.get('active'):
            lines.append(f"«{g['name']}»: я в группе, но ответы ещё не включены.")
        else:
            verified+=1
            lines.append(f"«{g['name']}»: я в группе, ответы включены.")
        if text.strip()=='/groups':lines[-1]+=' ID: '+k
    if verified:
        return ('Да. ' if family_only else '')+'\n'.join(lines)
    missing='В YaGPT пока нет привязки семейного чата.' if family_only else 'В YaGPT пока нет привязанных групп.'
    return (('\n'.join(lines) or missing)+'\nВыберите группу ниже, чтобы подключить её как семейную. Участники получат доступ к семейному Джарвису.',pick(state,state['owner']))


def pick(state,uid):
    rid=secrets.randbelow(2**30)+1
    state.setdefault('requests',{})[str(uid)]={'id':rid,'until':time.time()+600}
    return {'keyboard':[[{'text':'Выбрать группу с Джарвисом','request_chat':{
        'request_id':rid,'chat_is_channel':False,'bot_is_member':True,'request_title':True}}]],
        'resize_keyboard':True,'one_time_keyboard':True}


def enable(state,chat,uid,tg,notify):
    key=str(chat['id'])
    if chat.get('type') not in ('group','supergroup') or not key.startswith('-'):return 'Нужна группа Telegram.'
    groups=state.setdefault('groups',{})
    g=groups.get(key,{})
    if uid==state['owner']:
        g.update(name=clean_title(chat),active=True,family=True,sponsor=uid,parent=None)
        groups[key]=g
        return 'Подключил «'+g['name']+'». Участники могут писать мне лично и обращаться в группе. Не вижу сообщения, которые Telegram мне не доставляет.'
    parent=family(state,uid,tg)
    if not parent:return 'Подключать группы могут только участники семейной группы.'
    if g.get('active'):return 'Эта группа уже подключена.'
    count=sum(x.get('active',False) and x.get('sponsor')==uid for x in groups.values())
    if count>=MAX_DELEGATED:
        if not g.get('requested'):
            g.update(name=clean_title(chat),requested=True,sponsor=uid,parent=parent)
            groups[key]=g
            notify('Запрос второй группы «'+g['name']+'». Чтобы разрешить, ответьте «Разрешаю группу '+key+'».')
        return 'Передал запрос владельцу. До решения группа отключена.'
    g.update(name=clean_title(chat),active=True,family=False,sponsor=uid,parent=parent)
    groups[key]=g
    notify('Участник семьи подключил группу «'+g['name']+'». Участники могут общаться только в ней. Отключение: «Отключи группу '+key+'».')
    return 'Подключил «'+g['name']+'». Здесь можно задавать вопросы, но доступ к другим чатам не передаётся.'


def private_control(msg,state,tg,notify):
    uid=msg['from']['id']
    owner=uid==state['owner']
    groups=state.setdefault('groups',{})
    text=msg.get('text','').strip()
    q=norm(text)
    if msg.get('forward_origin') or msg.get('forward_date'):return
    if owner:
        op=re.fullmatch(r'(разрешаю|отключи|отклони) группу (-\d+)[.!]?',text.casefold())
        if op:
            key=op[2]
            g=groups.get(key)
            if not g:return 'Не нашёл такую группу.'
            if op[1]!='разрешаю':
                deactivate(state,key)
                return 'Группа отключена.'
            if not g.get('requested') or not family(state,g.get('sponsor'),tg):return 'Нет действующего запроса.'
            g.update(active=True,family=False,requested=False)
            return 'Разрешил общение в дополнительной группе.'
        if status_question(text):return group_status(state,tg,text)
    shared=msg.get('chat_shared')
    if shared:
        req=state.get('requests',{}).pop(str(uid),{})
        if req.get('id')!=shared.get('request_id') or time.time()>req.get('until',0):return 'Срок выбора истёк. Попросите подключить чат ещё раз.'
        key=shared.get('chat_id')
        if not member(tg,key,state['bot_id']) or not member(tg,key,uid):return 'Не удалось подтвердить участников. Обратитесь ко мне в самой группе.'
        chat=tg('getChat',chat_id=key)
        if chat.get('id')!=key:return 'Группа не подтверждена.'
        return enable(state,chat,uid,tg,notify)
    if re.search(r'\b(не|никогда|если|пример|цитата|переведи|почему|объясни|как)\b',q) or '?' in text:return
    if not re.search(r'\b(чат\w*|групп\w*)\b',q) or not re.search(r'\b(работай|подключи|подключись|отвечай|зарегистрируй|начни работать)\b',q):return
    if not owner and not family(state,uid,tg):return
    candidates=[g for g in groups.values() if g.get('added_by')==uid and not g.get('active') and not g.get('removed')]
    named=[g for g in candidates if norm(g['name']) and (norm(g['name']) in q or ('семейн' in q and 'семь' in norm(g['name'])))]
    if len(named)==1:
        chat_id=next(k for k,g in groups.items() if g is named[0])
        if member(tg,chat_id,state['bot_id']) and member(tg,chat_id,uid):
            return enable(state,dict(id=int(chat_id),type='group',title=named[0]['name']),uid,tg,notify)
    return ('Выберите группу, в которую меня уже добавили. Telegram не показывает мне полный список старых чатов.',pick(state,uid))
