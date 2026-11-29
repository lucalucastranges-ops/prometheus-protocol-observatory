import json
import os
import urllib.request
import urllib.error
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ARCHIVE_FILE = "published_articles.json"
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5-mini")
TELEGRAM_MESSAGE_LIMIT = 4096
ROME = ZoneInfo("Europe/Rome")
STATE_FILE = "publisher_state.json"
CYCLE_HOURS = (7, 9, 12, 14, 17, 19, 22)
CYCLE_MINUTES = (0, 30, 0, 30, 0, 30, 0)
TRACKING_PARAMETERS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "at_medium", "at_campaign", "ref", "ref_", "output"}
DEVELOPMENT_MARKERS = {
    "update", "updated", "latest", "breaking", "new", "fresh", "after", "following",
    "death toll", "casualties", "ceasefire", "deal", "agreement", "talks", "election",
    "strike", "strikes", "attack", "attacks", "killed", "injured", "escalation",
    "aggiornamento", "nuovo", "nuova", "ultime", "bilancio", "vittime", "tregua",
}

def load_archive():
    try:
        with open(ARCHIVE_FILE, "r", encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return []

def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)
            return state if isinstance(state, dict) else {}
    except FileNotFoundError:
        return {}

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)

class TelegramSendUncertain(RuntimeError):
    """The request may have reached Telegram; retrying could publish a duplicate."""

def mark_uncertain_send(url, error):
    state = load_state()
    pending = state.setdefault("uncertain_sends", {})
    pending.setdefault(url, {"error": str(error), "recorded_at": datetime.now(timezone.utc).isoformat()})
    save_state(state)

def _title_key(value):
    return " ".join(str(value or "").casefold().split())

