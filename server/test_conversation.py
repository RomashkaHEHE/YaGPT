import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import conversation as c


class Conversation(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        loc=patch.object(c,'DB',Path(tmp.name)/'test.sqlite')
        loc.start()
        self.addCleanup(loc.stop)

    @unittest.skipIf(os.name=='nt','Linux file lock; run on the server')
    def test_idle_return_and_channels(self):
        with patch.object(c,'stamp',return_value=100):
            c.route('вопрос','telegram','first')
        seen=[]
        def run(ref):
            seen.append(ref)
            return {'thread':ref or 'second'}
        with patch.object(c,'stamp',return_value=200):
            c.owner_turn('вопрос','station',run)
        with patch.object(c,'stamp',return_value=3800):
            c.owner_turn('вопрос','voice',run)
            c.route('/resume','telegram')
            c.owner_turn('вопрос','station',run)
        self.assertEqual(seen,['first',None,'first'])

    def test_jobs_survive_context_change(self):
        self.assertIn('№1',c.route('Так, сделай отчёт о продажах','telegram'))
        c.route('/new','telegram')
        self.assertIn('в очереди',c.route('Сколько осталось до отчёта?','station'))
        with c.database() as db:
            db.execute("UPDATE jobs SET state='done',result='42'")
        self.assertIn('42',c.route('/result 1','station'))
        self.assertEqual(c.notifications()['job'],1)
        self.assertEqual(c.notifications(1),{})
        self.assertIsNone(c.route('Не делай отчёт о продажах','telegram'))

    def test_topic_and_ambiguity(self):
        with c.database() as db:
            c.activate(db,'gpu','telegram')
            c.describe(db,'gpu','Выбор видеокарты','RTX 4070, пароль=проверка')
            c.activate(db,'mail','station')
        self.assertIn('Вернулся',c.route('Вернись к разговору о видеокартах','station'))
        self.assertNotIn('пароль',c.route('/history','station'))
        with c.database() as db:
            c.describe(db,'mail','Купил видеокарту','второй вариант')
        self.assertIn('/resume',c.route('Верни разговор про видеокарты','telegram'))
        with c.database() as db:self.assertEqual(c.current(db)['ref'],'gpu')

    def test_tokens(self):
        c.usage('station','test',dict(input_tokens=100,cached_input_tokens=80,output_tokens=5))
        self.assertIn('80.0%',c.route('/usage','telegram'))
        c.usage('telegram','test',dict(input_tokens=220,cached_input_tokens=180,output_tokens=11),
                dict(input_tokens=100,cached_input_tokens=80,output_tokens=5))
        self.assertIn('Вход: 220, из кэша 180',c.route('/usage','telegram'))

    def test_handoff(self):
        c.route('GPU','station','gpu')
        c.route('/separate','telegram')
        with c.database() as db:
            c.assign(db,'telegram','newtopic')
            self.assertEqual(c.selected(db,'station')['ref'],'gpu')
            self.assertEqual(c.selected(db,'voice')['ref'],'newtopic')
        self.assertIn('№1',c.route('Джарвис, я тебе отправлю в телеграм','station'))
        with c.database() as db:
            self.assertEqual(c.selected(db,'telegram')['ref'],'gpu')
        c.route('/separate','telegram')
        c.route('/resume 2','telegram')
        with c.database() as db:
            self.assertEqual(c.selected(db,'station')['ref'],'gpu')
            self.assertEqual(c.selected(db,'voice')['ref'],'newtopic')


if __name__=='__main__':unittest.main()
