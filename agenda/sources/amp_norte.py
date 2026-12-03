"""Municipal agendas north of Porto: Matosinhos, Maia, Valongo, Santo Tirso, Trofa — and Gondomar via iPorto.

matosinhos / maia / valongo / santo_tirso
    The four câmaras run the same CMS (widgets "events_list" / "event_detail", pages "/evento/<slug>").
    The list is server-rendered, newest start first, paginated with ?events_list_<id>_page=N; each item has
    the dates ("26 a 30 Dez", "08 a 10 Jan '27", "2026/11/28 a 2026/12/31"), the title and sometimes the
    place and categories. Pages are walked until the starts fall LOOKBACK days behind today (so exhibitions
    that opened weeks ago are still seen), then every event that is still on gets its own page fetched:
    the add-to-calendar block (<var class="atc_date_start">) has the year and the hour, and the "Horário",
    "Local" and "Categorias" fields fill in the rest. Matosinhos publishes ~25 events a week, so its list is
    only walked down to today and the "a decorrer" widget of /municipio/agenda supplies the running ones.
    No JSON-LD, no feed with dates, no API.

trofa
    mun-trofa.pt/agenda: server-rendered, soonest first, one item per session (a play on 3 nights = 3 items),
    "?page=N". The date is in the item; hour and place are the first line of the excerpt ("21h00 | Place").

gondomar / iporto
    cm-gondomar.pt (WordPress) has no agenda: only news posts, no event type, no dates. Its events reach
    iPorto (iporto.amp.pt), the Área Metropolitana do Porto's cultural agenda, which has a county filter
    (?s=&county=gondomar, then admin-ajax.php?action=more_search_events, allowed by robots.txt). The WP REST
    "event" type there carries no dates, so the server-rendered cards are parsed. iporto() reads the same
    filter for the other five towns: it overlaps the municipal feeds (the aggregator merges doubles) but
    adds what promoters publish only there (shopping-centre shows, Quinta da Caverneira, ...).
    iporto.amp.pt serves an incomplete certificate chain (leaf only), so the missing public intermediate
    (GoGetSSL RSA DV SSL CA 2, signed by Sectigo's root) is added to a normal verifying SSL context.

"postal" is the town's postal prefix (Matosinhos 4450, Maia 4470, Valongo 4440, Gondomar 4420 → Grande
Porto; Santo Tirso 4780, Trofa 4785 → distrito), or Porto's when an event of these agendas is in the city.
"""
from __future__ import annotations

import datetime as dt
import html
import re
import ssl
import time
import unicodedata
import urllib.request

from .common import NOW, UA, clean, fetch

HORIZON_DAYS = 120
MAX_DETAIL = 110  # event pages fetched at most per feed

MONTHS = {"jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "mai": 5, "may": 5, "jun": 6,
          "jul": 7, "ago": 8, "aug": 8, "set": 9, "sep": 9, "out": 10, "oct": 10, "nov": 11, "dez": 12, "dec": 12}

TOWNS = {  # county -> (city, postal prefix)
    "matosinhos": ("Matosinhos", "4450"), "maia": ("Maia", "4470"), "valongo": ("Valongo", "4440"),
    "gondomar": ("Gondomar", "4420"), "santo-tirso": ("Santo Tirso", "4780"), "trofa": ("Trofa", "4785"),
}
PLACES = [  # parishes / places whose own postal prefix is more precise than the town's
    (r"ermesinde", "4445"), (r"alfena", "4445"), (r"sobrado|campo\b", "4440"), (r"rio tinto", "4435"),
    (r"fanzeres|baguim|s[aã]o pedro da cova", "4510"), (r"le[cç]a da palmeira|perafita|lavra|santa cruz do bispo", "4450"),
    (r"senhora da hora|cust[oó]ias|guif[oõ]es", "4460"), (r"s[aã]o mamede de infesta|le[cç]a do balio", "4465"),
    (r"exponor", "4450"), (r"castelo da maia|moreira|nogueira|[aá]guas santas|pedrou[cç]os|vermoim", "4470"),
]
IN_PORTO = re.compile(r"casa da m[uú]sica|coliseu|rivoli|campo alegre|s[aã]o jo[aã]o|serralves|\bporto\s*$|, porto\b", re.I)


