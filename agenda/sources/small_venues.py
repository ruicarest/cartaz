"""Small Porto venues ("casas") with live music and comedy: bars and clubs that have no agenda of
their own in a machine-readable form, read through the public pages that do list them.

hotfive()     — hotfive.pt (WordPress + Elementor, no events plugin: /wp-json/ only has pages/posts).
    The /shows/ page is a hand-built grid of month blocks; every card is an image, an <h3> title
    ("The Doors<br>(Lizard King)") and a "DD mmm" date ("04 dez", no year), with a "Buy tickets"
    button that links to Fever (feverup.com/m/<id>) when tickets are sold there. Times are not on
    the site: they come from those Fever plans' session pickers ("starts_at_iso"), one request each.
    Cards titled "Evento Privado", "Closed!" or "To Be Announced!" are not events and are skipped.
    No robots.txt (404).
dice_porto()  — dice.fm. robots.txt allows everything except /api/. There is no usable city page
    (/browse/... answers 404 to plain GETs), but every venue page (/venue/<slug>) is server-rendered
    with its "Upcoming events" in __NEXT_DATA__ (name, start/end in UTC, price in cents, image,
    venue address + coordinates). Venues: a seed list of Porto venues known to sell on DICE, plus
    (discover=True) every venue of a Grande Porto event found in DICE's own event sitemaps
    (/sitemaps/sitemap1..7.xml; event slugs end in "-<venue>-<town>-tickets"). Those sitemaps are
    ~33 MB in all, so discovery costs 7 big requests; discover=False reads the seed venues only.
lastseat()    — thelastseat.com, a small Portuguese ticketing site used by comedy promoters (FeRRO
    Comedy Club at Ferro Bar, Plano B Comedy Club, Casa da Madeira Comédia, Sítio do Costume...).
    No robots.txt (it redirects to /). /explore is server-rendered with every on-sale event as a
    card: slug, hidden ISO date, "recurrent" flag, city ("Porto - Portugal" = the Porto district),
    the site's categories and "FROM x€". The event page (/<slug>) adds the day(s), the place
    (".eAddress": a venue name or a street address), a Google Maps embed (coordinates and often
    "R. da Madeira 84, 4000-542 Porto") and a free-text description, which is where the start time
    is ("início do espetáculo 21h", "Portas abrem às 21:30"). Recurrent listings ("every Sunday",
    a year-long range with no dated sessions) are skipped: we never invent the recurrence.
    Ferro Bar's weekly comedy night is published one week ahead (one dated event at a time).
mato_porto()  — ma.to (MATO), an events aggregator built from venues' own Instagram posts. robots.txt
    allows every canonical page for generic agents (no query strings, no /api/). A venue page
    (/venue/<handle>) has a "What's on" grid (tiles: /event/<slug>, MATO's category label such as
    "Live Music" or "Party, Free", and the time when known) that also mixes in events at OTHER
    venues nearby, so each event page is read for its schema.org Event (name, local start, venue,
    street address, price 0 when free) and kept for whatever venue it says. Seed venues: small
    Porto bars/clubs with no adapter of their own (Ferro Bar's concerts and DJ nights come from here).
    Dates without a time stay date-only.

Not usable (checked 2026-12-03): Viral Agenda (403 to automated clients), Songkick (406),
Bandsintown event/venue pages (Cloudflare block page, 403), Resident Advisor (403), Shotgun (Vercel
challenge), Xceed (allowed and readable, but its Porto listing is pub crawls and club nights at a
handful of clubs, none of the venues above).
"""
from __future__ import annotations

import datetime as dt
import html
import unicodedata
import json
import math
import re
import urllib.error
import urllib.parse
from zoneinfo import ZoneInfo

from .common import NOW, clean, fetch, jsonld_events

LISBON = ZoneInfo("Europe/Lisbon")
HORIZON_DAYS = 120
_PT_MONTHS = {m: i for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split(), 1)}
_EN_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}

