"""Juntas de freguesia (parish councils) of Porto, plus neighbours, that publish a structured agenda.

Only parishes whose sites carry events with a real date field are scraped. Parishes that post events
only as free-text news (or on Facebook/Instagram) are skipped on purpose; see SKIPPED at the bottom.

paranhos()            jfparanhos-porto.pt — custom CMS, no listing page (/pt/agenda 404s). The home page's
                      "Próximos Eventos" carousel + each event page's "Outros Eventos" strip list the
                      upcoming events; the event page has the date ("05 Dez, 2026") in a badge and the
                      hour/venue/run only in the text ("às 17h00", "de 2 a 9 de dezembro").
ramalde()             jf-ramalde.pt — "iLink" municipal CMS (same as Centro Histórico). /eventos-79 lists
centro_historico()    uf-centrohistoricodoporto.pt   events newest first with date spans; each event page
                      carries an add-to-calendar block (atc_date_start/end, local time).
aldoar_foz_nevogilde() aldoarfoznevogilde.pt — WordPress + Elementor. /agenda/ "A não perder" loop grid has
                      Início / Fim / Horário / Local; the permalinks come from the REST CPT /wp/v2/agenda.
lordelo_massarelos()  uf-lordeloouromassarelos.pt  — same vendor CMS: the home page embeds a FullCalendar
senhora_da_hora()     jf-senhoradahora.pt            with an inline `events: [...]` array (tipo 'evento' |
                      'aviso'). Both are empty of events today, kept because they cost one request.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.error

from .common import NOW, clean, fetch

HORIZON_DAYS = 120
MONTHS = {m: i for i, m in enumerate(
    ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
     "agosto", "setembro", "outubro", "novembro", "dezembro"], 1)}
MON3 = {m[:3]: i for m, i in MONTHS.items()}  # jan fev mar abr mai jun jul ago set out nov dez

# Not leisure events: council meetings, public notices.
INSTITUTIONAL = re.compile(r"assembleia de freguesia|sess[aã]o (extra)?ordin|reuni[aã]o p[uú]blica|edital|"
                           r"vot[oa] antecipado|elei[cç][oõ]es", re.I)
VENUE_WORDS = (r"Jardim|Parque|Audit[oó]rio|Sal[aã]o|Largo|Pra[cç]a|Centro|Casa|Igreja|Biblioteca|Escola|"
               r"Forte|Mercado|Cooperativa|Pavilh[aã]o|Espa[cç]o|Quinta|Capela|Cine|Teatro|Museu|Campo")
VENUE_IN_TEXT = re.compile(rf"\b(?:no|na|nos|nas|em|o)\s+((?:{VENUE_WORDS})\b[^,.;:<()\n]{{2,60}})")
VENUE_NAMED = re.compile(rf"\b((?:{VENUE_WORDS})\s+(?:d[aeo]s?\s+)?[A-ZÁÉÍÓÚ][^,.;:<()\n]{{2,50}})")
DATE_SUFFIX = re.compile(r"\s*[|–-]\s*\d{1,2}\s+de\s+[a-zç]+$", re.I)  # "Death Café | 24 de setembro"
FREE = re.compile(r"entrada (livre|gratuita)|gratuit[oa]|acesso livre", re.I)


def _today() -> dt.date:
    return NOW.date()


def _in_window(start: dt.date, end: dt.date | None = None) -> bool:
    return (end or start) >= _today() and start <= _today() + dt.timedelta(days=HORIZON_DAYS)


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


def _hhmm(text: str) -> str | None:
    """First announced start hour in free text: 'às 17h00', 'pelas 15h30', 'a partir das 19h', '21:00'."""
    m = re.search(r"(?:[àa]s|pelas|partir das)\s+(\d{1,2})\s*(?:h|:)\s*(\d{2})?", text, re.I) \
        or re.search(r"\b(\d{1,2})h(\d{2})?\b", text) or re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2) or 0)
    return f"{hh:02d}:{mm:02d}" if 0 <= hh <= 23 and 0 <= mm <= 59 else None


def _venue_from_text(text: str) -> str:
    m = VENUE_IN_TEXT.search(text) or VENUE_NAMED.search(text)  # "no Jardim X" / "a Casa da Cultura de Y recebe"
    if not m:
        return ""
    words = []
    for w in m.group(1).split():  # keep "Casa da Cultura de Paranhos", stop at "recebe", "em", "pelas"...
        if words and not (w[:1].isupper() or w[:1].isdigit() or w.lower() in ("de", "da", "do", "das", "dos")):
            break
        words.append(w)
    while words and words[-1].lower() in ("de", "da", "do", "das", "dos"):
        words.pop()
    v = " ".join(words).strip(" -–")
    return v if len(v.split()) >= 2 else ""


def _raw(*, title, start: dt.date, end: dt.date | None = None, time: str | None = None, venue, url,
         image=None, price=None, source, category="", postal="", city="Porto") -> dict:
    run = end is not None and end > start
    return {
        "title": DATE_SUFFIX.sub("", clean(title)),
        "start": f"{start:%Y-%m-%d}T{time}" if time and not run else start.isoformat(),
        "end": end.isoformat() if run else None,
        "times": [time] if time and not run else [],
        "venue": venue,
        "city": city,
        "region": "Porto",
        "postal": postal,
        "url": url,
        "image": image,
        "price": price,
        "source": source,
        "source_category": category,
        "type": "",
    }


# --------------------------------------------------------------------------- Paranhos

PARANHOS = "https://jfparanhos-porto.pt"


def _paranhos_range(text: str, start: dt.date) -> dt.date | None:
    """'de 2 a 9 de dezembro' / 'de 28 de novembro a 3 de dezembro' -> end date."""
    m = re.search(r"\bde\s+(\d{1,2})(?:\s+de\s+([a-zç]+))?\s+a\s+(\d{1,2})\s+de\s+([a-zç]+)", text, re.I)
    if not m or m.group(4).lower() not in MONTHS:
        return None
    end = _near_year(MONTHS[m.group(4).lower()], int(m.group(3)), start)
    return end if end and end > start else None


def paranhos() -> list[dict]:
    home = fetch(PARANHOS + "/")
    slugs = list(dict.fromkeys(re.findall(r'href="(/pt/agenda/[^"#?]+)"', home)))
    seen, out = set(), []
    while slugs and len(seen) < 40:
        path = slugs.pop(0)
        if path in seen:
            continue
        seen.add(path)
        try:
            page = fetch(PARANHOS + path)
        except (urllib.error.URLError, TimeoutError):
            continue
        for more in re.findall(r'href="(/pt/agenda/[^"#?]+)"', page):  # "Outros Eventos"
            if more not in seen and more not in slugs:
                slugs.append(more)
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
        badge = re.search(r'thumb-info-type[^"]*">\s*(\d{1,2})\s+([A-Za-zç]{3})\w*,\s*(\d{4})', page)
        if not h1 or not badge or badge.group(2).lower()[:3] not in MON3:
            continue
        start = dt.date(int(badge.group(3)), MON3[badge.group(2).lower()[:3]], int(badge.group(1)))
        body = re.search(r'thumb-info-type.*?</div>(.*?)<section', page, re.S)
        text = clean(body.group(1)) if body else ""
        end = _paranhos_range(text, start)
        if not _in_window(start, end):
            continue
        title = clean(h1.group(1))
        venue = ""
        if "|" in title:  # "Fado à Porta | Casa da Cultura de Paranhos"
            left, right = (s.strip() for s in title.rsplit("|", 1))
            if re.match(VENUE_WORDS, right):
                title, venue = left, right
        venue = venue or _venue_from_text(text) or "Junta de Freguesia de Paranhos"
        img = re.search(r'href="(/files/[^"]+_1200x1200[^"]*)"', page) or re.search(r'<img src="(/files/[^"]+)"', page)
        out.append(_raw(
            title=title, start=start, end=end, time=None if end else _hhmm(text), venue=venue,
            url=PARANHOS + path, image=PARANHOS + img.group(1) if img else None,
            price="Entrada livre" if FREE.search(text) else None,
            source="Junta de Paranhos", postal="4200"))
    return out


# --------------------------------------------------------------------------- iLink CMS (Ramalde, Centro Histórico)

def _ilink_span(block: str) -> tuple[dt.date, dt.date] | None:
    """'<span class=dia>02</span> <span class='separador_dias'>a</span> <span class="dia">18</span>
    <span class="mes_curto">Out</span> <span class="ano">2023</span>' -> (2023-10-02, 2023-10-18)."""
    toks = re.findall(r"""class=["']?(dia|mes_curto|ano|separador_dias)["']?>([^<]*)<""", block)
    parts, cur = [], {}
    for kind, val in toks:
        if kind == "separador_dias":
            parts.append(cur)
            cur = {}
        else:
            cur[kind] = val.strip()
    parts.append(cur)
    year = next((p["ano"] for p in reversed(parts) if p.get("ano")), None)
    month = next((p["mes_curto"] for p in reversed(parts) if p.get("mes_curto")), None)
    if not year or not month:
        return None
    dates = []
    for p in parts:
        mon = MON3.get((p.get("mes_curto") or month).lower()[:3])
        try:
            dates.append(dt.date(int(p.get("ano") or year), mon, int(p["dia"])))
        except (KeyError, TypeError, ValueError):
            return None
    if len(dates) == 2 and dates[1] < dates[0]:  # '20 Dez a 05 Jan 2027'
        dates[0] = dates[0].replace(year=dates[0].year - 1)
    return dates[0], dates[-1]


