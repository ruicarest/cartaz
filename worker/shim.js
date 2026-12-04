// The site's copy files (l10n/*.js) are browser scripts that write to window.L10N. Give them a window.
globalThis.window = globalThis.window || {};
