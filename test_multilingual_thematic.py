import unittest
from thematic_filter import local_decision
class MultilingualTests(unittest.TestCase):
    def test_strategic(self):
        for title in ("导弹袭击", "ミサイル攻撃", "ракетний удар", "ракетная атака", "能源供应", "重要インフラ"):
            with self.subTest(title=title):
                self.assertTrue(local_decision(title, "")[0])
    def test_unrelated(self):
        for title in ("中国美食", "日本の料理", "Українська музика"):
            self.assertFalse(local_decision(title, "")[0])
