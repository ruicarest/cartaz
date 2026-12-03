"""Hard Club (hardclubporto.com).

The /PT/agenda/ page is an empty shell: its grid is filled by jQuery from
  /include/ajax_functions.php?action=load-agenda&start=N&passo=M&langid=1
(the endpoint answers only with the X-Requested-With header the site's own JS sends).
Each item has slug, title, poster and time, but the date is the DAY NUMBER ONLY — no month, no year.
Details (price, text) come from action=loadevent, one call per event.

Month/year inference, best first:
  1. the server-rendered "agenda" nav (first ~3 events) shows "04 Dez";
  2. "<day> de <mês>" / "<day> <mês>" in the title or description;
  3. otherwise walk the (chronological) list and roll the month over whenever the day goes backwards,
     never earlier than the year in the slug suffix (".../<slug>-2027/").
Rule 3 cannot see a gap of more than a month between two consecutive events.
"""
from __future__ import annotations

import datetime as dt
import re
import time
import urllib.parse
import urllib.request

from .common import CTX, NOW, UA, clean, fetch

SITE = "https://www.hardclubporto.com"
AJAX = SITE + "/include/ajax_functions.php"
PASSO = 30
MAX_EVENTS = 40  # keeps the run at <= ~45 requests

MONTHS = {"jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "mai": 5, "may": 5, "jun": 6,
          "jul": 7, "ago": 8, "aug": 8, "set": 9, "sep": 9, "out": 10, "oct": 10, "nov": 11,
          "dez": 12, "dec": 12}
MONTH_RE = r"(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)[a-zç]*"


def _xhr(params: dict) -> str:
    req = urllib.request.Request(AJAX + "?" + urllib.parse.urlencode(params), headers={
        "User-Agent": UA, "Accept": "text/html, */*; q=0.01", "X-Requested-With": "XMLHttpRequest",
        "Referer": SITE + "/PT/agenda/", "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.5"})
    with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
        body = r.read().decode("utf-8", "replace")
    time.sleep(0.6)
    return body


def _list() -> list[dict]:
    items, start = [], 0
    while len(items) < MAX_EVENTS:
        chunk = _xhr({"action": "load-agenda", "start": start, "rand": "0.5", "langid": 1,
                      "passo": PASSO, "evento": ""})
        got = 0
        for li in re.findall(r'<li class="items[^"]*">(.*?)</li>', chunk, re.S):
            m = re.search(r'href="(/PT/evento/([^"/]+)/)"', li)
            day = re.search(r'<p class="data">\s*(\d{1,2})', li)
            if not m or not day:
                continue
            h3 = re.search(r"<h3>(.*?)</h3>", li, re.S)
            parts = [clean(x) for x in re.split(r'<p class="demi">', h3.group(1))] if h3 else []
            hour = re.search(r'<p class="local_hora">\s*(\d{1,2})H(\d{2})', li)
            img = re.search(r"background-image:url\(([^)]+)\)", li)
            items.append({
                "path": m.group(1), "slug": m.group(2), "day": int(day.group(1)),
                "time": f"{int(hour.group(1)):02d}:{hour.group(2)}" if hour else None,
                "title": parts[0] if parts else "", "subtitle": " ".join(p for p in parts[1:] if p),
                "image": urllib.parse.urljoin(SITE, img.group(1).strip("'\"")) if img else None,
            })
            got += 1
        if got < PASSO:
            break
        start += PASSO
    return items[:MAX_EVENTS]


def _nav_dates(page: str) -> dict[str, tuple[int, int]]:
    """slug -> (day, month) from the server-rendered agenda nav ("04 Dez")."""
    out = {}
    for d, mon, slug in re.findall(
            r'<p class="data">\s*(\d{1,2})\s+([A-Za-z]{3})[^<]*<span>.*?</p>\s*<a href="/PT/evento/([^"/]+)/"',
            page, re.S):
        if mon.lower()[:3] in MONTHS:
            out[slug] = (int(d), MONTHS[mon.lower()[:3]])
    return out


def hardclub() -> list[dict]:
    today = NOW.date()
    nav = _nav_dates(fetch(SITE + "/PT/agenda/"))
    events = _list()

    cur_y, cur_m, prev_day = today.year, today.month, 0
    out = []
    for e in events:
        detail = _xhr({"action": "loadevent", "langid": 1, "id": "#" + e["slug"],
                       "type": "load-agenda", "index": ""})
        price = re.search(r'<p class="preco"\s*>(.*?)</p>', detail, re.S)
        price = clean(price.group(1)) if price else ""
        text = clean(re.search(r'<div class="texto">(.*?)</div>', detail, re.S).group(1)) \
            if '<div class="texto">' in detail else ""

        d = e["day"]
        slug_year = re.search(r"-(20\d{2})$", e["slug"])
        slug_year = int(slug_year.group(1)) if slug_year else None
        month = None
        if e["slug"] in nav and nav[e["slug"]][0] == d:
            month = nav[e["slug"]][1]
        else:
            m = re.search(rf"\b0?{d}\s*(?:de\s+)?{MONTH_RE}\b", f"{e['title']} {e['subtitle']} {text}", re.I)
            if m:
                month = MONTHS[m.group(1).lower()]
        if month:
            # the list is chronological: an explicit month before the cursor means next year
            cur_y, cur_m = (cur_y + 1 if month < cur_m else cur_y), month
        elif d < prev_day:
            cur_y, cur_m = (cur_y + 1, 1) if cur_m == 12 else (cur_y, cur_m + 1)
        if slug_year and slug_year > cur_y:
            cur_y, cur_m = slug_year, 1
        prev_day = d
        try:
            day = dt.date(cur_y, cur_m, d)
        except ValueError:
            continue
        if day < today or (day - today).days > 120:
            continue

        sold_out = "sold out" in f"{e['subtitle']} {price}".lower() or "sold-out" in e["slug"]
        title = e["title"] if sold_out else " – ".join(x for x in (e["title"], e["subtitle"]) if x)
        if sold_out:
            price = "Esgotado" if not re.search(r"\d", price) else f"{price} (esgotado)"
        out.append({
            "title": title,
            "start": f"{day.isoformat()}T{e['time']}" if e["time"] else day.isoformat(),
            "end": None,
            "venue": "Hard Club",
            "city": "Porto",
            "region": "Porto",
            "url": SITE + e["path"],
            "image": e["image"],
            "price": price or None,
            "source": "Hard Club",
            "source_category": "",
            "type": "",
        })
    return out
