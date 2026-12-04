// The same copy the pages use, loaded into the Worker so it can print a page in the visitor's language.
// Two sets, because the agenda (eventos/l10n) and the rest of the site (l10n) each fill window.L10N.pt/en:
// load one, keep it, clear, load the other. Import order matters.
import "./shim.js";
import "../l10n/pt.js";
import "../l10n/en.js";
import { take as takeSite } from "./l10n-take.js";
import "../eventos/l10n/pt.js";
import "../eventos/l10n/en.js";
import "../eventos/intents.js";

const site = takeSite();                 // ran before the eventos files were loaded
const agenda = { pt: window.L10N.pt || {}, en: window.L10N.en || {} };

export const DICT = { site, agenda };
/** The agenda's topic pages (eventos/intents.js): slug → { date } or { cat }. */
export const INTENTS = window.AGENDA_INTENTS || {};

/** The copy for key in lang (Portuguese as fallback), with {placeholders} filled in. Same rules as the pages' t(). */
export function tr(set, lang, key, vars = {}) {
  let v = (DICT[set][lang] || {})[key];
  if (v == null) v = DICT[set].pt[key];
  if (v == null) return null;
  if (typeof v === "object") v = vars.n === 1 ? v.one : v.other;
  return String(v).replace(/\{(\w+)\}/g, (_, k) => (vars[k] != null ? vars[k] : ""));
}
