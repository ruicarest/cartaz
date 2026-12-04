#!/usr/bin/env python3
"""Agenda Porto — collect Porto events from several sources into one normalized feed.

Stdlib only. Usage:  python3 ingest.py   (writes data/events.json, not committed)

Each adapter returns raw dicts in a common shape; then we categorize, dedupe and write.
Adding a source = adding an adapter + one line in SOURCES.
"""
from __future__ import annotations

import datetime as dt
import difflib
import html
import json
import math
import re
import ssl
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


import geocode
from sources.common import NOW, clean, fetch, from_jsonld, jsonld_events, parse_dt  # noqa: E402

HERE = Path(__file__).resolve().parent
# A local copy of what gets synced, for inspection only. It is NOT published or committed: the page reads
# Supabase (Turnstile-gated) and the agenda isn't meant to be easy to copy. data/ also holds the fetch cache and log.
OUT = HERE / "data" / "events.json"
HORIZON_DAYS = 120  # ignore events starting further out than this

# ------------------------------------------------------------------------ adapters

BOL_GROUPS = {1: "Teatro & Arte", 2: "Música & Festivais", 3: "Família", 4: "Desporto & Aventura", 5: "Formação & Educação"}


def bol():
    """BOL search, district 13 (Porto). One request per group so we inherit BOL's category."""
    out = []
    # "Teatro & Arte" also holds the cinema listings; subgroup 1-125 tells them apart.
    cinema_urls = {e.get("url") for e in jsonld_events(fetch("https://www.bol.pt/Comprar/pesquisa/1-125-13-0-0-0/bilhetes"))}
    for gid, label in BOL_GROUPS.items():
        page = fetch(f"https://www.bol.pt/Comprar/pesquisa/{gid}-0-13-0-0-0/bilhetes")
        out += [from_jsonld(e, "BOL", "Cinema" if e.get("url") in cinema_urls else label) for e in jsonld_events(page)]
    expanded = []
    for raw in out:
        expanded += bol_sessions(raw)
    return expanded


MESES = {m: i for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split(), 1)}


def bol_sessions(raw: dict) -> list[dict]:
    """BOL lists a production as one start→end range, even when it only plays on some days.
    The production's /Sessoes page has a calendar of the real sessions for the current month,
    so a range becomes one dict per real session (+ a remaining range for later months)."""
    start, _ = parse_dt(raw["start"])
    end, _ = parse_dt(raw["end"])
    if not start or not end or end.date() <= start.date() or end.date() < NOW.date() or not raw.get("url"):
        return [raw]
    try:
        page = fetch(raw["url"].rstrip("/") + "/Sessoes")
    except (urllib.error.URLError, TimeoutError):
        return [raw]
    year = re.search(r'class="AnoSeleccionado"><span>(\d{4})', page)
    month = re.search(r'class="MesSeleccionado">(\w+)<', page)
    table = re.search(r'<table class="Dias">(.*?)</table>', page, re.S)
    if not (year and month and table) or month.group(1) not in MESES:
        return [raw]
    y, m = int(year.group(1)), MESES[month.group(1)]
    sessions = []
    for cell in re.findall(r'<td class="([^"]*)">(.*?)</td>', table.group(1), re.S):
        cls, body = cell
        if "DiaEvento" not in cls or "OutroMes" in cls:
            continue
        day = int(re.search(r"<span>(\d+)</span>", body).group(1))
        for hh, mm in re.findall(r">(\d{1,2}):(\d{2})</a>", body) or [("00", "00")]:
            sessions.append(dt.datetime(y, m, day, int(hh), int(mm)))
    if not sessions:
        return [raw]
    first_of_next = (dt.date(y, m, 28) + dt.timedelta(days=4)).replace(day=1)
    out = []
    seen_days = set()
    for s in sorted(sessions):
        if s.date() < NOW.date() or s.date() in seen_days:  # one card per day: keep the first session
            continue
        seen_days.add(s.date())
        times = sorted(f"{x:%H:%M}" for x in sessions if x.date() == s.date() and (x.hour or x.minute))
        out.append(raw | {"start": s.isoformat(), "end": None, "times": times})
    if end.date() >= first_of_next:  # later months: calendar not loaded, keep the range for those
        out.append(raw | {"start": first_of_next.isoformat(), "end": raw["end"], "range_rest": True})
    return out


