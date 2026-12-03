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
