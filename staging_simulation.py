import os
import tempfile
from unittest.mock import patch
from collections import Counter
import news_collector as collector
import telegram_publisher as publisher
from editorial_policy import allowed_article

def main():
    os.environ.pop("OPENAI_API_KEY", None)
    articles = collector.collect_news()
    assert all(allowed_article(a) for a in articles)
    assert len({a["url"] for a in articles}) == len(articles)
    print("SIMULATION candidates:", len(articles), flush=True)
    print("SIMULATION groups:", dict(Counter(publisher.article_group(a) for a in articles)), flush=True)
    def mock_summary(a):
        return {"title_it":a["title"],"summary_it":a["description"],"strategic_relevance":"Simulazione tecnica"}
    with tempfile.TemporaryDirectory() as d:
        with patch.object(publisher,"ARCHIVE_FILE",d+"/archive.json"), patch.object(publisher,"STATE_FILE",d+"/state.json"), patch.object(publisher,"DRY_RUN",True), patch.object(publisher,"generate_italian_summary",side_effect=mock_summary), patch.object(publisher,"send_telegram_message",side_effect=AssertionError("Telegram forbidden")) as send:
            count = publisher.publish_new_articles(articles)
            assert not send.called
            assert 0 < count <= 6, "No eligible candidates or limit exceeded"
            print("SIMULATION selected:",count,"Telegram calls:",send.call_count,flush=True)
if __name__=="__main__":
    main()
