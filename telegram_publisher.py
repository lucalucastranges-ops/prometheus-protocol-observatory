from editorial_policy import allowed_article
import json
import os
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ARCHIVE_FILE = "published_articles.json"
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5.6-luna")
TELEGRAM_MESSAGE_LIMIT = 4096
PUBLISH_SOURCE = os.environ.get("PUBLISH_SOURCE", "").strip()
try:
    PUBLISH_LIMIT = max(1, int(os.environ.get("PUBLISH_LIMIT", "6")))
except ValueError:
    PUBLISH_LIMIT = 6
ROME = ZoneInfo("Europe/Rome")
STATE_FILE = "publisher_state.json"
CYCLE_HOURS = (7, 12, 17, 22)
CYCLE_MINUTES = (30, 30, 30, 30)
CYCLE_RECOVERY_MINUTES = 150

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

def _title_key(value):
    return " ".join(str(value or "").casefold().split())

def generate_italian_summary(article):
    if not OPENAI_API_KEY: raise RuntimeError("Chiave API OpenAI non configurata")
    title, description = article.get("title", ""), article.get("description", "")
    if not title or not description: raise ValueError("Titolo o descrizione mancanti")
    prompt = "Redigi in italiano un oggetto JSON con title_it, summary_it e strategic_relevance, basato solo sui fatti forniti. Titolo: " + title + ". Descrizione: " + description
    schema={"type":"object","properties":{"title_it":{"type":"string"},"summary_it":{"type":"string"},"strategic_relevance":{"type":"string"}},"required":["title_it","summary_it","strategic_relevance"],"additionalProperties":False}
    for budget in (900,1200):
        payload={"model":OPENAI_MODEL,"input":prompt,"reasoning":{"effort":"low"},"text":{"format":{"type":"json_schema","name":"article","strict":True,"schema":schema}},"max_output_tokens":budget}
        request=urllib.request.Request("https://api.openai.com/v1/responses",data=json.dumps(payload).encode(),headers={"Authorization":"Bearer "+OPENAI_API_KEY,"Content-Type":"application/json"},method="POST")
        try:
            with urllib.request.urlopen(request,timeout=60) as response: result=json.load(response)
        except urllib.error.HTTPError as error:
            try:
                detail = json.loads(error.read(65536)).get("error", {})
                for field in ("type", "code", "param"):
                    value = detail.get(field)
                    if isinstance(value, str) and len(value) <= 100 and all(c.isalnum() or c in "_-." for c in value):
                        print("OpenAI error " + field + "=" + value, flush=True)
            except Exception:
                pass
            print("OpenAI API: HTTP " + str(error.code) + "; modello=" + OPENAI_MODEL, flush=True)
            if error.code == 404:
                try:
                    models_request = urllib.request.Request("https://api.openai.com/v1/models", headers={"Authorization":"Bearer " + OPENAI_API_KEY})
                    with urllib.request.urlopen(models_request, timeout=15) as models_response:
                        models = json.load(models_response).get("data", [])
                    ids = sorted(m["id"] for m in models if isinstance(m.get("id"), str) and m["id"].startswith("gpt-"))
                    print("OpenAI modelli GPT accessibili: " + ", ".join(ids), flush=True)
                except urllib.error.HTTPError as models_error:
                    print("OpenAI elenco modelli: HTTP " + str(models_error.code), flush=True)
                except Exception:
                    print("OpenAI elenco modelli: verifica non riuscita", flush=True)
            raise
        if any(part.get("type")=="refusal" for out in result.get("output",[]) for part in out.get("content",[])): raise ValueError("OpenAI ha rifiutato la richiesta")
        parts=[part.get("text","") for out in result.get("output",[]) for part in out.get("content",[]) if part.get("type")=="output_text"]
        if result.get("status")=="completed" and parts:
            parsed=_parse_json_object(" ".join(parts).strip())
            if isinstance(parsed,dict) and all(isinstance(parsed.get(k),str) and parsed[k].strip() for k in ("title_it","summary_it","strategic_relevance")): return {k:parsed[k].strip() for k in ("title_it","summary_it","strategic_relevance")}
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
    except urllib.error.HTTPError as error:
        print("Telegram API: HTTP " + str(error.code), flush=True)
        raise
    if not result.get("ok"):
        raise RuntimeError("Telegram non ha confermato l'invio.")
    print("Telegram sendMessage confermato: message_id=" + str(result.get("result", {}).get("message_id", "non fornito")), flush=True)
    return True

def article_group(article):
    text = (article.get("title", "") + " " + article.get("description", "")).casefold()
    conflict = any(x in text for x in ("war", "armed conflict", "military", "missile", "drone", "airstrike", "ceasefire", "battle", "front", "invasion", "troops", "guerra", "conflitto", "attacco", "insurgent", "militant"))
    conflict = conflict or any(x in text for x in ("军事", "軍事", "导弹", "ミサイル", "空袭", "空爆", "武装冲突", "ракет", "військ", "военн", "збройн", "обстріл", "обстрел"))
    if conflict and any(x in text for x in ("україн", "украин", "росі", "росси", "乌克兰", "俄罗斯", "ウクライナ", "ロシア", "ukraine", "ukrain", "russia", "russian", "moscow", "donbas")):
        return "russia_ukraine"
    if conflict and any(x in text for x in ("以色列", "伊朗", "加沙", "イスラエル", "イラン", "ガザ", "ізраїл", "израил", "іран", "иран", "israel", "gaza", "palest", "hamas", "hezbollah", "lebanon", "syria", "yemen", "iran", "iraq", "west bank")):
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
    caps = {"russia_ukraine": 1, "middle_east": 5, "rest_of_world": 5}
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
    for hour, minute in zip(CYCLE_HOURS, CYCLE_MINUTES):
        if local.hour == hour and minute <= local.minute < minute + 15:
            return local.strftime("%Y-%m-%d-%H%M")
    return None

