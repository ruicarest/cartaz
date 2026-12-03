"""Coliseu Porto Ageas — www.coliseu.pt is a React SPA backed by a public GraphQL API.

We replay the exact `events` query the /agenda page sends (filter copied from the site's bundle:
not archived, visible, category != 28) in a single POST. startDate comes back as a real UTC
instant ("2027-04-01T20:00:00.000Z" = 21:00 in Porto, doors 20h00), so it is converted to Lisbon time.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
import urllib.request

from .common import CTX, NOW, UA, clean

GRAPHQL_API = "https://nest.coliseu.pt/graph/"
MEDIA_URL = "https://api.coliseu.pt/static/media/"
SITE = "https://www.coliseu.pt"
VENUE = "Coliseu Porto Ageas"

EVENTS_QUERY = """
query events($filter: EventFilter, $paging: OffsetPaging, $sorting: [EventSort!]) {
  events(filter: $filter, paging: $paging, sorting: $sorting) {
    nodes {
      id name startDate slug state cover poster ticketsInfo
      room { id name }
      category { id name }
    }
  }
}"""


def post_json(url: str, payload: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json",
        "Origin": SITE, "Referer": SITE + "/agenda"})
    with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
        body = json.loads(r.read().decode("utf-8", "replace"))
    time.sleep(0.6)  # be polite
    return body


def _lisbon(utc: dt.datetime) -> dt.datetime:
    """UTC -> Europe/Lisbon wall time (naive)."""
    try:
        from zoneinfo import ZoneInfo
        return utc.replace(tzinfo=dt.timezone.utc).astimezone(ZoneInfo("Europe/Lisbon")).replace(tzinfo=None)
    except Exception:  # no tz database: EU rule, summer time from last Sun of March to last Sun of Oct, 01:00 UTC
        def last_sunday(month):
            d = dt.datetime(utc.year, month, 31, 1)
            return d - dt.timedelta(days=(d.weekday() + 1) % 7)
        return utc + dt.timedelta(hours=1 if last_sunday(3) <= utc < last_sunday(10) else 0)


def _price(info: str | None) -> str | None:
    """'1ª Plateia 40€ ... Camarote (6 lugares) 180€' -> '18€ – 45€' (per-seat prices only)."""
    vals = []
    for line in (info or "").splitlines():
        if "lugares" in line.lower():  # boxes are priced per box, not per seat
            continue
        for m in re.findall(r"(\d+(?:[.,]\d{1,2})?)\s*€", line):
            vals.append(float(m.replace(",", ".")))
    if not vals:
        return None
    fmt = lambda v: f"{v:g}€".replace(".", ",")
    lo, hi = min(vals), max(vals)
    return fmt(lo) if lo == hi else f"{fmt(lo)} – {fmt(hi)}"


def coliseu() -> list[dict]:
    data = post_json(GRAPHQL_API, {
        "operationName": "events",
        "query": EVENTS_QUERY,
        "variables": {
            "paging": {"limit": 9999},
            "sorting": [{"field": "startDate", "direction": "ASC"}],
            "filter": {"isArchived": {"is": False}, "isVisible": {"is": True}, "category": {"id": {"notIn": ["28"]}}},
        },
    })
    if data.get("errors"):
        raise RuntimeError(f"coliseu GraphQL error: {data['errors'][:1]}")
    today = NOW.date()
    out = []
    for e in ((data.get("data") or {}).get("events") or {}).get("nodes") or []:
        if e.get("state") == "CANCELED" or not e.get("startDate"):
            continue
        m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})", e["startDate"])
        if not m:
            continue
        start = _lisbon(dt.datetime.fromisoformat(m.group(1)))
        if start.date() < today:
            continue
        img = e.get("cover") or e.get("poster")
        title = clean(e.get("name"))
        if e.get("state") == "POSTPONED":
            title += " (adiado)"
        out.append({
            "title": title,
            "start": start.strftime("%Y-%m-%dT%H:%M"),
            "end": None,
            "venue": VENUE,
            "city": "Porto",
            "region": "Porto",
            "url": f"{SITE}/evento/{e['slug']}" if e.get("slug") else f"{SITE}/agenda",
            "image": (img if img.startswith("http") else MEDIA_URL + img) if img else None,
            "price": _price(e.get("ticketsInfo")),
            "source": VENUE,
            "source_category": clean((e.get("category") or {}).get("name")),
            "type": "",
        })
    return out
