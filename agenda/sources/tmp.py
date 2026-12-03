"""Teatro Municipal do Porto (Rivoli + Campo Alegre).

The programme list (/pt/programa/) is server-rendered and grouped by month
(<article id="list-programaYYYY-MM">). Each grid item carries the venue, a date or
date range ("3 — 5", "8/10 — 8/5"), sometimes hours, title/subtitle, highlight chips
("Escolas e Famílias", "Medeia Filmes", ...) and an image. The list is used to decide
which events fall inside the window; each of those event pages is then fetched for
the full session list (date + hour per session) and the price.
The site has no genre label (Teatro/Dança/Música), so source_category = the chips.
"""
from __future__ import annotations

import datetime as dt
import re

from .common import NOW, clean, fetch

BASE = "https://www.teatromunicipaldoporto.pt"
HORIZON_DAYS = 120
MAX_PAGES = 55  # event pages fetched at most (plus the list itself)

MONTHS = {m: i for i, m in enumerate(
    ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
     "agosto", "setembro", "outubro", "novembro", "dezembro"], 1)}


def _venue(local: str) -> str:
    local = clean(local)
    if local in ("Rivoli", "Campo Alegre"):
        return local
    if not local or ("Rivoli" in local and "Campo Alegre" in local):
        return "Teatro Municipal do Porto"
    return local  # e.g. "Praça D. João I" (outdoor, in front of the Rivoli)


def _near_year(month: int, day: int, anchor: dt.date) -> dt.date | None:
    """The date with this day/month closest to the anchor (handles Dec→Jan rollovers)."""
    best = None
    for y in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            d = dt.date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - anchor).days) < abs((best - anchor).days):
            best = d
    return best


def _list_dates(block: str, anchor: dt.date) -> tuple[list[tuple[dt.date, str]], bool]:
    """(date, "HH:MM" or "") pairs from a list item's horarios block; bool = it's a range."""
    block = re.sub(r"<!--.*?-->", "", block, flags=re.S)
    out, is_range = [], "dia-sep" in block
    for item in block.split('<div class="horario-item">')[1:]:
        hora = re.search(r'<p class="hora">\s*(\d{1,2}:\d{2})', item)
        for dd in re.findall(r'<div class="dia_dia">\s*([^<]+?)\s*</div>', item):
            m = re.match(r"(\d{1,2})(?:/(\d{1,2}))?$", dd)
            if not m:
                continue
            day, month = int(m.group(1)), int(m.group(2) or anchor.month)
            d = _near_year(month, day, anchor)
            if d:
                out.append((d, hora.group(1) if hora else ""))
    return out, is_range


def _page_sessions(page: str) -> list[tuple[dt.date, str, str]]:
    """(date, "HH:MM", session label) for every session listed on an event page."""
    top = re.search(r'<div class="data_top">(.*?)</div>\s*</div>', page, re.S)
    words = clean(top.group(1)).lower().split() if top else []
    month = next((MONTHS[w] for w in words if w in MONTHS), None)
    year = next((int(w) for w in words if re.fullmatch(r"\d{4}", w)), None)
    anchor = dt.date(year, month, 15) if month and year else NOW.date()
    out = []
    box = page.split('<div class="horarios-box">', 1)
    if len(box) < 2:
        return out
    for item in box[1].split('<div class="horarios-wrap-item')[1:]:
        dm = re.search(r'<p class="data">\s*(\d{1,2})\.(\d{1,2})\s*</p>', item)
        if not dm:
            continue
        d = _near_year(int(dm.group(2)), int(dm.group(1)), anchor)
        hours = re.findall(r'<p\s+(?:title="([^"]*)"\s+)?class="hora[^"]*"[^>]*>\s*(\d{1,2}:\d{2})', item)
        if not hours:
            out.append((d, "", ""))
        for label, hh in hours:
            out.append((d, hh, clean(label)))
    return out


