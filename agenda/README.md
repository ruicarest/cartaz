# Agenda Porto

Every event in Porto in one place: concerts, theatre, comedy, cinema, exhibitions and more. You can filter by date, category, area, free entry and family-friendly.

This folder is the ingest; the page itself is `../eventos/` (served at https://livez.art/eventos/).

- `ingest.py` collects events from every source, normalizes them, assigns categories and areas, merges duplicates, syncs them to Supabase and writes a local copy to `data/events.json` (not committed or published). It uses only the Python standard library.
- `sources/` holds one adapter per site; `common.py` documents the raw event format every adapter returns.
- `../eventos/index.html` is the static page. It reads the agenda from Supabase through `public.agenda_feed(p_token)`, which only answers a page that passed Cloudflare Turnstile (`../captcha.js`) and limits calls per IP. There is deliberately no public copy of the data. Its copy is in `../eventos/l10n/`.
- `data/` (not committed) holds the fetch cache `raw.json` and the refresh log.
- `supabase/schema.sql` holds the database: schema `agenda` in the Livez Supabase project (see below).

## Run

```bash
python3 ingest.py            # fetch every source (~4–5 min), cache raw data, sync, build data/events.json
python3 ingest.py --cached   # rebuild from data/raw.json without fetching (to tune categories/dedup)
(cd .. && python3 -m http.server 8779)  # then open http://localhost:8779/eventos/
```

## Where it is published

**https://livez.art/eventos/**, by GitHub Pages like the rest of this repo: pushing a change to `../eventos/` publishes it. Data changes need no push, because the page reads Supabase when it loads. This folder (and `supabase/`) is left out of the site by `../_config.yml`.

Until December 2026 this lived in its own repo, `ruicarest/agenda-porto`; its history was brought here with `git subtree`.

## Daily refresh

A launchd job runs `scripts/refresh.sh` every day at 06:30. If the Mac is asleep then, it runs on wake. The output goes to `data/refresh.log`. The plist points at this repo's path (`~/Projects/cartaz/agenda`).

```bash
cp scripts/local.agenda-porto.refresh.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.agenda-porto.refresh.plist   # install
launchctl kickstart gui/$(id -u)/local.agenda-porto.refresh                                 # run now
launchctl bootout gui/$(id -u)/local.agenda-porto.refresh                                   # uninstall
```

Sometimes a source breaks or comes back empty. When that happens it keeps its events from the last good fetch, and the sources report marks it `stale` with that fetch's `fetched_at`. Its events then age out as their dates pass. Files are written atomically, so the page never reads a half-written file.

## Sources

| Source | How |
|---|---|
| BOL (Porto district) | JSON-LD from the search page, plus each run's `/Sessoes` calendar for its real session days |
| Eventbrite, Bandsintown | JSON-LD |
| Ticketline (Porto district) | district search for candidate productions; each event page's sessions (microdata or the `calendar-data` JSON), **keeping only sessions whose own venue is in the Porto district** |
| Fever (Candlelight, Ballet of Lights, Auditório Francisco de Assis…) | show-type category pages → plan pages: JSON-LD plus the session picker's `starts_at_iso` for real session days |
| Super Bock Arena, Teatro Sá da Bandeira | WordPress The Events Calendar REST |
| Coliseu Porto Ageas | the site's public GraphQL |
| Cinema Trindade | headless WordPress REST (film sessions) |
| Teatro Municipal do Porto (Rivoli, Campo Alegre) | programme page plus event pages (sessions) |
| Teatro Nacional São João | schema.org microdata plus show pages plus BOL calendar |
| Casa da Música | agenda pages (`?paged=N`) plus filters by event type |
| Hard Club | the site's own XHR agenda endpoint |
| Serralves, Maus Hábitos, Batalha, agenda-porto.pt | Bondlayer repeater API (`sources/bondlayer.py`) |

| Gaia Cultura, Câmara de Gaia | municipal agenda HTML plus event pages (`sources/gaia.py`) |
| Matosinhos, Maia, Valongo, Santo Tirso, Trofa; iPorto (AMP agenda, also Gondomar) | municipal agenda HTML plus event pages (`sources/amp_norte.py`) |
| Póvoa de Varzim, Vila do Conde, Espinho, Santa Maria da Feira, S. João da Madeira, Oliveira de Azeméis, Arouca | WP REST, Bondlayer, BOL partner pages, JSON or HTML (`sources/amp_outer.py`) |
| Agenda Cultural Porto, Culturgest Porto | the site's "load more" endpoint with per-card schema.org Event; Culturgest homepage cards (`sources/extra_porto.py`) |
| The Last Seat (Ferro, Plano B and other comedy nights), Hot Five, DICE, MATO (bars' gigs and DJ nights) | /explore + event pages; Hot Five /shows/ with times from Fever; DICE venue pages' `__NEXT_DATA__`; MATO venue pages + schema.org Event (`sources/small_venues.py`) |
| Juntas de freguesia (Paranhos, Ramalde, Centro Histórico, Aldoar/Foz/Nevogilde, Lordelo/Massarelos, Senhora da Hora) | each junta site's agenda (`sources/juntas.py`); most list little |

Not used: Blueticket (queue-it waiting room), Viral Agenda (403), Shotgun (Vercel challenge), FNAC (403), festivais.pt (abandoned since 2024), Teatro dos Plebeus Avintenses (no programme on its site), Gondomar council (no agenda; covered via iPorto). Lisbon and other cities from the original source map are out of scope.

For development, `python3 ingest.py --only="Source A,Source B"` refetches only those sources and reuses the last fetch for the rest.

The agenda-porto.pt adapter skips venues that are read directly, to avoid duplicates.

## Database (Supabase)

The data lives in the Livez Supabase project (ref `lqwxqrntxlzytizjapzh`), in its own schema `agenda`: `events`, `event_links`, `venues`, `sources`, `categories`, `sync_runs`. The schema is **not** exposed through the API. Access goes through two functions:

- `public.agenda_feed(p_token)` (anon, with a Turnstile token; 120 calls an hour per IP): the current agenda as one JSON document, the same shape as `data/events.json`. The token-less `agenda_feed()` is internal.
- `public.agenda_sync(payload)` (service_role only): each ingest run writes everything in one transaction. Upcoming events that no source lists any more get `removed_at` instead of being deleted.

The ingest reads the service key from `~/.config/agenda-porto/supabase.env` (`SUPABASE_URL=…`, `SUPABASE_SERVICE_KEY=…`, chmod 600, never in the repo). Without that file it only writes `events.json`. `--no-sync` skips the write. To apply the schema, run `supabase/schema.sql` against the project; it is safe to run again.

## Rules that matter

- **"Today" means today.** A source that gives a start→end range gets expanded to its real session days wherever the data allows. Exhibitions and seasons without known days are listed separately as running ("a decorrer"). For a short window (today, tomorrow, a weekend) that list holds only exhibitions.
- **Area.** A postal code of 4000–4399 means the Porto municipality; otherwise coordinates decide (within 7 km of Aliados counts as Porto, within 22 km as Grande Porto). BOL's "Porto" locality means the district, so it is never trusted on its own. A ticketing site's venue name with no address is matched against what other sources know about the same venue (`place_venues`), which also builds the `venues` table.

- **Where.** Each venue gets coordinates: from its sources when they give them, otherwise from OpenStreetMap (`geocode.py`: Nominatim, one lookup per venue, answers kept in `data/geocode.json`; an answer must be in the venue's town and carry the venue's own words, and `MANUAL` in that file fixes what it gets wrong). A refresh looks up at most 40 new venues; `python3 geocode.py` does all of them. The feed sends each event's venue coordinates, and the page uses them for "Perto de mim" (the visitor's position stays in the browser) and for the map view (MapLibre GL with OpenFreeMap's tiles, loaded only when the map is opened). Events whose venue has no known place are left out of both, with a count.

## Languages

All of the page's copy is in `../eventos/l10n/pt.js` and `../eventos/l10n/en.js` (same keys; a key missing in English falls back to
Portuguese). Static text is marked with `data-i18n`, `data-i18n-html` or `data-i18n-attr`; dynamic text goes through
`t(key, vars)`. Plurals are `{one, other}` objects. Event data from the database (titles, venues, sources) is never
translated; category names are UI copy keyed by id (`cat.<id>`), with the database label as fallback.
The visitor picks the language in the footer; it is remembered under `livez.lang` (shared with livez.art), and `?lang=pt|en` sets it from a link.
