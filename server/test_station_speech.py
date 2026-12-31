import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import chat_turn
import midi_mcp
import station_speech as speech


class Speech(unittest.TestCase):
    def test_explicit_private_request_only(self):
        with patch.object(speech,'announce',return_value={'text':'ok'}) as speak:
            self.assertIsNone(speech.literal('Как сказать на колонке: привет?'))
            self.assertIsNone(speech.literal('Не произноси на колонке: привет'))
            self.assertIsNone(speech.literal('Скажи на станции сколько времени'))
            self.assertEqual(speech.literal('Джарвис, скажи на колонке: «Тест!»'),{'text':'ok'})
            speak.assert_called_once_with('Тест!')

    def test_room_is_verified_by_server(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(chat_turn.sessions,'DB',Path(tmp)/'test.sqlite'), \
                patch.object(chat_turn,'model_id',return_value='demo'),patch.object(chat_turn,'generate',return_value={'text':'ok'}) as gen:
            message=dict(guest=True,group=True,text='Скажи на колонке: не надо',station_voice=True)
            chat_turn.answer(message)
            self.assertEqual(gen.call_args.args[3],'guest')
            chat_turn.answer(message,station_peer=True)
            self.assertEqual(gen.call_args.args[3],'room')
        with patch.object(midi_mcp,'ANNOUNCE',False):
            with self.assertRaises(ValueError):midi_mcp.invoke('midi_speak',{'text':'test'})

    def test_player_result_and_text_is_not_shell(self):
        message="Кавычки ' $() ; и пробелы"
        with patch.object(speech,'synthesize',return_value=bytes(9600)),patch.object(speech.subprocess,'run') as run:
            run.return_value=subprocess.CompletedProcess([],0,b'')
            self.assertIn('error',speech.announce(message))
            self.assertNotIn(message,str(run.call_args))
            run.return_value=subprocess.CompletedProcess([],73,b'')
            self.assertIn('error',speech.announce(message))
            run.return_value=subprocess.CompletedProcess([],0,b'PLAYBACK_FINISHED\n')
            self.assertIn('text',speech.announce(message))
            run.side_effect=subprocess.TimeoutExpired([],55)
            self.assertIn('error',speech.announce(message))
            self.assertEqual(run.call_count,4)
