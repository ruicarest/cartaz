"""Vila Nova de Gaia — the municipality's cultural agenda.

gaia_cultura(): www.gaiacultura.pt (Umbraco, server-rendered, no JSON-LD). The Câmara's own culture
    agenda: Auditório Municipal de Gaia, Cine-Teatro Eduardo Brazão (Valadares), Biblioteca Municipal,
    Casa-Museu Teixeira Lopes, Solar Condes de Resende, Arquivo Municipal... The home page lists every
    upcoming event ("Ver mais" = /?pagina=N, cumulative); each event page is then read for the session
    text ("Quando": "5/12 21:30h, 6/12 17:00h", "5 de março, às 21:30h e 6 de março, às 16:00h",
    "21:00H"), the venue address (with postal code) and the date range from its Google Calendar link
    (date part only: the time in that link is not the event's). robots.txt disallows /api/ and the
    .ics export, so neither is used.
cm_gaia(): www.cm-gaia.pt/pt/eventos/ (two list pages). Mostly the same events as Gaia Cultura, plus
    a few the cultural site doesn't carry (Gaia Vila Natal, exhibitions at Espaço Corpus Christi /
    CIPA-Afurada...). Only those extras are returned; their page gives the venue name, no address,
    so postal is Gaia's CP4 (4400) — enough for the aggregator to file them under Grande Porto.

Teatro dos Plebeus Avintenses has no adapter: plebeusavintenses.pt publishes no programme (its
"Programação" page / WP `event` type holds a single April 2025 tour post).
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata

from .common import NOW, clean, fetch

HORIZON_DAYS = 120
CITY = "Vila Nova de Gaia"

GC_BASE = "https://www.gaiacultura.pt"
GC_SOURCE = "Gaia Cultura"
GC_MAX_LIST_PAGES = 10
GC_MAX_EVENT_PAGES = 100

CM_BASE = "https://www.cm-gaia.pt"
CM_SOURCE = "Câmara Municipal de Gaia"
CM_MAX_LIST_PAGES = 6
CM_MAX_EVENT_PAGES = 40

MONTHS = {m: i for i, m in enumerate(
    ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
     "agosto", "setembro", "outubro", "novembro", "dezembro"], 1)}
MON3 = {m[:3]: i for m, i in MONTHS.items()}  # jan fev mar abr mai jun jul ago set out nov dez


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def _postal(text: str) -> str:
    m = re.search(r"\b(4\d{3})\s*-\s*(\d{3})\b", text or "")
    return f"{m.group(1)}-{m.group(2)}" if m else ""


def _in_window(first: dt.date, last: dt.date) -> bool:
    today = NOW.date()
    return last >= today and first <= today + dt.timedelta(days=HORIZON_DAYS)


def _price(text: str) -> str | None:
    vals = [float(v.replace(",", ".")) for v in re.findall(r"(\d+(?:[.,]\d{1,2})?)\s*€", text)]
    if vals:
        fmt = lambda v: f"{v:g}€".replace(".", ",")
        lo, hi = min(vals), max(vals)
        return fmt(lo) if lo == hi else f"{fmt(lo)} – {fmt(hi)}"
    if re.search(r"entrada (livre|gratuita)|acesso (livre|gratuito)|\b(participação|visitas?)\b[^.]{0,60}?\bgratuit",
                 text, re.I):
        return "Gratuito"
    return None


# ---------------------------------------------------------------------------- Gaia Cultura

def _gc_list() -> list[dict]:
    """Every card of the home-page agenda (id, url, title, sub, tag), following 'Ver mais'."""
    cards: dict[str, dict] = {}
    for n in range(1, GC_MAX_LIST_PAGES + 1):
        page = fetch(GC_BASE + ("/" if n == 1 else f"/?pagina={n}"))
        for art in page.split('<article class="card"')[1:]:
            ide = re.search(r'data-evento="([^"]+)"', art)
            link = re.search(r'class="card__titulo"><a href="([^"]+)">(.*?)</a>', art, re.S)
            if not ide or not link:
                continue
            sub = re.search(r'<p class="card__sub">(.*?)</p>', art, re.S)
            tag = re.search(r'<span class="tag[^"]*">(.*?)</span>', art, re.S)
            cards.setdefault(ide.group(1), {
                "url": GC_BASE + link.group(1) if link.group(1).startswith("/") else link.group(1),
                "title": clean(link.group(2)),
                "sub": clean(sub.group(1)) if sub else "",
                "tag": clean(tag.group(1)) if tag else "",
            })
        count = re.search(r"A mostrar (\d+) de (\d+)", page)
        if not count or int(count.group(1)) >= int(count.group(2)) or "data-ver-mais" not in page:
            break
    return list(cards.values())


def _gc_year(month: int, first: dt.date, last: dt.date) -> int:
    for d in (first, last):
        if d.month == month:
            return d.year
    return first.year if month >= first.month else last.year


def _gc_sessions(when: str, first: dt.date, last: dt.date, exhibition: bool) -> list[tuple[dt.date, list[str]]] | None:
    """[(day, ["HH:MM", ...])] for the sessions in the 'Quando' text; None = treat as a run."""
    hm = r"(\d{1,2})\s*[:hH]\s*(\d{2})"
    explicit: dict[dt.date, set[str]] = {}
    for d, m, hh, mm in re.findall(r"\b(\d{1,2})/(\d{1,2})\s*,?\s*(?:às\s*)?" + hm, when):
        explicit.setdefault(dt.date(_gc_year(int(m), first, last), int(m), int(d)), set()).add(f"{int(hh):02d}:{mm}")
    for d, mon, hh, mm in re.findall(r"\b(\d{1,2})\s+de\s+([a-zç]+)\s*,?\s*(?:às|as|pelas)?\s*" + hm, when, re.I):
        m = MONTHS.get(mon.lower())
        if m:
            explicit.setdefault(dt.date(_gc_year(m, first, last), m, int(d)), set()).add(f"{int(hh):02d}:{mm}")
    if explicit:
        return sorted((d, sorted(t)) for d, t in explicit.items())
    span = (last - first).days
    opening_hours = re.search(r"\bdas\s+\d{1,2}\s*[:hH]", when, re.I) or re.search(r"-feira a|a domingo|a sábado", when, re.I)
    if exhibition or opening_hours or span > 6:
        return None
    times = sorted({f"{int(hh):02d}:{mm}" for hh, mm in re.findall(hm, when)})
    if not times and span > 2:
        return None
    return [(first + dt.timedelta(days=i), times) for i in range(span + 1)]


def _gc_event(card: dict) -> list[dict]:
    page = fetch(card["url"])
    head = re.search(r'<div class="evento__titulo">(.*?)</div>', page, re.S)
    h1 = re.search(r"<h1>(.*?)</h1>", head.group(1) if head else page, re.S)
    title = clean(h1.group(1)) if h1 else card["title"]
    cal = re.search(r"dates=(\d{8})(T\d{6})?/(\d{8})(T\d{6})?", page)
    if not cal:
        return []
    first = dt.datetime.strptime(cal.group(1), "%Y%m%d").date()
    last = dt.datetime.strptime(cal.group(3), "%Y%m%d").date()
    if not cal.group(2):  # all-day Google Calendar range: the end date is exclusive
        last -= dt.timedelta(days=1)
    last = max(first, last)
    if not _in_window(first, last):
        return []
    when = clean((re.search(r'<p class="onde__horas[^"]*">(.*?)</p>', page, re.S) or re.search(r"()", "")).group(1))
    venue = clean((re.search(r'<p class="onde__nome">(.*?)</p>', page, re.S) or re.search(r"()", "")).group(1))
    address = clean((re.search(r'<p class="onde__morada">(.*?)</p>', page, re.S) or re.search(r"()", "")).group(1))
    tag = re.search(r'<div class="evento__texto">\s*<span class="tag[^"]*">(.*?)</span>', page, re.S)
    tag = clean(tag.group(1)) if tag else card["tag"]
    sub = clean((re.search(r'<p class="evento__sub">(.*?)</p>', page, re.S) or re.search(r"()", "")).group(1)) or card["sub"]
    if re.search(r"\bcancelad[oa]\b", f"{sub} {title}", re.I):
        return []
    if re.search(r"\badiad[oa]\b", sub, re.I):
        title += " (adiado)"
    img = re.search(r'<div class="evento__cartaz">\s*<img src="([^"]+)"', page)
    image = (GC_BASE + img.group(1).replace("&amp;", "&") if img.group(1).startswith("/") else img.group(1)) if img else None
    body = clean((re.search(r'<div class="rte">(.*?)</div>', page, re.S) or re.search(r"()", "")).group(1))
    base = {
        "title": title,
        "venue": venue or "Vila Nova de Gaia",
        "city": CITY,
        "region": "Porto",
        "postal": _postal(address) or "4400",
        "url": card["url"],
        "image": image,
        "price": _price(f"{sub} {when} {body}"),
        "source": GC_SOURCE,
        "source_category": tag,
        "type": "",
    }
    sessions = _gc_sessions(when, first, last, exhibition=tag.lower().startswith("exposi"))
    if sessions is None:
        return [base | {"start": first.isoformat(), "end": last.isoformat() if last > first else None, "times": []}]
    out = []
    today, horizon = NOW.date(), NOW.date() + dt.timedelta(days=HORIZON_DAYS)
    for day, times in sessions:
        if today <= day <= horizon:
            start = f"{day.isoformat()}T{times[0]}" if times else day.isoformat()
            out.append(base | {"start": start, "end": None, "times": times})
    return out


def gaia_cultura() -> list[dict]:
    out = []
    for card in _gc_list()[:GC_MAX_EVENT_PAGES]:
        out += _gc_event(card)
    return out


# ---------------------------------------------------------------------------- Câmara Municipal

def _cm_dates(text: str) -> tuple[list[dt.date], bool] | None:
    """'05 e 06 Mar 2027' -> ([5/3, 6/3], False); '28 Jun a 31 Dez 2026' -> ([28/6, 31/12], True)."""
    text = clean(text).replace("\xa0", " ")
    parts = re.findall(r"(\d{1,2})(?:\s+([A-Za-zç]{3}))?(?:\s+(\d{4}))?", text)
    if not parts:
        return None
    days, month, year = [], None, None
    for d, mon, y in reversed(parts):  # month/year are written once, at the end of the run
        month = MON3.get(mon.lower(), month) if mon else month
        year = int(y) if y else year
        if not month or not year:
            return None
        days.append([int(d), month, year])
    days.reverse()
    for i in range(len(days) - 1):  # '28 Jun a 31 Dez 2026' vs '28 Nov 2026 a 28 Fev 2027'
        if days[i][1] > days[i + 1][1] and days[i][2] == days[i + 1][2]:
            days[i][2] -= 1
    try:
        dates = [dt.date(y, m, d) for d, m, y in days]
    except ValueError:
        return None
    return dates, bool(re.search(r"\d\s+(?:\S+\s+)*?a\s+\d", text)) and len(dates) == 2


def cm_gaia() -> list[dict]:
    """The Câmara's /pt/eventos/ list, minus everything Gaia Cultura already publishes."""
    known: set[str] = set()
    for card in _gc_list():
        for t in (card["title"], card["sub"]):
            if t:
                known.add(_fold(t.split("|")[0]))
                known.add(_fold(t))

    items, url = [], CM_BASE + "/pt/eventos/"
    for _ in range(CM_MAX_LIST_PAGES):
        page = fetch(url)
        for li in page.split("<li>")[1:]:
            t = re.search(r'<span class="titulo"><a href="([^"]+)">(.*?)</a>', li, re.S)
            if not t:
                continue
            d = re.search(r'<span class="data">(.*?)</span>', li, re.S)
            tag = re.search(r'<span class="tag"[^>]*><a[^>]*>(.*?)</a>', li, re.S)
            items.append({"path": t.group(1), "title": clean(t.group(2)), "date": d.group(1) if d else "",
                          "tag": clean(tag.group(1)).lstrip("# ").strip() if tag else ""})
        nxt = re.search(r"""class="setas pagSeguinte"><a href=['"]([^'"]+)['"]""", page)
        if not nxt:
            break
        url = CM_BASE + nxt.group(1)

    out, fetched, seen = [], 0, set()
    today = NOW.date()
    for it in items:
        if it["path"] in seen:
            continue
        seen.add(it["path"])
        ft = _fold(it["title"])
        if ft in known or _fold(it["title"].split("|")[0]) in known or "newsletter" in ft:
            continue
        parsed = _cm_dates(it["date"])
        if not parsed:  # permanent collections carry no date
            continue
        dates, is_run = parsed
        first, last = dates[0], dates[-1]
        if not _in_window(first, last):
            continue
        # months-long training courses / campaigns are not agenda events
        if is_run and (last - first).days > 60 and re.search(r"forma|curso", _fold(it["tag"])):
            continue
        if fetched >= CM_MAX_EVENT_PAGES:
            break
        page_url = CM_BASE + it["path"]
        page = fetch(page_url)
        fetched += 1
        venue = clean((re.search(r'<span class="descricaoDetalheNoticia">(.*?)</span>', page, re.S) or re.search(r"()", "")).group(1))
        img = re.search(r'<div class="divImgDetalheNoticia">\s*<img src="([^"]+)"', page)
        body = clean((re.search(r'<div class="textoDetalheNoticia">(.*?)</div>\s*</div>', page, re.S) or re.search(r"()", "")).group(1))
        base = {
            "title": it["title"],
            "venue": venue or CITY,
            "city": CITY,
            "region": "Porto",
            "postal": _postal(body) or "4400",
            "url": page_url,
            "image": (CM_BASE + img.group(1) if img.group(1).startswith("/") else img.group(1)) if img else None,
            "price": _price(body),
            "source": CM_SOURCE,
            "source_category": it["tag"],
            "type": "",
            "times": [],
        }
        if is_run:
            out.append(base | {"start": first.isoformat(), "end": last.isoformat()})
        else:
            out += [base | {"start": d.isoformat(), "end": None} for d in dates
                    if today <= d <= today + dt.timedelta(days=HORIZON_DAYS)]
    return out
