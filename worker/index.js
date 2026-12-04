// livez.art Worker: sits in front of the static site (dist/, see scripts/build-site.sh) and makes the HTML say
// what each page is before any JavaScript runs. Search engines and link previews (WhatsApp, Instagram…) read
// that HTML; most of them never run the page's scripts.
//
//   /                 → /eventos/ (livez.art opens the Porto agenda); /?artistas is the artists' landing page
//   /<handle>         artist page: the artist's name, bio, image and upcoming shows in the head; 404 if unknown;
//                     noindex and out of the sitemap when artists.hidden_from_search
//   /eventos/         agenda: language, head tags and a small sample of the week (public.agenda_teaser())
//   /eventos/<topic>  the agenda with one filter on (eventos/intents.js): hoje, fim-de-semana, concertos…
//                     each with its own title, description, heading and sample (public.agenda_teaser(view))
//   /privacy          language and head tags
//   /robots.txt, /sitemap.xml   generated here
//   anything else     the static file, or a real 404
//
// The page scripts still do everything they did; they just start from a page that is already right.
// If Supabase can't be reached the page is served as it is on disk: never an error because of the extras.
import { DICT, INTENTS, tr } from "./l10n.js";

const SITE = "https://livez.art";
const HOST = "livez.art";
const SUPABASE_URL = "https://lqwxqrntxlzytizjapzh.supabase.co";
// Public anon key, the same one the pages ship: reads are gated by Row-Level Security.
const SUPABASE_ANON = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Imxxd3hxcm50eGx6eXRpemphcHpoIiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODU3Mjg3NDQsImV4cCI6MjEwMTMwNDc0NH0.orqrk_8hksacqzGk5woBmt3C0gDy_Ya6yl-1E6REKtc";

const LOCALE = { pt: "pt-PT", en: "en-GB" };
const OG_LOCALE = { pt: "pt_PT", en: "en_GB" };
const TZ = "Europe/Lisbon";
const HANDLE_RE = /^[a-z0-9_-]{1,64}$/;
const SCHEMA_EVENT = { standup: "ComedyEvent", improv: "ComedyEvent", theatre: "TheaterEvent", music: "MusicEvent" };

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.hostname === "www." + HOST) return Response.redirect(SITE + url.pathname + url.search, 301);
    if (url.hostname === HOST && url.protocol === "http:") return Response.redirect(SITE + url.pathname + url.search, 301);
    if (request.method !== "GET" && request.method !== "HEAD") return env.ASSETS.fetch(request);

    const production = url.hostname === HOST;
    const path = url.pathname;
    let res;
    try {
      res = await route(request, env, ctx, url, path, production);
    } catch (err) {
      // never an error page because of the extras: the page as it is on disk
      console.error("worker error", path, err && err.stack || err);
      const last = path.split("/").filter(Boolean).pop() || "";
      const asset = last.includes(".") ? null : /^\/eventos\/?$/.test(path) ? "/eventos/" : /^\/(privacy|studio|admin)\/?$/.test(path) ? path.replace(/\/$/, "") : "/";
      res = await env.ASSETS.fetch(asset ? new Request(new URL(asset, url.origin)) : request);
    }
    // only livez.art is meant to be found: not the workers.dev address, not preview builds
    if (!production) { res = new Response(res.body, res); res.headers.set("X-Robots-Tag", "noindex, nofollow"); }
    return res;
  },
};

async function route(request, env, ctx, url, path, production) {
  if (path === "/robots.txt") return robots(production);
  if (path === "/sitemap.xml") return sitemap(ctx);

  if (path === "/" || path === "/index.html") {
    const u = url.searchParams.get("u");            // old links: /?u=handle
    if (u && HANDLE_RE.test(u.toLowerCase())) return Response.redirect(url.origin + "/" + u.toLowerCase(), 301);
    if (url.searchParams.has("artistas")) return landing(request, env, url);
    // livez.art opens the Porto agenda, the page search traffic should land on (index.html does the same in the
    // browser, for hosts without this Worker). The browser keeps the #hash (auth tokens).
    return Response.redirect(url.origin + "/eventos/" + url.search, 301);
  }
  if (path === "/eventos" || path === "/eventos/" || path === "/eventos/index.html") return agenda(request, env, ctx, url, null);
  const topic = path.match(/^\/eventos\/([a-z-]+)\/?$/);
  if (topic && INTENTS[topic[1]]) return agenda(request, env, ctx, url, topic[1]);
  if (path === "/privacy" || path === "/privacy.html" || path === "/privacy/") return privacy(request, env, url);
  if (/^\/(studio|admin)(\.html|\/)?$/.test(path)) return env.ASSETS.fetch(request);

  const segs = path.split("/").filter(Boolean);
  const last = segs[segs.length - 1] || "";
  if (last.includes(".")) return env.ASSETS.fetch(request);          // a file: served, or the asset layer's 404

  if (segs.length === 1) {
    let handle = "";
    try { handle = decodeURIComponent(last).toLowerCase(); } catch {}
    if (HANDLE_RE.test(handle)) return artistPage(request, env, ctx, url, handle);
  }
  return notFound(request, env, url);
}