def deaccent(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def _place(venue: str, county: str) -> dict:
    city, postal = TOWNS[county]
    v = venue or ""
    if IN_PORTO.search(v):
        return {"city": "Porto", "postal": "4000"}
    for pat, cp in PLACES:
        if re.search(pat, v, re.I):
            return {"city": city, "postal": cp}
    return {"city": city, "postal": postal}


# ----------------------------------------------------------------------------- dates & times

def _near_year(month: int, day: int) -> dt.date | None:
    """Date with this day/month closest to today (lists without a year)."""
    today, best = NOW.date(), None
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            d = dt.date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - today).days) < abs((best - today).days):
            best = d
    return best


def parse_dates(text: str) -> tuple[list[dt.date], bool]:
    """'26 a 30 Dez' / '08 a 10 Jan '27' / '03 e 2026/12/04' / '2026/11/28 a 2026/12/31' / '4 Jul - 5 Dez 2026'
    -> (dates in order, is_range). A list ('03 e 04') gives every day; a range gives [first, last]."""
    t = deaccent(text)
    t = re.sub(r"(\d{4})/(\d{1,2})/(\d{1,2})", lambda m: f" {m[3]} m{int(m[2])} y{m[1]} ", t)
    t = re.sub(r"\b(\d{1,2})\.(\d{1,2})\.(\d{2})\b", lambda m: f" {m[1]} m{int(m[2])} y20{m[3]} ", t)
    t = re.sub(r"'(\d{2})\b", r" y20\1 ", t)
    parts: list[dict] = []
    is_range = False
    for tok in re.findall(r"y\d{4}|m\d{1,2}\b|\d{4}|\d{1,2}|[a-z]+|[-–]", t):
        if tok.startswith("y") or (tok.isdigit() and len(tok) == 4):
            if parts:
                parts[-1].setdefault("y", int(tok.lstrip("y")))
        elif re.fullmatch(r"m\d{1,2}", tok):
            if parts:
                parts[-1].setdefault("m", int(tok[1:]))
        elif tok.isdigit():
            parts.append({"d": int(tok)})
        elif tok[:3] in MONTHS and len(tok) >= 3:
            if parts:
                parts[-1].setdefault("m", MONTHS[tok[:3]])
        elif tok in ("a", "ate", "-", "–"):
            is_range = True
    # a later part's month/year applies to the earlier ones ("26 a 30 Dez", "02 a 2026/12/31")
    m = y = None
    for p in reversed(parts):
        m = p.get("m") or m
        y = p.get("y") or y
        p.setdefault("m", m)
        if "y" not in p and y:
            p["y"] = y
    out: list[dt.date] = []
    for p in parts:
        if not p.get("m"):
            continue
        try:
            out.append(dt.date(p["y"], p["m"], p["d"]) if p.get("y") else _near_year(p["m"], p["d"]))
        except (ValueError, TypeError):
            continue
    out = [d for d in out if d]
    # '12 Out a 07 Dez 2026' -> Oct of the same year; '28 Nov a 10 Jan' (no year) -> Nov of the year before
    for i in range(len(out) - 1, 0, -1):
        if out[i - 1] > out[i]:
            try:
                out[i - 1] = out[i - 1].replace(year=out[i].year if out[i - 1].month <= out[i].month else out[i].year - 1)
            except ValueError:
                pass
    if is_range and len(out) >= 2:
        return [out[0], out[-1]], True
    return sorted(set(out)), False


def parse_times(text: str) -> list[str]:
    """'21h30', '16h00 e 21h30', '21:00', '17:00 | 21:30' -> ['HH:MM', ...]; opening hours ('09:00-17:30') ignored."""
    t = deaccent(text or "")
    t = re.sub(r"\d{1,2}[:h]\d{2}\s*[-–/]\s*\d{1,2}[:h]\d{2}", " ", t)  # ranges = opening hours
    out = []
    for h, mm in re.findall(r"(?<![\d/])(\d{1,2})\s*(?:h|:)\s*(\d{2})?(?![\d/])", t):
        h = int(h)
        if 7 <= h <= 23 or h == 0:
            v = f"{h:02d}:{mm or '00'}"
            if v not in out and v != "00:00":
                out.append(v)
    return out[:4]


