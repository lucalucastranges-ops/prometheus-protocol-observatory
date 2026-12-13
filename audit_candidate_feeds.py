"""Read-only feed probe. No API keys, Telegram, archive writes or production imports."""
import argparse
import concurrent.futures
import json
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime
from zoneinfo import ZoneInfo
from editorial_policy import allowed_article

def _probe_once(entry):
    name, url = entry
    result = {"source": name, "url": url, "verified": False}
    try:
        if urllib.parse.urlsplit(url).scheme != "https":
            raise ValueError("HTTPS required")
        req = urllib.request.Request(url, headers={"User-Agent": "PrometheusFeedAudit/1.0"})
        with urllib.request.urlopen(req, timeout=15) as response:
            result["final_url"] = response.geturl()
            result["http"] = response.status
            data = response.read(4000001)
        if len(data) > 4000000:
            raise ValueError("Feed exceeds size limit")
        root = ET.fromstring(data)
        items = [x for x in root.iter() if x.tag.rsplit("}",1)[-1] in ("item","entry")]
        dated = 0
        usable = 0
        today = 0
        eligible_today = 0
        rome = ZoneInfo('Europe/Rome')
        current_day = datetime.now(rome).date()
        for item in items:
            fields = {x.tag.rsplit("}",1)[-1]: x for x in item}
            date = next((fields[k].text for k in ("pubDate","published","updated","date") if k in fields and fields[k].text), None)
            if not date:
                continue
            try:
                try:
                    parsed = parsedate_to_datetime(date)
                except (ValueError, TypeError):
                    parsed = datetime.fromisoformat(date.replace("Z","+00:00"))
                if parsed.tzinfo is None:
                    continue
                dated += 1
                current = parsed.astimezone(rome).date() == current_day
                today += int(current)
                link = fields.get("link")
                if link is not None and (link.get("href") or link.text) and fields.get("title") is not None and fields["title"].text:
                    usable += 1
                    description = next((''.join(fields[k].itertext()) for k in ('description','summary','content') if k in fields), '')
                    if current and allowed_article({'source':name,'title':fields['title'].text,'description':description,'url':link.get('href') or link.text}):
                        eligible_today += 1
            except (ValueError, TypeError, OverflowError):
                continue
        result.update(entries=len(items), dated=dated, usable=usable, verified=usable>0,today=today,eligible_today=eligible_today)
    except Exception as exc:
        result["error"] = str(exc)
    return result

def probe(entry):
    result = _probe_once(entry)
    if not result["verified"]:
        first_error = result.get("error", "no usable entries")
        result = _probe_once(entry)
        result["first_attempt_error"] = first_error
    return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", help="JSON object mapping source names to candidate HTTPS feed URLs")
    args = parser.parse_args()
    with open(args.manifest, encoding="utf-8") as file:
        entries = json.load(file)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(probe, entries.items()))
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if not all(r['verified'] for r in results):
        raise SystemExit(1)

if __name__ == "__main__":
    main()
