"""Municipal theatres and agendas of the outer Área Metropolitana do Porto.

One function per feed; each returns raw dicts (see common.py) with "postal" set, so ingest's zone()
files them under 'distrito' (postal codes 4480+ / 3700+ are outside Porto and Grande Porto).

- povoa()      Póvoa de Varzim municipal agenda (Cine-Teatro Garrett, Póvoa Arena, Diana-Bar, library...)
               WordPress REST /wp-json/wp/v2/event: structured meta (_event_start_date/_time, event_schedule,
               location). robots.txt asks for Crawl-delay: 15, so ~3-4 requests spaced 15 s apart.
- viladoconde() agenda.cm-viladoconde.pt (Teatro Municipal, Auditório Municipal, parishes...). Bondlayer site
               built from the same template as agenda-porto.pt (collection "1.0 Eventos"), read through the
               public repeater API (sources/bondlayer.py). 1 request.
- espinho()    Centro Multimeios (cinema, auditorium, planetarium; WP REST list + event page, whose header
               carries room/dates/sessions as free text) + espinho.pt/pt/eventos (municipal list + detail pages).
- feira()      Cineteatro António Lamoso (its own site only shows 2 items; it sells via a BOL partner page,
               JSON-LD) + Europarque (/agenda-completa/, one HTML grid, dates only).
- sjm()        Casa da Criatividade (casadacriatividade.com is behind a Cloudflare challenge — not bypassed;
               its BOL partner page has the programme as JSON-LD).
- oliveiradeazemeis() TeMA – Teatro Municipal (tema.cm-oaz.pt "Próximos Espetáculos", free-text dates + detail
               page for price). The cm-oaz.pt agenda is library/school activities for the current week only.
- arouca()     cm-arouca.pt custom REST /wp-json/wp/v2/event?upcoming=true (epoch times that are wall-clock).

Not covered: Vale de Cambra (agenda only has past events), Paredes (municipal agenda = 3 long runs, CCP
programme page stale since June), Santa Maria da Feira / S. João da Madeira municipal agendas (a handful of
institutional items).
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import time
import urllib.parse
import urllib.request

from . import bondlayer as bl
from .common import CTX, NOW, UA, clean, fetch, from_jsonld, jsonld_events

HORIZON_DAYS = 120
SHORT_SPAN = 3  # a start→end of up to this many days with a time = one session per day; longer = a run

MONTHS = {m: i for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split(), 1)}
_TIME = r"(\d{1,2})\s*(?:[:h]\s*(\d{2})|h(?![a-z]))"


# --------------------------------------------------------------------------- helpers

def _get(url: str, *, encoding: str = "utf-8", delay: float = 0.6, accept: str = "text/html") -> str:
    """Like common.fetch, but for non-UTF-8 pages and sites asking for a longer crawl delay."""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": accept, "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.5"})
    with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
        body = r.read().decode(encoding, "replace")
    time.sleep(delay)
    return body


def _ev(**kw) -> dict:
    base = {"title": "", "start": None, "end": None, "venue": "", "city": "", "region": "Porto", "url": None,
            "image": None, "price": None, "source": "", "source_category": "", "type": "", "postal": None,
            "times": []}
    return base | kw


def _in_window(start: dt.date, end: dt.date | None = None) -> bool:
    return (end or start) >= NOW.date() and start <= (NOW + dt.timedelta(days=HORIZON_DAYS)).date()


def _lines(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", page, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "\n", page))
    return [x for x in (re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n")) if x]


def _price(text: str) -> str | None:
    text = text or ""
    if re.search(r"gratuit|entrada livre|acesso livre|entrada gratuita", text, re.I):
        return "Grátis"
    vals = [float(v.replace(",", ".")) for v in re.findall(r"(\d+(?:[.,]\d{1,2})?)\s*€", text)]
    if not vals:
        return None
    fmt = lambda v: f"{v:g}€".replace(".", ",")
    lo, hi = min(vals), max(vals)
    return fmt(lo) if lo == hi else f"{fmt(lo)} – {fmt(hi)}"


def _times(text: str) -> list[str]:
    """Start times in a free-text schedule: '18h00 e 21h45' -> both; '21:00 às 22:00' / '10h - 15h' /
    'entre as 15h00 e as 19h00' -> only the start."""
    t = (text or "").lower()
    out, prev_end = [], None
    for m in re.finditer(_TIME, t):
        hh, mm = int(m.group(1)), int(m.group(2) or 0)
        if hh > 23 or mm > 59:
            continue
        between = t[prev_end:m.start()] if prev_end is not None else ""
        prev_end = m.end()
        if out and re.fullmatch(r"\s*(?:às|as|a|até|-|–|—)\s*", between):
            continue  # end of a "from – to" range
        out.append(f"{hh:02d}:{mm:02d}")
    if re.search(r"\bentre\s+(?:as|às)\s+" + _TIME, t):
        out = out[:1]
    return list(dict.fromkeys(out))


def _year_for(month: int, day: int, anchor: dt.date) -> dt.date | None:
    """First date with this day/month not more than ~2 months before the anchor."""
    for y in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            d = dt.date(y, month, day)
        except ValueError:
            continue
        if d >= anchor - dt.timedelta(days=62):
            return d
    return None


def _pt_dates(text: str, anchor: dt.date | None = None) -> tuple[list[dt.date], bool, dict]:
    """Dates in Portuguese free text. Returns (dates, is_range, {date: "HH:MM"} for 'dd (16h30)' pairs).
    '22, 23 e 30 de dezembro de 2026' -> 3 dates; '19 de setembro a 25 de outubro de 2026' -> range;
    '5 de dezembro | 16:30' -> 1 date (year from the anchor); '22 Dez 2026 - 03 Jan 2027' -> range."""
    anchor = anchor or NOW.date()
    t = (text or "").lower()
    per_day = {int(d): f"{int(h):02d}:{int(m or 0):02d}"
               for d, h, m in re.findall(r"\b(\d{1,2})\s*\(\s*" + _TIME + r"\s*\)", t)}
    t = re.sub(r"\(\s*" + _TIME + r"\s*\)", " ", t)
    t = re.sub(_TIME, " ", t)  # times are read separately
    t = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", lambda m: f"{m.group(1)} {list(MONTHS)[int(m.group(2)) - 1]} "
               f"{m.group(3)}" if 1 <= int(m.group(2)) <= 12 else " ", t)
    found: list[list] = []  # [day, month, year|None]
    pending: list[int] = []
    connector_after: set[int] = set()  # indexes in `found` followed by "a"/"até"/"-"
    for tok in re.findall(r"\d{4}|\d{1,2}|[a-zçãõáéíóúâê]+|[-–]", t):
        if tok.isdigit() and len(tok) == 4:
            for f in found:
                if f[2] is None:
                    f[2] = int(tok)
        elif tok.isdigit():
            if 1 <= int(tok) <= 31:
                pending.append(int(tok))
        elif tok[:3] in MONTHS and (len(tok) == 3 or tok in (
                "janeiro", "fevereiro", "março", "marco", "abril", "maio", "junho", "julho", "agosto",
                "setembro", "outubro", "novembro", "dezembro")):
            for n in pending:
                found.append([n, MONTHS[tok[:3]], None])
            pending = []
        elif tok in ("a", "até", "ate", "-", "–") and (found or pending):
            if pending:  # "5 a 8 de dezembro": the days before the connector take the next month
                connector_after.add(len(found) + len(pending) - 1)
            else:
                connector_after.add(len(found) - 1)
    dates = []
    for d, m, y in found:
        try:
            dates.append(dt.date(y, m, d) if y else _year_for(m, d, anchor))
        except ValueError:
            continue
    dates = [d for d in dates if d]
    if len(dates) == 2 and 0 in connector_after:
        if dates[1] < dates[0]:  # '27 Nov - 03 Jan' without years
            dates[1] = dates[1].replace(year=dates[1].year + 1)
        return dates, True, {}
    by_date = {d: per_day[d.day] for d in dates if d.day in per_day}
    return sorted(set(dates)), False, by_date


def _sessions(base: dict, start: dt.date, end: dt.date | None, times: list[str]) -> list[dict]:
    """One dict per day for single dates and short spans (with all its times); a run for long spans and
    for untimed spans of more than two days (exhibitions, festivals, holiday programmes)."""
    out = []
    span = (end - start).days if end else 0
    if span > SHORT_SPAN or (span > 1 and not times):
        if _in_window(start, end):
            out.append(base | {"start": f"{start:%Y-%m-%d}", "end": f"{end:%Y-%m-%d}", "times": []})
        return out
    for i in range(span + 1):
        d = start + dt.timedelta(days=i)
        if not _in_window(d):
            continue
        out.append(base | {"start": f"{d:%Y-%m-%d}T{times[0]}" if times else f"{d:%Y-%m-%d}", "end": None,
                           "times": list(times)})
    return out


# --------------------------------------------------------------------------- Póvoa de Varzim

POVOA = "https://www.cm-pvarzim.pt"
POVOA_DELAY = 15  # robots.txt: Crawl-delay: 15
POVOA_POSTAL = "4490"
GENRE_PREFIX = re.compile(r"cinema|teatro(?: para bebés| infantil)?|musical|concerto|espetáculo(?: de dança| musical)?|"
                          r"dança|ópera|exposição|stand-up|comédia", re.I)
SKIP_POVOA = re.compile(r"rastreio|orçamento participativo|sessão de esclarecimento|sessões informativas", re.I)


def povoa() -> list[dict]:
    """Póvoa de Varzim municipal agenda (Cine-Teatro Garrett, Póvoa Arena, Diana-Bar, Auditório Municipal,
    library, museum...). Events come newest-published first; we read pages of 100 until one has nothing
    still running (upcoming events are published at most a few months ahead). Category = the site's tag
    (e.g. 'Cine-Teatro Garrett: programação') + the title's own prefix ('Cinema', 'Teatro', 'Espetáculo de
    dança'...)."""
    fields = "id,link,title,meta,event-tags,yoast_head_json.og_image"
    items = []
    for page in range(1, 5):
        url = f"{POVOA}/wp-json/wp/v2/event?per_page=100&page={page}&_fields={fields}"
        batch = json.loads(_get(url, accept="application/json", delay=POVOA_DELAY))
        items += batch
        live = [e for e in batch if ((e.get("meta") or {}).get("_event_end_date") or "") >= f"{NOW:%Y-%m-%d}"]
        if len(batch) < 100 or (page >= 2 and not live):
            break
    tag_ids = sorted({t for e in items for t in e.get("event-tags") or []})
    tags = {}
    if tag_ids:
        data = json.loads(_get(f"{POVOA}/wp-json/wp/v2/event-tags?per_page=100&_fields=id,name&include="
                               + ",".join(map(str, tag_ids)), accept="application/json", delay=0.6))
        tags = {t["id"]: clean(t["name"]) for t in data}
    out = []
    for e in items:
        m = e.get("meta") or {}
        try:
            start = dt.date.fromisoformat(m.get("_event_start_date") or "")
        except ValueError:
            continue
        try:
            end = dt.date.fromisoformat(m.get("_event_end_date") or "")
        except ValueError:
            end = start
        if end < start:
            end = start
        if not _in_window(start, end):
            continue
        where = clean(m.get("location"))
        if re.fullmatch(r"online", where, re.I):
            continue
        title = clean((e.get("title") or {}).get("rendered"))
        if not title or SKIP_POVOA.search(title):
            continue
        prefix = re.match(r"([^“\"«]{3,40}?)\s*[“\"«](.+?)[”\"»]\s*$", title)
        kind = prefix.group(1).strip(" :–-") if prefix else ""
        cat = ", ".join(x for x in [*(tags.get(t, "") for t in e.get("event-tags") or []), kind] if x)
        if GENRE_PREFIX.fullmatch(kind):  # 'Cinema “Natal Amargo”' -> 'Natal Amargo' (genre kept as category)
            title = prefix.group(2).strip()
        st = (m.get("_event_start_time") or "")[:5]
        times = _times(m.get("event_schedule")) or ([st] if st and st != "00:00" and not m.get("_event_all_day") else [])
        et = (m.get("_event_end_time") or "")[:5]
        if (end - start).days == 1 and st and et and et < st:  # overnight (New Year's Eve party)
            end = start
        img = ((e.get("yoast_head_json") or {}).get("og_image") or [{}])[0].get("url")
        try:
            lat, lng = float(m.get("latitude")), float(m.get("longitude"))
        except (TypeError, ValueError):
            lat = lng = None
        venue = re.split(r",\s*(?=(?:rua|r\.|av|avenida|largo|praça|travessa|n\.º)\b)", where, flags=re.I)[0]
        base = _ev(title=title, venue=venue or "Póvoa de Varzim", city="Póvoa de Varzim", postal=POVOA_POSTAL,
                   lat=lat, lng=lng, url=e.get("link"), image=img, source="Póvoa de Varzim (agenda municipal)",
                   source_category=cat)
        out += _sessions(base, start, end if end != start else None, times)
    return out