WEEKDAYS = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}


def weekday_times(text: str) -> dict[int, list[str]]:
    """'Sexta e sábado - 21h30 Domingo – 16h00' -> {4: ['21:30'], 5: ['21:30'], 6: ['16:00']};
    'Terça a sábado, 10h00' -> Tue..Sat 10:00. Empty when the text names no weekday."""
    out: dict[int, list[str]] = {}
    pending: list[int] = []
    span = False
    for tok in re.findall(r"[a-z]+|\d{1,2}\s*[h:]\s*\d{0,2}", deaccent(text or "")):
        if tok in WEEKDAYS:
            wd = WEEKDAYS[tok]
            if span and pending:
                pending += [(pending[-1] + k) % 7 for k in range(1, (wd - pending[-1]) % 7 + 1)]
            else:
                if pending and pending[-1] in out:  # a new group after "... 21h30"
                    pending = []
                pending.append(wd)
            span = False
        elif tok in ("a", "ate"):
            span = True
        elif tok[0].isdigit() and pending:
            for t in parse_times(tok):
                for wd in pending:
                    if t not in out.setdefault(wd, []):
                        out[wd].append(t)
    return out


def _sessions(dates: list[dt.date], is_range: bool, times: list[str], short_run_days: int = 3,
              by_weekday: dict[int, list[str]] | None = None) -> list[tuple[str, str | None, list[str]]]:
    """(start, end, times) dicts' worth: one per day for a list of days or a short range with a known hour;
    one start+end run otherwise."""
    if not dates:
        return []
    if is_range and len(dates) == 2 and dates[0] != dates[1]:
        a, b = dates
        one_time = len(times) == 1 or (by_weekday and all(by_weekday.get((a + dt.timedelta(days=i)).weekday())
                                                           for i in range((b - a).days + 1)))
        if one_time and (b - a).days < short_run_days:  # "3 - 4 Dez | 21:30": a session each night
            dates = [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]
        else:
            return [(a.isoformat(), b.isoformat(), [])]
    out = []
    for d in dates:
        tms = (by_weekday or {}).get(d.weekday()) or ([] if by_weekday else list(times))
        start = f"{d.isoformat()}T{tms[0]}" if tms else d.isoformat()
        out.append((start, None, tms))
    return out


def _in_window(start: str, end: str | None) -> bool:
    today = NOW.date()
    s = dt.date.fromisoformat(start[:10])
    e = dt.date.fromisoformat(end[:10]) if end else s
    return e >= today and s <= today + dt.timedelta(days=HORIZON_DAYS)


def _price(text: str) -> str | None:
    t = clean(text)
    if re.search(r"entrada (livre|gratuita)|gratuit|gr[aá]tis|acesso livre", t, re.I):
        return "Entrada livre"
    vals = []
    for sentence in re.split(r"(?<=[.!?])\s|\n", t):
        if re.search(r"pre[cç]o|bilhete|ingresso|entrada|inteiro", sentence, re.I):
            vals += [float(v.replace(",", ".")) for v in re.findall(r"(\d+(?:[.,]\d{1,2})?)\s*€", sentence)]
    if not vals:
        return None
    fmt = lambda v: f"{v:g}€".replace(".", ",")
    lo, hi = min(vals), max(vals)
    return fmt(lo) if lo == hi else f"{fmt(lo)} – {fmt(hi)}"


VENUE_IN_TEXT = re.compile(
    r"((?:Grande |Pequeno )?(?:Audit[oó]rio|Biblioteca|Centro Cultural|Centro de Arte|Casa da Cultura|F[oó]rum|Teatro|Museu|"
    r"Pal[aá]cio|Galeria|Mosteiro|Igreja|Pra[cç]a|Parque|Pavilh[aã]o|Cine-?Teatro|Quinta|F[aá]brica|Oficina|Espa[cç]o)"
    r"(?:\s+(?:[A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wÀ-ÿ'’.-]*|d[aeo]s?|de|e|“[^”]{2,40}”|\"[^\"]{2,40}\")){1,7})")


