"""Teatro Nacional São João (Teatro São João, Teatro Carlos Alberto, Mosteiro de São Bento da Vitória).

/pt/agenda/ lists every announced show (no month pagination; the "filter" AJAX only narrows
the same list) as schema.org/Event microdata: url, name, <time itemprop="startDate"
datetime=...> + a text range ("12 Nov — 13 Dez"), Place name, an `exibicao` label and
images under /imagens/eventos/.

Sessions, per show page (one request each, ~10 shows):
  1. `activeDays = [...]` (the datepicker's session days; a day repeats when it has 2 sessions);
  2. hours from the "texto-info" schedule ("qua+qui+sáb 19:00", "sex 21:00 dom 16:00",
     "qua+qui 15:00 (sessões escolas)"), school sessions skipped;
  3. when the show links to its BOL page (tnsj.bol.pt …/Sessoes), the BOL calendar for the
     month it opens on gives the exact public hours, which override (2) for that month.
The site's own per-day sessions AJAX returns nothing to plain GETs, so it is not used.
"""
from __future__ import annotations

import datetime as dt
import html
import re

from .common import NOW, clean, fetch

BASE = "https://www.tnsj.pt"
HORIZON_DAYS = 120

WEEKDAYS = {"seg": 0, "ter": 1, "qua": 2, "qui": 3, "sex": 4, "sáb": 5, "sab": 5, "dom": 6}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"], 1)}


def _weekly_hours(page: str) -> dict[int, list[str]]:
    """weekday -> public hours, from the free-text schedule ("qua+qui+sáb 19:00 sex 21:00")."""
    box = re.search(r'<div class="texto-info">(.*?)</div>', page, re.S)
    if not box:
        return {}
    out: dict[int, list[str]] = {}
    for para in re.findall(r"<p[^>]*>(.*?)</p>", box.group(1), re.S):
        text = clean(para).lower()
        # split each paragraph into "days time [(note)]" chunks
        for days, hh, note in re.findall(
                r"((?:(?:seg|ter|qua|qui|sex|s[áa]b|dom)\s*\+?\s*)+)\s*(\d{1,2}[:h]\d{2})\s*(\([^)]*\))?", text):
            if "escola" in (note or ""):
                continue
            hh = hh.replace("h", ":").zfill(5)
            for d in re.findall(r"seg|ter|qua|qui|sex|s[áa]b|dom", days):
                out.setdefault(WEEKDAYS[d], [])
                if hh not in out[WEEKDAYS[d]]:
                    out[WEEKDAYS[d]].append(hh)
    return out


def _bol_hours(url: str) -> tuple[tuple[int, int] | None, dict[dt.date, list[str]]]:
    """((year, month) shown, {date: [hours]}) from a BOL "…/Sessoes" calendar page."""
    page = fetch(url)
    ym = re.search(r'class="AnoSeleccionado"><span>(\d{4})', page)
    mm = re.search(r'class="MesSeleccionado">\s*([a-zç]{3})', page)
    if not (ym and mm and mm.group(1) in MONTHS):
        return None, {}
    year, month = int(ym.group(1)), MONTHS[mm.group(1)]
    out: dict[dt.date, list[str]] = {}
    for attrs, cell in re.findall(r"<td([^>]*)>(.*?)</td>", page, re.S):
        if "OutroMes" in attrs:
            continue
        day = re.search(r"<span>(\d{1,2})</span>", cell)
        hours = re.findall(r'class="hidden-xs[^"]*">\s*(\d{1,2}:\d{2})\s*<', cell)  # incl. "Esgotado"
        if day and hours:
            out[dt.date(year, month, int(day.group(1)))] = [h.zfill(5) for h in hours]
    return (year, month), out


def _price(page: str) -> str | None:
    text = clean(page[page.find("<h1"):page.find('class="relacionado"')]).lower()
    if "entrada gratuita" in text or "entrada livre" in text:
        return "Entrada livre" if "entrada livre" in text else "Gratuito"
    return None


def _image(li: str) -> str | None:
    srcset = re.search(r'data-srcset="([^"]+)"', li)
    if srcset:
        cands = [c.strip().split(" ")[0] for c in html.unescape(srcset.group(1)).split(",")]
        pick = next((c for c in cands if "/high_" in c), cands[-1] if cands else None)
        if pick:
            return BASE + pick if pick.startswith("/") else pick
    src = re.search(r'data-src="([^"]+)"', li)
    return (BASE + src.group(1)) if src and src.group(1).startswith("/") else (src.group(1) if src else None)


