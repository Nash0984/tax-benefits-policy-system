(function () {
  "use strict";
  var clerk;
  var status = document.getElementById("owner-auth-status");
  var publishButton = document.getElementById("btn-publish");
  var signOutButton = document.getElementById("owner-sign-out");
  var signIn = document.getElementById("owner-sign-in");
  var organization = document.getElementById("owner-organization");
  var organizationMounted = false;
  var signInMounted = false;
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

  function loadScript(url, attributes) {
    return new Promise(function (resolve, reject) {
      var script = document.createElement("script");
      script.src = url;
      script.crossOrigin = "anonymous";
      Object.entries(attributes || {}).forEach(function (entry) {
        script.setAttribute(entry[0], entry[1]);
      });
      script.onload = resolve;
      script.onerror = function () { reject(new Error("Clerk sign-in could not be loaded.")); };
      document.head.appendChild(script);
    });
  }

  async function authenticatedRequest(url, payload) {
    if (!clerk || !clerk.session) throw new Error("Sign in as Owner before publishing.");
    var token = await clerk.session.getToken();
    if (!token) throw new Error("Your sign-in expired. Sign in again.");
    var options = { headers: { Accept: "application/json", Authorization: "Bearer " + token } };
    if (payload !== undefined) {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(payload);
    }
    var response = await fetch(url, options);
    var body = await response.json();
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        window.OwnerPublishing.authorized = false;
        window.OwnerPublishing.identity = null;
        publishButton.disabled = true;
        window.dispatchEvent(new Event("owner-access-changed"));
      }
      throw new Error(PolicyUI.errorFromResponse(response.status, body));
    }
    return body;
  }

  async function updateAccess() {
    var generation = ++accessGeneration;
    window.OwnerPublishing.authorized = false;
    window.OwnerPublishing.identity = null;
    publishButton.disabled = true;
    signOutButton.hidden = !clerk.user;
    signIn.hidden = Boolean(clerk.user);
    organization.hidden = !clerk.user;
    if (clerk.user && !organizationMounted) {
      clerk.mountOrganizationSwitcher(organization, { hidePersonal: true });
      organizationMounted = true;
    }
    if (!clerk.user) {
      if (!signInMounted) {
        clerk.mountSignIn(signIn);
        signInMounted = true;
      }
      status.textContent = "Public consistency checks are available without signing in. Model drafting requires Owner access.";
      window.dispatchEvent(new Event("owner-access-changed"));
      return;
    }
    try {
      var me = await authenticatedRequest("/api/v1/staff/me");
      if (generation !== accessGeneration) return;
      window.OwnerPublishing.identity = me;
      window.OwnerPublishing.authorized = me.can_publish_policy === true;
      status.textContent = window.OwnerPublishing.authorized
        ? "Signed in as Owner. You can publish policy revisions."
        : "Public checks remain available. Model drafting and publishing require the Owner role in the configured policy-owner organization.";
    } catch (error) {
      if (generation !== accessGeneration) return;
      status.textContent = error.message + " Select your organization if needed.";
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
    try { await clerk.signOut(); } catch (error) { status.textContent = error.message; }
  });

  (async function () {
    try {
      var response = await fetch("/api/v1/staff/config");
      if (!response.ok) throw new Error("Sign-in configuration could not be checked.");
      var config = await response.json();
      if (!config.configured) throw new Error("Owner sign-in is not configured. Public checks remain available.");
      await loadScript(config.clerk_ui_url);
      await loadScript(config.clerk_js_url, {
        "data-clerk-js-script": "true",
        "data-clerk-publishable-key": config.publishable_key
      });
      clerk = window.Clerk;
      await clerk.load({ ui: { ClerkUI: window.__internal_ClerkUICtor } });
      clerk.addListener(updateAccess);
      await updateAccess();
    } catch (error) {
      showSignInSetupFailure(error);
    }
  })();
})();
