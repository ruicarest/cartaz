"""Shared helpers for source adapters.

Every adapter returns a list of "raw" dicts with these keys (missing ones may be None/""):
  title, start, end, venue, city, region, url, image, price, source, source_category, type
- start/end: "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM[:SS]" (local Porto time). One dict per session/date,
  or one dict with start+end for a run (exhibition, play running for weeks).
- source_category: the source's own category label (helps categorization), e.g. "Teatro", "Concertos".
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import ssl
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
CTX = ssl.create_default_context()
NOW = dt.datetime.now()

# --------------------------------------------------------------------------- http

def fetch(url: str, *, accept: str = "text/html") -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": accept, "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.5"})
    with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
        body = r.read().decode("utf-8", "replace")
    time.sleep(0.6)  # be polite
    return body


def jsonld_events(page: str) -> list[dict]:
    """Every schema.org *Event object found anywhere in the page's JSON-LD."""
    found = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                t = x.get("@type")
                types = t if isinstance(t, list) else [t]
                if any(isinstance(y, str) and y.endswith("Event") for y in types):
                    found.append(x)
                else:
                    stack.extend(v for v in x.values() if isinstance(v, (dict, list)))
    return found


def parse_dt(value) -> tuple[dt.datetime | None, bool]:
    """Returns (datetime, has_time). Accepts '2026-12-05', '2026-12-05T21:00:00.000', '2026-12-05 21:00:00'."""
    if not value:
        return None, False
    s = str(value).strip().replace(" ", "T")
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:T(\d{2}):(\d{2}))?", s)
    if not m:
        return None, False
    d = dt.datetime.fromisoformat(m.group(1))
    if m.group(2):
        hh, mm = int(m.group(2)), int(m.group(3))
        return d.replace(hour=hh, minute=mm), not (hh == 0 and mm == 0)
    return d, False


def clean(text) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(text or "")))
    return re.sub(r"\s+", " ", text).strip()


def from_jsonld(e: dict, source: str, hint: str = "") -> dict:
    loc = e.get("location") or {}
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    addr = loc.get("address") or {}
    if isinstance(addr, str):
        addr = {"streetAddress": addr}
    offers = e.get("offers") or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    img = e.get("image")
    if isinstance(img, list):
        img = img[0] if img else None
    if isinstance(img, dict):
        img = img.get("url")
    geo = loc.get("geo") or {}
    try:
        lat, lng = float(geo.get("latitude")), float(geo.get("longitude"))
    except (TypeError, ValueError):
        lat = lng = None
    if lng is not None and lng > 0 and lat and 36 < lat < 43:  # some sources drop the minus (Portugal is west)
        lng = -lng
    return {
        "lat": lat,
        "lng": lng,
        "postal": clean(addr.get("postalCode")),
        "title": clean(e.get("name")),
        "start": e.get("startDate"),
        "end": e.get("endDate"),
        "venue": clean(loc.get("name")),
        "city": clean(addr.get("addressLocality") or addr.get("addressRegion")),
        "region": clean(addr.get("addressRegion")),
        "url": e.get("url") or offers.get("url"),
        "image": img,
        "price": offers.get("price") or offers.get("lowPrice"),
        "source": source,
        "source_category": hint,
        "type": e.get("@type") if isinstance(e.get("@type"), str) else "",
    }