def tnsj() -> list[dict]:
    today, horizon = NOW.date(), NOW.date() + dt.timedelta(days=HORIZON_DAYS)
    page = fetch(f"{BASE}/pt/agenda/")
    out = []
    for li in re.findall(r'<li[^>]*itemtype="https://schema.org/Event"[^>]*>(.*?)</li>\s*(?=<li|</ul>)', page, re.S):
        href = re.search(r'itemprop="url" href="([^"]+)"', li)
        name = re.search(r'<span itemprop="name">(.*?)</span>', li, re.S)
        if not (href and name):
            continue
        url = BASE + href.group(1) if href.group(1).startswith("/") else href.group(1)
        start_attr = re.search(r'itemprop="startDate" datetime="(\d{4}-\d{2}-\d{2})', li)
        place = re.search(r'itemprop="location".*?itemprop="name">(.*?)</p>', li, re.S)
        label = re.search(r'class="exibicao"><p>(.*?)</p>', li, re.S)
        base = {
            "title": clean(name.group(1)), "end": None,
            "venue": clean(place.group(1)) if place else "Teatro Nacional São João",
            "city": "Porto", "region": "Porto", "url": url,
            "image": _image(li), "price": None,
            "source": "Teatro Nacional São João",
            "source_category": clean(label.group(1)).capitalize() if label else "",
            "type": "",
        }

        # date range from the listing (fallback when the show page has no session days)
        first = dt.date.fromisoformat(start_attr.group(1)) if start_attr else None
        last = first
        rng = re.search(r'<time[^>]*>(.*?)</time>', li, re.S)
        if first and rng:
            m = re.findall(r"(\d{1,2})\s*([A-Za-zç]{3})?", clean(rng.group(1)).lower())
            if m:
                d, mon = m[-1]
                month = MONTHS.get(mon, first.month)
                year = first.year + (1 if month < first.month else 0)
                try:
                    last = dt.date(year, month, int(d))
                except ValueError:
                    pass
        if last and last < today or first and first > horizon:
            continue

        try:
            ev = fetch(url)
        except Exception:
            ev = ""
        days = [dt.date.fromisoformat(d) for d in re.findall(
            r'"(\d{4}-\d{2}-\d{2})"', (re.search(r"activeDays\s*=\s*\[([^\]]*)\]", ev) or [None, ""])[1])]
        base["price"] = _price(ev) if ev else None
        weekly = _weekly_hours(ev) if ev else {}

        bol_month, bol = None, {}
        bol_link = re.search(r'href="(https://[a-z]+\.bol\.pt/Comprar/Bilhetes/[^"]+/Sessoes)"', ev)
        if bol_link and any(today <= d <= horizon for d in days):
            try:
                bol_month, bol = _bol_hours(html.unescape(bol_link.group(1)))
            except Exception:
                bol_month, bol = None, {}
        else:
            # single-session shows link straight to the BOL seat page, whose header has the time
            one = re.search(r'href="(https://[a-z]+\.bol\.pt/Comprar/Bilhetes/\d+/\d+/Sectores)"', ev)
            if one and len({d for d in days if today <= d <= horizon}) == 1:
                try:
                    head = clean(re.search(r'class="destaque-compra">(.*?)</div>', fetch(one.group(1)), re.S).group(1))
                    m = re.search(r"(\d{1,2}) ([a-zç]{3}) (\d{4}) \| (\d{1,2}:\d{2})", head.lower())
                    if m and m.group(2) in MONTHS:
                        d = dt.date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
                        bol_month, bol = (d.year, d.month), {d: [m.group(4).zfill(5)]}
                except Exception:
                    pass

        rows = []
        for d in sorted(set(days)):
            if not today <= d <= horizon:
                continue
            if bol_month == (d.year, d.month):
                # BOL lists the public sessions; a day missing there is school-only
                if d not in bol:
                    continue
                hours = bol[d]
            else:
                hours = weekly.get(d.weekday(), [])
            rows += [(d, h) for h in hours] or [(d, "")]
        if rows:
            for d, h in rows:
                out.append({**base, "start": f"{d:%Y-%m-%d}T{h}" if h else f"{d:%Y-%m-%d}"})
        elif not days and first and last:
            # no session list on the page: one dict for the whole run
            out.append({**base, "start": f"{max(first, today):%Y-%m-%d}",
                        "end": f"{last:%Y-%m-%d}" if last != first else None})
    return out
