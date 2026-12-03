"""Extra Porto sources: Agenda Cultural Porto, Shotgun, FNAC, festivais.pt, Culturgest Porto.

agendaculturalporto()  — agendaculturalporto.org (WordPress + Modern Events Calendar).
    /eventos/ and the /acp-categoria/<cat>/ pages render a MEC "grid" of 12 occurrences; its
    "load more" button POSTs to /wp-admin/admin-ajax.php (action=mec_grid_load_more, allowed by
    robots.txt) and gets back {html, end_date, offset, has_more_event}. Every card in that html
    carries its own schema.org Event JSON-LD for that occurrence (startDate/endDate as local
    clock time, location.address as a string with the postal code) and the WP post id
    (data-event-id). So: page through the grid from today (100 occurrences a request, cursor =
    end_date+offset) until the horizon, then read categories for those post ids in bulk from
    /wp-json/wp/v2/mec-events?include=... (event pages are ~400 KB each, so never fetched).
    Note: the /eventos/ grid's own atts (show_past_events) make admin-ajax return HTTP 500; a
    plain grid with no category works. Titles are editorial headlines ("X apresenta Y no Rivoli"),
    so ingest.same_event misses some duplicates. Evergreen ticket listings (runs ending > 1 year
    out: Clérigos, WOW, zoo, museum tickets) are dropped unless keep_evergreen=True.
shotgun()     — shotgun.live answers every request (city pages, sitemap) with a Vercel Security
    Checkpoint (HTTP 429, x-vercel-mitigated: challenge). We do not solve challenges: one probe,
    then [] while blocked. If it ever answers, the page's JSON-LD events are used.
fnac()        — www.fnac.pt (Agenda included, even robots.txt) answers 403 from Akamai with a
    "Maintenance" page to non-browser clients. Same policy: one probe, [] while blocked.
festivais()   — festivais.pt is stale: the newest content is "Festivais 2024" and the festival
    agenda says "No items found". One probe; returns [] unless a current-year edition appears.
culturgest_porto() — portoculturgest.pt no longer resolves (NXDOMAIN). Culturgest Porto (Av. dos
    Aliados 104) is now a "place" (id 2) of www.culturgest.pt. The programme list there is loaded
    from /pt/programacao/schedule/events/, which robots.txt disallows, so we read the homepage
    cards tagged place=2 and walk the "Eventos Relacionados" of Porto event pages (capped).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .common import CTX, NOW, UA, clean, fetch, from_jsonld, jsonld_events, parse_dt

HORIZON_DAYS = 120
RUN_DAYS = 20  # more distinct session days than this = treat as a running attraction

# --------------------------------------------------------------------------- Porto district

# 4-digit postal prefixes of the Porto district (+ Espinho, which ingest treats as Grande Porto).
_PORTO_CP = (set(range(4000, 4500)) | {4500} | set(range(4510, 4520)) | set(range(4560, 4650))
             | {4650, 4745, 4780, 4785, 4795, 4825})
_ELSEWHERE = re.compile(
    r"lisboa|lisbon|braga|guimar|famalic|barcelos|viana do castelo|aveiro|coimbra|feira|ovar"
    r"|s\.?\s*jo[aã]o da madeira|oliveira de azem|arouca|vale de cambra|castelo de paiva|esposende"
    r"|vila real|viseu|leiria|faro|algarve|madeira\b|a[cç]ores|online", re.I)


_TOWNS = re.compile(
    r"\b(Vila Nova de Gaia|Gaia|Matosinhos|Le[cç]a da Palmeira|Senhora da Hora|Maia|Gondomar|Rio Tinto|Valongo"
    r"|Ermesinde|P[oó]voa de Varzim|Vila do Conde|Santo Tirso|Trofa|Paredes|Penafiel|Amarante|Felgueiras"
    r"|Lousada|Pa[cç]os de Ferreira|Marco de Canaveses|Bai[aã]o|Espinho|Porto)\b", re.I)


def postal_of(text: str) -> str:
    m = re.search(r"\b(\d{4})\s*[-–]\s*(\d{3})\b", text or "")
    return f"{m.group(1)}-{m.group(2)}" if m else ""


def in_porto_district(postal: str, text: str = "") -> bool:
    """Postal code decides; without one, drop only places clearly named outside the district."""
    if postal:
        return int(postal[:4]) in _PORTO_CP
    return not _ELSEWHERE.search(text or "")


def _post(url: str, data: dict | str) -> str:
    body = data if isinstance(data, str) else urllib.parse.urlencode(data)
    req = urllib.request.Request(url, data=body.encode(), headers={
        "User-Agent": UA, "Accept": "application/json, text/javascript, */*; q=0.01",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest", "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.5"})
    with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
        out = r.read().decode("utf-8", "replace")
    time.sleep(0.6)  # be polite
    return out


def _blocked(url: str) -> str | None:
    """One GET; returns a reason string when the site answers with bot protection / an error."""
    try:
        fetch(url)
        return None
    except urllib.error.HTTPError as e:
        h = e.headers or {}
        if h.get("x-vercel-mitigated") or h.get("cf-mitigated"):
            return f"HTTP {e.code} challenge ({h.get('x-vercel-mitigated') or h.get('cf-mitigated')})"
        return f"HTTP {e.code}"
    except (urllib.error.URLError, TimeoutError) as e:
        return f"unreachable ({getattr(e, 'reason', e)})"


# --------------------------------------------------------------------- Agenda Cultural Porto

ACP = "https://agendaculturalporto.org"
ACP_PAGE = 100          # occurrences per load-more request
ACP_MAX_REQUESTS = 90
# MEC categories that say nothing about the kind of event (kept out of source_category)
ACP_META_CATS = {16, 3073, 4552}   # fim de semana, gratuitos, English-friendly
ACP_FREE, ACP_ONLINE = 3073, 2936
EVERGREEN_DAYS = 365  # a "run" ending further out than this is an attraction/ticket listing (zoo, museum
                      # ticket, Clérigos, WOW), not an event: dropped unless keep_evergreen=True


def _acp_cards(html_text: str) -> list[tuple[int, dict, str]]:
    """(post id, JSON-LD event, card location text) for every grid card."""
    out = []
    # each card is <script type="application/ld+json">…</script><article …data-event-id="N"…</article>
    for chunk in re.split(r'(?=<script[^>]+application/ld\+json)', html_text)[1:]:
        block = re.match(r'<script[^>]*>(.*?)</script>', chunk, re.S)
        pid = re.search(r'data-event-id="(\d+)"', chunk)
        if not pid or not block:
            continue
        try:
            ev = json.loads(block.group(1), strict=False)
        except json.JSONDecodeError:
            continue
        loc = re.search(r'mec-grid-event-location">(.*?)</p>', chunk, re.S)
        out.append((int(pid.group(1)), ev, clean(loc.group(1)) if loc else ""))
    return out


def _acp_categories(ids: list[int]) -> tuple[dict[int, list[int]], dict[int, str]]:
    names: dict[int, str] = {}
    try:
        for c in json.loads(fetch(f"{ACP}/wp-json/wp/v2/mec_category?per_page=100&_fields=id,name",
                                  accept="application/json")):
            names[c["id"]] = clean(c["name"])
    except (urllib.error.URLError, TimeoutError, ValueError):
        pass
    cats: dict[int, list[int]] = {}
    for i in range(0, len(ids), 100):
        chunk = ",".join(map(str, ids[i:i + 100]))
        try:
            rows = json.loads(fetch(f"{ACP}/wp-json/wp/v2/mec-events?include={chunk}&per_page=100"
                                    f"&_fields=id,mec_category", accept="application/json"))
        except (urllib.error.URLError, TimeoutError, ValueError):
            continue
        for r in rows:
            cats[r["id"]] = r.get("mec_category") or []
    return cats, names


def agendaculturalporto(horizon_days: int = HORIZON_DAYS, keep_evergreen: bool = False) -> list[dict]:
    limit = NOW.date() + dt.timedelta(days=horizon_days)
    cursor, offset = NOW.date().isoformat(), 0
    seen, cards = set(), []
    for _ in range(ACP_MAX_REQUESTS):
        try:
            data = json.loads(_post(f"{ACP}/wp-admin/admin-ajax.php", {
                "action": "mec_grid_load_more", "mec_start_date": cursor, "mec_offset": offset,
                "atts[sk-options][grid][style]": "classic", "atts[sk-options][grid][limit]": ACP_PAGE,
                "atts[instance_id]": "mec1", "atts[id]": "mec1", "apply_sf_date": 0}))
        except (urllib.error.URLError, TimeoutError, ValueError):
            break
        for pid, ev, loc in _acp_cards(data.get("html") or ""):
            key = (pid, ev.get("startDate"))
            if key not in seen:
                seen.add(key)
                cards.append((pid, ev, loc))
        nxt = (str(data.get("end_date") or ""), int(data.get("offset") or 0))
        if not data.get("count") or not data.get("has_more_event") or nxt == (cursor, offset) or nxt[0] > limit.isoformat():
            break
        cursor, offset = nxt

    cats, names = _acp_categories(sorted({pid for pid, _, _ in cards}))

    by_event: dict[int, list[dict]] = {}
    for pid, ev, loc_text in cards:
        if "Online" in str(ev.get("eventAttendanceMode") or "") or ACP_ONLINE in cats.get(pid, []):
            continue
        raw = from_jsonld(ev, "Agenda Cultural Porto")
        loc = ev.get("location") or {}
        loc = (loc[0] if loc else {}) if isinstance(loc, list) else loc
        address = loc.get("address")
        address = clean(address if isinstance(address, str) else (address or {}).get("streetAddress"))
        where = " ".join([address, raw["venue"], loc_text])
        raw["postal"] = raw["postal"] or postal_of(where)
        if not in_porto_district(raw["postal"], where):
            continue
        town = re.search(r"\d{4}\s*[-–]\s*\d{3}\s+([^,\d]+)", address) or _TOWNS.search(where)
        raw["city"] = clean(town.group(1)).title().replace(" De ", " de ").replace(" Do ", " do ").replace(" Da ", " da ") if town else ""
        raw["region"] = ""
        raw["url"] = ev.get("url") or raw["url"]
        cid = cats.get(pid, [])
        raw["source_category"] = ", ".join(names.get(c, "") for c in cid if c not in ACP_META_CATS and names.get(c))
        price = raw.get("price")
        raw["price"] = 0 if ACP_FREE in cid else (price if price not in (None, "", "0", 0) else None)
        if ACP_FREE in cid and "Gratuit" not in raw["source_category"]:
            raw["source_category"] = ", ".join(x for x in (raw["source_category"], "Eventos Gratuitos") if x)
        start, has_time = parse_dt(ev.get("startDate"))
        end, end_time = parse_dt(ev.get("endDate"))
        if not start or start.date() > limit:
            continue
        if end and end < start:
            end = None
        raw["_start"], raw["_has_time"], raw["_end"] = start, has_time, end
        by_event.setdefault(pid, []).append(raw)

    out = []
    for occ in by_event.values():
        occ.sort(key=lambda r: r["_start"])
        runs = [r for r in occ if r["_end"] and r["_end"].date() > r["_start"].date()]
        days = sorted({r["_start"].date() for r in occ})
        if runs or len(days) > RUN_DAYS:
            # a run (exhibition, attraction, multi-day festival): one card, first → last day
            last = max([(r["_end"] or r["_start"]).date() for r in occ])
            first = occ[0]
            if last < NOW.date() or (not keep_evergreen and last > NOW.date() + dt.timedelta(days=EVERGREEN_DAYS)):
                continue
            out.append(_acp_final(first) | {
                "start": first["_start"].date().isoformat(), "end": last.isoformat(), "times": []})
            continue
        for d in days:
            same = [r for r in occ if r["_start"].date() == d]
            times = sorted({f"{r['_start']:%H:%M}" for r in same if r["_has_time"]})
            first = same[0]
            out.append(_acp_final(first) | {
                "start": first["_start"].isoformat(timespec="minutes") if first["_has_time"] else d.isoformat(),
                "end": None, "times": times})
    return out


def _acp_final(raw: dict) -> dict:
    return {k: v for k, v in raw.items() if not k.startswith("_")}


# ------------------------------------------------------------------------------- Shotgun

def _generic_jsonld(url: str, source: str, hint: str = "", horizon_days: int = HORIZON_DAYS) -> list[dict]:
    limit = NOW.date() + dt.timedelta(days=horizon_days)
    out = []
    for e in jsonld_events(fetch(url)):
        raw = from_jsonld(e, source, hint)
        where = " ".join([raw["venue"], raw["city"], raw["region"], json.dumps(e.get("location") or {}, ensure_ascii=False)])
        raw["postal"] = raw["postal"] or postal_of(where)
        start, _ = parse_dt(raw["start"])
        if start and NOW.date() <= start.date() <= limit and in_porto_district(raw["postal"], where):
            out.append(raw)
    return out


def shotgun(horizon_days: int = HORIZON_DAYS) -> list[dict]:
    url = "https://shotgun.live/pt-pt/cities/porto"
    why = _blocked(url)
    if why:
        print(f"  shotgun: blocked ({why}) — skipped")
        return []
    return _generic_jsonld(url, "Shotgun", "Festas", horizon_days)


# ---------------------------------------------------------------------------------- FNAC

FNAC_PORTO_STORES = re.compile(r"santa catarina|norte ?shopping|gaia ?shopping|mar shopping|via catarina"
                               r"|arr[aá]bida|maia ?shopping|parque nascente|porto|gaia|matosinhos|maia", re.I)


def fnac(horizon_days: int = HORIZON_DAYS) -> list[dict]:
    url = "https://www.fnac.pt/Agenda"
    why = _blocked(url)
    if why:
        print(f"  fnac: blocked ({why}) — skipped")
        return []
    return [r for r in _generic_jsonld(url, "FNAC", "", horizon_days)
            if FNAC_PORTO_STORES.search(f"{r['venue']} {r['city']}")]


# --------------------------------------------------------------------------- festivais.pt

def festivais(horizon_days: int = HORIZON_DAYS) -> list[dict]:
    try:
        page = fetch("https://www.festivais.pt/")
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"  festivais.pt: unreachable ({e})")
        return []
    years = [int(y) for y in re.findall(r'href="/Festivais-(20\d\d)\.html"', page)]
    if not years or max(years) < NOW.year:
        print(f"  festivais.pt: stale (newest edition {max(years) if years else '?'}) — skipped")
        return []
    # A current edition exists again: its page is a FLEXIcontent list (no dates in the list);
    # not parsed until we can see one.
    print(f"  festivais.pt: edition {max(years)} found but not parsed yet")
    return []


# ----------------------------------------------------------------------- Culturgest Porto

CG = "https://www.culturgest.pt"
CG_MAX_PAGES = 30
_PT_MONTHS = {m: i for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split(), 1)}


def _cg_dates(text: str) -> tuple[dt.date | None, dt.date | None, list[str]]:
    """'3 OUT 2026 – 10 JAN 2027', '18 OUT – 8 FEV 2026', '12 DEZ 2026 SÁB 16:00'."""
    t = clean(text).lower()
    parts = re.findall(r"(\d{1,2})\s+(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)\w*\.?(?:\s+(\d{4}))?", t)
    if not parts:
        return None, None, []
    dates, year = [], None
    for d, m, y in reversed(parts):  # the year is usually only on the last date
        year = int(y) if y else year or NOW.year
        dates.append([int(d), _PT_MONTHS[m], year])
    dates.reverse()
    if len(dates) == 2 and (dates[0][1], dates[0][0]) > (dates[1][1], dates[1][0]) and dates[0][2] == dates[1][2]:
        dates[0][2] -= 1  # '18 OUT – 8 FEV 2026' → 2025
    try:
        start = dt.date(dates[0][2], dates[0][1], dates[0][0])
        end = dt.date(dates[-1][2], dates[-1][1], dates[-1][0]) if len(dates) > 1 else None
    except ValueError:
        return None, None, []
    times = sorted({f"{int(h):02d}:{mm}" for h, mm in re.findall(r"\b(\d{1,2})[:h](\d{2})\b", t)})
    return start, end, times


def _cg_events(path: str, page: str) -> list[dict] | None:
    """None when the page is not a Culturgest Porto event; else one dict per session / one run.
    The date block is one <p> per session ('08 JUN 2026<br />SEG 19:00') or one range
    ('3 OUT 2026<br />– 10 JAN 2027')."""
    aside = re.search(r'<div class="description-aside.*?<h4>Partilhar', page, re.S)
    aside = aside.group(0) if aside else ""
    if "Culturgest Porto" not in aside and 'href="/pt/programacao/por-evento/?place=2"' not in page:
        return None
    when = re.search(r'event-info-block date">(.*?)</div>', aside, re.S)
    if not when:
        return None
    title = re.search(r'<meta property="og:title" content="([^"]*)"', page)
    image = re.search(r'<meta property="og:image" content="([^"]*)"', page)
    kind = re.search(r'<ul class="event-types">.*?class="type">([^<]+)</a>', page, re.S)
    free = re.search(r"entrada (?:livre|gratuita)", clean(aside), re.I)
    base = {
        "title": re.sub(r"\s*\|\s*Culturgest\s*$", "", clean(title.group(1))) if title else "",
        "venue": "Culturgest Porto", "city": "Porto", "region": "Porto", "postal": "4000-065",
        "lat": None, "lng": None, "url": CG + path, "image": image.group(1) if image else None,
        "price": 0 if free else None, "source": "Culturgest",
        "source_category": clean(kind.group(1)) if kind else "", "type": "",
    }
    if base["source_category"] == "Artes Visuais":  # ingest.categorize knows "exposic", not "artes visuais"
        base["source_category"] = "Exposições, Artes Visuais"
    out = []
    for block in re.findall(r"<p>(.*?)</p>", when.group(1), re.S) or [when.group(1)]:
        start, end, times = _cg_dates(block.replace("<br />", " ").replace("<br>", " "))
        if not start:
            continue
        if end and end > start:
            out.append(base | {"start": start.isoformat(), "end": end.isoformat(), "times": []})
        else:
            out.append(base | {"start": f"{start.isoformat()}T{times[0]}" if times else start.isoformat(),
                               "end": None, "times": times})
    return out


def culturgest_porto(horizon_days: int = HORIZON_DAYS) -> list[dict]:
    limit = NOW.date() + dt.timedelta(days=horizon_days)
    try:
        home = fetch(f"{CG}/pt/")
    except (urllib.error.URLError, TimeoutError):
        return []
    # homepage cards: <article class="events-item"><a href="/pt/programacao/<slug>/"> ... place id
    queue = []
    for href, card in re.findall(r'<article class="events-item"><a href="(/pt/programacao/[a-z0-9-]+/)">(.*?)</article>', home, re.S):
        if 'data-property="place" data-id="2"' in card:
            queue.append(href)
    seen, out = set(), []
    while queue and len(seen) < CG_MAX_PAGES:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        try:
            page = fetch(CG + path)
        except (urllib.error.URLError, TimeoutError):
            continue
        raws = _cg_events(path, page)
        if raws is None:
            continue  # not a Porto event: don't follow its related events
        related = page.split("Eventos Relacionados", 1)[-1] if "Eventos Relacionados" in page else ""
        queue += [h for h in re.findall(r'href="(/pt/programacao/[a-z0-9-]+/)"', related)
                  if h not in seen and not h.startswith(("/pt/programacao/por-evento", "/pt/programacao/agenda-pdf",
                                                          "/pt/programacao/archive"))]
        for raw in raws:
            last = dt.date.fromisoformat((raw["end"] or raw["start"])[:10])
            first = dt.date.fromisoformat(raw["start"][:10])
            if last >= NOW.date() and first <= limit:
                out.append(raw)
    return out
