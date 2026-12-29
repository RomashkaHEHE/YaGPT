import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import personas

class Profiles(unittest.TestCase):
    def test_hot_update(self):
        with tempfile.TemporaryDirectory() as d,patch.object(personas,'ROOT',Path(d)):
            p=dict(name='Повар',purpose='Составляй меню',sites=['https://example.org'])
            personas.update(p)
            self.assertEqual(personas.match('Повар, привет')[1],'привет')
            personas.update(dict(p,purpose='Подбирай блюда'))
            self.assertEqual(personas.match('повар: как дела')[0]['purpose'],'Подбирай блюда')
            self.assertEqual(len(list((Path(d)/'versions').glob('*.json'))),1)
            for name in ['../bad','Джарвис','']:
                with self.assertRaises(ValueError):personas.update(dict(p,name=name))
            with self.assertRaises(ValueError):personas.update(dict(p,command='shell'))

if __name__=='__main__':unittest.main()
