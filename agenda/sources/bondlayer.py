"""Bondlayer sites: Serralves, Maus Hábitos, Batalha Centro de Cinema.

Bondlayer (cdn.bndlyr.com) pages are React SSR, but every listing ("repeater") is backed by one
public JSON endpoint the browser itself calls: POST https://repeater.bondlayer.com/fetch with
{projectId, repeater: {collection, filters, sorts, pagination, ...}}. It answers with the CMS items
of that collection (all fields, all locales) plus `related`: every item they reference (categories,
rooms, parent programmes...). So we skip the HTML and ask for exactly the collection we want, with
the same filter vocabulary the sites use (e.g. "end date is same or after _today").

Notes
- Datetimes come as "2026-12-03T21:30:00.000Z" but the "Z" is a lie: they are Porto wall-clock
  (Batalha's 19:15/21:15 sessions read 19:15/21:15 in summer and winter alike). We drop the suffix.
- Text fields are {"all": <pt>, "en": <en>}; "all" is the Portuguese default.
- Detail URLs are <site>/<collection screen slug>/<item slug>/ (slug per collection, from struct.js;
  hard-coded below since fetching the 2-6 MB struct.js on every run just for that is wasteful).
1-2 requests per venue.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
import urllib.request

from .common import CTX, NOW, UA, clean

API = "https://repeater.bondlayer.com/fetch"
HORIZON_DAYS = 120
MAX_PAGES = 5  # x PER_PAGE items; every query below fits in one page today
PER_PAGE = 200


# --------------------------------------------------------------------------- repeater API

def _filter(attr: str, condition: str, value: str = "") -> dict:
    """One repeater filter, in the shape the Bondlayer editor stores it. Date conditions are
    evaluated server-side against dateStart ('_today')."""
    return {"attr": attr, "condition": condition, "value": value, "action": "create", "activeIndex": None,
            "dateRange": "_day", "dateDirection": "_future", "dateStart": "_today", "dateExcludeToday": False,
            "isReferenceFilter": False, "remoteFilter": False}


def query(site: str, project_id: str, collection: str, filters: list[dict], sort: str) -> tuple[list[dict], dict]:
    """All items of `collection` matching `filters`, ascending by `sort`; plus the merged `related` map
    (id -> referenced item)."""
    items, related = [], {}
    for page in range(1, MAX_PAGES + 1):
        repeater = {"id": "cAgendaPorto", "collection": collection, "filters": filters,
                    "sorts": [{"attr": sort, "direction": "asc"}], "detail": False, "liveFetch": True,
                    "version": 1, "page": page, "userFilters": {}, "userSorts": {},
                    "pagination": {"enabled": True, "perPage": str(PER_PAGE), "pageRangeDisplayed": 6,
                                   "marginPagesDisplayed": 0},
                    "limit": {"enabled": False, "start": 0, "end": 100}}
        payload = {"hash": "0", "target": "production", "geoData": {"lat": 0, "lon": 0}, "searchQuery": "",
                   "repeater": repeater, "locale": "all", "contentId": "0", "projectId": project_id,
                   "favorites": {}}
        req = urllib.request.Request(API, data=json.dumps(payload).encode(), headers={
            "User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json",
            "Origin": site, "Referer": site + "/"})
        with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        time.sleep(0.6)  # be polite
        if not isinstance(data, dict) or "items" not in data:
            raise RuntimeError(f"bondlayer {project_id}/{collection}: unexpected response {str(data)[:200]}")
        items += data["items"]
        related.update(data.get("related") or {})
        if page >= (data.get("totalPages") or 1) or not data["items"]:
            break
    return items, related


# --------------------------------------------------------------------------- field helpers

def _t(field) -> str:
    """Localized text/image/link field -> plain Portuguese string."""
    if isinstance(field, dict):
        field = field.get("all") or field.get("pt") or next((v for v in field.values() if v), "")
    return clean(field)


def _dt(value) -> dt.datetime | None:
    """'2026-12-03T21:30:00.000Z' (wall-clock despite the Z) -> naive local datetime."""
    m = re.match(r"(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})", str(value or ""))
    return dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}:{m.group(3)}") if m else None


def _ref_title(related: dict, ref) -> str:
    return _t((related.get(ref) or {}).get("_title")) if isinstance(ref, str) else ""


def _labels(*xs: str) -> str:
    return ", ".join(dict.fromkeys(x for x in xs if x))


def _in_window(start: dt.datetime, end: dt.datetime | None) -> bool:
    return (end or start).date() >= NOW.date() and start <= NOW + dt.timedelta(days=HORIZON_DAYS)


def _session(start: dt.datetime, end: dt.datetime | None, has_time: bool = True) -> tuple[str, str | None]:
    """A single session: end only when it's later the same day (an overnight party ending at 06:00
    must not look like a 2-day run)."""
    if not has_time:
        return start.strftime("%Y-%m-%d"), None
    s = start.strftime("%Y-%m-%dT%H:%M")
    if end and end.date() == start.date() and end > start:
        return s, end.strftime("%Y-%m-%dT%H:%M")
    return s, None


def _img(*fields) -> str | None:
    """First non-empty image field, through Bondlayer's own resizer (the one the sites use): editors
    upload originals of any size/format (a 14 MB .tiff poster...); img.bndlyr.com serves an 800px JPEG."""
    url = next((u for u in map(_t, fields) if u), "")
    if not url:
        return None
    if url.startswith("https://cdn.bndlyr.com/") and not url.lower().endswith((".svg", ".gif")):
        return "https://img.bndlyr.com/" + url[len("https://cdn.bndlyr.com/"):] + "?fit=fill&w=800"
    return url


def _price(text: str) -> str | None:
    if not text:
        return None
    if re.search(r"gratuit|entrada livre|acesso livre", text, re.I):
        return "Grátis"
    m = re.search(r"(\d+(?:[.,]\d{1,2})?)\s*€|€\s*(\d+(?:[.,]\d{1,2})?)", text)
    return f"{m.group(1) or m.group(2)}€" if m else None


def _event(**kw) -> dict:
    base = {"title": "", "start": None, "end": None, "venue": "", "city": "Porto", "region": "Porto",
            "url": None, "image": None, "price": None, "source": "", "source_category": "", "type": ""}
    return base | kw


# --------------------------------------------------------------------------- Serralves

SERRALVES = "https://www.serralves.pt"
SERRALVES_PID = "nsa343pdfl"
SERRALVES_POSTAL = "4150-417"
OUTSIDE = "Fora de Portas"  # Serralves' "location" for touring/off-site activities


def _offsite_venue(where: str) -> str | None:
    """Off-site location text -> venue if it is in Porto, else None ('Teatro Miguel Franco, Leiria')."""
    parts = [p.strip() for p in where.split(",") if p.strip()]
    if len(parts) > 1 and not re.search(r"\bporto\b", parts[-1], re.I):
        return None
    return where or None


def _excluded_days(item: dict) -> set[dt.date]:
    out = set()
    for x in item.get("multiDatetime_exclusao") or []:
        d = _dt(x if isinstance(x, str) else json.dumps(x))
        if d:
            out.add(d.date())
    return out


def serralves() -> list[dict]:
    """Agenda = 'Atividade - Páginas' (sessions: films, talks, visits, workshops, concerts) +
    'Ciclos - Páginas' of type 'Exposições' (exhibitions, as start+end runs). Other cycle types
    (Cinema, Cursos, Artes Performativas...) are umbrellas whose sessions are already activities;
    'Itinerâncias' and 'Fora de Portas' items happen outside Serralves, kept only if in Porto."""
    out = []
    common = dict(source="Serralves", venue="Serralves", postal=SERRALVES_POSTAL)

    acts, rel = query(SERRALVES, SERRALVES_PID, "c1X91NVIzY", [
        _filter("datetime_data_de_fim", "datetime-isSameOrAfter"),
        _filter("boolean_desativar_na_agenda", "boolean-false"),
    ], "datetime_data_de_inicio")
    for a in acts:
        start, end = _dt(a.get("datetime_data_de_inicio")), _dt(a.get("datetime_data_de_fim"))
        if not start:
            continue
        if end and end < start:
            end = None
        place = dict(common)
        if _ref_title(rel, a.get("ref_local")) == OUTSIDE:
            venue = _offsite_venue(_t(a.get("text_display_local")))
            if not venue:
                continue
            place = dict(common, venue=venue, postal=None)
        title = _t(a.get("text_display_title")) or re.sub(r"^\d{4}\s+", "", _t(a.get("_title")))
        cat = _labels(_ref_title(rel, a.get("ref_main_category")).capitalize(),
                      _ref_title(rel, a.get("ref_categoria_da_atividade_filtro_")),
                      _t(a.get("text_categoria_da_atividade")))
        ev = _event(title=title, url=f"{SERRALVES}/atividades-serralves/{_t(a.get('_slug'))}/",
                    image=_img(a.get("image_image"), a.get("image_single_banner_image")),
                    price=_price(_t(a.get("text_info_compra_de_bilhete"))), source_category=cat, **place)
        days = (end.date() - start.date()).days if end else 0
        if days == 0:
            if _in_window(start, None):
                s, e = _session(start, end)
                out.append(ev | {"start": s, "end": e})
        elif days <= 7:  # short multi-day thing (a 4-day market): one dict per day, same hours
            skip = _excluded_days(a)
            for i in range(days + 1):
                d = start + dt.timedelta(days=i)
                if d.date() in skip or not _in_window(d, None):
                    continue
                e = d.replace(hour=end.hour, minute=end.minute)
                s, e = _session(d, e)
                out.append(ev | {"start": s, "end": e})
        elif _in_window(start, end):  # long run (holiday camp...)
            out.append(ev | {"start": f"{start:%Y-%m-%d}", "end": f"{end:%Y-%m-%d}"})

    cycles, rel = query(SERRALVES, SERRALVES_PID, "cMPCCrGZzt", [
        _filter("datetime_data_de_fim", "datetime-isSameOrAfter"),
        _filter("boolean_nao_aparece_na_agenda", "boolean-false"),
    ], "datetime_data_de_inicio")
    for c in cycles:
        kind = _ref_title(rel, c.get("ref_tipo_de_ciclos"))
        if kind != "Exposições":
            continue
        start, end = _dt(c.get("datetime_data_de_inicio")), _dt(c.get("datetime_data_de_fim"))
        if not start or not end or not _in_window(start, end):
            continue
        place = dict(common)
        if _ref_title(rel, c.get("ref_local_reference")) == OUTSIDE:
            venue = _offsite_venue(_t(c.get("text_local_display")))
            if not venue:
                continue
            place = dict(common, venue=venue, postal=None)
        out.append(_event(
            title=_t(c.get("text_display_title")) or re.sub(r"^\d{4}\s+", "", _t(c.get("_title"))),
            start=f"{start:%Y-%m-%d}", end=f"{end:%Y-%m-%d}",
            url=f"{SERRALVES}/ciclo-serralves/{_t(c.get('_slug'))}/",
            image=_img(c.get("image_imagem_thumb"), c.get("image_imagem_unica")),
            price=_price(_t(c.get("text_info_compra_de_bilhete"))), source_category="Exposição", **place))
    return out


# --------------------------------------------------------------------------- Maus Hábitos

MAUS = "https://www.maushabitos.com"
MAUS_PID = "slstbe4votfbw7yg"
MAUS_POSTAL = "4000-382"


def maushabitos() -> list[dict]:
    """Collection 'Events' (slug 'exposicoes', screen 'events'): concerts, club nights, fairs,
    cinema, plus exhibitions (type 'Arte') that run for weeks. Same filters as the site's
    /espetaculos-e-clubbing/ list, but on the END date so running exhibitions are included."""
    items, rel = query(MAUS, MAUS_PID, "exposicoes", [
        _filter("end-date-and-time_cSkH", "datetime-isSameOrAfter"),
        _filter("boolean_online", "boolean-false"),
    ], "start-date-and-time_cHJt")
    out = []
    for e in items:
        if e.get("boolean_cancelado"):
            continue
        start, end = _dt(e.get("start-date-and-time_cHJt")), _dt(e.get("end-date-and-time_cSkH"))
        if not start:
            continue
        if end and end < start:
            end = None
        # multiRef_venue: {} = the Porto house; 'Bonfim' = Maus Hábitos Bonfim (Porto); 'Café Concerto Vila Real'
        venues = [_ref_title(rel, v) for v in (e.get("multiRef_venue") or {})]
        venue, postal = "Maus Hábitos", MAUS_POSTAL
        if venues and not any(v in ("Porto", "Bonfim") for v in venues):
            continue
        if venues and "Porto" not in venues:
            venue, postal = "Maus Hábitos Bonfim", None
        run = bool(end and end - start > dt.timedelta(days=1))
        if run:
            if not _in_window(start, end):
                continue
            s, en = f"{start:%Y-%m-%d}", f"{end:%Y-%m-%d}"
        else:
            if not _in_window(start, None):
                continue
            s, en = _session(start, end)
        title = _t(e.get("title-dispaly_crJy")) or re.sub(r"^\d{2}\.\d{2}\.\d{2}\s+", "", _t(e.get("_title")))
        out.append(_event(
            title=title, start=s, end=en, venue=venue, postal=postal,
            url=f"{MAUS}/events/{_t(e.get('_slug'))}/",
            image=_img(e.get("cover-image_cr1c"), e.get("image_img_hor_crop"), e.get("poster_cSkx")),
            price=_t(e.get("text_porto_preco")) or None, source="Maus Hábitos",
            source_category=_labels(_ref_title(rel, e.get("event-type_cH1s")), _ref_title(rel, e.get("ref_rubrica")),
                                    _ref_title(rel, e.get("ref_categorias_agenda_porto")))))
    return out


# --------------------------------------------------------------------------- Batalha

BATALHA = "https://www.batalhacentrodecinema.pt"
BATALHA_PID = "sibrwridqpbpm4e3"
BATALHA_POSTAL = "4000-101"
BATALHA_VENUE = "Batalha Centro de Cinema"


def batalha() -> list[dict]:
    """Collection 'Viewings' = one item per screening/session (film, series, guided tour, quiz...,
    and exhibitions as one long viewing). Each points to its 'Program' (detail page /program/<slug>/,
    image) and 'Program line' (cycle, /programmes/<slug>/). One dict per programme per day (earliest
    session, all times in `times`); exhibitions as start+end runs."""
    items, rel = query(BATALHA, BATALHA_PID, "cjN82wrJdnNJZqCM", [
        _filter("datetime_end_date", "datetime-isSameOrAfter"),
        _filter("boolean_hide", "boolean-false"),
    ], "datetime_date")
    days: dict[tuple, dict] = {}
    out = []
    for v in items:
        start, end = _dt(v.get("datetime_date")), _dt(v.get("datetime_end_date"))
        if not start:
            continue
        if end and end < start:
            end = None
        prog = rel.get(v.get("ref_program") or "") or {}
        line = rel.get(v.get("ref_programline") or prog.get("ref_programline") or "") or {}
        film = rel.get(v.get("ref_film") or prog.get("ref_film") or "") or {}
        title = _t(prog.get("text_display_title")) or _t(v.get("text_display_title")) or _t(v.get("_title"))
        if prog:
            url = f"{BATALHA}/program/{_t(prog.get('_slug'))}/"
        elif line:
            url = f"{BATALHA}/programmes/{_t(line.get('_slug'))}/"
        else:
            url = f"{BATALHA}/programacao/"
        ev = _event(title=title, venue=BATALHA_VENUE, postal=BATALHA_POSTAL, url=url,
                    image=_img(prog.get("image_image"), film.get("image_photo"), line.get("image_image")),
                    source=BATALHA_VENUE,
                    source_category=_ref_title(rel, v.get("ref_type")) or _t(line.get("text_display_title")) or "Cinema")
        if end and end - start > dt.timedelta(days=1):  # exhibition / installation
            if _in_window(start, end):
                out.append(ev | {"start": f"{start:%Y-%m-%d}", "end": f"{end:%Y-%m-%d}"})
            continue
        if not _in_window(start, None):
            continue
        has_time = not v.get("boolean_esconder_hora")
        key = (prog.get("id") or title.lower(), start.date())
        if key in days:  # another session of the same programme that day
            d = days[key]
            if has_time:
                d["times"] = sorted(set(d["times"]) | {f"{start:%H:%M}"})
            continue
        s, e = _session(start, end, has_time)
        days[key] = ev | {"start": s, "end": e, "times": [f"{start:%H:%M}"] if has_time else []}
        out.append(days[key])
    for d in out:  # earliest session wins as start (items come sorted, but be safe)
        if d.get("times") and "T" in d["start"]:
            d["start"] = f"{d['start'][:10]}T{d['times'][0]}"
            if len(d["times"]) > 1:
                d["end"] = None
    return out


# --------------------------------------------------------------------------- Agenda Porto

AGENDA = "https://www.agenda-porto.pt"
AGENDA_PID = "snmlouf5g8jmtqva"
# Places that have their own adapter; agendaporto(exclude_direct=True) drops them (ingest dedupes anyway).
DIRECT_VENUES = re.compile(
    r"\b(serralves|maus h[aá]bitos|batalha centro|tmp|rivoli|campo alegre|tnsj|teatro nacional s[aã]o jo[aã]o|"
    r"teca|teatro carlos alberto|mosteiro de s[aã]o bento|casa da m[uú]sica|coliseu|hard club|cinema trindade|"
    r"super bock arena|s[aá] da bandeira)\b", re.I)
MESES_PT = {m: i for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split(), 1)}
MONTH_NAMES_PT = {"janeiro", "fevereiro", "março", "marco", "abril", "maio", "junho", "julho", "agosto",
                  "setembro", "outubro", "novembro", "dezembro"}
WEEKDAYS_PT = {"seg": 0, "ter": 1, "qua": 2, "qui": 3, "sex": 4, "sab": 5, "sáb": 5, "dom": 6}
_WD = r"\b(seg|ter|qua|qui|sex|s[aá]b|dom)(?:unda|ça|ca|rta|nta|ta|ado|ingo)?s?(?:-feiras?)?\b"


def _session_days(start: dt.date, end: dt.date, text: str) -> list[dt.date]:
    """Which days of a short (≤ 7 days) start→end span really have sessions, read from the free-text
    dates line: explicit days ('2, 3 e 4 de dezembro', '4 e 11 dezembro'), else weekdays
    ('quartas-feiras', 'qua a dom', 'qui, sex ... sáb'), else every day."""
    span = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    t = text.lower()
    t = re.sub(r"\d{1,2}\s*[h:]\s*\d{0,2}|\d{1,2}\s*horas", " ", t)  # drop times (10h30, 18:00, 15h)
    days, pending = set(), []
    for tok in re.findall(r"\b\d{1,2}\b|[a-zç]+", t):
        if tok.isdigit():
            pending.append(int(tok))
        elif tok in MESES_PT or tok in MONTH_NAMES_PT:
            for n in pending:
                days.add((MESES_PT[tok[:3]], n))
            pending = []
    days |= {(start.month, n) for n in pending}
    explicit = [d for d in span if (d.month, d.day) in days]
    if explicit:
        return explicit
    wds = set()
    for a, b in re.findall(_WD + r"\s+a\s+" + _WD, t):
        i, j = WEEKDAYS_PT[a[:3]], WEEKDAYS_PT[b[:3]]
        wds |= {k % 7 for k in range(i, j + (7 if j < i else 0) + 1)}
    wds |= {WEEKDAYS_PT[w[:3]] for w in re.findall(_WD, t)}
    return [d for d in span if d.weekday() in wds] if wds else span


def agendaporto(exclude_direct: bool = False) -> list[dict]:
    """agenda-porto.pt, the city's cultural agenda (many venues). Collection 'Eventos'; each item points
    to a 'Local/Organização' (name, street address, sometimes geo) and carries the site's section
    ('Música e clubbing', 'Palcos'...) and type tags ('Concerto', 'Teatro'...). Items are mostly single
    sessions; a ≤ 7-day span is split into its real days (see _session_days); longer spans
    (exhibitions, weekly classes) are runs. One dict per title+place+day, all start times in `times`."""
    items, rel = query(AGENDA, AGENDA_PID, "c8ks2f3U0auUJh8T", [
        _filter("datetime_end_date", "datetime-isSameOrAfter"),
        _filter("boolean_draft", "boolean-false"),
    ], "datetime_start_date")

    def refs(it, single, multi):
        ids = ([it.get(single)] if it.get(single) else []) + list(it.get(multi) or [])
        return [_ref_title(rel, i) for i in ids]

    out, by_day = [], {}
    for it in items:
        start, end = _dt(it.get("datetime_start_date")), _dt(it.get("datetime_end_date"))
        if not start:
            continue
        if end and end < start:
            end = None
        loc = rel.get(it.get("ref_local") or "") or {}
        venue = _t(loc.get("_title")) or _t(it.get("text_organizacao_em_texto")) or "Porto"
        if exclude_direct and DIRECT_VENUES.search(venue):
            continue
        address = f'{_t(it.get("text_morada"))} {_t(loc.get("text_morada"))}'
        postal = re.search(r"\b(4\d{3}-\d{3})\b", address)
        geo = loc.get("geo_location") or {}
        tags1 = refs(it, "ref_tags_1o_nivel", "multiRef_tags_1o_nivel")
        text_price = _t(it.get("text_price"))
        price = _price(text_price) or (text_price if 0 < len(text_price) <= 30 else None)
        if not price and "Gratuito" in tags1:
            price = "Grátis"
        ev = _event(
            title=_t(it.get("text_display_title")) or _t(it.get("_title")), venue=venue,
            postal=postal.group(1) if postal else None,
            lat=geo.get("lat") or None, lng=geo.get("lon") or None,
            url=f"{AGENDA}/evento/{_t(it.get('_slug'))}/",
            image=_img(it.get("image_image"), it.get("image_imagem_posts")), price=price, source="Agenda Porto",
            source_category=_labels(*refs(it, "ref_tags_2o_nivel", "multiRef_tags_2o_nivel"),
                                    _ref_title(rel, it.get("ref_seccao")), *tags1))
        has_time = not it.get("boolean_esconder_hora")
        span = (end.date() - start.date()).days if end else 0
        if span > 7:  # exhibition / long run / weekly class
            if _in_window(start, end):
                out.append(ev | {"start": f"{start:%Y-%m-%d}", "end": f"{end:%Y-%m-%d}"})
            continue
        if span == 0:
            sessions = [(start, end)]
        else:
            text = f'{_t(it.get("text_datas_em_texto"))} {_t(it.get("text_horas"))}'
            sessions = [(dt.datetime.combine(d, start.time()), dt.datetime.combine(d, end.time()))
                        for d in _session_days(start.date(), end.date(), text)]
        for s, e in sessions:
            if not _in_window(s, None):
                continue
            key = (ev["title"].lower(), venue, s.date())
            if key in by_day:  # another session of the same thing, same place, same day
                if has_time:
                    d = by_day[key]
                    d["times"] = sorted(set(d["times"]) | {f"{s:%H:%M}"})
                    d["start"], d["end"] = f"{s:%Y-%m-%d}T{d['times'][0]}", None
                continue
            st, en = _session(s, e, has_time)
            by_day[key] = ev | {"start": st, "end": en, "times": [f"{s:%H:%M}"] if has_time else []}
            out.append(by_day[key])
    return out