# --------------------------------------------------------------------------- Vila do Conde (Bondlayer)

VC = "https://agenda.cm-viladoconde.pt"
VC_PID = "sflunz0ml8bmfk2l"
VC_EVENTS = "c8ks2f3U0auUJh8T"  # "1.0 Eventos" (same template as agenda-porto.pt)


def viladoconde() -> list[dict]:
    """Agenda Vila do Conde: Teatro Municipal (cinema, theatre), Auditório Municipal, Centro Municipal de
    Juventude, parishes, Christmas programme... Same logic as bondlayer.agendaporto(): ≤ 7-day spans are
    split into their real days, longer spans are runs; extra session times read from 'text_horas'."""
    items, rel = bl.query(VC, VC_PID, VC_EVENTS, [bl._filter("datetime_end_date", "datetime-isSameOrAfter")],
                          "datetime_start_date")
    out, by_day = [], {}
    for it in items:
        start, end = bl._dt(it.get("datetime_start_date")), bl._dt(it.get("datetime_end_date"))
        if not start:
            continue
        if end and end < start:
            end = None
        loc = rel.get(it.get("ref_local") or "") or {}
        venue = bl._t(loc.get("_title")) or bl._t(it.get("text_local")) or "Vila do Conde"
        address = f'{bl._t(it.get("text_morada"))} {bl._t(loc.get("text_morada"))}'
        postal = re.search(r"\b(4\d{3}-\d{3})\b", address)
        text_price = bl._t(it.get("text_price"))
        ids = lambda single, multi: ([it.get(single)] if it.get(single) else []) + list(it.get(multi) or [])
        ev = _ev(title=bl._t(it.get("text_display_title")) or bl._t(it.get("_title")), venue=venue,
                 city="Vila do Conde", postal=postal.group(1) if postal else "4480",
                 url=f"{VC}/evento/{bl._t(it.get('_slug'))}/",
                 image=bl._img(it.get("image_image"), it.get("image_imagem_posts")),
                 price=_price(text_price) or (text_price if 0 < len(text_price) <= 30 else None),
                 source="Agenda Vila do Conde",
                 source_category=bl._labels(*(bl._ref_title(rel, i) for i in ids("ref_tags_2o_nivel", "multiRef_tags_2o_nivel")),
                                            bl._ref_title(rel, it.get("ref_seccao")),
                                            *(bl._ref_title(rel, i) for i in ids("ref_tags_1o_nivel", "multiRef_tags_1o_nivel"))))
        if not ev["title"] or re.search(r"\bonline\b", ev["title"], re.I):
            continue
        if re.fullmatch(r"\d+(?:[.,]\d{1,2})?", ev["price"] or ""):
            ev["price"] += "€"
        # The real hours are in 'text_horas' or 'text_datas_em_texto' ("10h00 | 15h00 | 21h30"); the start
        # datetime's clock is sometimes just the moment the editor saved it (15:43, 20:38...).
        listed = _times(bl._t(it.get("text_horas"))) or _times(bl._t(it.get("text_datas_em_texto")))
        has_time = not it.get("boolean_esconder_hora") and bool(listed or start.minute % 5 == 0)
        span = (end.date() - start.date()).days if end else 0
        if span > 7:
            if bl._in_window(start, end):
                out.append(ev | {"start": f"{start:%Y-%m-%d}", "end": f"{end:%Y-%m-%d}"})
            continue
        if span == 0:
            days = [start.date()]
        else:
            days = bl._session_days(start.date(), end.date(),
                                    f'{bl._t(it.get("text_datas_em_texto"))} {bl._t(it.get("text_horas"))}')
        for d in days:
            s = dt.datetime.combine(d, start.time())
            if not bl._in_window(s, None):
                continue
            times = (sorted(listed) if listed else [f"{s:%H:%M}"]) if has_time else []
            key = (ev["title"].lower(), venue, d)
            if key in by_day:
                if has_time:
                    x = by_day[key]
                    x["times"] = sorted(set(x["times"]) | set(times))
                    x["start"], x["end"] = f"{d:%Y-%m-%d}T{x['times'][0]}", None
                continue
            by_day[key] = ev | {"start": f"{d:%Y-%m-%d}T{times[0]}" if times else f"{d:%Y-%m-%d}", "end": None,
                                "times": times}
            out.append(by_day[key])
    return out


