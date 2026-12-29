"""Read-only status and fixed light scenes of the paired YNDX-00054."""
import json
import os
import re
import sys
import urllib.request

SCENES = {"свеча":"candle", "ночь":"night", "лава":"lava_lamp", "выкл":"inactive"}
KIND = "devices.capabilities.color_setting"


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def call(path, body=None):
    req=urllib.request.Request('https://api.iot.yandex.net/v1.0/'+path,
        json.dumps(body).encode() if body else None,
        {'Authorization':'Bearer '+os.environ['YANDEX_IOT_TOKEN'],'Content-Type':'application/json'})
    with urllib.request.build_opener(Direct).open(req,timeout=6) as r:
        return json.load(r)


def station(action):
    did=os.environ['MIDI_ID']
    if not re.fullmatch('[a-zA-Z0-9_-]{1,100}',did):raise ValueError()
    device=call('devices/'+did)
    if device.get('id')!=did:raise ValueError()
    caps=device.get('capabilities') or []
    if action=='status':
        data=['Миди · '+('на связи' if device.get('state')=='online' else 'связь не подтверждена')]
        for c in caps:
            value=c.get('state') or {}
            if 'brightness_level' in value:
                data.append('Яркость дисплея: '+str(value['brightness_level'])+'%'+(' (авто)' if value.get('brightness_auto_mode_enabled') else ''))
            if value.get('instance')=='do_not_disturb' and isinstance(value.get('is_do_not_disturb_enabled'),bool):
                data.append('Не беспокоить: '+('вкл' if value['is_do_not_disturb_enabled'] else 'выкл'))
        return '\n'.join(data)
    scene=SCENES[action]
    if device.get('state')!='online':return 'Миди не в сети.'
    if not any(c['type']==KIND and any(x['id']==scene for x in c['parameters']['color_scene']['scenes']) for c in caps):
        return 'Миди не объявила эту сцену.'
    result=call('devices/actions',{'devices':[{'id':did,'actions':[{'type':KIND,'state':{'instance':'scene','value':scene}}]}]})
    for d in result.get('devices',[]):
        if d.get('id')!=did:continue
        for c in d.get('capabilities',[]):
            v=c.get('state') or {}
            if c.get('type')==KIND and v.get('instance')=='scene' and (v.get('action_result') or {}).get('status')=='DONE':
                return 'Световая сцена выключена.' if scene=='inactive' else 'На Миди включена сцена «'+action+'».'
    return 'Яндекс не подтвердил переключение.'


if __name__=='__main__':
    try:
        action=json.loads(sys.stdin.buffer.readline(256))['action']
        print(json.dumps({'text':station(action)}))
    except Exception as e:
        print(json.dumps({'error':'Не удалось получить подтверждение от Яндекса.'}))