# Grande Porto towns (what ingest's PORTO_AREA understands, accent-free, lowercase)
_GRANDE_PORTO = re.compile(
    r"porto|gaia|matosinhos|maia|gondomar|valongo|vila do conde|povoa de varzim|santo tirso|trofa|paredes"
    r"|penafiel|amarante|felgueiras|lousada|marco de canaveses|pacos de ferreira|baiao|espinho|leca|rio tinto"
    r"|ermesinde|senhora da hora|frazao", re.I)


_TOWN_NAMES = {"porto": "Porto", "gaia": "Vila Nova de Gaia", "vila nova de gaia": "Vila Nova de Gaia",
               "vila do conde": "Vila do Conde", "povoa de varzim": "Póvoa de Varzim", "pacos de ferreira": "Paços de Ferreira",
               "frazao": "Paços de Ferreira", "leca": "Matosinhos", "senhora da hora": "Matosinhos",
               "rio tinto": "Gondomar", "ermesinde": "Valongo", "marco de canaveses": "Marco de Canaveses",
               "santo tirso": "Santo Tirso", "baiao": "Baião"}


def _deaccent(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn")


def _km_from_porto(lat, lng) -> float:
    if lat is None or lng is None:
        return 0.0
    la1, lo1, la2, lo2 = map(math.radians, (41.1496, -8.6110, lat, lng))
    a = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def _local(iso) -> dt.datetime | None:
    """ISO timestamp with offset → naive Porto local time."""
    try:
        t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t.astimezone(LISBON).replace(tzinfo=None) if t.tzinfo else t


def _postal(text: str) -> str:
    m = re.search(r"\b(4\d{3})\s*[-–]\s*(\d{3})\b", text or "")
    return f"{m.group(1)}-{m.group(2)}" if m else ""


def _in_window(d: dt.date, horizon_days: int) -> bool:
    return NOW.date() <= d <= NOW.date() + dt.timedelta(days=horizon_days)


def _base(**kw) -> dict:
    raw = {"title": "", "start": None, "end": None, "times": [], "venue": "", "city": "Porto", "region": "Porto",
           "postal": "", "lat": None, "lng": None, "url": None, "image": None, "price": None,
           "source": "", "source_category": "", "type": ""}
    raw.update(kw)
    return raw


# ------------------------------------------------------------------------------- Hot Five

HOTFIVE = "https://hotfive.pt"
HOTFIVE_VENUE = {"venue": "Hot Five Jazz & Blues Club", "city": "Porto", "postal": "4150-098",
                 "lat": 41.15633, "lng": -8.63322}  # R. de Guerra Junqueiro 495
HOTFIVE_SKIP = re.compile(r"evento privado|private event|closed|fechado|to be announced|a anunciar", re.I)
FEVER_MAX = 20


def _fever_times(plan_url: str) -> dict[dt.date, list[str]]:
    """Session times of a Fever plan, by local day."""
    out: dict[dt.date, set[str]] = {}
    try:
        page = fetch(plan_url)
    except (urllib.error.URLError, TimeoutError):
        return {}
    for iso in re.findall(r'"starts_at_iso":"([^"]+)"', page):
        t = _local(iso)
        if t:
            out.setdefault(t.date(), set()).add(f"{t:%H:%M}")
    return {d: sorted(v) for d, v in out.items()}


def hotfive(horizon_days: int = HORIZON_DAYS) -> list[dict]:
    try:
        page = fetch(f"{HOTFIVE}/shows/")
    except (urllib.error.URLError, TimeoutError):
        return []
    page = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    cards = []
    # one card = an image, an icon-box (<h3> title + <p> "DD mmm") and a button (href or not)
    for m in re.finditer(r'<img[^>]+src="([^"]+)"[^>]*>(?:(?!<img).)*?'
                         r'elementor-icon-box-title">\s*<span[^>]*>(.*?)</span>.*?'
                         r'elementor-icon-box-description">\s*(\d{1,2})\s+([a-zç]{3})\w*\s*</p>'
                         r'(.*?)elementor-button-text">([^<]*)<', page, re.S | re.I):
        img, title_html, day, mon, between, button = m.groups()
        mon = _PT_MONTHS.get(mon.lower()[:3])
        if not mon:
            continue
        title = clean(re.sub(r"<br\s*/?>", " ", title_html))
        href = re.search(r'href="([^"]+)"', between)
        cards.append((title, int(day), mon, img, href.group(1) if href else None, clean(button)))

    # the page has no year: a month more than ~2 months behind today belongs to next year
    def year_of(mon: int) -> int:
        return NOW.year + 1 if mon < NOW.month - 2 else NOW.year

    fever_cache: dict[str, dict] = {}
    out = []
    for title, day, mon, img, href, button in cards:
        try:
            d = dt.date(year_of(mon), mon, day)
        except ValueError:
            continue
        if not title or HOTFIVE_SKIP.search(title) or not _in_window(d, horizon_days):
            continue
        times = []
        if href and "feverup.com/m/" in href:
            if href not in fever_cache and len(fever_cache) < FEVER_MAX:
                fever_cache[href] = _fever_times(href)
            times = (fever_cache.get(href) or {}).get(d, [])
        img = re.sub(r"-\d+x\d+(\.\w+)$", r"\1", img)  # full-size poster
        out.append(_base(title=title, start=f"{d.isoformat()}T{times[0]}" if times else d.isoformat(),
                         times=times, url=href or f"{HOTFIVE}/shows/", image=img, source="Hot Five",
                         source_category="Live Music",
                         **HOTFIVE_VENUE))
    return out


# ----------------------------------------------------------------------------------- DICE

DICE = "https://dice.fm"
DICE_SEED_VENUES = [  # Porto-area venues seen selling on DICE (2026-12)
    "plano-b-rrk5", "passos-manuel-oe2nr", "prola-negra-bb5ao", "lovers--lollypops-omaa",
    "auditrio-ccop-avdr7", "the-barons-hall-92dwn", "super-bock-arena-mx69v", "tbc-porto-5337l",
    "parque-oriental-da-cidade-do-porto-porto-portugal-ry22w",
]
DICE_TOWNS = ("porto", "vila-nova-de-gaia", "gaia", "matosinhos", "maia", "gondomar", "valongo", "espinho",
              "leca-da-palmeira", "povoa-de-varzim", "vila-do-conde", "santo-tirso", "trofa", "paredes", "penafiel")
DICE_MAX_KM = 40


def _next_data(page: str) -> dict:
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    try:
        return json.loads(m.group(1)) if m else {}
    except ValueError:
        return {}


def _dice_discover() -> set[str]:
    """Venue slugs of Grande Porto events in DICE's event sitemaps."""
    event_urls = []
    try:
        index = fetch(f"{DICE}/sitemaps/sitemap.xml", accept="application/xml")
    except (urllib.error.URLError, TimeoutError):
        return set()
    towns = "|".join(DICE_TOWNS)
    for sm in re.findall(r"<loc>(https://dice\.fm/sitemaps/sitemap\d+\.xml)</loc>", index)[:10]:
        try:
            xml = fetch(sm, accept="application/xml")
        except (urllib.error.URLError, TimeoutError):
            continue
        event_urls += re.findall(rf"<loc>(https://dice\.fm/event/[a-z0-9-]+?-(?:{towns})-tickets)</loc>", xml)
    venues = set()
    for url in event_urls[:40]:
        if "portosanto" in url:
            continue
        try:
            page = fetch(url)
        except (urllib.error.URLError, TimeoutError):
            continue
        for e in jsonld_events(page):
            loc = e.get("location") or {}
            m = re.search(r"/venue/([a-z0-9-]+)", str(loc.get("url") or ""))
            if m:
                venues.add(m.group(1))
    return venues


def dice_porto(horizon_days: int = HORIZON_DAYS, discover: bool = True) -> list[dict]:
    slugs = list(DICE_SEED_VENUES)
    if discover:
        slugs += sorted(_dice_discover() - set(slugs))
    out, seen = [], set()
    for slug in slugs:
        try:
            data = _next_data(fetch(f"{DICE}/venue/{slug}"))
        except (urllib.error.URLError, TimeoutError):
            continue
        profile = ((data.get("props") or {}).get("pageProps") or {}).get("profile") or {}
        venue = profile.get("venue") or {}
        loc = venue.get("location") or {}
        if _km_from_porto(loc.get("lat"), loc.get("lng")) > DICE_MAX_KM:
            continue
        for section in profile.get("sections") or []:
            if section.get("key") != "upcoming":
                continue
            for e in section.get("events") or []:
                if e.get("id") in seen:
                    continue
                seen.add(e.get("id"))
                dates = e.get("dates") or {}
                start, end = _local(dates.get("event_start_date")), _local(dates.get("event_end_date"))
                if not start or not _in_window(start.date(), horizon_days):
                    continue
                ev_venue = (e.get("venues") or [venue])[0]
                address = ev_venue.get("address") or venue.get("address") or ""
                price = e.get("price") or {}
                cents = price.get("amount") if price.get("amount") is not None else price.get("amount_from")
                multi = dates.get("is_multi_days_event") and end and end.date() > start.date()
                out.append(_base(
                    title=clean(e.get("name")), start=start.isoformat(timespec="minutes"),
                    end=end.date().isoformat() if multi else None, times=[] if multi else [f"{start:%H:%M}"],
                    venue=clean(ev_venue.get("name") or venue.get("name")),
                    city=clean((venue.get("city") or {}).get("name")) or "Porto",
                    postal=_postal(address), lat=loc.get("lat"), lng=loc.get("lng"),
                    # the venue data has no event slug, but /event/<id> redirects (308) to the event page
                    url=f"{DICE}/event/{e.get('id')}" if e.get("id") else f"{DICE}/venue/{slug}",
                    image=(e.get("images") or {}).get("square"),
                    price=round(cents / 100, 2) if isinstance(cents, (int, float)) else None,
                    source="DICE", source_category=clean(e.get("event_tag") or ""),
                    type="MusicEvent",  # what DICE's own event pages declare in their JSON-LD
                ))
    return out


# ---------------------------------------------------------------------------- The Last Seat

TLS = "https://thelastseat.com"
TLS_MAX_EVENTS = 80
_ADDRESS_LIKE = re.compile(r"^\s*(r\.|rua|av\.?|avenida|pra[cç]a|largo|travessa|tv\.|estrada|alameda|\d)", re.I)


def _plain(text: str) -> str:
    """Unicode "mathematical" letters/digits (𝖱𝗎𝖺, 𝟦𝟤) → plain ones; everything else (41ª, emoji) untouched."""
    return "".join(unicodedata.normalize("NFKC", c) if 0x1D400 <= ord(c) <= 0x1D7FF else c for c in text)


def _tls_time(text: str) -> list[str]:
    """Start time from the free text: 'início do espetáculo 21h', 'começa às 22h', 'Portas abrem às 21:30',
    '- 22:00', '21.30h'. Prefers the show start over the doors."""
    t = _deaccent(text).lower()
    tok = r"(\d{1,2})\s*(?:h\s*(\d{2})?|[:.](\d{2})\s*h?)(?![\d])"
    for pat in (rf"(?:inicio|comeca|start|espetaculo as|show at|sobe ao palco)\D{{0,30}}?{tok}", tok):
        for m in re.finditer(pat, t):
            hh, mm = int(m.group(1)), int(m.group(2) or m.group(3) or 0)
            if 12 <= hh <= 23 and mm < 60:
                return [f"{hh:02d}:{mm:02d}"]
    return []


def _tls_event(slug: str) -> dict | None:
    try:
        page = fetch(f"{TLS}/{slug}")
    except (urllib.error.URLError, TimeoutError):
        return None
    title = re.search(r'og:title" content="([^"]*)"', page)
    # "qua., 09 dez. 2026" (pt, what fetch's Accept-Language gets) or "Wed, 09 Dec 2026"
    label = (re.search(r'class="lblDateStart">(.*?)</label>', page, re.S) or re.search("()", "")).group(1)
    days = []
    for d, mon, y in re.findall(r"(\d{1,2})\s+([A-Za-z]{3})\w*\.?\s+(\d{4})", label):
        m = _PT_MONTHS.get(mon.lower()) or _EN_MONTHS.get(mon.lower())
        if m:
            days.append(dt.date(int(y), m, int(d)))
    desc = re.search(r'class="lblDescription[^"]*">(.*?)</label>', page, re.S)
    content = re.search(r'id="divContent"[^>]*>(.*?)</div>', page, re.S)
    place = re.search(r'class="eAddress">([^<]*)<', page)
    image = re.search(r'og:image"[^>]*content="([^"]+)"', page)
    maps = re.search(r'maps/embed\?pb=([^"]+)"', page)
    lat = lng = None
    map_name = ""
    if maps:
        c = re.search(r"!2d(-?[\d.]+)!3d(-?[\d.]+)", maps.group(1))
        if c:
            lng, lat = float(c.group(1)), float(c.group(2))
        n = re.search(r"!2s([^!]*)", maps.group(1))
        if n:
            map_name = clean(urllib.parse.unquote(n.group(1)).replace("+", " "))
    return {
        "title": _plain(clean(html.unescape(title.group(1)))) if title else "",
        "days": days,
        "text": _plain(clean(desc.group(1) if desc else "") + " " + clean(content.group(1) if content else "")),
        # some promoters write in "𝖱𝗎𝖺 𝖢â𝗇𝖽𝗂𝖽𝗈" math letters
        "place": _plain(clean(place.group(1))) if place else "",
        "map_name": map_name, "lat": lat, "lng": lng,
        "image": html.unescape(image.group(1)) if image else None,
    }


def lastseat(horizon_days: int = HORIZON_DAYS) -> list[dict]:
    try:
        explore = fetch(f"{TLS}/explore")
    except (urllib.error.URLError, TimeoutError):
        return []
    cards = []
    for href, body in re.findall(r'<div class="category-event-card">\s*<a href="([^"?#]+)[^"]*">(.*?)</a>', explore, re.S):
        city = clean(html.unescape((re.search(r'cCity">([^<]*)', body) or re.search("()", "")).group(1)))
        recurrent = "True" in (re.search(r'event-recurrent" hidden>([^<]*)', body) or re.search("()", "")).group(1)
        when = (re.search(r'event-date" hidden>([^<]*)', body) or re.search("()", "")).group(1)
        cats = [clean(c) for c in re.findall(r'cEventCategory">([^<]*)', body)]
        price = re.search(r'colorOrange">\s*FROM\s*([\d.,]+)', body)
        if not city.lower().startswith("porto") or recurrent:  # "Porto - Portugal" = Porto district
            continue
        try:
            d = dt.date.fromisoformat(when[:10])
        except ValueError:
            continue
        if _in_window(d, horizon_days):
            cards.append((href.strip("/"), cats, float(price.group(1).replace(",", ".")) if price else None))

    out = []
    for slug, cats, price in cards[:TLS_MAX_EVENTS]:
        ev = _tls_event(slug)
        if not ev or not ev["title"] or not ev["days"]:
            continue
        first, last = ev["days"][0], ev["days"][-1]
        # the place line is a venue name ("FeRRO Comedy Club (FERRO BAR)", "Plano B /Porto") or an address
        place = re.sub(r"\s*/\s*porto\s*$", "", ev["place"], flags=re.I)
        map_is_place = ev["map_name"] and not _ADDRESS_LIKE.match(ev["map_name"])
        pin = re.search(r"📍\s*([^—–|,!.:\d📅🕒⏰]{3,40}?)(?:\s+[-—–|]|[,!.]|\s+(?:em|no|na|ao|próximo|junto)\s|$)", ev["text"])
        pin_name = clean(pin.group(1)) if pin and not _ADDRESS_LIKE.match(pin.group(1)) else ""
        if place and not _ADDRESS_LIKE.match(place):
            venue = place
        elif map_is_place:
            venue = ev["map_name"]
        else:
            venue = pin_name or place  # "📍 Essência Garden Social Club — próximo…", else the street address
        where = f"{ev['place']} {ev['map_name']} {ev['text'][:400]}"
        town = _GRANDE_PORTO.search(_deaccent(f"{ev['place']} {ev['map_name']}").lower())
        times = _tls_time(ev["text"])
        out.append(_base(
            title=ev["title"], start=f"{first.isoformat()}T{times[0]}" if times else first.isoformat(),
            # a second day right after the first is an overnight party, not another session
            end=last.isoformat() if (last - first).days > 1 else None, times=times,
            venue="" if venue.lower() == "porto" else venue,  # "Local: a anunciar"
            city=_TOWN_NAMES.get(town.group(0), town.group(0).title()) if town else "Porto",
            postal=_postal(where), lat=ev["lat"], lng=ev["lng"], url=f"{TLS}/{slug}", image=ev["image"],
            price=price, source="The Last Seat", source_category=", ".join(cats)))
    return out


# ------------------------------------------------------------------------------------ MATO

MATO = "https://ma.to"
MATO_SEED_VENUES = [  # Instagram handles = MATO venue slugs; small Porto venues without their own adapter
    "ferro.bar", "hotfivejazzbluesclub", "planobporto", "perolanegraporto", "musadasvirtudes",
    "torto.porto", "fiascoporto", "baseporto", "toa.porto", "rca_porto", "donauporto",
    "era_uma_vez_no_porto",  # sells on Shotgun, which is behind a bot checkpoint
]
MATO_MAX_EVENTS = 130


def mato_porto(horizon_days: int = HORIZON_DAYS, venues: list[str] | None = None) -> list[dict]:
    tiles: dict[str, str] = {}  # event slug → MATO's label ("Live Music", "Party, Free")
    for handle in venues or MATO_SEED_VENUES:
        try:
            page = fetch(f"{MATO}/venue/{handle}")
        except (urllib.error.URLError, TimeoutError):
            continue
        whats_on = re.search(r'<section class="sec"[^>]*>(.*?)</section>', page, re.S)
        for slug, label in re.findall(r'<a class="tile" href="/event/([^"?#]+)".*?<span class="m">([^<]*)</span>',
                                      whats_on.group(1) if whats_on else "", re.S):
            tiles.setdefault(slug, clean(label))
    out = []
    for slug, label in list(tiles.items())[:MATO_MAX_EVENTS]:
        try:
            evs = jsonld_events(fetch(f"{MATO}/event/{slug}"))
        except (urllib.error.URLError, TimeoutError):
            continue
        if not evs:
            continue
        e = evs[0]
        loc = e.get("location") or {}
        addr = loc.get("address") or {}
        if isinstance(addr, str):
            addr = {"streetAddress": addr}
        town = clean(addr.get("addressLocality"))
        venue = clean(loc.get("name")).lstrip("@")
        if not venue or not _GRANDE_PORTO.search(_deaccent(town or "porto")):
            continue
        raw_start = str(e.get("startDate") or "")
        has_time = "T" in raw_start
        start = _local(raw_start) if has_time else None
        if not start:
            try:
                start = dt.datetime.fromisoformat(raw_start[:10])
            except ValueError:
                continue
        if not _in_window(start.date(), horizon_days):
            continue
        end = _local(e.get("endDate")) if e.get("endDate") else None
        offers = e.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        free = "free" in label.lower()
        labels = [x.strip() for x in label.split(",")  # "Party, Free", "Food and Drinks, €80"
                  if x.strip() and x.strip().lower() != "free" and not re.search(r"[€$£]|\d", x)]
        street = clean(addr.get("streetAddress"))
        out.append(_base(
            title=clean(e.get("name")), start=start.isoformat(timespec="minutes") if has_time else start.date().isoformat(),
            end=end.date().isoformat() if end and (end.date() - start.date()).days > 1 else None,
            times=[f"{start:%H:%M}"] if has_time else [], venue=venue, city=town or "Porto",
            postal=_postal(street), url=e.get("url") or f"{MATO}/event/{slug}",
            image=e.get("image") if isinstance(e.get("image"), str) else None,
            price=0 if free else offers.get("price"), source="MATO",
            source_category=", ".join(labels) + (", Gratuito" if free else "")))
    return out


# ------------------------------------------------------------------------------------ Xceed

XCEED = "https://xceed.me"
XCEED_MAX_EVENTS = 120
_XCEED_SKIP = re.compile(r"^\s*cancelad|pub ?crawl", re.I)  # cancelled nights; the daily tourist pub crawl


def xceed_porto(horizon_days: int = HORIZON_DAYS) -> list[dict]:
    """xceed.me, club and party ticketing. The Porto city page links its upcoming nights (the venue pages
    add nothing it doesn't, checked 2026-12-03). Every event page has a schema.org Event (NightClub location
    with address and coordinates, offers). It covers part of what the Porto clubs sell on Shotgun, whose site
    is behind a Vercel bot checkpoint and is not read."""
    city = fetch(f"{XCEED}/en/porto/events")
    links = list(dict.fromkeys(re.findall(r'/en/porto/event/[a-z0-9-]+/\d+', city)))
    out = []
    for link in links[:XCEED_MAX_EVENTS]:
        try:
            evs = jsonld_events(fetch(XCEED + link))
        except OSError:  # URLError, timeouts, connection resets
            continue
        if not evs:
            continue
        e = evs[0]
        title = clean(e.get("name"))
        if not title or _XCEED_SKIP.search(title) or "Cancel" in str(e.get("eventStatus") or ""):
            continue
        start = _local(e.get("startDate"))
        if not start or not _in_window(start.date(), horizon_days):
            continue
        loc = e.get("location") or {}
        addr = loc.get("address") or {}
        geo = loc.get("geo") or {}
        town = clean(addr.get("addressLocality")) or "Porto"
        lat, lng = geo.get("latitude"), geo.get("longitude")
        if not _GRANDE_PORTO.search(_deaccent(town)) and not (lat and lng and _km_from_porto(lat, lng) < 40):
            continue
        end = _local(e.get("endDate"))
        offers = e.get("offers") or []
        offers = offers if isinstance(offers, list) else [offers]
        prices = [float(o["price"]) for o in offers if isinstance(o, dict) and str(o.get("price", "")).replace(".", "", 1).isdigit()]
        image = e.get("image")
        image = image[0] if isinstance(image, list) and image else image if isinstance(image, str) else None
        out.append(_base(
            title=title, start=start.isoformat(timespec="minutes"),
            end=end.date().isoformat() if end and (end.date() - start.date()).days > 1 else None,
            times=[f"{start:%H:%M}"], venue=clean(loc.get("name")), city=town,
            postal=_postal(clean(addr.get("postalCode")) or clean(addr.get("streetAddress"))),
            lat=lat, lng=lng, url=e.get("url") or XCEED + link, image=image,
            price=min(prices) if prices else None, source="Xceed", source_category="Clubbing"))
    return out