# --------------------------------------------------------------------------- Espinho

MULTIMEIOS = "https://www.multimeios.pt"
MULTIMEIOS_POSTAL = "4500-202"
ESPINHO = "https://www.espinho.pt"
ESPINHO_POSTAL = "4500"
MAX_MULTIMEIOS_PAGES = 25
_NORM = lambda s: re.sub(r"[^a-z0-9]+", "", clean(s).lower())


def _multimeios() -> list[dict]:
    """Centro Multimeios: the WP REST 'programacao' post type has no dates (they live in ACF fields that
    are only rendered on the page), so the list gives the recent items and each page's header block —
    room, date lines, 'Sessão: 15:00', then the title — gives when."""
    fields = "id,date,link,title,class_list"
    items = json.loads(fetch(f"{MULTIMEIOS}/wp-json/wp/v2/programacao?per_page=40&_fields={fields}",
                             accept="application/json"))
    out = []
    since = (NOW - dt.timedelta(days=200)).strftime("%Y-%m-%d")
    for e in [e for e in items if (e.get("date") or "") >= since][:MAX_MULTIMEIOS_PAGES]:
        title = clean((e.get("title") or {}).get("rendered"))
        page = fetch(e["link"])
        lines = _lines(page)
        try:
            i = lines.index("Contactos") + 1  # end of the site menu
            j = next(k for k in range(i, min(i + 30, len(lines))) if _NORM(lines[k]) == _NORM(title))
        except (ValueError, StopIteration):
            continue
        head = [x for x in lines[i:j] if x != ","]
        date_lines = [x for x in head if re.search(r"\d", x)]
        rooms = [x for x in head if not re.search(r"\d", x)]
        published = dt.date.fromisoformat(e["date"][:10])
        dates, is_range, per_day = _pt_dates(" ; ".join(date_lines), published)
        if not dates:
            continue
        times = _times(" ".join(date_lines))
        bilhetes = " ".join(lines[lines.index("Bilhetes"):][:4]) if "Bilhetes" in lines else ""
        kind = [c[len("programacao-"):].replace("arquivo-", "") for c in e.get("class_list") or []
                if c.startswith("programacao-")]
        img = re.search(r'is-acf-field[^>]*>\s*<div class="value">\s*<img[^>]+src="([^"]+)"', page)  # the poster
        base = _ev(title=title, venue="Centro Multimeios de Espinho" + (f" – {rooms[0]}" if rooms else ""),
                   city="Espinho", region="Aveiro", postal=MULTIMEIOS_POSTAL, url=e["link"],
                   image=img.group(1) if img else None, price=_price(bilhetes),
                   source="Centro Multimeios de Espinho", source_category=", ".join(k.capitalize() for k in kind))
        if is_range:
            out += _sessions(base, dates[0], dates[1], times)
        else:
            for d in dates:
                t = [per_day[d]] if d in per_day else times
                out += _sessions(base, d, None, t)
    return out