def _venue_from_text(text: str) -> str:
    m = VENUE_IN_TEXT.search(clean(text)[:600])
    return re.sub(r"\s+(?:d[aeo]s?|de|e)$", "", m.group(1)).strip() if m else ""


# ----------------------------------------------------------------------------- the shared municipal CMS

def _field(block: str, name: str) -> str:
    m = re.search(r'<div class="%s widget_field[^"]*">(.*?)(?=<div class="[a-z_]+ widget_field|<div class="addtocalendar|'
                  r'<div class="google_map|<div class="galleria|</li>|$)' % name, block, re.S)
    if not m:
        return ""
    return clean(re.sub(r'<div class="widget_label">.*?</div>', " ", m.group(1), flags=re.S))


def _list_items(page: str, base: str) -> list[dict]:
    out = []
    for li in re.split(r'<li class="[^"]*\bpos_\d+', page)[1:]:
        li = li.split("</li>")[0]
        h = re.search(r'class="linl_overlay" href="([^"]+)"', li)
        if not h or "/evento" not in h.group(1):
            continue
        title = re.search(r'<h2 class="linl_hidden">(.*?)</h2>', li, re.S)
        img = re.search(r'<img[^>]+src="([^"]+)"', li)
        dates, is_range = parse_dates(_field(li, "dates"))
        url = h.group(1) if h.group(1).startswith("http") else base + h.group(1)
        out.append({"url": url, "title": clean(title.group(1)) if title else "", "dates": dates, "range": is_range,
                    "venue": _field(li, "location"), "cats": _field(li, "categories"),
                    "image": (img.group(1) if img.group(1).startswith("http") else base + img.group(1)) if img else None})
    return out


def _cats(text: str) -> str:
    """'Agenda | Geral Eventos | Desporto Constantino Nery | Arquivo' -> 'Desporto'; 'Cultura Homepage | ...' -> 'Cultura'."""
    labels = re.findall(r"Eventos \| ([^|]+?)(?=\s+(?:Agenda|Eventos|Constantino|Outros|Homepage)\b|$)", text)
    if labels:
        return ", ".join(dict.fromkeys(l.strip() for l in labels))
    words = [w for w in re.split(r"\s+(?=[A-ZÁÉÍÓÚ])", re.sub(r"\s*\|.*", "", text)) if w and w not in ("Homepage", "Agenda")]
    return ", ".join(dict.fromkeys(words))[:60]


def _detail(page: str) -> dict:
    i = page.find('class="widget event_detail"')
    block = page[i:] if i >= 0 else page
    j = block.find("related_events_list")
    block = block[:j] if j > 0 else block[:60000]
    atc = dict(re.findall(r'<var class="atc_([a-z_]+)[^"]*">(.*?)</var>', block, re.S))
    text = " ".join(_field(block, f) for f in ("summary", "text", "additional_info"))
    return {"dates_text": _field(block, "dates"), "schedule": _field(block, "schedule"), "location": _field(block, "location"),
            "cats": _field(block, "categories"), "atc_start": atc.get("date_start", ""), "atc_end": atc.get("date_end", ""),
            "atc_location": clean(atc.get("location")), "text": text}


# news-like items the câmaras file as events: calls for entries, results, the monthly/quarterly agenda itself
NOT_AN_EVENT = re.compile(r"candidatura|inscricoes abertas|orcamento participativo|projeto vencedor|^agenda\b|"
                          r"^programacao (cultural|mensal)|^balanco|^resultados")