// ------------------------------------------------------------------------------------------------ language

/** ?lang= first; then the browser's languages (any Portuguese → pt, otherwise en); no header (crawlers) → pt. */
function pickLang(request, url) {
  const q = url.searchParams.get("lang");
  if (q === "pt" || q === "en") return q;
  const al = request.headers.get("accept-language");
  if (!al) return "pt";
  return /(^|,)\s*pt\b/i.test(al) ? "pt" : "en";
}

/** The address of a page in one language: Portuguese is the plain address, English adds lang=en. */
const langUrl = (path, lang) => SITE + path + (lang === "en" ? (path.includes("?") ? "&" : "?") + "lang=en" : "");

const LANDING = "/?artistas";
const SITE_GRAPH = [
  { "@type": "Organization", "@id": SITE + "/#org", name: "Livez", url: SITE + "/", logo: SITE + "/favicon.png" },
  { "@type": "WebSite", "@id": SITE + "/#site", name: "Livez", alternateName: "Agenda Porto", url: SITE + "/",
    publisher: { "@id": SITE + "/#org" } },
];

// ------------------------------------------------------------------------------------------------ pages

async function landing(request, env, url) {
  const lang = pickLang(request, url);
  const title = tr("site", lang, "meta.homeTitle");
  const description = tr("site", lang, "meta.homeDescription");
  const page = await shell(env, url, "/");
  return render(page, {
    set: "site", lang, title, description, path: LANDING, artistsCard: true, alternates: true, explicitEn: url.searchParams.get("lang") === "en",
    jsonld: [{ "@context": "https://schema.org", "@graph": [
      ...SITE_GRAPH,
      { "@type": "WebPage", "@id": langUrl(LANDING, url.searchParams.get("lang") === "en" ? "en" : "pt"),
        url: langUrl(LANDING, url.searchParams.get("lang") === "en" ? "en" : "pt"), name: title, description,
        inLanguage: LOCALE[lang], isPartOf: { "@id": SITE + "/#site" } },
    ] }],
    // the page shows the landing instead of an artist: same as index.html's showLanding()
    extra: r => r
      .on("#landing", { element(e) { e.removeAttribute("hidden"); } })
      .on("div.app", { element(e) { e.setAttribute("style", "display:none"); } }),
  });
}

async function privacy(request, env, url) {
  if (url.pathname !== "/privacy") return Response.redirect(url.origin + "/privacy" + url.search, 301);
  const lang = pickLang(request, url);
  const page = await shell(env, url, "/privacy");
  return render(page, {
    set: "site", lang, path: "/privacy", alternates: true, explicitEn: url.searchParams.get("lang") === "en",
    title: tr("site", lang, "privacy.docTitle"), description: tr("site", lang, "meta.privacyDescription"),
  });
}

