"""Cinema Trindade — cinematrindade.pt is a Nuxt front for a headless WordPress, exposed (read-only,
no auth) at api.cinematrindade.pt/wp-json/wp/v2/.

- films: same query the site uses for "films with upcoming sessions" (meta _active_ticket_event_session_datetime
  != ''). Each film carries active_ticket_event.sessions[] with local "YYYY-MM-DD HH:MM:SS" dates
  (match the times printed on /pt/filmes/<slug>). We emit ONE dict per film per day, at the earliest session.
- events: cycles/festivals (acf.dates.start/end, "YYYYMMDD"); emitted as one start+end run when still current.
- media: one batched lookup for the films' acf.main_image ids (1024px "medium" rendition).
About 3 requests per run.
"""
from __future__ import annotations

import json
import urllib.parse

from .common import NOW, clean, fetch, parse_dt

API = "https://api.cinematrindade.pt/wp-json/wp/v2"
SITE = "https://cinematrindade.pt"
VENUE = "Cinema Trindade"


def _get(model: str, params: dict) -> list:
    data = json.loads(fetch(f"{API}/{model}/?{urllib.parse.urlencode(params)}", accept="application/json"))
    if not isinstance(data, list):
        raise RuntimeError(f"trindade {model}: unexpected response {str(data)[:200]}")
    return data


def _images(ids: set[int]) -> dict[int, str]:
    ids = sorted(i for i in ids if isinstance(i, int) and i > 0)
    if not ids:
        return {}
    out = {}
    for m in _get("media", {"include": ",".join(map(str, ids)), "per_page": 100,
                            "_fields": "id,source_url,media_details"}):
        sizes = (m.get("media_details") or {}).get("sizes") or {}
        out[m["id"]] = (sizes.get("medium") or {}).get("source_url") or m.get("source_url")
    return out


def _ymd(v) -> str | None:
    v = str(v or "")
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if len(v) == 8 and v.isdigit() else None


def trindade() -> list[dict]:
    today = NOW.date()
    films = _get("films", {
        "lang": "pt", "per_page": 99, "order": "asc", "orderby": "field",
        "orderfield": "_active_ticket_event_session_datetime",
        "filter[meta_query][0][key]": "_active_ticket_event_session_datetime",
        "filter[meta_query][0][compare]": "!=",
        "filter[meta_query][0][value]": "",
        "_fields": "id,slug,link,title,acf,featured_media,active_ticket_event",
    })
    events = _get("events", {"lang": "pt", "per_page": 50,
                             "_fields": "id,slug,link,title,acf.dates,acf.main_image,featured_media"})

    def img_id(x):
        acf = x.get("acf") or {}
        return acf.get("main_image") or x.get("featured_media") or acf.get("poster")

    images = _images({img_id(x) for x in films + events})
    out = []

    for f in films:
        # earliest session per day (sessions are local Porto time)
        days: dict[str, tuple] = {}
        for s in (f.get("active_ticket_event") or {}).get("sessions") or []:
            if str(s.get("status") or "scheduled").lower() in ("cancelled", "canceled"):
                continue
            d, _ = parse_dt(s.get("date"))
            if not d or d.date() < today:
                continue
            key = d.strftime("%Y-%m-%d")
            if key not in days or d < days[key][0]:
                days[key] = (d, s)
        acf = f.get("acf") or {}
        url = f.get("link") or f"{SITE}/pt/filmes/{f.get('slug')}/"
        for _, (d, s) in sorted(days.items()):
            out.append({
                "title": clean((f.get("title") or {}).get("rendered")),
                "start": d.strftime("%Y-%m-%dT%H:%M"),
                "end": None,
                "venue": VENUE,
                "city": "Porto",
                "region": "Porto",
                "url": url,
                "image": images.get(img_id(f)),
                "price": "Grátis" if s.get("free") else None,
                "source": VENUE,
                "source_category": "Cinema",
                "type": "",
            })

    for e in events:
        dates = (e.get("acf") or {}).get("dates") or {}
        start, end = _ymd(dates.get("start")), _ymd(dates.get("end"))
        if not start or (end or start) < today.isoformat():
            continue
        out.append({
            "title": clean((e.get("title") or {}).get("rendered")),
            "start": start,
            "end": end if end and end != start else None,
            "venue": VENUE,
            "city": "Porto",
            "region": "Porto",
            "url": e.get("link") or f"{SITE}/pt/eventos/{e.get('slug')}",
            "image": images.get(img_id(e)),
            "price": None,
            "source": VENUE,
            "source_category": "Cinema",
            "type": "",
        })
    return out