def _municipal(base: str, list_path: str, widget: int, county: str, source: str, *,
               lookback_days: int, max_pages: int, extra_lists: tuple[str, ...] = ()) -> list[dict]:
    today = NOW.date()
    items: dict[str, dict] = {}
    for n in range(1, max_pages + 1):
        page = fetch(f"{base}{list_path}" + (f"?events_list_{widget}_page={n}" if n > 1 else ""))
        got = _list_items(page, base)
        if not got:
            break
        for it in got:
            items.setdefault(it["url"], it)
        starts = [it["dates"][0] for it in got if it["dates"]]
        if starts and min(starts) < today - dt.timedelta(days=lookback_days):
            break
    for path in extra_lists:  # e.g. Matosinhos' "a decorrer" widget (running exhibitions, with years)
        for it in _list_items(fetch(base + path), base):
            items.setdefault(it["url"], it)

    def still_on(it):
        if not it["dates"]:
            return True  # unknown: let the detail page decide
        return it["dates"][-1] >= today and it["dates"][0] <= today + dt.timedelta(days=HORIZON_DAYS)

    out = []
    for k, it in enumerate(x for x in items.values() if still_on(x)):
        d = _detail(fetch(it["url"])) if k < MAX_DETAIL else {}
        dates, is_range = parse_dates(d.get("dates_text", "")) if d.get("dates_text") else ([], False)
        if not dates:
            dates, is_range = it["dates"], it["range"]
        atc_s = re.match(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})", d.get("atc_start", ""))
        atc_e = re.match(r"(\d{4}-\d{2}-\d{2})", d.get("atc_end", ""))
        if atc_s and dates and dates[0].isoformat() != atc_s.group(1):  # list/day field without the right year
            a = dt.date.fromisoformat(atc_s.group(1))
            if (a.month, a.day) == (dates[0].month, dates[0].day):
                shift = a.year - dates[0].year
                dates = [x.replace(year=x.year + shift) for x in dates]
        if not dates and atc_s:
            a = dt.date.fromisoformat(atc_s.group(1))
            b = dt.date.fromisoformat(atc_e.group(1)) if atc_e else a
            dates, is_range = ([a, b], True) if b > a else ([a], False)
        times = parse_times(d.get("schedule", ""))
        if not times and atc_s and atc_s.group(2) != "00:00":
            times = [atc_s.group(2)]
        if not times and county == "santo-tirso":  # no hour field there: "no dia 19 de dezembro, às 15h30"
            m = re.search(r"\b[àa]s\s+(\d{1,2}h\d{0,2})", d.get("text", ""))
            times = parse_times(m.group(1)) if m else []
        venue = (d.get("location") or it["venue"] or
                 (d.get("atc_location") if d.get("atc_location") not in ("", "Evento") else "") or
                 _venue_from_text(d.get("text", "")))
        title = it["title"]
        cats = _cats(d.get("cats") or it["cats"])
        price = _price(d.get("text", "") + " " + d.get("schedule", ""))
        if NOT_AN_EVENT.search(deaccent(title)):
            continue
        for start, end, tms in _sessions(dates, is_range, times, by_weekday=weekday_times(d.get("schedule", ""))):
            if not _in_window(start, end):
                continue
            out.append({
                "title": title, "start": start, "end": end, "times": tms,
                "venue": venue, "region": "Porto", **_place(venue, county),
                "url": it["url"], "image": it["image"], "price": price,
                "source": source, "source_category": cats, "type": "",
            })
    return out


def matosinhos() -> list[dict]:
    """cm-matosinhos.pt: the whole municipal programme (Constantino Nery, libraries, museums, markets, sport)."""
    return _municipal("https://www.cm-matosinhos.pt", "/servicos/comunicacao-e-imagem/eventos", 37, "matosinhos",
                      "Agenda Matosinhos", lookback_days=1, max_pages=10, extra_lists=("/municipio/agenda",))


def maia() -> list[dict]:
    """cm-maia.pt 'Todos os eventos' (Fórum da Maia, Biblioteca, Quinta da Caverneira, ...)."""
    return _municipal("https://www.cm-maia.pt", "/institucional/atualidade-e-participacao/agenda/todos-os-eventos", 54,
                      "maia", "Agenda Maia", lookback_days=100, max_pages=12)


def valongo() -> list[dict]:
    """cm-valongo.pt 'Eventos' (Fórum Cultural de Ermesinde, Auditório António Macedo, Oficina do Brinquedo, ...)."""
    return _municipal("https://www.cm-valongo.pt", "/descobrir/eventos", 43, "valongo", "Agenda Valongo",
                      lookback_days=100, max_pages=12)


