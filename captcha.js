// Cloudflare Turnstile for every livez.art page that talks to the database without a sign-in: the agenda
// feed (livez.art/eventos), follow, reminders and suggestions. The database checks the token
// (supabase/migrations/20261203210000_turnstile_and_rate_limits.sql), so a call without one is refused.
//   livezCaptcha() → Promise<token | null>. One invisible widget per page, loaded on first use.
// Tokens are single-use: ask for a new one for every call.
(function () {
  "use strict";
  var SITEKEY = "0x4AAAAAAET5lT_TjGOdeYjA";
  var loading = null, widget = null, current = null, queue = Promise.resolve();

  function load() {
    if (loading) return loading;
    loading = new Promise(function (res) {
      var s = document.createElement("script");
      s.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
      s.async = true; s.onload = res; s.onerror = res;
      document.head.appendChild(s);
    });
    return loading;
  }

  function settle(token) { var f = current; current = null; if (f) f(token || null); }

  function one() {
    return load().then(function () {
      if (!window.turnstile) return null;
      return new Promise(function (resolve) {
        current = resolve;
        setTimeout(function () { if (current === resolve) settle(null); }, 12000);
        try {
          if (widget === null) {
            var box = document.createElement("div");
            box.setAttribute("aria-hidden", "true");
            document.body.appendChild(box);
            widget = window.turnstile.render(box, {
              sitekey: SITEKEY, size: "invisible", execution: "execute",
              callback: settle, "error-callback": function () { settle(null); },
            });
          } else {
            window.turnstile.reset(widget);
          }
          window.turnstile.execute(widget);
        } catch (e) { settle(null); }
      });
    });
  }

  // One request at a time on the single widget.
  window.livezCaptcha = function () {
    var next = queue.then(one, one);
    queue = next.catch(function () {});
    return next;
  };
})();
