(function () {
  "use strict";
  var status = document.getElementById("owner-auth-status");
  var publishButton = document.getElementById("btn-publish");
  var signOutButton = document.getElementById("owner-sign-out");
  var signIn = document.getElementById("owner-sign-in");
  var accessGeneration = 0;

  function showSignInSetupFailure(error) {
    status.replaceChildren(document.createTextNode(
      error.message + " Reload to retry setup; any unsaved policy draft on this page will be lost. "
    ));
    var retry = document.createElement("button");
    retry.type = "button";
    retry.className = "button-secondary";
    retry.textContent = "Reload to retry";
    retry.addEventListener("click", function () { window.location.reload(); });
    status.appendChild(retry);
  }

  async function authenticatedRequest(url, payload) {
    var options = { credentials: "same-origin", headers: { Accept: "application/json" } };
    if (payload !== undefined) {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(payload);
    }
    var response = await window.PolicyAuth.request(url, options);
    var body = await response.json().catch(function () { return {}; });
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        window.OwnerPublishing.authorized = false;
        window.OwnerPublishing.identity = null;
        publishButton.disabled = true;
        window.dispatchEvent(new Event("owner-access-changed"));
      }
      var error = new Error(PolicyUI.errorFromResponse(response.status, body));
      error.status = response.status;
      throw error;
    }
    return body;
  }

  async function updateAccess() {
    var generation = ++accessGeneration;
    window.OwnerPublishing.authorized = false;
    window.OwnerPublishing.identity = null;
    publishButton.disabled = true;
    signIn.href = window.PolicyAuth.loginUrl();
    signIn.hidden = false;
    signOutButton.hidden = true;
    try {
      var me = await authenticatedRequest("/api/v1/staff/me");
      if (generation !== accessGeneration) return;
      window.OwnerPublishing.identity = me;
      window.OwnerPublishing.authorized = me.can_publish_policy === true;
      signIn.hidden = true;
      signOutButton.hidden = false;
      status.textContent = window.OwnerPublishing.authorized
        ? "Signed in as Owner. You can publish policy revisions."
        : "Public checks remain available. Model drafting and publishing require the Owner role in the configured policy-owner organization.";
    } catch (error) {
      if (generation !== accessGeneration) return;
      status.textContent = error.status === 401
        ? "Public checks remain available. Sign in with your organization to check Owner access."
        : error.message;
    }
    window.dispatchEvent(new Event("owner-access-changed"));
  }

  window.OwnerPublishing = {
    authorized: false,
    identity: null,
    request: authenticatedRequest,
    publish: function (payload) {
      return authenticatedRequest("/api/v1/studio/chapters", payload);
    }
  };
  signOutButton.addEventListener("click", async function () {
    ++accessGeneration;
    window.OwnerPublishing.authorized = false;
    window.OwnerPublishing.identity = null;
    publishButton.disabled = true;
    window.dispatchEvent(new Event("owner-access-changed"));
    window.location.assign(window.PolicyAuth.logoutUrl());
  });

  (async function () {
    try {
      var response = await fetch("/api/v1/staff/config");
      if (!response.ok) throw new Error("Sign-in configuration could not be checked.");
      var config = await response.json();
      if (!config.configured) throw new Error("Owner sign-in is not configured. Public checks remain available.");
      await updateAccess();
    } catch (error) {
      signIn.hidden = true;
      showSignInSetupFailure(error);
    }
  })();
})();
