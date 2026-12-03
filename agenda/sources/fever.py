"""Fever (feverup.com) — Porto.

Fever sells Candlelight concerts, Ballet of Lights, The Jury Experience and shows at rented venues
such as the Auditório Francisco de Assis, which has no agenda of its own.

- Show-type category pages (/pt/porto/<category>) link to plans (/m/<id>).
- A plan page has one schema.org Event with a start→end RANGE, plus the session picker's tree
  (date → time → session) with every real session as "starts_at_iso" (UTC).
- So a plan becomes one raw dict per real session day, with its times in Porto local time.
  A plan that plays on very many days (a permanent attraction) stays a single run.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import urllib.error
from zoneinfo import ZoneInfo

from .common import NOW, fetch, from_jsonld, jsonld_events

LISBON = ZoneInfo("Europe/Lisbon")
BASE = "https://feverup.com"

# category page → label for categorize(); order matters: a plan keeps the first label it was seen with
CATEGORY_PAGES = {
    "candlelight": "Concertos",
    "concertos": "Concertos",
    "the-jazz-room": "Concertos",
    "eventos-musica": "Concertos",
    "ballet-of-lights": "Dança",
    "ballet": "Dança",
    "espetaculos-danca": "Dança",
    "teatro-comedia-espetaculos": "Teatro",
    "teatro": "Teatro",
    "the-jury-experience": "Teatro",
    "burlesque-cabaret": "Teatro",
    "natal": "Concertos",  # seasonal Candlelight concerts listed only here; gift cards are skipped below
    "restaurante-jantar-espetaculo": "Teatro",  # dinner shows (Magic Mike); other Fever categories are gift cards, tastings, tours
    "festas-discotecas": "Festas",
    "festas-tematicas": "Festas",
    "festivais": "Concertos",
    "exposicoes": "Exposições",
    "experiencias-imersivas": "Exposições",
}
RUN_DAYS = 25  # more session days than this inside the horizon = treat as a running attraction
GIFT_CARD = re.compile(r"cart[aã]o[- ](?:presente|oferta)|gift ?card", re.I)
MAX_KM = 40     # Fever's "Porto" also lists places like Braga


def _km_from_porto(lat, lng) -> float:
    if lat is None or lng is None:
        return 0.0
    la1, lo1, la2, lo2 = map(math.radians, (41.1496, -8.6110, lat, lng))
    a = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def _local(iso) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(iso)).astimezone(LISBON).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _sessions(page: str) -> list[dt.datetime]:
    out = set()
    for iso in re.findall(r'"starts_at_iso":"([^"]+)"', page):
        try:
            t = dt.datetime.fromisoformat(iso).astimezone(LISBON).replace(tzinfo=None)
        except ValueError:
            continue
        if t.date() >= NOW.date():
            out.add(t)
    return sorted(out)


def fever(horizon_days: int = 120) -> list[dict]:
    plans: dict[str, str] = {}
    for slug, label in CATEGORY_PAGES.items():
        try:
            page = fetch(f"{BASE}/pt/porto/{slug}")
        except OSError:  # URLError, timeouts, connection resets
            continue
        for pid in re.findall(r'/m/(\d+)', page):
            plans.setdefault(pid, label)

    limit = NOW.date() + dt.timedelta(days=horizon_days)
    out = []
    for pid, label in plans.items():
        try:
            page = fetch(f"{BASE}/m/{pid}")
        except OSError:  # URLError, timeouts, connection resets
            continue
        evs = jsonld_events(page)
        if not evs or GIFT_CARD.search(str(evs[0].get("name") or "")):
            continue
        base = from_jsonld(evs[0], "Fever", label)
        base["url"] = f"{BASE}/m/{pid}"
        if _km_from_porto(base["lat"], base["lng"]) > MAX_KM:
            continue
        sessions = [s for s in _sessions(page) if s.date() <= limit]
        days = sorted({s.date() for s in sessions})
        if '"type":"date"' not in page:
            # no date picker in the page (loaded lazily): only the first session is there, so the
            # schema.org range is all we know. A short range becomes its days; a long one, a run.
            start = _local(evs[0].get("startDate")); end = _local(evs[0].get("endDate"))
            if start and end and (end.date() - start.date()).days <= 2:
                for i in range((end.date() - start.date()).days + 1):
                    d = start.date() + dt.timedelta(days=i)
                    if d >= NOW.date():
                        out.append(base | {"start": dt.datetime.combine(d, start.time()).isoformat(timespec="minutes"),
                                           "end": None, "times": [f"{start:%H:%M}"]})
            elif start:
                out.append(base | {"start": start.isoformat(timespec="minutes"),
                                   "end": end.date().isoformat() if end else None})
            continue
        if not days or len(days) > RUN_DAYS:
            base["start"] = (days[0].isoformat() if days else base["start"])
            base["end"] = (days[-1].isoformat() if days else base["end"])
            out.append(base)
            continue
        for d in days:
            times = sorted(f"{s:%H:%M}" for s in sessions if s.date() == d)
            first = next(s for s in sessions if s.date() == d)
            out.append(base | {"start": first.isoformat(timespec="minutes"), "end": None, "times": times})
    return out