def _ilink(base: str, list_path: str, source: str, default_venue: str, postal: str,
           max_pages: int = 3) -> list[dict]:
    candidates = []
    for n in range(1, max_pages + 1):
        url = base + list_path
        page = fetch(url)
        wid = re.search(r'id="events_list_(\d+)"', page)
        if n > 1 and not wid:
            break
        items = re.findall(r'<li class="cell pos_\d+.*?</li>', page, re.S)
        fresh = False
        for it in items:
            href = re.search(r'href="([^"]+)"', it)
            title = re.search(r'<h4 class="linl_hidden">(.*?)</h4>', it, re.S)
            dates = re.search(r'<div class="dates widget_field ">(.*?)</div></div>', it, re.S)
            span = _ilink_span(dates.group(1)) if dates else None
            if not (href and title and span):
                continue
            if span[1] >= _today() - dt.timedelta(days=60):
                fresh = True
            if _in_window(*span) and not INSTITUTIONAL.search(clean(title.group(1))):
                candidates.append((href.group(1).replace("&amp;", "&"), clean(title.group(1)), span))
        nxt = f"events_list_{wid.group(1)}_page={n + 1}" if wid else None
        if not fresh or not nxt or nxt not in page:  # list is newest-first: stop at old pages
            break
        list_path = list_path.split("?")[0] + "?" + nxt
    out = []
    for href, title, (d0, d1) in candidates[:40]:
        url = href if href.startswith("http") else base + href
        start, end, time, text, img = d0, d1 if d1 > d0 else None, None, "", None
        try:
            page = fetch(url)
        except (urllib.error.URLError, TimeoutError):
            page = ""
        a = re.search(r'atc_date_start">(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})', page)
        b = re.search(r'atc_date_end">(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})', page)
        if a and not end:
            hhmm = f"{a.group(2)}:{a.group(3)}"
            same = b and (b.group(1), b.group(2), b.group(3)) == a.groups()
            # editors who leave the hour blank get 00:00 or (UTC-shifted) 23:00 with end == start
            if a.group(1) == d0.isoformat() and hhmm != "00:00" and not (same and hhmm == "23:00"):
                time = hhmm
        body = re.search(r'<div class="text widget_field ">(.*?)<div class="writer_text_clear">', page, re.S)
        text = clean(body.group(1)) if body else ""
        if not time and not end:
            time = _hhmm(text)
        im = re.search(r'src="(/(?:thumbs|imgcrop)/[^"]+)"', page)
        out.append(_raw(title=title, start=start, end=end, time=time,
                        venue=_venue_from_text(text) or default_venue, url=url,
                        image=base + im.group(1) if im else None,
                        price="Entrada livre" if FREE.search(text) else None,
                        source=source, postal=postal))
    return out


