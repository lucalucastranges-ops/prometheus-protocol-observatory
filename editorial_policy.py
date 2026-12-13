"""Conservative Israel mention screening for RSS and generated text."""
import re
import unicodedata
from urllib.parse import urlsplit

def _normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "")).casefold() if unicodedata.category(c) not in ("Mn", "Cf"))

PATTERN = re.compile(_normalize(r"isra[eë]l|israël|izrael|izrail|ישראל|اسرائيل|اسرائیل|اسرایل|إسرائيل|израил|ізраїл|израїл|以色列|イスラエル|इज़राइल|इजराइल|इज़रायल|इजरायल|इस्राइल|इस्राएल|이스라엘"), re.I)

def mentions_israel(text):
    return bool(PATTERN.search(_normalize(text)))

def allowed_article(article):
    source = article.get("source", "")
    try:
        host = urlsplit(article.get("url", "")).hostname or ""
    except ValueError:
        return False
    if "haaretz" in source.casefold() or host == "haaretz.com" or host.endswith(".haaretz.com") or host == "haaretz.co.il" or host.endswith(".haaretz.co.il"):
        return False
    trusted = source == "The Jerusalem Post" or source.startswith("Jerusalem Post - ")
    if trusted:
        return host == "jpost.com" or host.endswith(".jpost.com")
    return not any(mentions_israel(article.get(k, "")) for k in ("title", "description", "url", "title_it", "summary_it", "strategic_relevance"))
