import base64
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('TELEGRAM_BOT_TOKEN','test')
import chat_turn
import conversation as sessions
import knowledge as k
import local_clock
import midi_mcp
import telegram_bot as bot


class Knowledge(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        for obj,name,value in [(k,'DB',self.root/'knowledge.sqlite'),(k,'SOCKET',self.root/'missing'),
                               (sessions,'DB',self.root/'history.sqlite'),(bot,'STATE',self.root/'state.json')]:
            p=patch.object(obj,name,value)
            p.start()
            self.addCleanup(p.stop)

    def test_calendar_and_whole_query(self):
        with patch.dict(os.environ,{'YAGPT_TIMEZONE':'Asia/Yekaterinburg'}):
            instant=dt.datetime(2026,12,31,20,5,tzinfo=dt.timezone.utc)
            self.assertEqual(local_clock.answer("Джарвис, сколько время?",instant),"Сейчас 1:05.")
            self.assertIn("1 января 2027",local_clock.answer("Какое сегодня число?",instant))
            self.assertIn("пятница",local_clock.answer("Какой сегодня день недели?",instant))
            for q in ["Сколько времени до ужина?", "Который час в Берлине?", "Сколько времени, и какая погода?",
                      "Дай рецепт на сегодня", "Сколько времени осталось?", "Когда было это время?"]:
                self.assertIsNone(local_clock.answer(q,instant))

    def test_seeds_and_retirement(self):
        cards=json.loads(k.SEED.read_text(encoding="utf-8-sig"))
        k.install(cards)
        for word in ('h2','q3','p3','a1','deg'):
            self.assertEqual(k.search(word)[0]['id'],'midi.display.segments')
        self.assertIn("midi.audio.filter",k.context("промежуточная обработка аудио"))
        self.assertFalse(k.context("Джарвис, сколько времени?"))
        first=cards[0]
        older=first['summary']
        first['summary']='Изменение только в тестовой копии.'
        k.install(cards)
        self.assertEqual(k.read(first['id'],1)['summary'],older)
        self.assertEqual(k.read(first['id'])['version'],2)
        with k.database() as c:k.retire(c,'seed',set())
        self.assertEqual(k.search('p3'),[])
        k.install(cards)
        self.assertEqual(k.search('p3')[0]['id'],'midi.display.segments')

    def test_scope_and_history(self):
        for lane in ['guest','station','family','group','worker']:
            self.assertIsNone(k.remember('Запомни секретную фразу',lane))
        with patch.object(midi_mcp,'OWNER_MEMORY',False):
            with self.assertRaises(ValueError):midi_mcp.invoke('knowledge_search',{'query':'текст'})
        self.assertFalse(k.DB.exists())
        with patch.object(midi_mcp,'OWNER_MEMORY',True):
            self.assertIn('Личная заметка',k.remember('Запомни, что сорт базилика называется Арарат.','telegram'))
            self.assertIn('Арарат',k.context('Как называется сорт базилика?'))
            self.assertNotIn('пароль', k.remember('Запомни: пароль=qwerty','voice'))
            result=midi_mcp.invoke('research_save',dict(title='Тест',body='Обрыв подписки',sources=['test.py']))
            ref=json.loads(result['content'][0]['text'])['id']
            self.assertEqual(k.read(ref)['status'],'unverified')
            with patch.object(midi_mcp,'FAMILY_ONLY',True):
                with self.assertRaises(ValueError):midi_mcp.invoke('knowledge_read',{'id':ref})

    def test_old_facts_and_locked_handoff(self):
        with sessions.database() as c:
            sessions.activate(c,'one','telegram')
            sessions.describe(c,'one','Первое сообщение','Привет')
            sessions.describe(c,'one','Тест с шумоподавлением','Сравнили три варианта')
            sessions.describe(c,'one','Следующий вопрос','Один')
            for i in range(225):sessions.activate(c,str(i),'telegram')
            self.assertEqual(sessions.topics(c,'шумодав')[0]['ref'],'one')
            sessions.describe(c,'224','Аудиомаршрутизатор','Работает')
            self.assertEqual(sessions.topics(c,'аудиозапись'),[])
        sessions.route('/task продолжай исследование','telegram')
        sessions.route('/new','telegram')
        self.assertIn('Аудиомаршрутизатор',sessions.job_context(1))
        self.assertNotIn('шумоподавлением',sessions.job_context(1))

    def test_file_import(self):
        encoded=base64.b64encode(('А'*2800+'\nМаркировка гидропоники Стрелка').encode()).decode()
        doc=dict(name='garden.md',data=encoded)
        with patch.object(chat_turn,'WORKSHOP',self.root):
            reply=chat_turn.answer(dict(text='',document=doc,thread=None))
            self.assertIn('Разделов в поиске: 2',reply['text'])
            self.assertTrue(k.search('гидропоники Стрелка',raw=True))
            self.assertEqual(len(list((self.root/'documents').glob('*'))),1)
            with self.assertRaises(ValueError):chat_turn.answer(dict(text='',document=doc,guest=True,group=True))
            with self.assertRaises(ValueError):k.document(dict(doc,name='../bad.txt'),self.root)
            with self.assertRaises(ValueError):k.document(dict(doc,data='AA=='),self.root)

    def test_bot_file_gate(self):
        data={'document':dict(file_name='d.md',file_id='123'),'chat':{'type':'private','id':2},'from':{'id':2}}
        with patch.object(bot,'tg',return_value={'file_path':'documents/d.md'}) as tg, \
             patch.object(bot,'fetch',return_value=b'Hello'),patch.object(bot,'turn',return_value={'text':'ok'}) as turn:
            bot.handle(data,{'owner':1})
            tg.assert_not_called()
            self.assertEqual(bot.handle(data,{'owner':2}),'ok')
            self.assertEqual(turn.call_args.kwargs['document']['data'],'SGVsbG8=')

    def test_no_memory_context_for_others(self):
        with patch.object(chat_turn,'WORKSHOP',self.root),patch.object(chat_turn,'monitored',return_value=True), \
             patch.object(k,'context',side_effect=AssertionError), \
             patch.object(chat_turn.subprocess,'run') as run:
            run.return_value.stdout=b''
            for ch in ('family','guest','station','group','room'):
                chat_turn.generate('Вопрос',None,'test',ch,directory=self.root)
                self.assertNotIn('--knowledge',' '.join(run.call_args.args[0]))
                self.assertNotIn('--announce',' '.join(run.call_args.args[0]))
            chat_turn.generate('Тест',None,'test','telegram',profile=dict(name='Повар',purpose='готовить',sites=[]))
            self.assertNotIn('--knowledge',' '.join(run.call_args.args[0]))