def tribe(site: str, name: str):
    """WordPress + The Events Calendar REST API."""
    out, url = [], f"{site}/wp-json/tribe/events/v1/events?per_page=50&start_date={NOW:%Y-%m-%d}"
    for _ in range(10):
        data = json.loads(fetch(url, accept="application/json"))
        for e in data.get("events", []):
            venue = e.get("venue") or {}
            cats = ", ".join(c.get("name", "") for c in e.get("categories") or [])
            out.append({
                "title": clean(e.get("title")),
                "start": e.get("start_date"),
                "end": e.get("end_date"),
                "venue": name if not venue.get("venue") or venue.get("venue", "").lower().startswith("sala") else clean(venue.get("venue")),
                "city": clean(venue.get("city")) or "Porto",
                "region": "Porto",
                "url": e.get("url"),
                "image": (e.get("image") or {}).get("url") if isinstance(e.get("image"), dict) else None,
                "price": clean(e.get("cost")) or None,
                "source": name,
                "source_category": cats,
                "type": "",
            })
        url = data.get("next_rest_url")
        if not url:
            break
    return out


def eventbrite(pages: int = 5):
    out = []
    for p in range(1, pages + 1):
        page = fetch(f"https://www.eventbrite.pt/d/portugal--porto/all-events/?page={p}")
        evs = jsonld_events(page)
        if not evs:
            break
        out += [from_jsonld(e, "Eventbrite") for e in evs]
    return out


def bandsintown():
    page = fetch("https://www.bandsintown.com/c/porto-portugal")
    return [from_jsonld(e, "Bandsintown", "Concertos") for e in jsonld_events(page)]


def _adapter(module: str, fn: str, *args, **kw) -> list[dict]:
    return getattr(__import__(f"sources.{module}", fromlist=["x"]), fn)(*args, **kw)


