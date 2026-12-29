import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import static_site
import telegram_bot as bot


class Permissions(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        s=patch.object(bot,"STATE",self.root/"state.json")
        s.start()
        self.addCleanup(s.stop)

    def test_owner_decision_is_private_and_once(self):
        state={'owner':1}
        with patch.object(bot,'turn',return_value={'text':'OK'}) as turn:
            bot.family_answer(state,{},'Переустанови сервер',group=True,uid=2)
            turn.assert_not_called()
            self.assertEqual(state['outbox'][0]['chat'],1)
            key=next(iter(state['proposals']))
            callback={'data':'accept:'+key,'from':{'id':2},'message':{'chat':{'id':1,'type':'private'}}}
            bot.owner_decision(state,callback)
            callback['from']['id']=1
            callback['message']['chat']['type']='group'
            bot.owner_decision(state,callback)
            turn.assert_not_called()
            callback['message']['chat']['type']='private'
            bot.owner_decision(state,callback)
            bot.owner_decision(state,callback)
            turn.assert_called_once()

    @unittest.skipIf(__import__('os').name=='nt','Linux publishing')
    def test_publish(self):
        domain=self.root/'domain'
        domain.write_text('example.org')
        sites=self.root/'www'
        sites.mkdir()
        space='b'*32
        source=self.root/space/'public'
        source.mkdir(parents=True)
        with patch.multiple(static_site,DOMAIN=domain,SITES=sites,FAMILY=self.root):
            (source/'index.html').write_text('first')
            static_site.publish(space)
            (source/'index.html').write_text('second')
            static_site.publish(space)
            target=next(sites.glob('*/live/index.html'))
            self.assertEqual(target.read_text(),'second')
            (source/'other.txt').symlink_to(domain)
            with self.assertRaises(ValueError):static_site.publish(space)
            self.assertEqual(target.read_text(),'second')

if __name__=='__main__':unittest.main()