def _espinho_municipal(skip_titles: set[str], multimeios_days: set[dt.date]) -> list[dict]:
    """espinho.pt/pt/eventos: one list page (title, date text, theme tag, image) + each event's page for
    the exact <time datetime>, 'Hora', 'Local' and 'Preço'. Items also on the Multimeios site (same title,
    or 'Local' = Multimeios on a day the Multimeios site has something) are skipped, as are the
    'Agenda Municipal ...' digest posts."""
    page = fetch(f"{ESPINHO}/pt/eventos/")
    out = []
    for block in page.split('<div class="col-event ')[1:]:
        href = re.search(r'href="(/pt/eventos/[^"]+)"', block)
        title = re.search(r'<h3 class="title-event-list"[^>]*>(.*?)</h3>', block, re.S)
        if not href or not title:
            continue
        title = clean(title.group(1))
        if _NORM(title) in skip_titles or re.match(r"agenda municipal", title, re.I):
            continue
        date_text = clean((re.search(r'<span class="date-event-list"[^>]*>(.*?)</span>', block, re.S) or [None, ""])[1])
        tag = clean((re.search(r'<span class="theme-tag[^"]*">(.*?)</span>', block, re.S) or [None, ""])[1])
        img = re.search(r'<img src="([^"]+)"', block)
        url = ESPINHO + href.group(1)
        detail = fetch(url)
        info = {}
        for k, v in re.findall(r'<span class="title-col-event-infomation[^"]*">(.*?)</span>\s*<span class="[^"]*">(.*?)</span>',
                               detail, re.S):
            info[clean(k).rstrip(":").lower()] = clean(v)
        exact = re.search(r'<time class="hide" datetime="(\d{4}-\d{2}-\d{2})', detail)
        anchor = dt.date.fromisoformat(exact.group(1)) if exact else NOW.date()
        dates, is_range, _ = _pt_dates(info.get("data") or date_text, anchor)
        if not dates and exact:
            dates = [anchor]
        if not dates:
            continue
        times = _times(info.get("hora", ""))
        if "multimeios" in (info.get("local") or "").lower() and set(dates) & multimeios_days:
            continue
        preco = info.get("preço") if re.search(r"\w", info.get("preço") or "") else None
        base = _ev(title=title, venue=info.get("local") or "Espinho", city="Espinho", region="Aveiro",
                   postal=ESPINHO_POSTAL, url=url, image=ESPINHO + img.group(1) if img and img.group(1).startswith("/") else None,
                   price=_price(preco or "") or preco, source="Município de Espinho",
                   source_category=tag)
        if is_range:
            out += _sessions(base, dates[0], dates[1], times)
        else:
            for d in dates:
                out += _sessions(base, d, None, times)
    return out