SOURCES = {
    "BOL": bol,
    "Super Bock Arena": lambda: tribe("https://www.superbockarena.pt", "Super Bock Arena"),
    "Teatro Sá da Bandeira": lambda: tribe("https://www.teatrosadabandeira.pt", "Teatro Sá da Bandeira"),
    "Eventbrite": eventbrite,
    "Bandsintown": bandsintown,
    "Fever": lambda: __import__("sources.fever", fromlist=["x"]).fever(),
    "Ticketline": lambda: __import__("sources.ticketline", fromlist=["x"]).ticketline(),
    "Coliseu Porto Ageas": lambda: __import__("sources.coliseu", fromlist=["x"]).coliseu(),
    "Cinema Trindade": lambda: __import__("sources.trindade", fromlist=["x"]).trindade(),
    "Teatro Municipal do Porto": lambda: __import__("sources.tmp", fromlist=["x"]).teatromunicipal(),
    "Teatro Nacional São João": lambda: __import__("sources.tnsj", fromlist=["x"]).tnsj(),
    "Casa da Música": lambda: __import__("sources.casadamusica", fromlist=["x"]).casadamusica(),
    "Hard Club": lambda: __import__("sources.hardclub", fromlist=["x"]).hardclub(),
    "Serralves": lambda: __import__("sources.bondlayer", fromlist=["x"]).serralves(),
    "Maus Hábitos": lambda: __import__("sources.bondlayer", fromlist=["x"]).maushabitos(),
    "Batalha Centro de Cinema": lambda: __import__("sources.bondlayer", fromlist=["x"]).batalha(),
    # small venues (bars, clubs, comedy nights) with no machine-readable agenda of their own
    "The Last Seat": lambda: _adapter("small_venues", "lastseat"),
    "Hot Five": lambda: _adapter("small_venues", "hotfive"),
    "DICE": lambda: _adapter("small_venues", "dice_porto", discover=False),  # discovery = ~33 MB of sitemaps
    # MATO lists bars' Instagram-announced gigs (Ferro Bar's concerts and DJ nights come from here)
    "MATO": lambda: _adapter("small_venues", "mato_porto"),
    "Xceed": lambda: _adapter("small_venues", "xceed_porto"),
    # the city's cultural agenda; venues we already read directly are skipped there to avoid doubles
    "Agenda Porto (CMP)": lambda: __import__("sources.bondlayer", fromlist=["x"]).agendaporto(exclude_direct=True),
    # Grande Porto municipalities
    "Gaia Cultura": lambda: _adapter("gaia", "gaia_cultura"),
    "Câmara de Gaia": lambda: _adapter("gaia", "cm_gaia"),
    "Agenda Matosinhos": lambda: _adapter("amp_norte", "matosinhos"),
    "Agenda Maia": lambda: _adapter("amp_norte", "maia"),
    "Agenda Valongo": lambda: _adapter("amp_norte", "valongo"),
    "Agenda Gondomar (iPorto)": lambda: _adapter("amp_norte", "gondomar"),
    "Agenda Trofa": lambda: _adapter("amp_norte", "trofa"),
    "Agenda Santo Tirso": lambda: _adapter("amp_norte", "santo_tirso"),
    "iPorto (AMP)": lambda: _adapter("amp_norte", "iporto"),
    "Agenda Póvoa de Varzim": lambda: _adapter("amp_outer", "povoa"),
    "Agenda Vila do Conde": lambda: _adapter("amp_outer", "viladoconde"),
    "Agenda Espinho": lambda: _adapter("amp_outer", "espinho"),
    "Santa Maria da Feira (Lamoso, Europarque)": lambda: _adapter("amp_outer", "feira"),
    "Casa da Criatividade (S. João da Madeira)": lambda: _adapter("amp_outer", "sjm"),
    "TeMA Oliveira de Azeméis": lambda: _adapter("amp_outer", "oliveiradeazemeis"),
    "Agenda Arouca": lambda: _adapter("amp_outer", "arouca"),
    # aggregators last, so venue and ticketing sources come first in each event's links
    "Agenda Cultural Porto": lambda: _adapter("extra_porto", "agendaculturalporto"),
    "Culturgest Porto": lambda: _adapter("extra_porto", "culturgest_porto"),
    # Porto's juntas de freguesia (most publish little; empty is normal)
    "Junta de Paranhos": lambda: _adapter("juntas", "paranhos"),
    "Junta de Ramalde": lambda: _adapter("juntas", "ramalde"),
    "Junta do Centro Histórico": lambda: _adapter("juntas", "centro_historico"),
    "Junta de Aldoar, Foz e Nevogilde": lambda: _adapter("juntas", "aldoar_foz_nevogilde"),
    "Junta de Lordelo e Massarelos": lambda: _adapter("juntas", "lordelo_massarelos"),
    "Junta da Senhora da Hora": lambda: _adapter("juntas", "senhora_da_hora"),
}

# ---------------------------------------------------------------------- categories

CATEGORIES = [
    # (id, label, keywords matched against title + source category, accent-free lowercase)
    ("comedia", "Comédia", r"stand.?up|comedia|humor|humorista|(?<!contact )improv|roast|comedy"),
    ("danca", "Dança", r"danca|dance|bailado|ballet|contact improv|flamenco|tango|salsa|kizomba|bachata|bellydance"),
    ("cinema", "Cinema", r"cinema|filme|film|cineconcerto|curtas|screening"),
    ("teatro", "Teatro & Circo", r"teatro|peca|drama|tragedia|opera|musical|espetaculo|monologo|circo|cirque|magia|ilusionis"),
    ("musica", "Música", r"musica|concerto|concert|festival|ao vivo|fado|jazz|rock|orquestra|sinfon|dj|live|banda|recital|coro|piano|guitarra|a solo|quarteto|trio|classica|forro|pop|cello|violoncelo|voz"),
    ("festas", "Festas & Noite", r"festa|party|reveillon|passagem de ano|new year|clubbing|rave|techno|crawl|pubcrawl|throwback|jukebox|night|klub"),
    ("comida", "Comida & Vinho", r"vinho|wine|tasting|prova|jantar|dinner|brunch|gastronom|food|cerveja|beer"),
    ("mercados", "Feiras & Mercados", r"market|mercado|feira|bazar"),
    ("exposicoes", "Exposições & Visitas", r"exposic|museu|galeria|exhibition|instalac|visita|walking|passeio|escape|tour guiad|gemas|minerais"),
    ("desporto", "Desporto & Bem-estar", r"desporto|futebol|football|basquet|andebol|hoquei|corrida|running|maratona|trail|padel|surf|swim|dip|wrestling|ufc|aventura|ioga|yoga|pilates|fitness|meditat|meditac|walk|run\b"),
    ("workshops", "Workshops & Encontros", r"workshop|oficina|atividade|laborator|kit|curso|formac|educac|palestra|talk|conferenc|masterclass|semin|meetup|networking|aula|\bclass(es)?\b|exame|hangout|reading|coffee|friends|vision|livro|book|clube de leitura|clube do livro|toastmasters|croche|desafios"),
]
LABELS = {cid: label for cid, label, _ in CATEGORIES} | {"outros": "Outros"}
SOURCE_HINTS = {  # strong signals from the source's own taxonomy
    "Desporto & Aventura": "desporto", "Formação & Educação": "workshops",
    "Música & Festivais": "musica", "Concertos": "musica",
    # Ticketline's own categories (upper case on event pages)
    "TEATRO": "teatro", "MUSICAL": "teatro", "ÓPERA": "teatro", "TEATRO IMERSIVO": "teatro",
    "MÚSICA": "musica", "DANÇA": "danca", "CINEMA": "cinema", "STAND UP COMEDY": "comedia",
    "MUSEUS & EXPOSIÇÕES": "exposicoes", "VISITAS": "exposicoes", "DESPORTO": "desporto",
    "FORMAÇÃO": "workshops", "CONFERÊNCIA": "workshops", "FESTIVAL": "musica",
}


