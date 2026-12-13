import unittest
from editorial_policy import allowed_article, mentions_israel

class EditorialPolicyTests(unittest.TestCase):
    def test_languages(self):
        for word in ("Israele","Israeli","ישראל","إسرائيل","اسرائیل","Израиль","Ізраїль","以色列","イスラエル","इज़राइल","이스라엘"):
            with self.subTest(word=word):
                self.assertTrue(mentions_israel(word))
                self.assertFalse(allowed_article({"source":"NPR","title":word,"url":"https://npr.org/news"}))
    def test_generated_fields(self):
        for field in ("title_it","summary_it","strategic_relevance"):
            self.assertFalse(allowed_article({"source":"NPR","url":"https://npr.org/news",field:"Israele"}))
    def test_trusted(self):
        self.assertTrue(allowed_article({"source":"Jerusalem Post - Iran","title":"Israel","url":"https://www.jpost.com/news"}))
    def test_spoof(self):
        self.assertFalse(allowed_article({"source":"Jerusalem Post - Iran","title":"Israel","url":"https://jpost.com.example.org/news"}))
    def test_unrelated(self):
        self.assertTrue(allowed_article({"source":"NPR","title":"Sudan conflict","url":"https://npr.org/news"}))

if __name__ == "__main__":
    unittest.main()