def santo_tirso() -> list[dict]:
    """cm-stirso.pt 'Eventos' (Biblioteca, CAAC, Fábrica de Santo Thyrso, ...)."""
    return _municipal("https://www.cm-stirso.pt", "/conhecer/comunicacao/eventos", 3, "santo-tirso", "Agenda Santo Tirso",
                      lookback_days=120, max_pages=8)


# ----------------------------------------------------------------------------- Trofa

PLACE_WORD = re.compile(r"\b(casa|parques?|igreja|capela|centro|audit[oó]rio|biblioteca|pra[cç]a|museu|escola|pavilh[aã]o|"
                        r"esta[cç][aã]o|teatro|jardim|largo|concha|est[aá]dio|piscina|mercado|f[aá]brica|quinta|cine)\b", re.I)


def _trofa_venue(segments: list[str]) -> str:
    """'21h00 | Parques ... | Concha Acústica' -> 'Parques ...'; '15h00 | Inauguração' + next line 'Casa da Cultura'."""
    segs = [clean(x).strip(" .") for x in segments if clean(x).strip(" .")]
    return next((x for x in segs if PLACE_WORD.search(x)), "")


def trofa() -> list[dict]:
    base, out, seen = "https://mun-trofa.pt", [], set()
    for n in range(1, 11):
        page = fetch(f"{base}/agenda" + (f"?page={n}" if n > 1 else ""))
        arts = page.split('<article class="template-list-item')[1:]
        if not arts:
            break
        new = 0
        for a in arts:
            t = re.search(r'class="js-hover" href="([^"]+)"[^>]*>(.*?)</a>', a, re.S)
            d = re.search(r'class="item-date[^"]*">\s*(\d{2})/(\d{2})/(\d{4})', a)
            if not t or not d:
                continue
            url = base + t.group(1) if t.group(1).startswith("/") else t.group(1)
            if url in seen:
                continue
            seen.add(url)
            new += 1
            day = dt.date(int(d.group(3)), int(d.group(2)), int(d.group(1)))
            desc = re.search(r'class="item-description[^"]*">(.*?)</div>', a, re.S)
            desc = desc.group(1) if desc else ""
            # first lines: "Por Coletivo Aleatório\n21h00 | Parques Nossa Senhora das Dores ..."
            lines = html.unescape(re.sub(r"<[^>]+>", "\n", desc)).replace("\xa0", " ")
            head = re.search(r"^\s*(\d{1,2}\s*h\s*\d{0,2}[^|\n]*)\|([^\n]*)\n?\s*([^\n]*)", lines, re.M)
            times = parse_times(head.group(1)) if head else []
            venue = _trofa_venue([*head.group(2).split("|"), head.group(3)]) if head else ""
            cat = re.search(r'class="item-category"[^>]*>(.*?)</a>', a)
            img = re.search(r'<img src="([^"?]+)', a)
            start = f"{day.isoformat()}T{times[0]}" if times else day.isoformat()
            if not _in_window(start, None):
                continue
            out.append({
                "title": clean(t.group(2)), "start": start, "end": None, "times": times,
                "venue": venue, "region": "Porto", **_place(venue, "trofa"),
                "url": url, "image": base + img.group(1) if img else None, "price": _price(desc),
                "source": "Agenda Trofa", "source_category": clean(cat.group(1)) if cat else "", "type": "",
            })
        if not new or 'href="?page=%d"' % (n + 1) not in page:
            break
    return out


# ----------------------------------------------------------------------------- iPorto (AMP)