def ramalde() -> list[dict]:
    return _ilink("https://www.jf-ramalde.pt", "/eventos-79", "Junta de Ramalde",
                  "Junta de Freguesia de Ramalde", "4100")


def centro_historico() -> list[dict]:
    return _ilink("https://www.uf-centrohistoricodoporto.pt", "/pages/570", "Junta do Centro Histórico",
                  "União de Freguesias do Centro Histórico do Porto", "4050")


# --------------------------------------------------------------------------- Aldoar, Foz do Douro e Nevogilde

AFN = "https://aldoarfoznevogilde.pt"


def _long_date(s: str) -> dt.date | None:
    m = re.match(r"(\d{1,2})\s+(?:de\s+)?([A-Za-zç]+)\s+(?:de\s+)?(\d{4})", s.strip())
    if not m or m.group(2).lower() not in MONTHS:
        return None
    return dt.date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))


def aldoar_foz_nevogilde() -> list[dict]:
    page = fetch(AFN + "/agenda/")
    upcoming = page.split("Eventos Passados")[0]  # second loop grid = past events
    items = re.split(r'(?=<div data-elementor-type="loop-item")', upcoming)[1:]
    rows = []
    for it in items:
        pid = re.search(r"e-loop-item-(\d+)", it)
        title = re.search(r'elementor-heading-title[^>]*>(.*?)</', it, re.S)
        fields = {clean(k).rstrip(":").lower(): clean(v) for k, v in
                  re.findall(r'elementor-icon-list-text"><b>(.*?)</b>(.*?)</span>', it, re.S)}
        start = _long_date(fields.get("início", ""))
        if not (pid and title and start):
            continue
        end = _long_date(fields.get("fim", ""))
        name = clean(title.group(1))
        if re.search(r"cancelad|adiad", name, re.I) or not _in_window(start, end):
            continue
        img = re.search(r'<img[^>]+src="([^"]+)"', it)
        rows.append((pid.group(1), name, start, end, fields, img.group(1) if img else None))
    links = {}
    if rows:
        try:
            ids = ",".join(r[0] for r in rows)
            for p in json.loads(fetch(f"{AFN}/wp-json/wp/v2/agenda?include={ids}&per_page=100&_fields=id,link",
                                      accept="application/json")):
                links[str(p["id"])] = p["link"]
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass
    out = []
    for pid, name, start, end, fields, img in rows:
        time = None
        hm = re.search(r"(\d{1,2})\s*[:h]\s*(\d{2})?", fields.get("horário", ""))
        if hm and not (end and end > start):
            time = f"{int(hm.group(1)):02d}:{int(hm.group(2) or 0):02d}"
        local = fields.get("local", "")
        out.append(_raw(title=name, start=start, end=end, time=time,
                        venue=local if local and "União das Freguesias" not in local
                        else "União das Freguesias de Aldoar, Foz do Douro e Nevogilde",
                        url=links.get(pid) or f"{AFN}/?p={pid}", image=img,
                        source="Junta de Aldoar, Foz e Nevogilde", category="Agenda", postal="4150"))
    return out


