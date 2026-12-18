(function () {
  "use strict";

  function returnPath() {
    return window.location.pathname + window.location.search + window.location.hash;
  }

  window.PolicyAuth = {
    loginUrl: function (path) {
      return "/auth/login?returnTo=" + encodeURIComponent(path || returnPath());
    },
    logoutUrl: function () {
      if (channel) channel.postMessage("sign-out");
      return "/auth/logout";
    },
    request: function (url, options) {
      var settings = Object.assign({ credentials: "same-origin", cache: "no-store" }, options || {});
      settings.headers = Object.assign({ Accept: "application/json" }, settings.headers || {});
      return fetch(url, settings);
    }
  };

  var channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("policy-auth") : null;
  if (channel) channel.onmessage = function () { window.location.reload(); };
  var identity;
  async function checkIdentity() {
    try {
      var response = await fetch("/api/v1/staff/me", { credentials: "same-origin", cache: "no-store" });
      var me = await response.json();
      var next = response.ok
        ? [me.subject, me.organization_id, me.role, me.can_publish_policy].join("|")
        : String(response.status);
      if (identity !== undefined && next !== identity) {
        window.location.reload();
        return;
      }
      identity = next;
    } catch (_error) {
      // Keep the page's existing service-error handling during a network outage.
    }
  }
  void checkIdentity();
  window.addEventListener("focus", checkIdentity);
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) window.location.reload();
  });
  ["brand-sign-out", "comparison-sign-out", "owner-sign-out", "sign-out"].forEach(function (id) {
    var button = document.getElementById(id);
    if (!button) return;
    var switchAccount = document.createElement("a");
    switchAccount.className = "button-secondary";
    switchAccount.textContent = "Change account or organization";
    switchAccount.href = window.PolicyAuth.loginUrl() + "&prompt=login";
    switchAccount.hidden = button.hidden;
    button.insertAdjacentElement("afterend", switchAccount);
    new MutationObserver(function () {
      switchAccount.hidden = button.hidden;
    }).observe(button, { attributes: true, attributeFilter: ["hidden"] });
  });
})();
