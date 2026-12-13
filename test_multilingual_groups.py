import unittest
from telegram_publisher import article_group
class MultilingualGroups(unittest.TestCase):
    def test_ukraine(self):
        for title in ("Україна: ракетний удар", "俄罗斯军事演习", "ウクライナへのミサイル攻撃"):
            self.assertEqual(article_group({"title":title}),"russia_ukraine")
    def test_middle_east(self):
        for title in ("伊朗军事演习", "イランへのミサイル攻撃"):
            self.assertEqual(article_group({"title":title}),"middle_east")