def espinho() -> list[dict]:
    mm = _multimeios()
    return mm + _espinho_municipal({_NORM(e["title"]) for e in mm},
                                   {dt.date.fromisoformat(e["start"][:10]) for e in mm})


# --------------------------------------------------------------------------- BOL partner pages

BOL = "https://www.bol.pt"
MESES_BOL = {m: i for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split(), 1)}


def _bol_calendar(url: str) -> list[dt.datetime]:
    """Real sessions of a BOL production for the month its /Sessoes calendar opens on."""
    try:
        page = fetch(url.rstrip("/") + "/Sessoes")
    except Exception:  # noqa: BLE001 - a missing calendar just keeps the JSON-LD dates
        return []
    year = re.search(r'class="AnoSeleccionado"><span>(\d{4})', page)
    month = re.search(r'class="MesSeleccionado">(\w+)<', page)
    table = re.search(r'<table class="Dias">(.*?)</table>', page, re.S)
    if not (year and month and table) or month.group(1) not in MESES_BOL:
        return []
    y, m = int(year.group(1)), MESES_BOL[month.group(1)]
    out = []
    for cls, body in re.findall(r'<td class="([^"]*)">(.*?)</td>', table.group(1), re.S):
        if "DiaEvento" not in cls or "OutroMes" in cls:
            continue
        day = int(re.search(r"<span>(\d+)</span>", body).group(1))
        for hh, mm in re.findall(r">(\d{1,2}):(\d{2})</a>", body) or [("00", "00")]:
            out.append(dt.datetime(y, m, day, int(hh), int(mm)))
    return out