IPORTO = "https://iporto.amp.pt"
# iporto.amp.pt sends only its leaf certificate; this is the public intermediate it is issued by
# (http://crt.sectigo.com/GoGetSSLRSADVSSLCA2.crt, valid to 2035-08-19), chained to the Sectigo R46 root.
GOGETSSL_CA2 = """-----BEGIN CERTIFICATE-----
MIIGHjCCBAagAwIBAgIRAKmWRHPh0AHswhf4RLEmCdIwDQYJKoZIhvcNAQEMBQAw
XzELMAkGA1UEBhMCR0IxGDAWBgNVBAoTD1NlY3RpZ28gTGltaXRlZDE2MDQGA1UE
AxMtU2VjdGlnbyBQdWJsaWMgU2VydmVyIEF1dGhlbnRpY2F0aW9uIFJvb3QgUjQ2
MB4XDTI1MDgyMDAwMDAwMFoXDTM1MDgxOTIzNTk1OVowQzELMAkGA1UEBhMCTFYx
ETAPBgNVBAoTCEdvR2V0U1NMMSEwHwYDVQQDExhHb0dldFNTTCBSU0EgRFYgU1NM
IENBIDIwggGiMA0GCSqGSIb3DQEBAQUAA4IBjwAwggGKAoIBgQCiZUtexunY9sQY
LmkHHAcaTdLwW2T7S27OAsLp0RtUPtTBBF4hr+79A7AnBFcu00Ls8tDIzUF/OTgd
cDEes/KT3SCBPXbl5Q/9KSbePYsjtUm78fZbPOVcnyh8HSchFSr86jd37PmrrZFe
LFtz0wWVawet0LOmn/agivfFLu+5hzYM0E8HPIDGKFvBK/eO73pPFrskIxGKQ2kc
tvSb3INWm+xSt/41SujxKM6DFN8vh0pGmgJpzaILfbMYA/Pbal0AkLB8e4Hz3yqj
b8C9qJBsQzulJbGW/leNI2Wfp/2aAz5YOM7RW7Pwljo+DAkykaGeDDRAQqLmdLwP
qMO/rNucmIdQLABFTdfYbXboK4LsBnC/ZMYz16D6uJQ52fqAHThZ6Ccn1F1pSJ4t
0wr0N2KonE6SMRfPzPPnjU40Y3zBGKQHK3bM9ZGqbEMctzluLHcxHVz8E+txS4Ir
+8oAsj+cEFHU3sKvj/tRW/PUQCxSyLNR78orpkbzltOu2yp2u9UCAwEAAaOCAW8w
ggFrMB8GA1UdIwQYMBaAFFZzWGSV+ZIasBIqBGJ5oUAViCFJMB0GA1UdDgQWBBSi
OZTYJ7COCvjo6ho3fevC4XepjTAOBgNVHQ8BAf8EBAMCAYYwEgYDVR0TAQH/BAgw
BgEB/wIBADATBgNVHSUEDDAKBggrBgEFBQcDATATBgNVHSAEDDAKMAgGBmeBDAEC
ATBUBgNVHR8ETTBLMEmgR6BFhkNodHRwOi8vY3JsLnNlY3RpZ28uY29tL1NlY3Rp
Z29QdWJsaWNTZXJ2ZXJBdXRoZW50aWNhdGlvblJvb3RSNDYuY3JsMIGEBggrBgEF
BQcBAQR4MHYwTwYIKwYBBQUHMAKGQ2h0dHA6Ly9jcnQuc2VjdGlnby5jb20vU2Vj
dGlnb1B1YmxpY1NlcnZlckF1dGhlbnRpY2F0aW9uUm9vdFI0Ni5wN2MwIwYIKwYB
BQUHMAGGF2h0dHA6Ly9vY3NwLnNlY3RpZ28uY29tMA0GCSqGSIb3DQEBDAUAA4IC
AQA662//hIbvyr34YaNoZVUXu/CDIa5wOTk5hA6YtWEBTwJKyJ4YCYmBBIIRJIn1
hvYHDjbfFnxR/Ovpdt02yugT07H0AjMzK86g6RxikAhmoW0y03FgBFBRyQKy9Vle
vfXLxh+4zUQxzdpr4wGPGonhWiAeQME1p3jzEZT1/kHVSZi21PHKxRa2YTR8IO5w
dwOfbFgyLszDVm5gcWY8X/JUPZLCZq/q/wwIFci/i5A8iCBFEpU2wmSqdkIRgf8B
3PIZmvXkVIdMdupjg8NmM2JRiVBFaYgwwVivYSIukEk+mBlpuJhzN1ueqv56rty6
WfBT/3vz0bjVHUbJIBeIQM2xArTPsUlXyrm85MhZn9LkKE0tWhgDGs+RJsRW4KrH
K0cAPcz2jJKQNvyeC0zlO7qmuGzycMmhDE2r8KGtloNQkb8knmgTUWKhD057o46I
z6ICpIPAaYuyVSfTNgotH27msLomFpDf2tQ/fTh21UWFENR3GmasZZy7xl81sNsP
A8TQq9sI19Q87HmXoudqowrXHfAByqPO2oF9t9DhJArNjTQ2Nep1H28/bO30C8xI
eJgkM52eAQOKagE+ofCbt6ASZk6lUYXssIG5yK0Pd1+v5gk9XpfEpP1zkrMeeSHT
wesst8+Fsnezm88KNuiJcz2dLoSOj0Hhs5AjmdXyMFFFNQ==
-----END CERTIFICATE-----"""
_IPORTO_CTX = None


