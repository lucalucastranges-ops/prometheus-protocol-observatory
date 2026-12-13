import os
from collections import Counter
from unittest.mock import patch
import news_collector as collector
import telegram_publisher as publisher
from editorial_policy import allowed_article

def main():
    assert os.environ.get("OPENAI_API_KEY"), "Missing API credential"
    assert not os.environ.get("TELEGRAM_BOT_TOKEN")
    articles = collector.collect_news()
    groups = Counter()
    attempts = accepted = 0
    with patch.object(publisher, "send_telegram_message", side_effect=AssertionError("Telegram forbidden")) as send:
        for article in publisher.iter_articles_for_cycle(articles):
            if attempts >= 6:
                break
            group = publisher.article_group(article)
            if groups[group] >= (1 if group == "russia_ukraine" else 5):
                continue
            if not allowed_article(article) or not article.get("description"):
                continue
            attempts += 1
            generated = publisher.generate_italian_summary(article)
            assert all(isinstance(generated.get(k), str) and generated[k].strip() for k in ("title_it","summary_it","strategic_relevance"))
            if allowed_article(dict(article, **generated)):
                accepted += 1
                groups[group] += 1
        assert not send.called
    print("AI validation:", attempts, "attempted,", accepted, "accepted; Telegram calls: 0")
    assert attempts == 6 and accepted > 0

if __name__ == "__main__":
    main()
