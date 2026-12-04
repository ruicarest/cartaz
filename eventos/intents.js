// The agenda's topic pages: livez.art/eventos/<slug> is the agenda with one filter already on, with its own
// title and sample for search engines (see worker/index.js). Shared by the page and the Worker.
//   date: a date filter id (DATES in index.html)      cat: a category id (agenda.categories)
// Copy: intent.<slug>.h (the heading) in l10n/pt.js and l10n/en.js.
window.AGENDA_INTENTS = {
  "hoje":          { date: "hoje" },
  "amanha":        { date: "amanha" },
  "fim-de-semana": { date: "fds" },
  "concertos":     { cat: "musica" },
  "teatro":        { cat: "teatro" },
  "comedia":       { cat: "comedia" },
  "cinema":        { cat: "cinema" },
  "danca":         { cat: "danca" },
  "exposicoes":    { cat: "exposicoes" },
  "festas":        { cat: "festas" },
  "mercados":      { cat: "mercados" },
  "workshops":     { cat: "workshops" },
  "desporto":      { cat: "desporto" },
  "gastronomia":   { cat: "comida" },
};
