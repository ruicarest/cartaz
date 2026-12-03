"""Casa da Música (casadamusica.com) — server-rendered WordPress agenda.

The /agenda/ archive lists one card per *session* (12 per page, ?paged=N), soonest first,
starting today. Each card is schema.org/Event microdata with a <time datetime="YYYY-MM-DD HH:MM:SS">,
the hall (Sala Suggia, Sala 2...), title, image and price range. The cards carry no category,
so we re-crawl the agenda filtered by each "Tipo de evento" (Concerto, Oficinas...) and by the
"Música para Famílias" genre to label sessions. The WP REST API is login-only (401).
"""
from __future__ import annotations

import datetime as dt
import re
import time
import urllib.error
import urllib.parse

from .common import NOW, clean, fetch

BASE = "https://www.casadamusica.com/agenda/"
HORIZON_DAYS = 120
MAX_PAGES = 15  # per crawl; ~12 sessions/page, the unfiltered 120-day window is ~7 pages

# "Tipo de evento" taxonomy (filter[tax][event_types][]) as shown in the agenda filter.
EVENT_TYPES = {"3": "Concerto", "225": "Digressão", "272": "Formação",
               "567": "Oficinas +6 anos", "791": "Oficinas até 6 anos", "281": "Outros"}
# Extra genre labels worth carrying (filter[tax][musical_styles][]).
STYLES = {"609": "Música para Famílias"}

CARD_SPLIT = 'itemtype="https://schema.org/Event"'


def _parse_cards(page: str) -> list[dict]:
    out = []
    for card in page.split(CARD_SPLIT)[1:]:
        m_url = re.search(r'href="([^"]+/event/[^"]+selected_session=(\d+))"', card)
        m_dt = re.search(r'<time[^>]*datetime="([^"]+)"', card)
        if not m_url or not m_dt:
            continue
        m_title = re.search(r'itemprop="name"[^>]*>(.*?)</a>', card, re.S)
        m_hall = re.search(r'uppercase flex-grow flex flex-col gap-1">\s*<div>(.*?)</div>', card, re.S)
        m_img = re.search(r'<img[^>]+src="([^"]+)"', card)
        m_price = re.search(r'<div\s+class="text-sm font-mono"\s*>(.*?)</div>', card, re.S)
        status = "esgotado" if re.search(r">\s*Esgotado\s*<", card) else ""
        out.append({
            "session": m_url.group(2),
            "url": m_url.group(1),
            "when": m_dt.group(1),
            "title": clean(m_title.group(1)) if m_title else "",
            "hall": clean(m_hall.group(1)) if m_hall else "",
            "image": m_img.group(1) if m_img else None,
            "price": clean(m_price.group(1)) if m_price else "",
            "status": status,
        })
    return out


def _crawl(params: list[tuple[str, str]], until: dt.datetime) -> list[dict]:
    """All cards of one (optionally filtered) agenda listing, up to `until`."""
    cards = []
    for n in range(1, MAX_PAGES + 1):
        q = urllib.parse.urlencode(params + ([("paged", str(n))] if n > 1 else []))
        page = None
        for attempt in range(2):
            try:
                page = fetch(BASE + ("?" + q if q else ""))
                break
            except urllib.error.HTTPError:
                # the site sometimes answers a valid page with 404 after a burst: back off once
                time.sleep(6)
        if page is None:
            break  # keep what we have
        time.sleep(0.6)  # ~1.2s between pages in total
        got = _parse_cards(page)
        cards += got
        if not got or f"paged={n + 1}" not in page:
            break
        if dt.datetime.fromisoformat(got[-1]["when"][:10]) > until:
            break
    return cards


def casadamusica() -> list[dict]:
    today = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    until = today + dt.timedelta(days=HORIZON_DAYS)

    sessions = _crawl([], until)  # everything first: categories are a bonus
    labels: dict[str, list[str]] = {}
    for tid, label in EVENT_TYPES.items():
        for c in _crawl([("filter[tax][event_types][]", tid)], until):
            labels.setdefault(c["session"], []).append(label)
    for sid, label in STYLES.items():
        for c in _crawl([("filter[tax][musical_styles][]", sid)], until):
            labels.setdefault(c["session"], []).append(label)

    out, seen = [], set()
    for c in sessions:
        if c["session"] in seen:
            continue
        seen.add(c["session"])
        start = c["when"].replace(" ", "T")[:16]
        day = dt.datetime.fromisoformat(start[:10])
        if day < today or day > until:
            continue
        price = c["price"].replace(" – ", " - ").replace("‐", "-") or None
        if c["status"]:
            price = f"{price} (esgotado)" if price else "Esgotado"
        out.append({
            "title": c["title"],
            "start": start,
            "end": None,
            "venue": "Casa da Música",
            "city": "Porto",
            "region": "Porto",
            "url": c["url"],
            "image": c["image"],
            "price": price,
            "source": "Casa da Música",
            "source_category": ", ".join(dict.fromkeys(labels.get(c["session"], []))),
            "type": "",
        })
    return out