def _bol_entity(path: str, source: str, city: str) -> list[dict]:
    """Every production a BOL partner ('Entidade aderente') has on sale, from the JSON-LD of its page.
    Productions listed as a start→end (several sessions) are expanded with their /Sessoes calendar."""
    out = []
    for e in jsonld_events(fetch(f"{BOL}/Projecto/EntidadesAderentes/{path}")):
        raw = from_jsonld(e, source)
        raw["title"] = clean(raw["title"])
        raw |= {"city": city, "region": "Aveiro", "source_category": "", "times": []}
        s, en = str(raw.get("start") or ""), str(raw.get("end") or "")
        if not s:
            continue
        if en[:16] and en[:16] != s[:16] and raw.get("url"):
            sessions = _bol_calendar(raw["url"])
            if sessions:
                for day in sorted({x.date() for x in sessions}):
                    if not _in_window(day):
                        continue
                    times = sorted(f"{x:%H:%M}" for x in sessions if x.date() == day and (x.hour or x.minute))
                    out.append(raw | {"start": f"{day:%Y-%m-%d}T{times[0]}" if times else f"{day:%Y-%m-%d}",
                                      "end": None, "times": times})
                first_next = (dt.date(sessions[0].year, sessions[0].month, 28) + dt.timedelta(days=4)).replace(day=1)
                if en[:10] >= f"{first_next:%Y-%m-%d}":  # later months: keep the remaining range
                    out.append(raw | {"start": f"{first_next:%Y-%m-%d}", "end": en[:10]})
                continue
        day = dt.date.fromisoformat(s[:10])
        if _in_window(day):
            hhmm = s[11:16]
            out.append(raw | {"start": s[:16], "end": None, "times": [hhmm] if hhmm and hhmm != "00:00" else []})
    return out


