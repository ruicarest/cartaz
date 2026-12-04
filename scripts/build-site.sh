#!/bin/bash
# Build the public site for Cloudflare (Workers static assets, see wrangler.jsonc): copy ONLY the files below
# into dist/. Anything not listed here (agenda/ ingest, supabase/, READMEs, og.html…) is never published.
# Workers Builds settings: build command `bash scripts/build-site.sh`, deploy command `npx wrangler deploy`.
#
# No 404.html in dist/: wrangler.jsonc's single-page-application mode serves index.html (HTTP 200) for any path
# that isn't a file, so artist pages like livez.art/miguel work (index.html reads the handle from the path).
# /studio is served from studio.html (html_handling).
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf dist && mkdir -p dist
cp index.html studio.html privacy.html admin.html captcha.js favicon.png logo-dark.png logo-white.png og.png _headers dist/
cp -R l10n dist/l10n
mkdir -p dist/eventos && cp eventos/index.html dist/eventos/ && cp -R eventos/l10n dist/eventos/l10n
# guard: the agenda data must never be published
if find dist -name 'events.json' | grep -q .; then echo "events.json found in dist/" >&2; exit 1; fi
echo "built dist/: $(find dist -type f | wc -l | tr -d ' ') files"
