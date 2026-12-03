"""Agenda do Porto (porto.pt, Câmara Municipal do Porto).

www.porto.pt/pt/agenda is a Next.js shell; the page data comes from the site's own GraphQL proxy:
  GET https://www.porto.pt/api/graphql?queryName=PageByUrl&urlPath=/agenda/&startDate=YYYY-MM-DD&page=N
which resolves to the EventsIndexPage (/pt/eventos/) and returns `events { items, pagination }`
(10 per page). With startDate the list holds events still running on/after that date.
Each event has `dates[] {start, end, repeating[]}`, `locations[].location {locality, address}`,
a `categoryPage` (Cultura, Sociedade, Política, Economia...) and a thumbnail.
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.parse

from .common import NOW, clean, fetch, parse_dt

API = "https://www.porto.pt/api/graphql"
SITE = "https://www.porto.pt"
HORIZON_DAYS = 120
MAX_PAGES = 15


def _page(n: int) -> dict:
    q = urllib.parse.urlencode({"queryName": "PageByUrl", "urlPath": "/agenda/",
                                "startDate": f"{NOW:%Y-%m-%d}", "page": n})
    data = json.loads(fetch(f"{API}?{q}", accept="application/json"))
    return ((data.get("pageByUrl") or {}).get("events")) or {}


def _image(thumb) -> str | None:
    if not isinstance(thumb, dict):
        return None
    for size in ("large", "medium", "small"):
        u = (thumb.get(size) or {}).get("url")
        if u:
            # unwrap the Next.js image proxy to the original media.porto.pt file
            orig = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("url")
            return orig[0] if orig else u
    return None


def _venue(e: dict) -> str:
    for loc in e.get("locations") or []:
        loc = loc.get("location") or {}
        name, addr = clean(loc.get("locality")), clean(loc.get("address"))
        # "locality" usually holds the venue name; when it is just "Porto" the venue is in "address"
        if name and name.lower() != "porto":
            return name
        if addr and addr.lower() != "porto":
            return addr
    return ""


def _fmt(d: dt.datetime, has_time: bool) -> str:
    return d.strftime("%Y-%m-%dT%H:%M") if has_time else d.strftime("%Y-%m-%d")


def portopt() -> list[dict]:
    today = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    until = today + dt.timedelta(days=HORIZON_DAYS)
    out, seen = [], set()
    n = 1
    while n and n <= MAX_PAGES:
        events = _page(n)
        for e in events.get("items") or []:
            title = clean(e.get("title"))
            prefix = title.split(" | ", 1)[0] if " | " in title else ""
            cat = clean((e.get("categoryPage") or {}).get("title"))
            url = e.get("fullUrl") or urllib.parse.urljoin(SITE, e.get("url") or "")
            for d in e.get("dates") or []:
                start, st = parse_dt(d.get("start"))
                end, et = parse_dt(d.get("end"))
                if not start:
                    continue
                end = end or start
                if end < today or start > until:
                    continue
                key = (url, d.get("start"))
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "title": title,
                    "start": _fmt(start, st),
                    "end": _fmt(end, et),
                    "venue": _venue(e),
                    "city": "Porto",
                    "region": "Porto",
                    "url": url,
                    "image": _image(e.get("thumbnail")),
                    "price": None,
                    "source": "Agenda do Porto",
                    "source_category": ", ".join(dict.fromkeys(x for x in (cat, prefix) if x)),
                    "type": "",
                })
        n = (events.get("pagination") or {}).get("nextPage")
    return out