# --------------------------------------------------------------------------- Santa Maria da Feira

EUROPARQUE = "https://www.europarque.pt"
EUROPARQUE_POSTAL = "4520-153"


def _europarque() -> list[dict]:
    """Europarque /agenda-completa/: one server-rendered grid (image, 'dd/mm/yyyy' or 'de dd/mm/yyyy a
    dd/mm/yyyy', title, ticket link when there is one). No times on the site."""
    page = fetch(f"{EUROPARQUE}/agenda-completa/")
    grid = page.split('<div class="grelha">', 1)[-1]
    out = []
    for block in grid.split('<div class="myCol">')[1:]:
        title = re.search(r'entry-title"[^>]*>\s*<a[^>]*>(.*?)</a>', block, re.S)
        date = re.search(r'entry-date">(.*?)</div>', block, re.S)
        if not title or not date:
            continue
        ds = re.findall(r"(\d{2})/(\d{2})/(\d{4})", date.group(1))
        if not ds:
            continue
        days = [dt.date(int(y), int(m), int(d)) for d, m, y in ds]
        link = re.search(r'<a\s+href="(https?://[^"]+)"', block)
        img = re.search(r'<img\s+src="([^"]+)"', block)
        base = _ev(title=clean(title.group(1)), venue="Europarque", city="Santa Maria da Feira", region="Aveiro",
                   postal=EUROPARQUE_POSTAL, url=link.group(1) if link else f"{EUROPARQUE}/agenda-completa/",
                   image=img.group(1) if img else None, source="Europarque")
        out += _sessions(base, days[0], days[-1] if len(days) > 1 else None, [])
    return out


def feira() -> list[dict]:
    """Santa Maria da Feira: Cineteatro António Lamoso (BOL partner page, JSON-LD, real sessions) + Europarque."""
    return _bol_entity("6370-cineteatro_antonio_lamoso", "Cineteatro António Lamoso", "Santa Maria da Feira") \
        + _europarque()


# --------------------------------------------------------------------------- São João da Madeira

def sjm() -> list[dict]:
    """Casa da Criatividade (S. João da Madeira). Its own site is behind a Cloudflare challenge; the
    programme on sale is on its BOL partner page."""
    return _bol_entity("1871-casa_da_criatividade", "Casa da Criatividade", "São João da Madeira")


# --------------------------------------------------------------------------- Oliveira de Azeméis

TEMA = "https://tema.cm-oaz.pt"
TEMA_POSTAL = "3720-239"