def deaccent(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()


VENUE_HINTS = {"Hard Club": "musica"}  # venues whose feed has no categories


def first_label(text: str, *, skip=()) -> str | None:
    """Category of the EARLIEST label in a source's label list ("Espetáculo, Famílias, Gratuito" → teatro):
    sites list the main type first and audience tags (Famílias, Gratuito) after."""
    best = None
    for cid, _, pattern in CATEGORIES:
        if cid in skip:
            continue
        m = re.search(rf"\b(?:{pattern})", text)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), cid)
    return best[1] if best else None


def categorize(ev: dict) -> str:
    title = deaccent(ev["title"])
    src = deaccent(ev.get("source_category") or "")
    if ev.get("type") == "MusicEvent":
        return "musica"
    if re.search(r"\bcinemas?\b|\bcine\w*\b", deaccent(ev.get("venue") or "")) or re.match(r"v[po]\s*[|l]", title):
        return "cinema"
    for cid in ("comedia", "danca"):  # specific genres beat broad buckets, wherever they appear
        pattern = next(p for c, _, p in CATEGORIES if c == cid)
        if re.search(pattern, title) or re.search(pattern, src):
            return cid
    if ev.get("source_category") in SOURCE_HINTS:
        return SOURCE_HINTS[ev["source_category"]]
    by_title = first_label(title)
    if by_title:
        return by_title
    by_src = first_label(src)  # "Famílias"/"Gratuito" are audience flags (see normalize), not types
    if by_src:
        return by_src
    if ev.get("source") in VENUE_HINTS:
        return VENUE_HINTS[ev["source"]]
    if ev.get("source_category") == "Teatro & Arte":
        return "teatro"
    return "outros"

# --------------------------------------------------------------------------- dedupe

STOP = {"porto", "ao", "vivo", "live", "tour", "o", "a", "os", "as", "de", "da", "do", "no", "na", "em", "e", "the", "2026", "2027"}


def norm_title(t: str) -> str:
    words = re.findall(r"[a-z0-9]+", deaccent(t))
    return " ".join(w for w in words if w not in STOP)


def norm_venue(v: str) -> str:
    v = deaccent(v or "")
    v = re.sub(r"\b(ageas|porto|sala principal|grande auditorio|auditorio)\b", " ", v)
    return " ".join(re.findall(r"[a-z0-9]+", v))


def base_title(t: str) -> str:
    """The title before its subtitle: "Brazil, de Terry Gilliam — Um Natal à Passos Manuel" and
    "Brazil, de Terry Gilliam (Era Uma Vez No Passos)" both give "brazil terry gilliam"."""
    return norm_title(re.split(r"\s[—–-]\s|\s?[(\[|:]", t or "", maxsplit=1)[0])


