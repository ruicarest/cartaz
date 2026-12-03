"""Ticketline (www.ticketline.pt) — Porto district.

Why it needs care: Ticketline's search filters by district per *production*, so "Porto, today"
also lists a touring play that is in Lisbon today and in Porto next month. So the search only
gives candidate productions. The real sessions come from each event page, and only sessions
whose own venue is in the Porto district are kept.

- Search: /pesquisa/?district=3&month=M&year=Y&page=N (20 cards a page) → /evento/<slug>-<id>
- Event page, one of three shapes:
  1. "aggregator": a list of child events (one per venue/run) → follow those
  2. few sessions: schema.org microdata <li itemprop="Event"> with startDate, venue, district
  3. many sessions: <script data-name="calendar-data"> JSON (venue.poi.district, startDate epoch)
robots.txt allows everything except /carrinho and /locate for generic agents.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import urllib.error

from .common import NOW, clean, fetch

BASE = "https://www.ticketline.pt"
DISTRICT_PORTO = 3
MAX_PAGES = 8
RUN_DAYS = 20  # more session days than this = a running attraction


def _event_links(page: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r'href="(/evento/[a-z0-9-]+-\d+)"', page)))


def _price(text) -> float | None:
    try:
        return round(float(str(text).replace("€", "").replace(",", ".").strip()), 2)
    except ValueError:
        return None


def _meta(page: str) -> dict:
    title = re.search(r'<h2 class="title">(.*?)</h2>', page, re.S)
    tags = re.findall(r'<ul class="tags_list[^"]*">(.*?)</ul>', page, re.S)
    image = re.search(r'href="(https://info\.ticketline\.pt/images/Espectaculos/[^"]+)" rel="lightbox', page)
    return {
        # touring productions get a per-city page titled "PORTO | <show>": drop the city
        "title": re.sub(r"^\s*porto\s*[|:–-]\s*|\s*[|:–-]\s*porto\s*$", "", clean(title.group(1)), flags=re.I) if title else "",
        "source_category": ", ".join(clean(t) for t in re.findall(r">([^<]+)</a>", tags[0])) if tags else "",
        "image": html.unescape(image.group(1)) if image else None,
    }


def _sessions(page: str) -> list[dict]:
    """Every session on an event page as {start, venue, district, municipality, price}."""
    out = []
    cal = re.search(r'data-name="calendar-data">\s*(\[.*?\])\s*</script>', page, re.S)
    if cal:
        try:
            for s in json.loads(cal.group(1)):
                v = s.get("venue") or {}
                poi = v.get("poi") or {}
                out.append({
                    "start": dt.datetime.fromtimestamp(int(s["startDate"])),
                    "venue": clean(v.get("name")),
                    "district": (poi.get("district") or {}).get("name") or v.get("districtName") or "",
                    "municipality": v.get("municipalityName") or (poi.get("municipality") or {}).get("name") or "",
                    "price": _price(s.get("lowestPriceWithCommission") or s.get("lowestPrice") or ""),
                })
        except (ValueError, KeyError, TypeError):
            pass
    for li in re.findall(r'itemprop="Event" itemscope itemtype="http://schema.org/Event">(.*?)</li>', page, re.S):
        when = re.search(r'itemprop="startDate" content="(\d{4}-\d\d-\d\dT\d\d:\d\d)"', li)
        venue = re.search(r'class="venue" itemprop="name">([^<]*)', li)
        district = re.search(r'class="district" itemprop="addressRegion">([^<]*)', li)
        price = re.search(r'itemprop="lowPrice">([^<]*)', li)
        if not when or not venue or "#" in venue.group(1):
            continue
        out.append({
            "start": dt.datetime.fromisoformat(when.group(1)),
            "venue": clean(venue.group(1)),
            "district": clean(district.group(1)) if district else "",
            "municipality": "",
            "price": _price(price.group(1)) if price else None,
        })
    return out


def ticketline(horizon_days: int = 120) -> list[dict]:
    limit = NOW.date() + dt.timedelta(days=horizon_days)
    queue: list[str] = []
    month = NOW.date().replace(day=1)
    while month <= limit:
        for page_no in range(MAX_PAGES):
            try:
                page = fetch(f"{BASE}/pesquisa/?district={DISTRICT_PORTO}&month={month.month}&year={month.year}&page={page_no}")
            except (urllib.error.URLError, TimeoutError):
                break
            links = _event_links(page.split('class="list events_list', 1)[-1])
            new = [u for u in links if u not in queue]
            queue += new
            if len(links) < 20 or not new:
                break
        month = (month + dt.timedelta(days=32)).replace(day=1)

    out, seen = [], set()
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        try:
            page = fetch(BASE + path)
        except (urllib.error.URLError, TimeoutError):
            continue
        if 'id="sessoes" class="events"' in page:  # aggregator → its child events
            block = page.split('id="sessoes"', 1)[1].split("<h2>Promotor</h2>", 1)[0]
            queue += [u for u in _event_links(block) if u not in seen]
            continue
        meta = _meta(page)
        days: dict[tuple, list] = {}
        for s in _sessions(page):
            if s["district"].lower() != "porto" or not (NOW.date() <= s["start"].date() <= limit):
                continue
            days.setdefault((s["start"].date(), s["venue"]), []).append(s)
        per_venue: dict[str, list] = {}
        for (day, venue) in days:
            per_venue.setdefault(venue, []).append(day)
        for venue, vdays in per_venue.items():
            if len(vdays) > RUN_DAYS or (len(vdays) > 6 and re.search(r"EXPOSI|VISITA|MUSEU", meta["source_category"].upper())):
                # an exhibition or attraction open most days: one running entry, not a card per day
                ss = [s for d in vdays for s in days[(d, venue)]]
                prices = [s["price"] for s in ss if s["price"] is not None]
                out.append(_raw(meta, path, venue, ss[0], min(vdays).isoformat(), max(vdays).isoformat(), [],
                                min(prices) if prices else None))
                for d in vdays:
                    del days[(d, venue)]
        for (day, venue), ss in sorted(days.items()):
            ss.sort(key=lambda s: s["start"])
            first = ss[0]
            prices = [s["price"] for s in ss if s["price"] is not None]
            out.append(_raw(meta, path, venue, first, first["start"].isoformat(timespec="minutes"), None,
                            sorted({f"{s['start']:%H:%M}" for s in ss if s["start"].hour or s["start"].minute}),
                            min(prices) if prices else None))
    return out


def _raw(meta, path, venue, first, start, end, times, price) -> dict:
    return {
        "title": meta["title"], "start": start, "end": end, "times": times,
        "venue": venue, "city": first["municipality"], "region": "Porto",
        "url": BASE + path, "image": meta["image"], "price": price,
        "source": "Ticketline", "source_category": meta["source_category"], "type": "",
    }
