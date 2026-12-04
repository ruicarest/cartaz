// Livez l10n runtime (Portuguese and English), shared by every livez.art page.
// Load the copy first (l10n/pt.js, l10n/en.js and any page files such as l10n/studio.pt.js), then this file,
// at the end of <body> before the page's own script:
//   <script src="/l10n/pt.js"></script> <script src="/l10n/en.js"></script> <script src="/l10n/l10n.js"></script>
//
// Static text: data-i18n="key" (text), data-i18n-html="key" (markup, trusted copy only),
//              data-i18n-attr="placeholder=key;aria-label=key".
// Dynamic text: t("key", {n: 3, name: "Rui"}); a value {one, other} is a plural chosen by vars.n.
// Language: ?lang=pt|en (remembered) > the visitor's earlier choice (localStorage "livez.lang", shared
// with livez.art/eventos) > the language the page was sent in (<html data-server-lang>, see worker/index.js)
// > the browser's language (Portuguese → pt, anything else → en).
// A language switch: any element with [data-lang="pt"|"en"] inside a [data-lang-switch] container.
// Changing language fires a "langchange" event on document, so pages can redraw what they built in JS.
(function () {
  "use strict";
  var LANGS = ["pt", "en"], KEY = "livez.lang";
  var L10N = window.L10N = window.L10N || {};
  LANGS.forEach(function (l) { L10N[l] = L10N[l] || {}; });

  function pick() {
    var q = new URLSearchParams(location.search).get("lang");
    if (LANGS.indexOf(q) >= 0) { try { localStorage.setItem(KEY, q); } catch (e) {} return q; }
    try { var s = localStorage.getItem(KEY); if (LANGS.indexOf(s) >= 0) return s; } catch (e) {}
    // the language the page was sent in (set by the site's Worker): keeps the first paint and the scripts in step
    var srv = document.documentElement.getAttribute("data-server-lang");
    if (LANGS.indexOf(srv) >= 0) return srv;
    var prefs = navigator.languages || [navigator.language || ""];
    for (var i = 0; i < prefs.length; i++) if (/^pt\b/i.test(prefs[i])) return "pt";
    return "en";
  }
  window.LANG = pick();

  /** The copy for key in the current language (Portuguese as fallback), with {placeholders} filled in. */
  window.t = function (key, vars) {
    vars = vars || {};
    var v = L10N[window.LANG][key];
    if (v == null) v = L10N.pt[key];
    if (v == null) return vars.fallback != null ? vars.fallback : key;
    if (typeof v === "object") v = vars.n === 1 ? v.one : v.other;
    return String(v).replace(/\{(\w+)\}/g, function (_, k) { return vars[k] != null ? vars[k] : ""; });
  };
  /** BCP 47 locale for dates and numbers. */
  window.l10nLocale = function () { return window.LANG === "pt" ? "pt-PT" : "en-GB"; };

  window.applyL10n = function (root) {
    root = root || document;
    if (root === document) document.documentElement.lang = window.l10nLocale();
    root.querySelectorAll("[data-i18n]").forEach(function (el) { el.textContent = window.t(el.getAttribute("data-i18n")); });
    root.querySelectorAll("[data-i18n-html]").forEach(function (el) { el.innerHTML = window.t(el.getAttribute("data-i18n-html")); });
    root.querySelectorAll("[data-i18n-attr]").forEach(function (el) {
      el.getAttribute("data-i18n-attr").split(";").forEach(function (pair) {
        var i = pair.indexOf("=");
        if (i > 0) el.setAttribute(pair.slice(0, i).trim(), window.t(pair.slice(i + 1).trim()));
      });
    });
    document.querySelectorAll("[data-lang-switch] [data-lang]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-lang") === window.LANG));
    });
  };

  window.setLang = function (lang) {
    if (LANGS.indexOf(lang) < 0 || lang === window.LANG) return;
    window.LANG = lang;
    try { localStorage.setItem(KEY, lang); } catch (e) {}
    window.applyL10n();
    document.dispatchEvent(new CustomEvent("langchange"));
  };

  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-lang-switch] [data-lang]");
    if (b) { e.preventDefault(); window.setLang(b.getAttribute("data-lang")); }
  });

  window.applyL10n();
})();