def normalize_url(value):
    """Canonicalize article URLs without changing the source or its article identity."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw if "://" in raw else "https://" + raw)
    host = parts.netloc.casefold().removeprefix("www.")
    path = re.sub(r"/{2,}", "/", parts.path).rstrip("/") or "/"
    query = urlencode(sorted((key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
                             if key.casefold() not in TRACKING_PARAMETERS and not key.casefold().startswith("utm_")))
    return urlunsplit((parts.scheme.casefold(), host, path, query, ""))

def _title_tokens(value):
    return set(re.findall(r"[a-z0-9à-ÿ]+", _title_key(value)))

def is_semantic_duplicate(candidate, archived):
    """Block copied/reworded headlines, while allowing a clearly marked development."""
    candidate_title = _title_key(candidate.get("title"))
    candidate_url = normalize_url(candidate.get("url"))
    candidate_tokens = _title_tokens(candidate_title)
    if not candidate_title:
        return False
    for item in archived:
        if not isinstance(item, dict):
            continue
        if candidate_url and candidate_url == normalize_url(item.get("url")):
            return True
        archived_title = _title_key(item.get("title"))
        if candidate_title == archived_title:
            return True
        archived_tokens = _title_tokens(archived_title)
        if not candidate_tokens or not archived_tokens:
            continue
        similarity = len(candidate_tokens & archived_tokens) / len(candidate_tokens | archived_tokens)
        has_development = any(marker in candidate_title or marker in archived_title for marker in DEVELOPMENT_MARKERS)
        if similarity >= 0.86 and not has_development:
            return True
    return False

def generate_italian_summary(article):
    if not OPENAI_API_KEY:
        raise RuntimeError("Chiave API OpenAI non configurata")
    title = article.get("title", "")
    description = article.get("description", "")
    if not title or not description:
        raise ValueError("Titolo o descrizione mancanti")
    prompt = (
        "Sei un redattore geopolitico prudente. Rispondi esclusivamente con un oggetto JSON valido, senza markdown, con le chiavi "
        "title_it, summary_it e strategic_relevance. Scrivi tutto in italiano. title_it deve essere un titolo giornalistico accurato, "
        "chiaro e non sensazionalistico. summary_it deve riassumere fedelmente i fatti in 60-100 parole quando le informazioni lo consentono; "
        "se la fonte è scarna, resta proporzionato e dichiara il limite senza aggiungere dettagli. strategic_relevance deve contenere 30-50 parole "
        "di breve approfondimento basato soltanto su elementi documentati e inferenze esplicitamente caute; evita speculazioni, falsi virgolettati "
        "e fatti inventati. Non duplicare la sintesi. Se non ci sono elementi sufficienti per l'analisi, usa una stringa vuota. "
        "Titolo originale: " + title + ". Descrizione originale: " + description
    )
    for budget in (700, 1400):
        payload = {"model": OPENAI_MODEL, "input": prompt, "max_output_tokens": budget}
        request = urllib.request.Request(
            "https://api.openai.com/v1/responses",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": "Bearer " + OPENAI_API_KEY, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.load(response)
        parts = [
            part.get("text", "")
            for output in result.get("output", [])
            for part in output.get("content", [])
            if part.get("type") == "output_text"
        ]
        summary = " ".join(parts).strip()
        if summary:
            parsed = _parse_json_object(summary)
            if isinstance(parsed, dict) and isinstance(parsed.get("title_it"), str) and isinstance(parsed.get("summary_it"), str) and parsed["title_it"].strip() and parsed["summary_it"].strip():
                return {
                    "title_it": str(parsed["title_it"]).strip(),
                    "summary_it": str(parsed["summary_it"]).strip(),
                    "strategic_relevance": str(parsed.get("strategic_relevance", "")).strip(),
                }
        print("OpenAI: risposta senza testo; stato=" + str(result.get("status")) +
              "; motivo=" + str(result.get("incomplete_details")) +
              "; token=" + str(result.get("usage", {}).get("output_tokens")) +
              "; limite=" + str(budget), flush=True)
    raise RuntimeError("OpenAI non ha prodotto testo dopo due tentativi")

def _parse_json_object(text):
    """Accetta JSON puro e il solo involucro markdown che i modelli talvolta aggiungono."""
    candidate = text.strip()
    if candidate.startswith("```") and candidate.endswith("```"):
        candidate = candidate[3:-3].strip()
        if candidate.lower().startswith("json"):
            candidate = candidate[4:].strip()
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        start, end = candidate.find("{"), candidate.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(candidate[start:end + 1])
            except json.JSONDecodeError:
                pass
    return None

def prepare_message(article):
    title = article.get("title_it") or article.get("title", "Senza titolo")
    source = article.get("source", "Fonte sconosciuta")
    url = article.get("url", "")
    summary = article.get("summary_it", "[Sintesi italiana non disponibile]")
    relevance = str(article.get("strategic_relevance", "") or "").strip()
    if relevance and relevance.casefold() == str(summary).strip().casefold():
        relevance = ""
    sections = [title, "Sintesi", summary]
    if relevance:
        sections.extend(["Rilevanza strategica", relevance])
    sections.extend(["Fonte: " + source, "Link originale: " + url])
    message = "\n\n".join(sections)
    if len(message) > TELEGRAM_MESSAGE_LIMIT:
        raise ValueError("Messaggio oltre il limite Telegram di 4096 caratteri")
    return message

def send_telegram_message(message):
    if DRY_RUN:
        print("MODALITA PROVA - INVIO BLOCCATO")
        print(message)
        return False
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Credenziali Telegram mancanti.")
    api_url = "https://api.telegram.org/bot" + token + "/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = urllib.request.Request(api_url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.load(response)
    except (TimeoutError, urllib.error.URLError, ConnectionError) as error:
        raise TelegramSendUncertain(str(error)) from error
    if not result.get("ok"):
        raise RuntimeError("Telegram non ha confermato l'invio.")
    return True

def article_group(article):
    from news_collector import is_middle_east_article
    text = (article.get("title", "") + " " + article.get("description", "")).casefold()
    conflict = any(x in text for x in ("war", "armed conflict", "military", "missile", "drone", "airstrike", "ceasefire", "battle", "invasion", "troops", "guerra", "conflitto", "attacco", "insurgent", "militant"))
    if conflict and any(x in text for x in ("ukraine", "ukrain", "russia", "russian", "moscow", "donbas")):
        return "russia_ukraine"
    if is_middle_east_article(article.get("title", ""), article.get("description", "")):
        return "middle_east"
    return "rest_of_world"

def _theater_key(article):
    text = (article.get("title", "") + " " + article.get("description", "")).casefold()
    for key in ("ukrain", "russia", "gaza", "israel", "sudan", "somalia", "ethiopia", "congo", "myanmar", "haiti", "mexico", "afghanistan", "pakistan", "taiwan", "papua"):
        if key in text:
            return key
    return article.get("source", "")

def select_articles_for_cycle(articles, limit=6):
    """Return up to limit candidates, applying caps while preferring distinct theatres."""
    caps = {"russia_ukraine": 1, "middle_east": 1, "rest_of_world": 4}
    selected, used_theatres = [], set()
    remaining = list(articles)
    for prefer_unique in (True, False):
        for article in remaining:
            if len(selected) >= limit:
                break
            group = article_group(article)
            theatre = _theater_key(article)
            if caps[group] <= 0 or article in selected or (prefer_unique and theatre in used_theatres):
                continue
            selected.append(article); caps[group] -= 1; used_theatres.add(theatre)
    return selected

def iter_articles_for_cycle(articles):
    """Yield candidates in diversified order; caps are applied only after success."""
    ordered = []
    used_theatres = set()
    remaining = list(articles)
    for prefer_unique in (True, False):
        for article in remaining:
            theatre = _theater_key(article)
            if article in ordered or (prefer_unique and theatre in used_theatres):
                continue
            ordered.append(article)
            used_theatres.add(theatre)
    yield from ordered

def cycle_slot(now=None):
    local = (now or datetime.now(timezone.utc)).astimezone(ROME)
    due = [
        (hour, minute) for hour, minute in zip(CYCLE_HOURS, CYCLE_MINUTES)
        if (hour, minute) <= (local.hour, local.minute)
    ]
    if not due:
        return None
    hour, minute = due[-1]
    return f"{local.date().isoformat()}-{hour:02d}{minute:02d}"

def scheduled_cycle_due(now=None):
    """Allow a delayed Actions start to recover the latest missed slot."""
    local = (now or datetime.now(timezone.utc)).astimezone(ROME)
    slot = cycle_slot(now)
    if slot is None:
        return False
    return slot not in set(load_state().get("completed_slots", []))

def publish_new_articles(input_articles=None):
    from news_collector import MIDDLE_EAST_SOURCES, collect_news, is_middle_east_article
    archive = load_archive()
    known = {normalize_url(item.get("url")) for item in archive if isinstance(item, dict)}
    known_titles = {_title_key(item.get("title")) for item in archive if isinstance(item, dict)}
    uncertain_sends = load_state().get("uncertain_sends", {})
    published_count = 0
    successful_groups = {"russia_ukraine": 0, "middle_east": 0, "rest_of_world": 0}
    temporary_failures = 0
    valid_candidates = 0
    candidates = []
    seen_titles = set(known_titles)
    for article in (collect_news() if input_articles is None else input_articles):
        if (is_middle_east_article(article.get("title", ""), article.get("description", ""))
                and article.get("source") not in MIDDLE_EAST_SOURCES):
            print("Escluso articolo regionale da fonte non autorizzata: " + str(article.get("title", "")), flush=True)
            continue
        title_key = _title_key(article.get("title"))
        if (normalize_url(article.get("url")) in known or
                normalize_url(article.get("url")) in {normalize_url(url) for url in uncertain_sends} or
                not title_key or title_key in seen_titles or is_semantic_duplicate(article, archive)):
            continue
        seen_titles.add(title_key)
        candidates.append(article)
    for article in iter_articles_for_cycle(candidates):
        if published_count >= 6:
            break
        group = article_group(article)
        if successful_groups[group] >= {"russia_ukraine": 1, "middle_east": 1, "rest_of_world": 4}[group]:
            continue
        if not article.get("title") or not article.get("description"):
            continue
        valid_candidates += 1
        try:
            generated = generate_italian_summary(article)
            if not isinstance(generated, dict):
                raise ValueError("La risposta AI non contiene il formato strutturato richiesto")
            article.update(generated)
            if not DRY_RUN and send_telegram_message(prepare_message(article)):
                archive.append({"url": article["url"], "title": article.get("title", ""), "source": article.get("source", ""), "published_at": datetime.now(timezone.utc).isoformat()})
                known.add(normalize_url(article["url"]))
                published_count += 1
                successful_groups[group] += 1
                with open(ARCHIVE_FILE, "w", encoding="utf-8") as file:
                    json.dump(archive, file, ensure_ascii=False, indent=2)
                print("Pubblicato: " + article["title"], flush=True)
        except TelegramSendUncertain as error:
            mark_uncertain_send(article.get("url", ""), error)
            temporary_failures += 1
            print("Invio Telegram con esito incerto; nessun retry automatico: " + str(error), flush=True)
        except Exception as error:
            temporary_failures += 1
            print("Errore elaborazione/invio articolo: " + str(error), flush=True)
            if isinstance(error, urllib.error.HTTPError) and error.code in (401, 402, 403, 429):
                raise
    print("Articoli pubblicati in questo ciclo: " + str(published_count), flush=True)
    slot = cycle_slot(datetime.now(timezone.utc))
    if slot and not DRY_RUN and not temporary_failures and (published_count > 0 or valid_candidates == 0):
        state = load_state()
        completed = set(state.get("completed_slots", []))
        completed.add(slot)
        state["completed_slots"] = sorted(completed)[-64:]
        save_state(state)

if __name__ == "__main__":
    import sys
    if "--scheduled" in sys.argv and not scheduled_cycle_due():
        print("Nessun ciclo Prometheus previsto nell'orario locale corrente.")
        raise SystemExit(0)
    if DRY_RUN:
        print("PROMETHEUS PROTOCOL - MODALITA PROVA")
        print("Nessun messaggio verra inviato a Telegram.")
    else:
        publish_new_articles()

