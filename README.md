# Livez

A link-in-bio for live comedy & theatre artists — every date and ticket link in one place.

**Live demo:** https://livez.art/

This is a static, dependency-free prototype (single `index.html`) demonstrating the core idea:

- **Multi-faceted artist** — standup, improv and theatre under one link, filterable.
- **Collaborative events** — a show shared by several artists from one source.
- **Follow → get notified** — fans follow and get pinged about the next date (mocked with `localStorage`).

## Local preview

Just open `index.html` in a browser. No build step.

## Files

- `index.html` — the prototype (inline CSS + JS, mock data).
- `og.html` / `og.png` — the Open Graph share card and its rendered image.
- `eventos/` — the Porto events agenda at https://livez.art/eventos/ (page and its `l10n/` copy). Its data comes from Supabase, Turnstile-gated (`captcha.js`).
- `agenda/` — the agenda's ingest (Python, stdlib only) that collects every event in Porto into Supabase; see `agenda/README.md`. Left out of the site by `_config.yml`, like `supabase/`.

## Deploy

Cloudflare Workers (static assets, Workers Builds from this repo): build command `bash scripts/build-site.sh`,
deploy command `npx wrangler deploy`, configured by `wrangler.jsonc` (assets from `dist/`).
The build copies only the public files (an explicit list in the script) into `dist/`, so `agenda/`,
`supabase/` and docs are never served. `_headers` sets
basic security headers. Visits are counted by Cloudflare Web Analytics (cookieless).

`worker/index.js` runs in front of the pages (plain files are served directly, see `run_worker_first`).
It writes into the HTML what search engines and link previews need before any script runs:

- the page in the visitor's language (`?lang=`, then `Accept-Language`, Portuguese by default), with
  canonical and `hreflang` links; the page scripts follow `<html data-server-lang>`;
- artist pages (`/<handle>`): name, bio, image and upcoming shows in the head tags and as schema.org
  data; an unknown handle is a real 404;
- `/eventos/`: head tags and a small sample of the week from `public.agenda_teaser()` (the full agenda
  stays behind Turnstile);
- `/` redirects to `/eventos/`; the artists' landing page is `/?artistas`;
- `/robots.txt` and `/sitemap.xml`; any host other than livez.art is `noindex`.

Try it locally with `bash scripts/build-site.sh && npx wrangler dev`.