def venue_words_match(va: str, vb: str) -> bool:
    """"t m constantino nery" vs "teatro municipal de matosinhos constantino nery": every word of 4+ letters in
    the shorter name is in the longer one (at least two such words, so "teatro" alone never matches)."""
    wa = {w for w in va.split() if len(w) >= 4}
    wb = {w for w in vb.split() if len(w) >= 4}
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    return len(short) >= 2 and short <= long_


def same_event(a: dict, b: dict) -> bool:
    if a["start_date"] != b["start_date"]:
        return False
    ta, tb = a["_nt"], b["_nt"]
    if not ta or not tb:
        return False
    sim = difflib.SequenceMatcher(None, ta, tb).ratio()
    contained = (ta in tb or tb in ta) and min(len(ta), len(tb)) >= 6
    venue_match = (not a["_nv"] or not b["_nv"] or a["_nv"] == b["_nv"]
                   or (min(len(a["_nv"]), len(b["_nv"])) >= 5 and (a["_nv"] in b["_nv"] or b["_nv"] in a["_nv"]))
                   or difflib.SequenceMatcher(None, a["_nv"], b["_nv"]).ratio() > 0.6
                   or venue_words_match(a["_nv"], b["_nv"]))
    if venue_match and (sim >= 0.82 or contained):
        return True
    # Same session (same time, both named venues that match) and the same title before the subtitle, which
    # each source writes its own way. Strict on purpose: a duplicate is better than a lost event.
    if (a["has_time"] and b["has_time"] and a["start"] == b["start"] and a["_nv"] and b["_nv"] and venue_match):
        ba, bb = base_title(a["title"]), base_title(b["title"])
        if ba == bb and len(ba.split()) >= 2 and len(ba) >= 8:
            return True
    # Editorial headlines ("Panda Bear e Sonic Boom apresentam A ? of WHEN no Rivoli") vs the venue's own
    # title ("Panda Bear & Sonic Boom / A ? of WHEN"): same day, same known venue, and every word of the
    # shorter title found in the longer one.
    if a["_nv"] and b["_nv"] and venue_match:
        wa, wb = set(ta.split()), set(tb.split())
        short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
        if len(short) >= 2 and sum(len(w) for w in short) >= 8 and short <= long_:
            return True
    return False

# ---------------------------------------------------------------------------- build

PORTO_AREA = re.compile(r"porto|gaia|matosinhos|maia|gondomar|valongo|vila do conde|povoa de varzim|santo tirso|trofa|paredes|penafiel|amarante|felgueiras|lousada|marco de canaveses|pacos de ferreira|bai[aã]o|espinho|leca")


PORTO_CENTER = (41.1496, -8.6110)  # Aliados
METRO = re.compile(r"gaia|matosinhos|maia|gondomar|valongo|leca|senhora da hora|ermesinde|rio tinto|espinho|vila do conde"
                   r"|povoa de varzim|trofa|santo tirso|exponor|fanzeres|mamede infesta|lavra|perafita|custoias|avintes"
                   r"|valadares|canidelo|olival|baguim|alfena|pedroucos|valbom")
OUTER = re.compile(r"felgueiras|penafiel|paredes|amarante|lousada|marco de canaveses|pacos de ferreira|baiao")
TICKETING = ("BOL", "Eventbrite", "Ticketline")  # sell everywhere: their venue text alone can't place an event


def km(lat: float, lng: float) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*PORTO_CENTER, lat, lng))
    a = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def zone_guess(raw: dict) -> tuple[str, bool]:
    """('porto' | 'metro' | 'distrito', confident?). 'porto' is the city (~7 km from Aliados, incl. riverside
    Gaia), 'metro' Grande Porto, 'distrito' the rest. Postal code first (4000–4399 = Porto municipality),
    then coordinates, then the town named in the text. A ticketing site's venue name alone is only a guess:
    main() replaces guesses with what other sources say about the same venue."""
    cp = re.match(r"\s*(\d{4})", raw.get("postal") or "")
    if cp:
        n = int(cp.group(1))
        return ("porto" if 4000 <= n <= 4399 else "metro" if 4400 <= n <= 4479 or 4510 <= n <= 4515 else "distrito"), True
    if raw.get("lat") and raw.get("lng"):
        d = km(raw["lat"], raw["lng"])
        return ("porto" if d <= 7 else "metro" if d <= 22 else "distrito"), True
    city = deaccent(raw.get("city") or "")
    venue = deaccent(raw.get("venue") or "")
    if raw["source"] == "Ticketline" and city:  # Ticketline's municipality, when it gives one
        return ("porto" if city == "porto" else "metro" if METRO.search(city) else "distrito"), True
    if METRO.search(f"{city} {venue}"):
        return "metro", True
    if OUTER.search(f"{city} {venue}"):
        return "distrito", True
    if raw["source"] in TICKETING:
        porto_named = re.search(r"\bporto\b", venue)
        return ("porto" if porto_named or raw["source"] == "Ticketline" else "distrito"), False
    return "porto", True  # venue adapters are venues in the city


