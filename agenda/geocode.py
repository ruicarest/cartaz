#!/usr/bin/env python3
"""Coordinates for the venues whose sources give none, so the page can show a map and "near me".

Most sources name a venue without saying where it is. fill() looks each of those up once in
OpenStreetMap's Nominatim (by name and town, inside the Porto district) and remembers the answer,
hit or miss, in data/geocode.json (not committed: it is derived from OpenStreetMap data).

    python3 geocode.py            look up every venue of the last fetch that has no answer yet
    python3 geocode.py --retry    also ask again for the ones that were not found

ingest.py calls fill() on every run with a small budget, so new venues get placed day by day.
Nominatim's usage policy: one request a second at most, results cached, no repeated misses.
A wrong or missing place is fixed by hand in MANUAL below.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "data" / "geocode.json"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "agenda-venue-geocoder/1.0"
PAUSE = 1.2                               # seconds between requests
BOX = (-8.95, 41.55, -7.85, 40.75)        # left, top, right, bottom: the Porto district and its edges
CENTER = (41.1496, -8.6110)               # Aliados
MAX_KM = {"porto": 10, "metro": 30}       # a venue filed under a zone can't be further from Aliados than this
RETRY_MISS_DAYS = 45

# venue id (agenda.venues.id) -> (lat, lng), or None for a "venue" that is not one place
MANUAL: dict[str, tuple[float, float] | None] = {
    "mumma": (41.18351, -8.68291),   # Museu da Memória de Matosinhos
    "museu-fc": (41.161095, -8.582354),   # Museu Futebol Clube do Porto, at the Dragão
    "biblioteca-municipal-jose-marmelo-e-silva": (41.007599, -8.638306),   # Espinho's municipal library
    "campo-alegre": (41.150785, -8.639524),   # the Teatro Campo Alegre, not the tram stop of the same name
    "praca-de-mouzinho-de-albuquerque": (41.157922, -8.629121),   # Rotunda da Boavista
    "campus": None,   # BOL's name for a programme's rooms; OpenStreetMap answers with a student residence
    "switch": None,   # the answer is an office of the same name
}

# not a place: "Vários locais", "Online", "A anunciar"…
VAGUE = re.compile(r"^(varios|diversos|varias|diversas|outros|outras)\b|\b(online|a anunciar|a definir|a confirmar|por anunciar|tba)\b"
                   r"|^(porto|grande porto|portugal|norte)$")
# an answer this coarse says nothing about where the event is
COARSE = {"city", "town", "village", "municipality", "county", "state", "region", "country", "suburb", "quarter",
          "neighbourhood", "borough", "hamlet", "administrative", "postcode", "district", "province", "locality"}


# words that say what kind of place it is, not which one: they can't confirm a match on their own
GENERIC = set("""a o e de da do das dos em no na the of and del la el
    porto oporto teatro cine cinema auditorio sala salao casa centro cultural municipal biblioteca museu galeria
    hotel hostel bar cafe club clube pub restaurante igreja paroquial capela parque jardim praca rua r avenida av
    largo travessa espaco associacao junta freguesia pavilhao estadio grande pequeno novo nova""".split())


def _deaccent(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def short_name(venue: dict) -> str:
    """The venue's name without the room: "Teatro Sá da Bandeira - Sala Principal" → "Teatro Sá da Bandeira"."""
    return re.split(r"\s[-–|]\s|\(|,", venue.get("name") or "", maxsplit=1)[0].strip()


def queries(venue: dict) -> list[str]:
    """What to ask for a venue: its name, with its town and then alone."""
    name = short_name(venue)
    plain = _deaccent(name)
    if len(plain) < 3 or VAGUE.search(plain):
        return []
    city = (venue.get("city") or "").strip() or "Porto"
    if plain == _deaccent(city):  # the "venue" is just the town
        return []
    out = [f"{name}, {city}"]
    if _deaccent(city) != "porto" or len(plain.split()) >= 2:
        out.append(name)  # the town in the source may be wrong, or the name may already say it
    return out


def plausible(venue: dict, label: str) -> bool:
    """Is the place Nominatim answered with (label: its name and address) the venue we asked about?
    Nominatim matches loosely ("Vilar Oporto Hotel" → another hotel; a street of the same name in another
    town), so: the answer must be in the venue's town, when the source names one, and at least half of the
    venue's own words must be in the answer's name and street. Initials count ("FLUP"), and so does the same
    name written together or apart ("MAR Shopping" / "MarShopping")."""
    words = lambda t: re.findall(r"[a-z0-9]+", _deaccent(t))
    city = words(venue.get("city") or "")
    if city and city != ["porto"] and not {w for w in city if len(w) >= 4} <= set(words(label)):
        return False   # sources also name parishes ("Sra. da Hora", "S. Cosme"): the long words are enough
    mine = set(words(short_name(venue)))
    own = {w for w in mine - GENERIC - set(city) if len(w) > 1 and not w.isdigit()} or mine
    head = label.split(",")[0]
    theirs = set(words(" ".join(label.split(",")[:3])))
    if own and len(own & theirs) * 2 >= len(own):
        return True
    squash = lambda t: "".join(words(t))
    if len(squash(short_name(venue))) >= 5 and squash(short_name(venue)) in squash(head):
        return True
    initials = "".join(w[0] for w in words(head) if w not in GENERIC or w in ("centro", "museu", "casa", "teatro", "porto"))
    return len(mine) == 1 and len(squash(short_name(venue))) >= 3 and initials.startswith(squash(short_name(venue)))


