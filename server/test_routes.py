import os,unittest
from unittest.mock import patch
os.environ.setdefault('TELEGRAM_BOT_TOKEN','test')
import chat_turn as chat
import telegram_bot as bot
import midi_home as midi
import midi_mcp


class Routes(unittest.TestCase):
    def test_station_ssh_scope(self):
        with patch.object(chat, "MIDI_CLIENT") as client, patch.object(chat, "MIDI_HOSTS") as hosts:
            client.is_file.return_value = hosts.is_file.return_value = True
            for channel in ("telegram", "voice", "worker"):
                flags, hint = chat.station_access(channel, None)
                self.assertIn("127.0.0.1", " ".join(flags))
                self.assertIn("midi-ssh", hint)
            for channel in ("guest", "station", "group", "family", "unknown"):
                self.assertEqual(chat.station_access(channel, None), ([], ""))
            self.assertEqual(chat.station_access("telegram", {"name": "Повар"}), ([], ""))
            hosts.is_file.return_value = False
            self.assertEqual(chat.station_access("telegram", None), ([], ""))

    @patch.object(midi_mcp,'FAMILY_ONLY',True)
    def test_shared_tool_boundary(self):
        tools=midi_mcp.dispatch(dict(id=1,method='tools/list'))['result']['tools']
        self.assertEqual({t['name'] for t in tools},{'midi_status','midi_light','site_publish'})
        for name in ['task_lookup','agent_list','agent_save']:
            with self.assertRaises(ValueError):midi_mcp.invoke(name,{})

    @patch.object(chat,'model_id',return_value='gpt-test')
    @patch.object(chat,'generate',return_value={'text':'ответ'})
    @patch.object(chat,'workspace',return_value='/tmp')
    def test_family_never_enters_owner_router(self,workspace,generate,model):
        with patch.object(chat.sessions,'route') as route:
            chat.answer(dict(text='/task перепиши ядро',family=True))
            route.assert_not_called()
            self.assertEqual(generate.call_args.args[-1],'family')
            self.assertIn('gpt-test',chat.answer(dict(text='какая модель',family=True))['text'])
    def test_identity(self):
        for text in ['щас какая модель у тебя выбрана','luna?','Джарвис, на какой модели работаешь?']:
            self.assertIn('gpt-test',chat.quick(text,'gpt-test')['text'])
        for text in ['какая модель телевизора?', 'какую модель выбрать?','не включай свечу','он сказал включи свечу']:
            self.assertIsNone(chat.quick(text,'gpt-test'))

    @patch.object(chat,'home')
    def test_scene(self,home):
        for q,a in [('Включи свечу на колонке','свеча'),('Включи лава-лампу','лава'),('Погаси подсветку','выкл')]:
            chat.quick(q,'model')
            home.assert_called_with(a)

    def test_actual_status(self):
        sample={'id':'demo','state':'online','capabilities':[{'state':{'brightness_level':63}}]}
        with patch.dict(os.environ,{'MIDI_ID':'demo'}),patch.object(midi,'call',return_value=sample):
            self.assertIn('63%',midi.station('status'))

    def test_format(self):
        self.assertEqual(bot.formatted('**A** & <B>'),'<b>A</b> &amp; &lt;B&gt;')


if __name__=='__main__':unittest.main()
