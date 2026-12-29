import hashlib, tempfile, time, unittest, os
from pathlib import Path
from unittest.mock import patch
import telegram_bot as bot


def message(uid, text):
    return {"from":{"id":uid},"chat":{"id":uid,"type":"private"},"text":text}


class TestBot(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        loc=patch.object(bot,"STATE",Path(tmp.name)/"state.json")
        loc.start()
        self.addCleanup(loc.stop)
        self.state={"proof":hashlib.sha256(b"example").hexdigest(),"expires":time.time()+60}

    def test_pairing(self):
        self.assertIsNone(bot.handle(message(2,"/start wrong"),self.state))
        msg=message(1,"/start example")
        msg['chat']['type']='group'
        self.assertIsNone(bot.handle(msg,self.state))
        bot.handle(message(1,"/start example"),self.state)
        self.assertNotIn("proof",self.state)
        self.assertIsNone(bot.handle(message(2,"/start example"),self.state))
        self.assertEqual(self.state['owner'],1)

    def test_voice_confirm(self):
        self.state={'owner':1}
        with patch.object(bot,'voice_text',return_value='привет'), patch.object(bot,'turn',return_value={'text':'ответ','thread':'a'}) as turn:
            bot.handle({**message(1,''),'voice':{'duration':2}},self.state)
            bot.handle(message(2,'/ok'),self.state)
            turn.assert_not_called()
            self.assertEqual(bot.handle(message(1,'/ok'),self.state),'ответ')
            bot.handle(message(1,'/ok'),self.state)
            turn.assert_called_once_with('привет',None,channel='voice')
            bot.handle(message(1,'дальше'),self.state)
            turn.assert_called_with('дальше',None)
            bot.handle(message(1,'/new'),self.state)
            self.assertNotIn('thread',self.state)

    def test_delivery_recovers_without_second_codex_turn(self):
        state={'owner':1,'outbox':['first','second']}
        with patch.object(bot,'tg',side_effect=[{},TimeoutError(),{}]) as tg:
            with self.assertRaises(TimeoutError):bot.deliver(state)
            self.assertEqual(state['outbox'],['second'])
            bot.deliver(state)
            self.assertEqual([x.kwargs['text'] for x in tg.call_args_list],['first','second','second'])

    def test_remote_turn_uses_stdin(self):
        with patch.dict(os.environ,{'YAGPT_RELAY':'relay@example.org'}), patch.object(bot.subprocess,'run') as run:
            run.return_value.stdout=b'{"text":"ok"}'
            self.assertEqual(bot.turn('private text',None)['text'],'ok')
            self.assertNotIn('private text',str(run.call_args.args))
            self.assertIn(b'private text',run.call_args.kwargs['input'])

    def test_group_scope(self):
        state={'owner':1,'username':'jarvis','thread':'private'}
        msg=message(1,'/ask@jarvis привет')
        msg['chat']={'type':'supergroup','id':-3,'title':'Family'}
        with patch.object(bot,'turn',return_value={'text':'ответ','thread':'fam'}) as turn:
            self.assertIsNone(bot.group_reply(msg,state))
            bot.group_reply({**msg,'text':'/bind@jarvis'},state)
            self.assertIsNone(bot.group_reply({**msg,'from':{'id':2}},state))
            self.assertEqual(bot.group_reply(msg,state),'ответ')
            turn.assert_called_once_with('привет',None,group=True)
            self.assertEqual(state['thread'],'private')
            bot.enqueue(state,bot.DEMO,-3,123)
            with patch.object(bot,'tg') as tg:
                bot.deliver(state)
                tg.assert_called_once_with('sendRichMessage',chat_id=-3,message_thread_id=123,rich_message={'markdown':bot.DEMO})

    def test_rich_fallback(self):
        state={'owner':1,'outbox':[bot.DEMO]}
        error=bot.urllib.error.HTTPError('test',400,'bad request',{},None)
        with patch.object(bot,'tg',side_effect=[error,{}]) as tg:
            bot.deliver(state)
            self.assertEqual([x.args[0] for x in tg.call_args_list],['sendRichMessage','sendMessage'])

    def test_member_and_topic_isolation(self):
        state={'owner':1,'username':'jarvis'}
        def send(uid,text,topic=1):
            return bot.group_reply({'chat':{'id':-3,'type':'supergroup'},'from':{'id':uid},
                'is_topic_message':True,'message_thread_id':topic,'text':text,
                'reply_to_message':{'from':{'id':2}}},state)
        send(1,'/bind@jarvis')
        send(1,'/allow@jarvis')
        with patch.object(bot,'turn',side_effect=[dict(text='ok',thread=str(i)) for i in range(4)]) as call:
            for uid,topic in [(1,1),(2,1),(2,2),(2,1)]:send(uid,'/ask@jarvis вопрос',topic)
            self.assertEqual([v.args[1] for v in call.call_args_list],[None,None,None,'1'])
            send(1,'/revoke@jarvis')
            self.assertIsNone(send(2,'/ask@jarvis что там?'))

if __name__=='__main__':
    unittest.main()