async function agenda(request, env, ctx, url, slug) {
  const path = slug ? "/eventos/" + slug : "/eventos/";
  if (url.pathname !== path) return Response.redirect(url.origin + path + url.search, 301);
  const lang = pickLang(request, url);
  const it = slug ? INTENTS[slug] : null;
  const view = it ? it.cat || slug : null;          // the date views are named like their pages
  const [page, sample] = await Promise.all([
    shell(env, url, "/eventos/"),
    cached(ctx, `agenda-teaser:${view || "week"}:${dayInLisbon(0)}`, 1800,
      () => supabase("/rest/v1/rpc/agenda_teaser", { method: "POST", body: JSON.stringify(view ? { p_view: view } : {}) })),
  ]);
  // the week's sample is a list; a view's is {total, events}
  const events = Array.isArray(sample) ? sample : sample && Array.isArray(sample.events) ? sample.events : [];
  const total = sample && !Array.isArray(sample) ? Number(sample.total) || 0 : events.length;

  let title = tr("agenda", lang, "meta.title"), description = tr("agenda", lang, "meta.description"), heading = null;
  if (it) {
    heading = tr("agenda", lang, `intent.${slug}.h`);
    const titles = headline(events).map(e => clip(e.title, 48)).join(", ");
    title = it.date ? tr("agenda", lang, `intent.title.${slug}`, { date: windowLabel(slug, lang) })
                    : tr("agenda", lang, "intent.title.cat", { h: heading });
    description = !total || !titles ? tr("agenda", lang, "intent.desc.empty", { h: heading })
      : it.date ? tr("agenda", lang, "intent.desc.date", { n: total, when: tr("agenda", lang, `intent.when.${slug}`), titles })
      : tr("agenda", lang, "intent.desc.cat", { n: total, h: heading, titles });
    description = clip(description, 300);
  }

  const pageUrl = langUrl(path, url.searchParams.get("lang") === "en" ? "en" : "pt");
  const dated = events.filter(e => !e.until);
  const jsonld = [{ "@context": "https://schema.org", "@graph": SITE_GRAPH }, {
    "@context": "https://schema.org", "@type": "CollectionPage", name: heading || title, description, url: pageUrl,
    inLanguage: LOCALE[lang], isPartOf: { "@id": SITE + "/#site" },
    ...(dated.length ? { mainEntity: { "@type": "ItemList", itemListElement: dated.map((e, i) => ({
      "@type": "ListItem", position: i + 1, item: {
        "@type": "Event", name: e.title, startDate: e.time ? `${e.date}T${e.time}` : e.date,
        eventAttendanceMode: "https://schema.org/OfflineEventAttendanceMode",
        location: { "@type": "Place", name: e.venue || e.city || "Porto",
                    address: { "@type": "PostalAddress", addressLocality: e.city || "Porto", addressCountry: "PT" } },
      } })) } } : {}),
  }, ...(it ? [{
    "@context": "https://schema.org", "@type": "BreadcrumbList", itemListElement: [
      { "@type": "ListItem", position: 1, name: "Agenda Porto", item: SITE + "/eventos/" },
      { "@type": "ListItem", position: 2, name: heading, item: SITE + path },
    ] }] : [])];

  const html = events.length ? sampleHtml(events, lang) : "";
  return render(page, {
    set: "agenda", lang, title, description, path, alternates: true, explicitEn: url.searchParams.get("lang") === "en", jsonld,
    extra: r => {
      if (html) r = r.on("main#list", { element(e) { e.setInnerContent(html, { html: true }); } });
      if (heading) r = r.on("#intent", { element(e) { e.removeAttribute("hidden"); e.setInnerContent(heading); } });
      return r;
    },
  });
}

/** Three events to name in a description: one per category, the ones people search for first, evening before morning. */
function headline(events) {
  const order = ["Música", "Teatro & Circo", "Comédia", "Dança", "Festas & Noite", "Cinema", "Exposições & Visitas",
                 "Comida & Vinho", "Feiras & Mercados", "Desporto & Bem-estar"];
  const rank = e => { const i = order.indexOf(e.category); return i < 0 ? order.length : i; };
  const sorted = events.filter(e => !e.until).sort((a, b) => rank(a) - rank(b) || (b.time || "").localeCompare(a.time || ""));
  const seen = new Set(), out = [];
  for (const e of sorted) { if (!seen.has(e.category)) { seen.add(e.category); out.push(e); } if (out.length === 3) break; }
  return out.length === 3 ? out : sorted.slice(0, 3);       // a category's page: just its three latest-in-the-day
}

