// Runs between the two sets of copy files (see l10n.js): keeps what is loaded so far and clears window.L10N.
const kept = { pt: window.L10N.pt || {}, en: window.L10N.en || {} };
window.L10N = {};
export function take() { return kept; }
