(function () {
  "use strict";

  function returnPath() {
    return window.location.pathname + window.location.search + window.location.hash;
  }

  window.PolicyAuth = {
    loginUrl: function (path) {
      return "/auth/login?returnTo=" + encodeURIComponent(path || returnPath());
    },
    logoutUrl: function (path) {
      return "/auth/logout?returnTo=" + encodeURIComponent(path || "/");
    },
    request: function (url, options) {
      var settings = Object.assign({ credentials: "same-origin" }, options || {});
      settings.headers = Object.assign({ Accept: "application/json" }, settings.headers || {});
      return fetch(url, settings);
    }
  };
})();