/** "sexta-feira, 4 de dezembro" for a day's page, "4 a 6 de dezembro" for the weekend's (same rule as the page's filter). */
function windowLabel(slug, lang) {
  const day = n => new Date(dayInLisbon(n) + "T12:00:00Z");
  const fmt = (d, o) => d.toLocaleDateString(LOCALE[lang], { timeZone: "UTC", ...o });
  if (slug === "hoje" || slug === "amanha") return fmt(day(slug === "hoje" ? 0 : 1), { weekday: "long", day: "numeric", month: "long" });
  const dow = day(0).getUTCDay();                                   // 0 Sunday … 6 Saturday
  const from = day(dow === 0 || dow >= 5 ? 0 : 5 - dow), to = day(dow === 0 ? 0 : 7 - dow);
  if (from.getTime() === to.getTime()) return fmt(to, { weekday: "long", day: "numeric", month: "long" });
  const sameMonth = from.getUTCMonth() === to.getUTCMonth();
  const first = fmt(from, sameMonth ? { day: "numeric" } : { day: "numeric", month: "long" });
  return first + (lang === "pt" ? " a " : sameMonth ? "–" : " – ") + fmt(to, { day: "numeric", month: "long" });
}

/** A sample in the page's own markup (section.day > .grid > article.ev); the page replaces it with the full list.
 *  It has no pictures or links: skeletons hold their place (.ev.sample in eventos/index.html), so nothing jumps. */