def zone(raw: dict) -> str:
    return raw.get("_zone") or zone_guess(raw)[0]


# Venues that sources spell in ways the generic rules can't join: accent-free pattern → one key
VENUE_ALIASES = [
    (r"\bhot ?five\b", "hot five"),
    (r"\bferro bar\b|^ferro$", "ferro bar"),
    (r"\bm\.?\s?ou\.?\s?co\b|\bmouco\b", "mouco"),
    (r"\bmaus habitos\b", "maus habitos"),
    (r"\bcoliseu\b.*\bporto\b|\bcoliseu ageas\b", "coliseu"),
    (r"\bsuper bock arena\b|\bpavilhao rosa mota\b", "super bock arena"),
    (r"\brivoli\b", "rivoli"),
]


def venue_key(v: str) -> str:
    """'TEATRO SÁ DA BANDEIRA - Sala Principal', 'Teatro Sá Da Bandeira | Sala Estudio Latino | Porto' → 'teatro sa da bandeira'"""
    full = deaccent(v or "")
    for pattern, key in VENUE_ALIASES:
        if re.search(pattern, full):
            return key
    v = re.split(r"\s[-–|]\s|\(|,", full)[0]
    return norm_venue(v)


def place_venues(raw: list[dict]) -> list[dict]:
    """Settle each raw event's zone using every source's knowledge of its venue, and build the venue table."""
    seen: dict[str, dict] = {}
    guesses = [zone_guess(r) for r in raw]
    for r, (z, sure) in zip(raw, guesses):
        k = venue_key(r.get("venue"))
        if not k:
            continue
        v = seen.setdefault(k, {"names": {}, "zones": {}, "sure": {}, "lat": None, "lng": None, "postal": None, "city": None})
        v["names"][r["venue"]] = v["names"].get(r["venue"], 0) + 1
        (v["sure"] if sure else v["zones"])[z] = (v["sure"] if sure else v["zones"]).get(z, 0) + 1
        for f in ("lat", "lng", "postal"):
            v[f] = v[f] or r.get(f) or None
        if r.get("city") and r["source"] not in ("BOL",):
            v["city"] = v["city"] or r["city"]
    for r, (z, sure) in zip(raw, guesses):
        k = venue_key(r.get("venue"))
        r["_venue_id"] = re.sub(r"[^a-z0-9]+", "-", k).strip("-") or None
        if not sure and k in seen and seen[k]["sure"]:
            z = max(seen[k]["sure"], key=seen[k]["sure"].get)
        r["_zone"] = z
    venues = []
    for k, v in seen.items():
        votes = v["sure"] or v["zones"]
        venues.append({
            "id": re.sub(r"[^a-z0-9]+", "-", k).strip("-"),
            "name": max(v["names"], key=v["names"].get),
            "aliases": sorted(v["names"]),
            "zone": max(votes, key=votes.get) if votes else None,
            "city": v["city"], "lat": v["lat"], "lng": v["lng"], "postal": v["postal"],
        })
    return [v for v in venues if v["id"]]


def is_free(raw: dict, price) -> bool:
    text = deaccent(f'{price or ""} {raw.get("source_category") or ""}')
    if re.search(r"gratis|gratuit|entrada livre|free", text):
        return True
    try:
        return price is not None and float(str(price).replace(",", ".")) == 0
    except ValueError:
        return False