def _price(page: str) -> str | None:
    info = re.search(r'<div class="info-column-inner maisinfo">(.*?)</div>', page, re.S)
    if not info:
        return None
    text = clean(re.sub(r"<br\s*/?>", " ", info.group(1)))
    m = re.search(r"Preço\s*(.+?)(?=\s+(?:Duração|Classificação|M/\d|Lotação|Bilhetes)\b|$)", text, re.I)
    if not m:
        m = re.search(r"(entrada (?:livre|gratuita)[^.]*)", text, re.I)
    if not m:
        return None
    # "Gratuito mediante levantamento de bilhete no próprio dia…" -> "Gratuito"
    return re.split(r"\s+mediante\b|[,;(]", m.group(1))[0].strip()[:60] or None


def _fmt(d: dt.date, hh: str = "") -> str:
    return f"{d:%Y-%m-%d}T{hh.zfill(5)}" if hh else f"{d:%Y-%m-%d}"


def teatromunicipal() -> list[dict]:
    today, horizon = NOW.date(), NOW.date() + dt.timedelta(days=HORIZON_DAYS)
    page = fetch(f"{BASE}/pt/programa/")
    months = [(m.start(), dt.date(int(m.group(1)), int(m.group(2)), 1))
              for m in re.finditer(r'id="list-programa(\d{4})-(\d{2})"', page)]
    starts = [m.start() for m in re.finditer(r'<div class="grid-item[^"]*" id="p_', page)]
    out, fetched = [], 0
    for i, pos in enumerate(starts):
        item = page[pos: starts[i + 1] if i + 1 < len(starts) else len(page)]
        anchor = next((d for p, d in reversed(months) if p < pos), today.replace(day=1))
        link = re.search(r'<a href="(/pt/programa/[^"]+/)"><h2>(.*?)</h2>(?:<p class="subtitulo">(.*?)</p>)?', item, re.S)
        if not link:
            continue
        url = BASE + link.group(1)
        title, sub = clean(link.group(2)), clean(link.group(3))
        if sub:
            title = f"{title} / {sub}"
        hb = re.search(r'<div class="horarios_2023">(.*?)<a href=', item, re.S)
        dates, is_range = _list_dates(hb.group(1) if hb else "", anchor)
        if not dates or max(d for d, _ in dates) < today or min(d for d, _ in dates) > horizon:
            continue
        local = re.search(r'<span class="local-p">(.*?)</span>', item, re.S)
        img = re.search(r'data-src="([^"]*/imagens/eventos/[^"]+)"', item)
        chips = [clean(c) for c in re.findall(
            r'<p class="linka[^"]*"[^>]*>\s*<a[^>]*>(.*?)</a>', item, re.S)]
        base = {
            "title": title, "end": None,
            "venue": _venue(local.group(1) if local else ""),
            "city": "Porto", "region": "Porto", "url": url,
            "image": img.group(1) if img else None, "price": None,
            "source": "Teatro Municipal do Porto",
            "source_category": ", ".join(dict.fromkeys(c for c in chips if c)),
            "type": "",
        }

        sessions: list[tuple[dt.date, str, str]] = []
        if fetched < MAX_PAGES:
            try:
                ev = fetch(url)
                fetched += 1
                sessions = _page_sessions(ev)
                base["price"] = _price(ev)
                vloc = re.search(r'info-evento-column bilhetes.*?<span class="local-p">(.*?)</span>', ev, re.S)
                if vloc:
                    base["venue"] = _venue(vloc.group(1))
            except Exception:
                sessions = []
        if not sessions and not is_range:
            sessions = [(d, hh, "") for d, hh in dates]

        public = [s for s in sessions if s[2].lower() not in ("escolas", "escola")]
        if sessions and not public:
            continue  # school-only bookings, not open to the public
        rows = sorted({(d, hh) for d, hh, _ in public if today <= d <= horizon})
        if rows:
            for d, hh in rows:
                out.append({**base, "start": _fmt(d, hh)})
        elif is_range or not sessions:
            # a run with no individual sessions listed (exhibition, film run, installation)
            first, last = min(d for d, _ in dates), max(d for d, _ in dates)
            if last >= today and first <= horizon:
                out.append({**base, "start": _fmt(max(first, today)), "end": _fmt(last)})
    return out
