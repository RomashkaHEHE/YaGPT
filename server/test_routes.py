import os,unittest
from unittest.mock import patch
os.environ.setdefault('TELEGRAM_BOT_TOKEN','test')
import chat_turn as chat
import telegram_bot as bot
import midi_home as midi


class Routes(unittest.TestCase):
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