def normalize(raw: dict) -> dict | None:
    start, has_time = parse_dt(raw["start"])
    if not start or not raw["title"]:
        return None
    end, _ = parse_dt(raw["end"])
    if end and end < start:
        end = None
    last_day = (end or start).date()
    if last_day < NOW.date() or start > NOW + dt.timedelta(days=HORIZON_DAYS):
        return None
    where = deaccent(" ".join([raw.get("city") or "", raw.get("region") or "", raw.get("venue") or ""]))
    if raw["source"] in ("Eventbrite", "Bandsintown") and not PORTO_AREA.search(where):
        return None
    price = raw.get("price")
    if isinstance(price, str):
        price = price.strip() or None
    try:
        if price is not None and float(str(price).replace(",", ".")) >= 5000:  # BOL writes 9999 for "no price"
            price = None
    except ValueError:
        pass
    run = bool(end and (end.date() - start.date()).days >= 1)
    ev = {
        "title": raw["title"],
        "category": categorize(raw),
        "start": start.isoformat(timespec="minutes"),
        "start_date": start.date().isoformat(),
        "end_date": last_day.isoformat() if run else None,
        "has_time": has_time and not run,
        "times": raw.get("times") or [],
        "venue": raw.get("venue") or "",
        "city": raw.get("city") or "Porto",
        "zone": zone(raw),
        "venue_id": raw.get("_venue_id"),
        "free": is_free(raw, price),
        "family": bool(re.search(r"famil|infantil|crianc|kids|mais novos|bebe|miudos|\b\d\s*\+\s*anos|m/[3-6]\b",
                                 deaccent(f'{raw["title"]} {raw.get("source_category") or ""}'))),
        "image": raw.get("image"),
        "links": [{"source": raw["source"], "url": raw.get("url"), "price": price}],
    }
    ev["_nt"], ev["_nv"] = norm_title(ev["title"]), venue_key(ev["venue"])  # "Maus Hábitos - Espaço de…" = "Maus Hábitos"
    return ev


def merge(a: dict, b: dict) -> None:
    for link in b["links"]:
        if link["source"] not in {l["source"] for l in a["links"]}:
            a["links"].append(link)
    a["image"] = a["image"] or b["image"]
    a["times"] = sorted(set(a.get("times", [])) | set(b.get("times", [])))
    a["free"] = a["free"] or b["free"]
    a["family"] = a["family"] or b["family"]
    if not a["has_time"] and b["has_time"]:
        a["start"], a["has_time"] = b["start"], True
    if a["category"] == "outros":
        a["category"] = b["category"]
    if len(b["venue"]) > len(a["venue"]):
        a["venue"] = b["venue"]


RAW_CACHE = HERE / "data" / "raw.json"


SUPABASE_ENV = Path.home() / ".config" / "agenda-porto" / "supabase.env"  # SUPABASE_URL=… SUPABASE_SERVICE_KEY=…