function sampleHtml(events, lang) {
  const today = dayInLisbon(0), tomorrow = dayInLisbon(1);
  const fmt = d => new Date(d + "T12:00:00Z").toLocaleDateString(LOCALE[lang], { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
  const short = d => new Date(d + "T12:00:00Z").toLocaleDateString(LOCALE[lang], { day: "numeric", month: "short", timeZone: "UTC" });
  const groups = new Map();                       // a day, or "running" for what is on over several days
  for (const e of events) { const k = e.until ? "running" : e.date; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(e); }
  let out = "";
  for (const [key, evs] of groups) {
    const label = key === "running" ? tr("agenda", lang, "runs.title")
      : key === today ? tr("agenda", lang, "day.today", { date: fmt(key) })
      : key === tomorrow ? tr("agenda", lang, "day.tomorrow", { date: fmt(key) }) : fmt(key);
    out += `<section class="day"><h2>${esc(label)}</h2><div class="grid">` + evs.map(e => `
      <article class="ev sample"><div class="img"><span class="sk"></span>${e.category ? `<span class="tag">${esc(e.category)}</span>` : ""}</div><div class="body">
        <div class="top"><span class="time">${esc(e.until ? tr("agenda", lang, "card.until", { date: short(e.until) }) : e.time || tr("agenda", lang, "card.timeTbc"))}</span></div>
        <h3>${esc(e.title)}</h3>
        <div class="where">${esc(e.venue || "")}${e.city && e.city !== "Porto" && !(e.venue || "").includes(e.city) ? " · " + esc(e.city) : ""}</div>
        <div class="links"><span class="sk" style="width:64px;height:27px"></span></div>
      </div></article>`).join("") + `</div></section>`;
  }
  return out;
}

async function artistPage(request, env, ctx, url, handle) {
  const found = await cached(ctx, "artist2:" + handle, 300, async () => {
    const rows = await supabase("/rest/v1/artists?handle=eq." + encodeURIComponent(handle)
      + "&select=handle,name,bio,city,avatar_url,is_group,hidden_from_search,instagram,youtube,tiktok,linkedin,website,"
      + "event_artists(status,event:events(title,kind,venue,city,starts_at,ticket_url,ticket_status,price_cents,currency,image_url))");
    if (!Array.isArray(rows)) return undefined;                     // Supabase unreachable: don't cache, don't 404
    return rows[0] || { missing: true };
  }, a => (a.missing ? 60 : 300));

  if (!found) return render(await shell(env, url, "/"), { set: "site", lang: pickLang(request, url), bare: true });
  if (found.missing) return notFound(request, env, url);
  if (url.pathname !== "/" + found.handle) return Response.redirect(url.origin + "/" + found.handle + url.search, 301);

  const a = found, lang = pickLang(request, url), pageUrl = SITE + "/" + a.handle;
  const now = Date.now();
  const shows = (a.event_artists || []).filter(x => x.status === "accepted" && x.event).map(x => x.event)
    .filter(e => new Date(e.starts_at).getTime() >= now).sort((x, y) => new Date(x.starts_at) - new Date(y.starts_at));

  const title = tr("site", lang, "profile.metaTitle", { name: a.name });
  const next = shows[0];
  // what a search result or a link preview shows: the next show first, then the artist's own words
  const lead = [
    next ? tr("site", lang, "profile.metaNext", { what: [next.title, fmtDate(next.starts_at, lang), next.venue, next.city].filter(Boolean).join(", ") }) : "",
    (a.bio || "").split(/\s*\n+\s*/).filter(Boolean).join(" · "),
  ].filter(Boolean).join(" ");
  const description = clip(lead.length < 110 ? [lead, tr("site", lang, "profile.metaDesc", { name: a.name })].filter(Boolean).join(" ") : lead, 200);

  const who = {
    "@type": a.is_group ? "PerformingGroup" : "Person", "@id": pageUrl + "#artist", name: a.name, url: pageUrl,
    ...(a.bio ? { description: a.bio } : {}), ...(a.avatar_url ? { image: a.avatar_url } : {}),
    ...(sameAs(a).length ? { sameAs: sameAs(a) } : {}),
  };
  const jsonld = [{
    "@context": "https://schema.org", "@graph": [
      { "@type": "ProfilePage", "@id": pageUrl, url: pageUrl, name: title, inLanguage: LOCALE[lang],
        isPartOf: { "@id": SITE + "/#site" }, mainEntity: { "@id": pageUrl + "#artist" } },
      who,
      ...shows.slice(0, 20).map(e => ({
        "@type": SCHEMA_EVENT[e.kind] || "Event", name: e.title, startDate: e.starts_at, url: pageUrl,
        eventStatus: "https://schema.org/EventScheduled",
        eventAttendanceMode: "https://schema.org/OfflineEventAttendanceMode",
        location: { "@type": "Place", name: e.venue || e.city || "",
                    address: { "@type": "PostalAddress", ...(e.city ? { addressLocality: e.city } : {}) } },
        performer: { "@id": pageUrl + "#artist" },
        ...(e.image_url ? { image: e.image_url } : {}),
        ...(e.ticket_url ? { offers: {
          "@type": "Offer", url: e.ticket_url,
          ...(e.ticket_status === "free" ? { price: 0, priceCurrency: e.currency || "EUR" }
            : e.price_cents != null ? { price: e.price_cents / 100, priceCurrency: e.currency || "EUR" } : {}),
          availability: "https://schema.org/" + (e.ticket_status === "sold" ? "SoldOut" : e.ticket_status === "soon" ? "PreOrder" : "InStock"),
        } } : {}),
      })),
    ],
  }];

  return render(await shell(env, url, "/"), {
    set: "site", lang, title, description, path: "/" + a.handle, jsonld, ogType: "profile", artistsCard: true,
    noindex: !!a.hidden_from_search,            // demo profiles: open by link, not listed by search engines
    image: a.avatar_url || null,
    extra: r => r
      .on("section.profile h1", { element(e) { e.setInnerContent(a.name); } })
      .on("section.profile .handle", { element(e) { e.setInnerContent(HOST + "/" + a.handle); } })
      .on("section.profile .bio", { element(e) { e.setInnerContent(a.bio || ""); } }),
  });
}

async function notFound(request, env, url) {
  const lang = pickLang(request, url);
  const page = await shell(env, url, "/");
  const res = render(page, { set: "site", lang, title: tr("site", lang, "meta.notFoundTitle"), noindex: true, bare: true });
  return new Response(res.body, { status: 404, headers: res.headers });
}

// ------------------------------------------------------------------------------------------------ rendering

/** The static HTML file for a page (index.html for "/", and so on), straight from the asset layer. */
async function shell(env, url, assetPath) {
  const res = await env.ASSETS.fetch(new Request(new URL(assetPath, url.origin), { method: "GET" }));
  if (!res.ok) throw new Error(`asset ${assetPath}: HTTP ${res.status}`);
  return res;
}

/**
 * Rewrite a page: language and copy (the same data-i18n rules as l10n/l10n.js), then the head.
 * o.bare: language only, leave the head as it is on disk (nothing known about the page).
 */
function render(page, o) {
  const dict = k => { const v = tr(o.set, o.lang, k); return typeof v === "string" ? v : null; };
  let r = new HTMLRewriter()
    .on("html", { element(e) { e.setAttribute("lang", LOCALE[o.lang]); e.setAttribute("data-server-lang", o.lang); } })
    .on("[data-i18n]", { element(e) { const v = dict(e.getAttribute("data-i18n")); if (v != null) e.setInnerContent(v); } })
    .on("[data-i18n-html]", { element(e) { const v = dict(e.getAttribute("data-i18n-html")); if (v != null) e.setInnerContent(v, { html: true }); } })
    .on("[data-i18n-attr]", { element(e) {
      for (const pair of e.getAttribute("data-i18n-attr").split(";")) {
        const i = pair.indexOf("="); if (i < 1) continue;
        const v = dict(pair.slice(i + 1).trim()); if (v != null) e.setAttribute(pair.slice(0, i).trim(), v);
      } } });

  if (o.title) r = r.on("title", { element(e) { e.setInnerContent(o.title); } });
  if (o.noindex) r = r.on("head", { element(e) { e.append('<meta name="robots" content="noindex" />\n', { html: true }); } });
  if (!o.bare) {
    // The plain address is the default (Portuguese) location, even when a visitor's browser got it in English;
    // only an address that says lang=en is the English location. Otherwise canonical and hreflang disagree.
    const canonical = o.alternates && o.explicitEn ? langUrl(o.path, "en") : o.alternates ? langUrl(o.path, "pt") : SITE + o.path;
    // og.png is the agenda's card (for the public); og-artists.png the one for the artists' side.
    const image = o.image || SITE + (o.artistsCard ? "/og-artists.png?v=2" : "/og.png?v=4");   // ?v: previews cache by address
    const head = [
      `<meta name="description" content="${esc(o.description)}" />`,
      `<link rel="canonical" href="${esc(canonical)}" />`,
      ...(o.alternates ? [
        `<link rel="alternate" hreflang="pt" href="${esc(langUrl(o.path, "pt"))}" />`,
        `<link rel="alternate" hreflang="en" href="${esc(langUrl(o.path, "en"))}" />`,
        `<link rel="alternate" hreflang="x-default" href="${esc(langUrl(o.path, "pt"))}" />`] : []),
      `<meta property="og:type" content="${o.ogType || "website"}" />`,
      `<meta property="og:site_name" content="Livez" />`,
      `<meta property="og:locale" content="${OG_LOCALE[o.lang]}" />`,
      `<meta property="og:title" content="${esc(o.title)}" />`,
      `<meta property="og:description" content="${esc(o.description)}" />`,
      `<meta property="og:url" content="${esc(canonical)}" />`,
      `<meta property="og:image" content="${esc(image)}" />`,
      ...(o.image ? [] : [`<meta property="og:image:width" content="1200" />`, `<meta property="og:image:height" content="630" />`,
                          `<meta property="og:image:alt" content="Livez" />`]),
      `<meta name="twitter:card" content="${o.image ? "summary" : "summary_large_image"}" />`,
      `<meta name="twitter:title" content="${esc(o.title)}" />`,
      `<meta name="twitter:description" content="${esc(o.description)}" />`,
      `<meta name="twitter:image" content="${esc(image)}" />`,
      ...(o.jsonld || []).map(j => `<script type="application/ld+json">${JSON.stringify(j).replace(/</g, "\\u003c")}</script>`),
    ].join("\n") + "\n";
    r = r
      .on('meta[name="description"], meta[property^="og:"], meta[name^="twitter:"], link[rel="canonical"], link[rel="alternate"][hreflang]',
          { element(e) { e.remove(); } })
      .on("head", { element(e) { e.append(head, { html: true }); } });
  }
  if (o.extra) r = o.extra(r);

  const out = r.transform(page);
  const headers = new Headers(out.headers);
  headers.delete("etag");                       // the file's ETag no longer describes what is sent
  headers.delete("content-length");
  headers.set("Cache-Control", "public, max-age=0, must-revalidate");
  headers.set("Vary", "Accept-Language");
  headers.set("Content-Language", LOCALE[o.lang]);
  return new Response(out.body, { status: 200, headers });
}

// ------------------------------------------------------------------------------------------------ robots, sitemap

function robots(production) {
  const body = production
    ? `User-agent: *\nAllow: /\n\nSitemap: ${SITE}/sitemap.xml\n`
    : "User-agent: *\nDisallow: /\n";
  return new Response(body, { headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=3600" } });
}

async function sitemap(ctx) {
  const artists = await cached(ctx, "sitemap-artists2", 3600, () => supabase("/rest/v1/artists?select=handle&hidden_from_search=is.false&order=handle"));
  const alt = path => ["pt", "en"].map(l => `<xhtml:link rel="alternate" hreflang="${l}" href="${esc(langUrl(path, l))}"/>`).join("")
    + `<xhtml:link rel="alternate" hreflang="x-default" href="${esc(langUrl(path, "pt"))}"/>`;
  const both = path => ["pt", "en"].map(l => `<url><loc>${esc(langUrl(path, l))}</loc>${alt(path)}</url>`).join("\n");
  const urls = [
    both("/eventos/"), ...Object.keys(INTENTS).map(k => both("/eventos/" + k)), both(LANDING), both("/privacy"),
    ...(Array.isArray(artists) ? artists : []).filter(a => HANDLE_RE.test(a.handle || ""))
      .map(a => `<url><loc>${SITE}/${esc(a.handle)}</loc></url>`),
  ];
  const xml = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n${urls.join("\n")}\n</urlset>\n`;
  return new Response(xml, { headers: { "Content-Type": "application/xml; charset=utf-8", "Cache-Control": "public, max-age=3600" } });
}

// ------------------------------------------------------------------------------------------------ helpers

/** JSON from Supabase with the public key, or undefined when it can't be reached in time. */
async function supabase(pathAndQuery, init = {}) {
  try {
    const res = await fetch(SUPABASE_URL + pathAndQuery, {
      ...init,
      headers: { apikey: SUPABASE_ANON, Authorization: "Bearer " + SUPABASE_ANON, "Content-Type": "application/json" },
      signal: AbortSignal.timeout(2500),
    });
    if (!res.ok) { console.error("supabase", res.status, pathAndQuery.split("?")[0]); return undefined; }
    return await res.json();
  } catch (err) {
    console.error("supabase", pathAndQuery.split("?")[0], String(err));
    return undefined;
  }
}

/** load() through the edge cache for ttl seconds (ttl may depend on the value). undefined is never cached. */
async function cached(ctx, key, ttl, load, ttlFor) {
  const cache = caches.default, req = new Request("https://cache.livez.internal/" + encodeURIComponent(key));
  try { const hit = await cache.match(req); if (hit) return await hit.json(); } catch {}
  const value = await load();
  if (value !== undefined) {
    const seconds = ttlFor ? ttlFor(value) : ttl;
    try {
      ctx.waitUntil(cache.put(req, new Response(JSON.stringify(value),
        { headers: { "Content-Type": "application/json", "Cache-Control": "public, max-age=" + seconds } })));
    } catch {}
  }
  return value;
}

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/** Cut at a word, with an ellipsis, when longer than max. */
function clip(s, max) {
  s = s.replace(/\s+/g, " ").trim();
  if (s.length <= max) return s;
  const cut = s.slice(0, max - 1);
  return cut.slice(0, Math.max(cut.lastIndexOf(" "), max - 40)).replace(/[\s,.;:—-]+$/, "") + "…";
}

const fmtDate = (iso, lang) => new Date(iso).toLocaleDateString(LOCALE[lang], { day: "numeric", month: "long", timeZone: TZ });

/** YYYY-MM-DD in Lisbon, offset days from today. */
function dayInLisbon(offset) {
  const d = new Date(Date.now() + offset * 864e5);
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
}

function sameAs(a) {
  const link = (v, base) => !v ? null : /^https?:\/\//i.test(v) ? v : base + String(v).replace(/^@/, "");
  return [link(a.instagram, "https://www.instagram.com/"), link(a.youtube, "https://www.youtube.com/@"),
          link(a.tiktok, "https://www.tiktok.com/@"), link(a.linkedin, "https://www.linkedin.com/in/"),
          !a.website ? null : /^https?:\/\//i.test(a.website) ? a.website : "https://" + a.website].filter(Boolean);
}

// Fail the deploy, not the site, if the copy files didn't load as two separate sets (see l10n.js).
if (!DICT.site.pt["home.hero"] || !DICT.agenda.pt["meta.title"] || DICT.agenda.pt["home.hero"] || !INTENTS.hoje) {
  throw new Error("l10n: copy files did not load as expected");
}