def oliveiradeazemeis() -> list[dict]:
    """TeMA – Teatro Municipal de Oliveira de Azeméis, 'Próximos Espetáculos' (?op=menu&mn=829): each item is
    'Categoria | Título' + a sentence with the date(s) and time(s) ('Nos dias 08 (16h30) e 09 (21h30) de
    dezembro'); the item's page adds the price ('Entrada: 25€'). Pages are windows-1252."""
    page = _get(f"{TEMA}/?op=menu&mn=829", encoding="cp1252")
    listing = page.split('<ul class="listagem">', 1)[-1].split("</ul>", 1)[0]
    out = []
    for href, inner in re.findall(r'<a href="(\?op=artigo&(?:amp;)?mn=829&(?:amp;)?id=\d+)">(.*?)</a>', listing, re.S):
        heading = clean((re.search(r'<span class="tit">(.*?)</span>', inner, re.S) or [None, ""])[1])
        summary = clean((re.search(r'<span class="info">(.*?)</span>', inner, re.S) or [None, ""])[1])
        img = re.search(r'<img src="(getimage\.php\?file=[^"&]+)', inner)
        if not heading:
            continue
        url = f"{TEMA}/{html.unescape(href)}"
        detail = _lines(_get(url, encoding="cp1252"))
        cat, _, title = heading.partition(" | ")
        if not title:
            cat, title = "", heading
        dates, is_range, per_day = _pt_dates(summary)
        if not dates:
            continue
        times = _times(summary)
        entrada = next((detail[k + 1] for k, x in enumerate(detail[:-1]) if x.startswith("Entrada")), "")
        base = _ev(title=title.strip(), venue="TeMA – Teatro Municipal de Oliveira de Azeméis",
                   city="Oliveira de Azeméis", region="Aveiro", postal=TEMA_POSTAL, url=url,
                   image=f"{TEMA}/{img.group(1)}&x=503&y=269&min=1&crop=1" if img else None,
                   price=_price(entrada) or (entrada if 0 < len(entrada) <= 30 else None),
                   source="TeMA Oliveira de Azeméis", source_category=cat.strip())
        if is_range:
            out += _sessions(base, dates[0], dates[1], times)
        else:
            for d in dates:
                own = [per_day[d]] if d in per_day else ([] if per_day else times)
                out += _sessions(base, d, None, own)
    return out


# --------------------------------------------------------------------------- Arouca

AROUCA = "https://www.cm-arouca.pt"
AROUCA_POSTAL = "4540"


def arouca() -> list[dict]:
    """Arouca municipal agenda: custom REST endpoint /wp-json/wp/v2/event?upcoming=true (one request).
    start_time/end_time are epoch seconds of the local wall-clock time (a 21:30 film reads 21:30 as UTC)."""
    data = json.loads(fetch(f"{AROUCA}/wp-json/wp/v2/event?upcoming=true", accept="application/json"))
    out = []
    for e in data.get("data") or []:
        try:
            start = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=int(e["start_time"]))
            end = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=int(e["end_time"]))
        except (KeyError, TypeError, ValueError):
            continue
        all_day = bool(e.get("event_all_day"))
        loc = e.get("location") or {}
        try:
            lat, lng = float(loc.get("lat")), float(loc.get("lon"))
        except (TypeError, ValueError):
            lat = lng = None
        base = _ev(title=clean(e.get("title")), venue=clean(loc.get("name")) or "Arouca", city="Arouca",
                   region="Aveiro", postal=AROUCA_POSTAL, lat=lat, lng=lng, url=f"{AROUCA}/?p={e.get('id')}",
                   image=e.get("featured_image") or None, price=_price(e.get("price")) or (clean(e.get("price"))[:40] or None),
                   source="Município de Arouca",
                   source_category=", ".join(clean(t.get("term_name")) for t in e.get("event_type") or []))
        if not base["title"]:
            continue
        times = [] if all_day else [f"{start:%H:%M}"]
        last = end.date()
        if not all_day and (last - start.date()).days == 1 and end.hour < 8:  # ends after midnight
            last = start.date()
        out += _sessions(base, start.date(), last if last > start.date() else None, times)
    return out