def _iporto_get(url: str) -> str:
    global _IPORTO_CTX
    if _IPORTO_CTX is None:
        _IPORTO_CTX = ssl.create_default_context()
        _IPORTO_CTX.load_verify_locations(cadata=GOGETSSL_CA2)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html",
                                               "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.5"})
    with urllib.request.urlopen(req, timeout=30, context=_IPORTO_CTX) as r:
        body = r.read().decode("utf-8", "replace")
    time.sleep(0.6)  # be polite
    return body


def _iporto_county(county: str, source: str, max_pages: int = 15) -> list[dict]:
    url, out, seen = f"{IPORTO}/?s=&county={county}", [], set()
    for _ in range(max_pages):
        page = _iporto_get(url)
        for card in page.split('class="iporto-card event-card')[1:]:
            link = re.search(r'href="([^"]+/eventos/[^"]+)"', card)
            if not link or link.group(1) in seen:
                continue
            seen.add(link.group(1))
            grab = lambda pat: (lambda m: m.group(1) if m else "")(re.search(pat, card, re.S))
            emphasis = clean(grab(r'class="card-emphasis"[^>]*>(.*?)</p>'))  # "3 - 4 Dez 2026 | Matosinhos"
            equip = clean(grab(r'class="card-equipment">(.*?)</p>'))         # "Fórum da Maia | 17:00 | 21:30"
            cat = clean(grab(r'class="card-supertitle"[^>]*>(.*?)</p>'))
            img = grab(r'data-src="([^"]+)"')
            when = emphasis.rsplit(" | ", 1)[0]
            venue, _, hours = equip.partition(" | ")
            dates, is_range = parse_dates(when)
            # a series with its days in the hours slot: "13 Jun, 19 Set, 12 Dez 17:00", "1, 5, 6, 8 Dez 11:00-13:00"
            listed, _ = parse_dates(re.sub(r"\d{1,2}:\d{2}(\s*[-–/]\s*\d{1,2}:\d{2})*", " ", hours))
            if listed and re.search(r"\d\s+[A-Za-zç]{3}", hours):
                dates, is_range = listed, False
            times = parse_times(hours)
            if venue.lower().startswith("vários"):
                venue = ""
            short = 3 if cat not in ("Exposições",) else 0
            for start, end, tms in _sessions(dates, is_range, times, short_run_days=short):
                if not _in_window(start, end):
                    continue
                out.append({
                    "title": clean(grab(r'<h2 class="card-title">(.*?)</h2>')), "start": start, "end": end, "times": tms,
                    "venue": venue, "region": "Porto", **_place(venue, county),
                    "url": link.group(1), "image": (IPORTO + img if img.startswith("/") else img) or None, "price": None,
                    "source": source, "source_category": cat, "type": "",
                })
        nxt = re.search(r'href="([^"]*admin-ajax\.php[^"]*more_search_events[^"]*)"', page)
        if not nxt:
            break
        url = clean(nxt.group(1))
    return out


def gondomar() -> list[dict]:
    """Gondomar has no agenda of its own online (news posts only): its events as published on iPorto."""
    return _iporto_county("gondomar", "iPorto (AMP)")


def iporto() -> list[dict]:
    """iPorto for the other five towns: overlaps the municipal feeds, adds promoters that only publish there."""
    out = []
    for county in ("matosinhos", "maia", "valongo", "trofa", "santo-tirso"):
        out += _iporto_county(county, "iPorto (AMP)")
    return out