def supabase_sync(doc: dict) -> None:
    """Write the run to Supabase (Livez project, schema "agenda") through public.agenda_sync().
    The service key lives outside the repo, in ~/.config/agenda-porto/supabase.env (chmod 600)."""
    if not SUPABASE_ENV.exists():
        print("supabase: no credentials file, skipped", file=sys.stderr)
        return
    env = dict(line.split("=", 1) for line in SUPABASE_ENV.read_text().split() if "=" in line)
    req = urllib.request.Request(
        env["SUPABASE_URL"].rstrip("/") + "/rest/v1/rpc/agenda_sync",
        data=json.dumps({"payload": doc}, ensure_ascii=False, default=str).encode(),
        headers={"apikey": env["SUPABASE_SERVICE_KEY"], "Authorization": f'Bearer {env["SUPABASE_SERVICE_KEY"]}',
                 "Content-Type": "application/json", "User-Agent": "agenda-porto-ingest"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            print(f"supabase: {r.read().decode()}", file=sys.stderr)
    except urllib.error.HTTPError as e:
        print(f"supabase: HTTP {e.code} {e.read().decode()[:300]}", file=sys.stderr)
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"supabase: {e}", file=sys.stderr)


def write_atomic(path: Path, text: str) -> None:
    """The page may be reading the file while a refresh runs: never let it see half a file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def main() -> int:
    """python3 ingest.py              fetch every source, then build data/events.json (and sync to Supabase)
       python3 ingest.py --cached     rebuild from the last fetch (data/raw.json), no network
       python3 ingest.py --only=A,B   refetch only sources A and B, reuse the last fetch for the rest
       --no-sync                      don't write to Supabase"""
    if "--cached" in sys.argv:
        cached = json.loads(RAW_CACHE.read_text())
        raw, report = cached["raw"], cached["report"]
    else:
        # The previous fetch is the fallback: a source that breaks or comes back empty for a day
        # keeps its last good events instead of vanishing from the agenda.
        try:
            prev = json.loads(RAW_CACHE.read_text())
        except (OSError, ValueError):
            prev = {"raw": [], "report": {}}
        raw, report = [], {}
        only = next((a.split("=", 1)[1].split(",") for a in sys.argv if a.startswith("--only=")), None)
        for name, adapter in SOURCES.items():
            if only and name not in only:  # --only=A,B: refetch those, reuse the last fetch for the rest
                got = [r for r in prev["raw"] if r.get("_src", r.get("source")) == name]
                report[name] = prev["report"].get(name, {"raw": len(got)}) | {"raw": len(got)}
                raw += got
                continue
            try:
                got = adapter()
                for r in got:
                    r.setdefault("source", name)
                    r["_src"] = name
                report[name] = {"raw": len(got)}
            except Exception as e:  # one broken source must not stop the others
                got = []
                report[name] = {"error": f"{type(e).__name__}: {e}"[:160]}
            if not got:
                got = [r for r in prev["raw"] if r.get("_src", r.get("source")) == name]
                if got:
                    p = prev["report"].get(name, {})
                    report[name].update(stale=True, fetched_at=p.get("fetched_at") or p.get("stale_since") or "?", raw=len(got))
            else:
                report[name]["fetched_at"] = NOW.isoformat(timespec="seconds")
            raw += got
            print(f"  {name:26} {report[name]}", file=sys.stderr)
        write_atomic(RAW_CACHE, json.dumps({"raw": raw, "report": report}, ensure_ascii=False, default=str))

    venues = place_venues(raw)
    # venues the sources don't place get coordinates from OpenStreetMap, a few new ones per run (geocode.py)
    placed = geocode.fill(venues, budget=0 if "--cached" in sys.argv else 40)
    print(f"  venues: {len(venues)}, coordinates: {placed}", file=sys.stderr)
    events: list[dict] = []
    by_day: dict[str, list[dict]] = {}
    for r in raw:
        ev = normalize(r)
        if not ev:
            continue
        twin = next((x for x in by_day.get(ev["start_date"], []) if same_event(x, ev)), None)
        if twin:
            merge(twin, ev)
            continue
        events.append(ev)
        by_day.setdefault(ev["start_date"], []).append(ev)

    ids: set[str] = set()
    for ev in events:
        ev.pop("_nt"), ev.pop("_nv")
        base = re.sub(r"[^a-z0-9]+", "-", deaccent(f'{ev["start_date"]} {ev["title"]}'))[:80].strip("-")
        eid = base if base not in ids else f'{base}-{ev.get("venue_id") or "x"}'[:110]
        n = 2
        while eid in ids:  # same day, same title, same venue, different source session: keep ids unique
            eid, n = f"{base}-{n}", n + 1
        ids.add(eid)
        ev["id"] = eid
    events.sort(key=lambda e: (e["start_date"], e["start"], e["title"]))

    kept = {}
    for ev in events:
        for l in ev["links"]:
            kept[l["source"]] = kept.get(l["source"], 0) + 1
    for name in report:
        report[name]["kept"] = kept.get(name, 0)

    doc = {
        "generated_at": NOW.astimezone().isoformat(timespec="seconds"),
        "region": "Porto",
        "categories": [{"id": k, "label": v} for k, v in LABELS.items()],
        "sources": report,
        "events": events,
    }
    write_atomic(OUT, json.dumps(doc, ensure_ascii=False, indent=1))
    if "--no-sync" not in sys.argv:
        supabase_sync(doc | {"venues": venues})
    merged = sum(len(e["links"]) > 1 for e in events)
    print(f"raw={len(raw)} events={len(events)} merged_across_sources={merged} -> {OUT}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
