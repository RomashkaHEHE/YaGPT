import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import urllib.error
from unittest.mock import patch

os.environ.setdefault('TELEGRAM_BOT_TOKEN','test')
import telegram_bot as bot
import midi_home as midi
import midi_mcp
import voice_history as history


class SelfCheck(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        s=patch.object(bot,'STATE',self.root/'state.json')
        s.start()
        self.addCleanup(s.stop)
        self.state={'owner':123,'bot_id':987,'username':'jarvis'}
        self.sample=dict(chat={'id':123,'type':'private'},text='джарвис, ты подключён к нашему семейному чату?',**{'from':{'id':123}})

    def test_unknown_shows_picker(self):
        with patch.object(bot,'turn',side_effect=AssertionError):
            text,kb=bot.handle(self.sample,self.state)
            self.assertIn('нет привязки',text)
            self.assertTrue(kb['keyboard'][0][0]['request_chat']['bot_is_member'])
            self.assertNotIn('/groups',text)

    def test_check_actual_telegram(self):
        self.state['groups']={'-7':dict(name='Семья',family=True,active=True)}
        with patch.object(bot,'tg',return_value={'status':'administrator'}) as tg:
            self.assertIn('ответы включены',bot.handle(self.sample,self.state))
            tg.assert_called_once_with('getChatMember',chat_id=-7,user_id=987)
        with patch.object(bot,'tg',side_effect=TimeoutError()):
            text,kb=bot.handle(self.sample,self.state)
            self.assertIn('не подтвердил',text)
            self.assertTrue(self.state['groups']['-7']['active'])
        with patch.object(bot,'tg',return_value={'status':'left'}):
            bot.handle(self.sample,self.state)
            self.assertNotIn('-7',self.state['groups'])

    def test_rebind_exact_unit(self):
        item={'id':'new','device_info':{'model':'YNDX-00054'},'quasar_info':{'platform':'cucumber','device_id':'correct'}}
        def missing():return urllib.error.HTTPError('test',404,'Gone',{},None)
        with patch.dict(os.environ,dict(MIDI_ID='old',MIDI_FINGERPRINT=hashlib.sha256(b'correct').hexdigest())):
            with patch.object(midi,'call',side_effect=[missing(),{'devices':[item]},dict(id='new',state='online')]):
                self.assertIn('на связи',midi.station('status'))
            item['quasar_info']['device_id']='different'
            with patch.object(midi,'call',side_effect=[missing(),{'devices':[item]}]) as req:
                with self.assertRaises(ValueError):midi.station('свеча')
                self.assertEqual(req.call_count,2)

    def test_filter(self):
        ref='11111111-2222-3333-4444-555555555555'
        p=self.root/'2026/01/01'
        p.mkdir(parents=True)
        ts=time.time()
        def row(role,text):
            return json.dumps(dict(type='response_item',timestamp=history.dt.datetime.fromtimestamp(ts,history.dt.timezone.utc).isoformat(),
                payload=dict(type='message',role=role,phase='final_answer',content=[dict(text=text)])))
        (p/f'rollout-1-{ref}.jsonl').write_text('\n'.join([row('user','other'),row('assistant','private'),
             row('user',history.PREFIX+'time?'),row('assistant','midnight')]))
        file=self.root/'events.json'
        file.write_text(json.dumps([dict(ts=ts,stage='sent',ref=ref),dict(ts=ts-100000,stage='busy')]))
        with patch.multiple(history,REPORT=file,SESSIONS=self.root):
            answer=history.recent()
            self.assertIn('midnight',answer)
            self.assertNotIn('private',answer)
            self.assertNotIn('предыдущий вопрос',answer)
            with patch.object(midi_mcp,'FAMILY_ONLY',True):
                with self.assertRaises(ValueError):midi_mcp.invoke('midi_voice_history',{})

if __name__=='__main__':unittest.main()