# --------------------------------------------------------------------------- FullCalendar sites (Lordelo, Sra. da Hora)

def _fullcalendar(base: str, source: str, default_venue: str, postal: str, city: str = "Porto") -> list[dict]:
    page = fetch(base + "/")
    block = re.search(r"events:\s*\[(.*?)\]\s*,\s*initialView", page, re.S)
    out = []
    for obj in re.findall(r"\{(.*?)\}", block.group(1) if block else "", re.S):
        kv = {}
        for k, v in re.findall(r"""(\w+):\s*('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""", obj):
            try:
                kv[k] = json.loads(v) if v.startswith('"') else v[1:-1]
            except ValueError:
                kv[k] = v[1:-1]
        if kv.get("tipo") != "evento" or INSTITUTIONAL.search(kv.get("title", "")):
            continue
        m0 = re.match(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}))?", kv.get("start", ""))
        if not m0:
            continue
        start = dt.date.fromisoformat(m0.group(1))
        m1 = re.match(r"(\d{4}-\d{2}-\d{2})", kv.get("end", ""))
        end = dt.date.fromisoformat(m1.group(1)) if m1 else None
        if end and not re.search(r"\d{2}:\d{2}", kv.get("end", "")):
            end -= dt.timedelta(days=1)  # FullCalendar all-day end is exclusive
        if not _in_window(start, end):
            continue
        time = m0.group(2) if m0.group(2) and m0.group(2) != "00:00" else None
        out.append(_raw(title=kv.get("title", ""), start=start, end=end, time=time, venue=default_venue,
                        url=kv.get("url_detalhe") or base + "/", source=source, postal=postal, city=city))
    return out


def lordelo_massarelos() -> list[dict]:
    return _fullcalendar("https://www.uf-lordeloouromassarelos.pt", "Junta de Lordelo do Ouro e Massarelos",
                         "União das Freguesias de Lordelo do Ouro e Massarelos", "4150")


def senhora_da_hora() -> list[dict]:
    return _fullcalendar("https://www.jf-senhoradahora.pt", "Junta da Senhora da Hora",
                         "Junta de Freguesia de Senhora da Hora", "4460", city="Matosinhos")


ALL = {
    "Junta de Paranhos": paranhos,
    "Junta de Ramalde": ramalde,
    "Junta do Centro Histórico": centro_historico,
    "Junta de Aldoar, Foz e Nevogilde": aldoar_foz_nevogilde,
    "Junta de Lordelo do Ouro e Massarelos": lordelo_massarelos,
    "Junta da Senhora da Hora": senhora_da_hora,
}

# Checked and skipped (2026-12): events only as free-text news posts or on social networks.
SKIPPED = {
    "Campanhã (campanha.net)": "Joomla news categories (cultura/desporto); dates only in article text",
    "Bonfim (jfbonfim.pt)": "WordPress 'Agenda Cultural' = ordinary posts in category 'eventos'; event date "
                            "only in free text (post date = publish date); many are sign-ups, not events",
    "Rio Tinto (riotinto.pt)": "JEvents calendar abandoned since Jan 2026; current events are Joomla articles",
    "Mafamude e Vilar do Paraíso (mafamudevilarparaiso.pt)": "site serves an empty page (3-URL sitemap)",
}
