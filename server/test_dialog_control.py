import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import conversation
from dialog_control import new_dialog

if os.name == 'posix':
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'audio-router'/'voice'))
    import voice_turn as voice

REQUEST = 'Джарвис, закончи текущий диалог и создай новый чат.'


class DialogControl(unittest.TestCase):
    def test_direct_command_only(self):
        for text in [REQUEST, 'Новый чат!', 'Давай начнём с чистого листа.',
                     'Пожалуйста, закрой этот разговор', 'Заверши диалог. Начни новый.',
                     'Сбрось контекст', 'Открой новый диалог, пожалуйста']:
            self.assertTrue(new_dialog(text), text)
        for text in ['Не создавай новый чат', 'Как создать новый чат?',
                     'Скажи «новый чат»', 'Создай новый чат в Telegram', 'Начни новый отчёт',
                     'Джарвис, не закончи текущий диалог и создай новый чат', 'Что значит новый чат?']:
            self.assertFalse(new_dialog(text), text)

    def test_personal_reset_keeps_history_and_separate_lane(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(conversation,'DB',Path(tmp)/'test.sqlite'):
            conversation.route('GPU','station','station-ref')
            conversation.route('/separate','telegram')
            with conversation.database() as db:
                conversation.assign(db,'telegram','personal-ref')
            self.assertIn('Новый диалог', conversation.route(REQUEST,'voice'))
            with conversation.database() as db:
                self.assertIsNone(conversation.selected(db,'telegram'))
                self.assertEqual(conversation.selected(db,'station')['ref'],'station-ref')
                self.assertTrue(db.execute("SELECT 1 FROM sessions WHERE ref='personal-ref'").fetchone())

    @unittest.skipUnless(os.name=='posix','Linux station service')
    def test_station_starts_fresh_then_resumes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(voice,'ROOT',Path(tmp)), \
                patch.object(voice.socket,'socket') as sock:
            file=Path(tmp)/'context.json'
            file.write_text(json.dumps(dict(thread='old',time=time.time())))
            remote=sock.return_value.__enter__.return_value
            remote.makefile.return_value.readline.return_value=json.dumps({'text':'Начинаем новый разговор.'}).encode()
            event={}
            command=voice.command_from(REQUEST,False)
            self.assertIn('новый разговор',voice.ask(command,event))
            self.assertEqual(event,{'control':'new'})
            self.assertFalse(file.exists())
            voice.ask('новый чат',{})
            resets=[json.loads(c.args[0]) for c in remote.sendall.call_args_list]
            self.assertEqual([x['text'] for x in resets],['/new','/new'])
            self.assertTrue(all(x['guest'] and x['group'] and x['station_voice'] for x in resets))
            remote.sendall.reset_mock()
            remote.makefile.return_value.readline.return_value=b'{"text":"ok","thread":"fresh"}'
            voice.ask('Первый вопрос',{})
            voice.ask('Следующий вопрос',{})
            turns=[json.loads(c.args[0]) for c in remote.sendall.call_args_list]
            self.assertEqual([t['thread'] for t in turns],[None,'fresh'])
            self.assertTrue(all(t['guest'] and t['group'] for t in turns))
            self.assertEqual(json.loads(file.read_text())['thread'],'fresh')

    @unittest.skipUnless(os.name=='posix','Linux station service')
    def test_wake_required(self):
        misheard=REQUEST.replace('Джарвис','Чарли')
        self.assertIsNone(voice.command_from(misheard,False))
        self.assertTrue(new_dialog(voice.command_from(misheard,True)))
        self.assertIsNone(voice.command_from('новый чат',False))
        self.assertEqual(voice.command_from('Чарли, какой прогноз?',True),'Чарли, какой прогноз?')
