#!/bin/bash
# Build the public site for Cloudflare Pages: copy ONLY the files below into dist/ (the Pages output
# directory). Anything not listed here (agenda/ ingest, supabase/, READMEs, og.html…) is never published.
# Cloudflare Pages settings: build command `bash scripts/build-site.sh`, output directory `dist`.
#
# There is deliberately no 404.html in dist/: Pages then serves index.html (HTTP 200) for any path that isn't
# a file, so artist pages like livez.art/miguel work with a real 200 (index.html reads the handle from the path).
# /studio is served from studio.html by Pages' clean URLs.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf dist && mkdir -p dist
cp index.html studio.html privacy.html admin.html captcha.js favicon.png logo-dark.png logo-white.png og.png _headers dist/
cp -R l10n dist/l10n
mkdir -p dist/eventos && cp eventos/index.html dist/eventos/ && cp -R eventos/l10n dist/eventos/l10n
# guard: the agenda data must never be published
if find dist -name 'events.json' | grep -q .; then echo "events.json found in dist/" >&2; exit 1; fi
echo "built dist/: $(find dist -type f | wc -l | tr -d ' ') files"
