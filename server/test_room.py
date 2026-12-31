import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import chat_turn as chat
import conversation as sessions
import knowledge
import room
import voice_history


class Room(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.calls = []
        self.now = 10000
        for obj, key, value in [(sessions, "DB", root/"index"), (knowledge, "DB", root/"cards"),
                                (sessions, "stamp", lambda: self.now), (chat, "WORKSHOP", root),
                                (chat, "model_id", lambda: "test"), (chat, "generate", self.generate)]:
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)

    def generate(self, prompt, ref, model, channel, **kwargs):
        self.calls.append((prompt, ref, channel))
        return {"text": "OK", "thread": ref or str(uuid.uuid4())}

    def station(self, text, ref=None):
        return chat.answer(dict(text=voice_history.PREFIX + text, group=True, guest=True,
                                station_voice=True, thread=ref), station_peer=True)

    def send(self, body, caption=""):
        data = base64.b64encode(body.encode()).decode()
        return chat.answer(dict(text=caption, document=dict(name="hidden-name.txt", data=data)))["text"]

    def dm(self, text):
        return chat.answer(dict(text=text))["text"]

    def test_explicit_bidirectional_resume(self):
        self.assertIn("Подпиши", self.station("Я тебе сейчас отправлю документ в Телеграм")["text"])
        first = self.station("Выбираем видеокарту", str(uuid.uuid4()))["thread"]
        self.assertIsNone(self.calls[-1][1])
        self.assertIn("Общий", self.dm("Продолжим с колонки"))
        self.assertIn("Миди", self.dm("А если в 4K?"))
        self.assertEqual(self.calls[-1][1:], (first, "room"))
        self.assertIn("Telegram", self.calls[-1][0])
        self.assertEqual(self.station("А второй вариант?")["thread"], first)
        self.dm("/separate")
        self.assertNotEqual(self.station("тема? ", first)["thread"], first)
        self.assertNotIn("Общий", self.dm("/context"))

    def test_privileged_ref_never_resumed(self):
        owner = str(uuid.uuid4())
        with sessions.database() as c:
            sessions.activate(c, owner, "telegram")
            sessions.describe(c, owner, "раньше", "PRIVATE")
            sessions.describe(c, owner, "бюджет", "Предел 23000")
        self.assertIn("Общий", self.dm("Продолжим на колонке"))
        self.station("Сколько?", owner)
        prompt, ref, channel = self.calls[-1]
        self.assertIn("23000", prompt)
        self.assertNotIn("PRIVATE", prompt)
        self.assertIsNone(ref)
        self.assertEqual(channel, "room")
        with sessions.database() as c:
            self.assertEqual(sessions.selected(c, "telegram")["ref"], owner)

    def test_one_file_only_and_revocation(self):
        self.send("Личная запись Ананас")
        self.station("Я отправил документ в телеграм, что в нём?")
        self.assertFalse(self.calls)
        self.assertIn("Передал", self.send("Я" * 8300 + " Ананас 315 грамм " + "Б" * 8300, "Для колонки"))
        ref = self.station("Сколько весит ананас?")["thread"]
        prompt = self.calls[-1][0]
        self.assertIn("315 грамм", prompt)
        for private in ["Личная запись", "hidden-name", "/documents/"]:
            self.assertNotIn(private, prompt)
        self.assertLess(len(prompt), 8100)
        self.send("Другой файл")
        self.assertIn("Передал", self.dm("Передай последний файл на колонку"))
        new = self.station("А теперь?", ref)["thread"]
        self.assertNotEqual(ref, new)
        self.assertIn("Другой файл", self.calls[-1][0])
        self.assertNotIn("315", self.calls[-1][0])
        self.station("Закончи текущий диалог и создай новый чат", new)
        self.station("А теперь?", new)
        self.assertNotIn("Другой файл", self.calls[-1][0])
        self.assertIsNone(self.calls[-1][1])
        self.assertIn("Нет недавнего", self.dm("Отправь файл на Миди"))

    def test_guest_and_ttl(self):
        self.dm("Для колонки: Синяя лодка")
        first = self.station("Цвет?")["thread"]
        self.assertIn("лодка", self.calls[-1][0])
        chat.answer(dict(guest=True, group=True, station_voice=True, text="файл?"))
        self.assertEqual(self.calls[-1][-1], "guest")
        self.assertNotIn("лодка", self.calls[-1][0])
        with self.assertRaises(ValueError):
            chat.answer(dict(text="/history"), station_peer=True)
        self.now += room.TTL
        self.station("Цвет?", first)
        self.assertNotIn("лодка", self.calls[-1][0])
        self.assertIsNone(self.calls[-1][1])

    def test_reset_during_generation(self):
        def inflight(prompt, ref):
            self.assertIn("error", self.station("ещё вопрос"))
            self.station("новый чат")
            return {"thread": str(uuid.uuid4()), "text": "late"}
        self.assertIn("error", room.turn("первый", inflight))
        self.station("следующий")
        self.assertIsNone(self.calls[-1][1])

    def test_task_status_only(self):
        sessions.route("/task Отчёт по закрытому проекту", "telegram")
        self.assertIn("очереди", self.station("Сколько осталось до отчёта?")["text"])
        with sessions.database() as c:
            c.execute("UPDATE jobs SET state='done',result='private'")
        reply = self.station("Готов ли отчёт?")["text"]
        self.assertIn("готово", reply)
        self.assertNotIn("private", reply)
        self.assertNotIn("проект", reply)
        self.assertFalse(self.calls)
        self.station("Что с отчётом и сколько сейчас времени?")
        self.assertEqual(len(self.calls), 1)

    def test_only_direct_owner_can_delegate_room_topic_to_worker(self):
        self.dm("Для колонки: Сравнение двух моторов")
        self.dm("Продолжим с колонки")
        self.station("Сделай отчёт о продажах")
        with sessions.database() as c:
            self.assertFalse(c.execute("SELECT * FROM jobs").fetchall())
        with patch.object(voice_history, 'history', return_value=[
                (0, "посторонний текст", "[SKIP]"), (1, "какой дешевле", "второй")]):
            self.assertIn("№1", self.dm("В фоне подготовь отчёт из нашего обсуждения"))
        context = sessions.job_context(1)
        self.assertIn("моторов", context)
        self.assertIn("второй", context)
        self.assertNotIn("посторонний", context)
        self.assertIn("очереди", self.station("Как там отчёт?")["text"])

    def test_followup_preserves_adapter_instructions_and_does_not_repeat_document(self):
        prefix = voice_history.PREFIX
        follow = prefix + "Реплика без повторной активации. Верни [SKIP] по такой реплике. "
        self.dm("Для колонки: Вес картофеля 370 граммов")
        def ask(text):
            return chat.answer(dict(text=text, guest=True, group=True), station_peer=True)
        supplement = follow+"Предыдущий ответ ещё не звучал. Не повторяй выполненные действия. "
        self.assertEqual(ask(supplement+"посторонний звук")["text"], "[SKIP]")
        first = ask(prefix+"А сколько картофеля?")
        self.assertIn("370", self.calls[-1][0])
        self.assertEqual(first["thread"], ask(follow+"А если вдвое больше?")["thread"])
        self.assertEqual(self.calls[-1][0], follow+"А если вдвое больше?")
        self.assertTrue(voice_history.clarification(self.calls[-1][0]))
        self.assertEqual(voice_history.split_prompt(self.calls[-1][0])[1], "А если вдвое больше?")
        self.assertIn("новый разговор", ask("/new")["text"])
        self.assertEqual(ask(supplement+"фоновая речь")["text"], "[SKIP]")
        self.assertEqual(ask(follow+"Какая планета ближе к Солнцу?")["text"], "OK")
        self.assertIsNone(self.calls[-1][1])
        self.assertNotIn("370", self.calls[-1][0])