def scheduled_cycle_slot(now=None):
    """Recover only the latest elapsed editorial slot of the current Rome day.

    A delayed scheduler must not publish multiple missed slots in a burst,
    nor recover yesterday's news after midnight.
    """
    local = (now or datetime.now(timezone.utc)).astimezone(ROME)
    completed = set(load_state().get("completed_slots", []))
    latest = None
    for hour, minute in zip(CYCLE_HOURS, CYCLE_MINUTES):
        slot_time = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if slot_time <= local:
            latest = f"{local.date().isoformat()}-{hour:02d}{minute:02d}"
    return latest if latest and latest not in completed else None
def scheduled_cycle_due(now=None):
    """Allow punctual starts and bounded recovery after a delayed Actions start."""
    return scheduled_cycle_slot(now) is not None

def publish_new_articles(input_articles=None):
    from news_collector import collect_news
    archive = load_archive()
    known = {item.get("url") for item in archive if isinstance(item, dict)}
    known_titles = {_title_key(item.get("title")) for item in archive if isinstance(item, dict)}
    uncertain_sends = load_state().get("uncertain_sends", {})
    published_count = 0
    cycle_count = 0
    attempt_count = 0
    successful_groups = {"russia_ukraine": 0, "middle_east": 0, "rest_of_world": 0}
    temporary_failures = 0
    valid_candidates = 0
    candidates = []
    seen_titles = set(known_titles)
    for article in (input_articles if input_articles is not None else collect_news()):
        if not allowed_article(article):
            continue
        title_key = _title_key(article.get("title"))
        if article.get("url") in known or article.get("url") in uncertain_sends or not title_key or title_key in seen_titles:
            continue
        seen_titles.add(title_key)
        candidates.append(article)
    for article in iter_articles_for_cycle(candidates):
        if published_count >= 6:
            break
        group = article_group(article)
        if successful_groups[group] >= {"russia_ukraine": 1, "middle_east": 5, "rest_of_world": 5}[group]:
            continue
        if not article.get("title") or not article.get("description"):
            continue
        valid_candidates += 1
        attempt_count += 1
        try:
            generated = generate_italian_summary(article)
            if not isinstance(generated, dict):
                raise ValueError("La risposta AI non contiene il formato strutturato richiesto")
            enriched = dict(article)
            enriched.update(generated)
            if not allowed_article(enriched):
                print('Escluso dal filtro editoriale dopo elaborazione AI', flush=True)
                continue
            if DRY_RUN:
                published_count += 1
                cycle_count += 1
                successful_groups[group] += 1
            else:
                cycle_count += 1
                if send_telegram_message(prepare_message(enriched)):
                    archive.append({"url": enriched["url"], "title": enriched.get("title", ""), "source": enriched.get("source", ""), "published_at": datetime.now(timezone.utc).isoformat()})
                    known.add(article["url"])
                    published_count += 1
                    successful_groups[group] += 1
                    with open(ARCHIVE_FILE, "w", encoding="utf-8") as file:
                        json.dump(archive, file, ensure_ascii=False, indent=2)
                    print("Pubblicato: " + enriched["title"], flush=True)
        except Exception as error:
            temporary_failures += 1
            print("Errore elaborazione/invio articolo: " + str(error), flush=True)
            if isinstance(error, urllib.error.HTTPError) and error.code in (401, 402, 403, 429):
                raise
    print("Diagnostica invii: candidati validi=" + str(valid_candidates) + ", tentativi=" + str(attempt_count) + ", conferme Telegram=" + str(published_count) + ", errori=" + str(temporary_failures), flush=True)
    print("Articoli pubblicati in questo ciclo: " + str(published_count), flush=True)
    slot = scheduled_cycle_slot(datetime.now(timezone.utc))
    if slot and not DRY_RUN and not temporary_failures and (published_count > 0 or valid_candidates == 0):
        state = load_state()
        completed = set(state.get("completed_slots", []))
        completed.add(slot)
        state["completed_slots"] = sorted(completed)[-64:]
        save_state(state)
    if temporary_failures and not published_count and not DRY_RUN:
        raise RuntimeError("Ciclo fallito: nessuna pubblicazione confermata")
    return cycle_count

if __name__ == "__main__":
    import sys
    if "--scheduled" in sys.argv and not scheduled_cycle_due():
        print("Nessun ciclo Prometheus dovuto: ora locale=" + datetime.now(timezone.utc).astimezone(ROME).isoformat() + "; nessun nuovo slot editoriale odierno da elaborare.", flush=True)
        raise SystemExit(0)
    if DRY_RUN:
        print("PROMETHEUS PROTOCOL - MODALITA PROVA")
        print("Nessun messaggio verra inviato a Telegram.")
    else:
        publish_new_articles()