class Blocked(Exception):
    """Nominatim asked us to stop (429 / 403): end the run, keep what was learned."""


def ask(query: str, venue: dict) -> dict | None:
    """The first answer for query inside BOX that is a place (not a whole town) and is plausibly the venue
    in question: {lat, lng, kind, label}, or None."""
    url = NOMINATIM + "?" + urllib.parse.urlencode({
        "q": query, "format": "jsonv2", "limit": 3, "countrycodes": "pt", "accept-language": "pt",
        "viewbox": ",".join(map(str, BOX)), "bounded": 1})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            rows = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            raise Blocked(f"HTTP {e.code}") from e
        return None
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None
    for row in rows:
        if row.get("category") in ("boundary", "place") and row.get("type") in COARSE:
            continue
        if not plausible(venue, row.get("display_name") or ""):
            continue
        try:
            return {"lat": round(float(row["lat"]), 6), "lng": round(float(row["lon"]), 6),
                    "kind": f'{row.get("category")}/{row.get("type")}', "label": (row.get("display_name") or "")[:240]}
        except (KeyError, TypeError, ValueError):
            continue
    return None


def load() -> dict:
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def save(cache: dict) -> None:
    CACHE.parent.mkdir(exist_ok=True)
    tmp = CACHE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True))
    tmp.replace(CACHE)


def fill(venues: list[dict], budget: int = 40, retry: bool = False, log=sys.stderr) -> dict:
    """Give lat/lng to the venues that have none: by hand (MANUAL), from the cache, or by asking Nominatim
    for at most `budget` venues. Returns counts for the run's report."""
    cache = load()
    today = dt.date.today()
    stats = {"had": 0, "manual": 0, "cached": 0, "found": 0, "missed": 0, "vague": 0, "waiting": 0}
    asked = 0
    blocked = False
    try:
        for v in venues:
            vid = v["id"]
            if vid in MANUAL:
                if MANUAL[vid]:
                    v["lat"], v["lng"] = MANUAL[vid]
                stats["manual"] += 1
                continue
            if v.get("lat") and v.get("lng"):
                stats["had"] += 1
                continue
            hit = cache.get(vid)
            if hit and "lat" in hit and not plausible(v, hit.get("label") or ""):
                hit = None
            if hit and "lat" in hit:
                v["lat"], v["lng"] = hit["lat"], hit["lng"]
                stats["cached"] += 1
                continue
            if hit and not retry:
                try:
                    age = (today - dt.date.fromisoformat(hit.get("at", ""))).days
                except ValueError:
                    age = RETRY_MISS_DAYS
                if age < RETRY_MISS_DAYS:
                    stats["missed"] += 1
                    continue
            qs = queries(v)
            if not qs:
                stats["vague"] += 1
                continue
            if blocked or asked >= budget:
                stats["waiting"] += 1
                continue
            asked += 1
            found = None
            limit = MAX_KM.get(v.get("zone") or "")
            for q in qs:
                time.sleep(PAUSE)
                try:
                    got = ask(q, v)
                except Blocked as e:
                    print(f"geocode: {e}, stopping for this run", file=log)
                    blocked = True
                    break
                if got and (not limit or km(CENTER, (got["lat"], got["lng"])) <= limit):
                    found = got | {"q": q}
                    break
            if blocked:
                stats["waiting"] += 1
                continue
            if found:
                cache[vid] = found | {"at": today.isoformat()}
                v["lat"], v["lng"] = found["lat"], found["lng"]
                stats["found"] += 1
            else:
                cache[vid] = {"miss": True, "q": qs[0], "at": today.isoformat()}
                stats["missed"] += 1
            if asked % 25 == 0:
                save(cache)
                print(f"geocode: asked {asked}, found {stats['found']}", file=log)
    finally:
        if asked:
            save(cache)
    return stats


def main() -> int:
    import ingest  # the venue table is built from the last fetch, the same way a refresh builds it
    raw = json.loads(ingest.RAW_CACHE.read_text())["raw"]
    venues = ingest.place_venues(raw)
    stats = fill(venues, budget=10 ** 6, retry="--retry" in sys.argv)
    placed = sum(1 for v in venues if v.get("lat") and v.get("lng"))
    print(f"geocode: {stats} -> {placed}/{len(venues)} venues with coordinates", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
