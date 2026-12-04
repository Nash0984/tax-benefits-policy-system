(function () {
  "use strict";

  var authStatus = document.getElementById("comparison-auth-status");
  var signInMount = document.getElementById("comparison-sign-in");
  var organizationMount = document.getElementById("comparison-organization");
  var signOutButton = document.getElementById("comparison-sign-out");
  var accessMessage = document.getElementById("comparison-access-message");
  var workspace = document.getElementById("comparison-workspace");
  var workspaceStatus = document.getElementById("comparison-status");
  var resultsRoot = document.getElementById("comparison-results");
  var runButton = document.getElementById("comparison-run");
  var repositoriesInput = document.getElementById("comparison-repositories");
  var clerk = null;
  var accessGeneration = 0;
  var identityKey = "";
  var verifiedKey = "";
  var authorized = false;
  var requestBusy = false;
  var packagedData = null;

  function element(tag, text, className) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function clearProtectedData(message) {
    packagedData = null;
    repositoriesInput.value = "";
    authorized = false;
    verifiedKey = "";
    requestBusy = false;
    workspace.hidden = true;
    runButton.disabled = true;
    resultsRoot.replaceChildren();
    resultsRoot.hidden = true;
    workspaceStatus.replaceChildren(element("p", message || "Owner access is required."));
  }

  function showAuthMessage(message, kind) {
    authStatus.className = "alert alert-" + (kind || "info");
    authStatus.textContent = message;
  }

  function apiError(response, body) {
    if (window.PolicyUI && typeof window.PolicyUI.errorFromResponse === "function") {
      return window.PolicyUI.errorFromResponse(response.status, body);
    }
    return body && (body.detail || body.message) ? String(body.detail || body.message) :
      "The protected request could not be completed (HTTP " + response.status + ").";
  }

  function loadScript(url, attributes) {
    return new Promise(function (resolve, reject) {
      var script = document.createElement("script");
      script.src = url;
      script.crossOrigin = "anonymous";
      Object.keys(attributes || {}).forEach(function (key) {
        script.setAttribute(key, attributes[key]);
      });
      script.onload = resolve;
      script.onerror = function () { reject(new Error("Clerk sign-in could not be loaded.")); };
      document.head.appendChild(script);
    });
  }

  function currentIdentityKey(state) {
    var userId = clerk && clerk.user ? clerk.user.id || "" : "";
    var organizationId = "";
    if (state && Object.prototype.hasOwnProperty.call(state, "organization")) {
      organizationId = state.organization && state.organization.id || "";
    } else if (clerk && clerk.organization) {
      organizationId = clerk.organization.id || "";
    } else if (clerk && clerk.session) {
      organizationId = clerk.session.lastActiveOrganizationId || "";
    }
    var membership = clerk && clerk.user && clerk.user.organizationMemberships
      ? clerk.user.organizationMemberships.find(function (item) {
        return item.organization && item.organization.id === organizationId;
      }) : null;
    return userId + "::" + (clerk && clerk.session ? clerk.session.id || "" : "") +
      "::" + organizationId + "::" + (membership ? membership.role || "" : "");
  }

  async function bearerToken(expectedGeneration) {
    if (!clerk || !clerk.session) throw new Error("Sign in with the configured Owner account to continue.");
    var token = await clerk.session.getToken();
    if (expectedGeneration !== accessGeneration) throw new Error("Your sign-in context changed. Check access again.");
    if (!token) throw new Error("Your sign-in session expired. Sign in again.");
    return token;
  }

  async function authenticatedRequest(url, method, expectedGeneration, payload) {
    var token = await bearerToken(expectedGeneration);
    var response;
    try {
      response = await fetch(url, {
        method: method || "GET",
        headers: { Accept: "application/json", Authorization: "Bearer " + token,
          ...(payload ? { "Content-Type": "application/json" } : {}) },
        ...(payload ? { body: JSON.stringify(payload) } : {})
      });
    } catch (error) {
      throw new Error(error && error.message ? error.message : "The protected service could not be reached.");
    }
    var authFailure = response.status === 401 || response.status === 403;
    if (authFailure) {
      ++accessGeneration;
      clearProtectedData("Access could not be confirmed. Protected source data has been cleared.");
      showAuthMessage("Owner access was not confirmed. Choose the configured policy-owner organization or sign in with an authorized account.", "warning");
    }
    var body = null;
    try { body = await response.json(); } catch (_error) { body = {}; }
    if (expectedGeneration !== accessGeneration) {
      if (authFailure) {
        var authError = new Error(apiError(response, body));
        authError.status = response.status;
        throw authError;
      }
      return null;
    }
    if (!response.ok) {
      var failure = new Error(apiError(response, body));
      failure.status = response.status;
      throw failure;
    }
    return body;
  }

  function listSection(title, values, emptyText) {
    var section = element("section", null, "comparison-list-section");
    section.appendChild(element("h4", title));
    if (!Array.isArray(values) || values.length === 0) {
      section.appendChild(element("p", emptyText || "None reported.", "page-note"));
      return section;
    }
    var list = element("ul", null, "comparison-list");
    values.forEach(function (value) { list.appendChild(element("li", value)); });
    section.appendChild(list);
    return section;
  }

  function displayStatus(value) {
    return String(value === null || value === undefined || value === "" ? "Not reported" : value)
      .replace(/_/g, " ");
  }

  function recordDetails(label, record) {
    var details = document.createElement("details");
    details.className = "record-details";
    details.appendChild(element("summary", label));
    var body = element("div", null, "details-body");
    if (record === null || record === undefined) {
      body.appendChild(element("p", "Record unavailable."));
    } else {
      var pre = element("pre", null, "record-json");
      try {
        pre.textContent = JSON.stringify(record, null, 2);
      } catch (_error) {
        pre.textContent = "Record could not be displayed.";
      }
      body.appendChild(pre);
    }
    details.appendChild(body);
    return details;
  }

  function changesTable(changes) {
    var section = element("section", null, "comparison-change-section");
    section.appendChild(element("h4", "Field-by-field changes"));
    if (!Array.isArray(changes) || changes.length === 0) {
      section.appendChild(element("p", "No field changes were reported.", "page-note"));
      return section;
    }
    var wrap = element("div", null, "table-wrap change-table-wrap");
    var table = document.createElement("table");
    table.className = "stack comparison-change-table";
    var caption = element("caption", "Every reported difference");
    table.appendChild(caption);
    var thead = document.createElement("thead");
    var headingRow = document.createElement("tr");
    ["Field", "Before", "After", "Category"].forEach(function (name) {
      headingRow.appendChild(element("th", name));
    });
    thead.appendChild(headingRow);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    changes.forEach(function (change) {
      var row = document.createElement("tr");
      [change && change.field, change && change.before, change && change.after, change && change.category]
        .forEach(function (value) {
          var cell = document.createElement("td");
          cell.textContent = value === null || value === undefined || value === ""
            ? "Not reported" : typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
          row.appendChild(cell);
        });
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    section.appendChild(wrap);
    return section;
  }

  function renderCandidate(candidate, index) {
    var item = element("article", null, "candidate-card");
    var record = candidate && candidate.record;
    item.appendChild(element("h4", "Candidate " + (index + 1) + " · " +
      displayStatus(candidate && candidate.approval_status), "candidate-heading"));
    item.appendChild(element("p", displayStatus(candidate && candidate.period_relationship)));
    item.appendChild(recordDetails("Primary authority consultation", candidate && candidate.authority_check));
    item.appendChild(changesTable(candidate && candidate.changes));
    item.appendChild(listSection("Evidence gaps", candidate && candidate.gaps, "No candidate gaps reported."));
    item.appendChild(recordDetails("Full candidate record · source quotes, dates, amounts, units, conditions, periods and approval evidence", record));
    return item;
  }

  function renderFinding(finding, index) {
    var card = element("article", null, "finding-card");
    var title = finding && finding.source_rule_id
      ? "Source rule " + finding.source_rule_id : "Finding " + (index + 1);
    card.appendChild(element("h3", title, "finding-title"));
    card.appendChild(element("p", "Imported rule: " + displayStatus(finding && finding.import_key)));
    var metadata = element("dl", null, "finding-meta");
    [
      ["Repository", finding && finding.repository],
      ["Path", finding && finding.path],
      ["Pinned revision", finding && finding.pinned_revision],
      ["Target revision", finding && finding.target_revision],
      ["Status", displayStatus(finding && finding.status)]
    ].forEach(function (pair) {
      metadata.appendChild(element("dt", pair[0]));
      metadata.appendChild(element("dd", pair[1] === null || pair[1] === undefined || pair[1] === ""
        ? "Not reported" : pair[1]));
    });
    card.appendChild(metadata);
    card.appendChild(listSection("Import evidence gaps", finding && finding.import_gaps, "No import gaps reported."));
    card.appendChild(listSection("Limitations", finding && finding.limitations, "No limitations reported."));
    card.appendChild(recordDetails("Full pinned record · source quotes, dates, amounts, units, conditions and periods", finding && finding.pinned_record));
    card.appendChild(recordDetails("Imported document-review adaptation", finding && finding.imported_record));
    var candidates = Array.isArray(finding && finding.candidates) ? finding.candidates : [];
    var candidateSection = element("section", null, "candidate-section");
    candidateSection.appendChild(element("h4", "Candidate records (" + candidates.length + ")"));
    if (!candidates.length) candidateSection.appendChild(element("p", "No candidate records were reported.", "page-note"));
    candidates.forEach(function (candidate, candidateIndex) {
      candidateSection.appendChild(renderCandidate(candidate, candidateIndex));
    });
    card.appendChild(candidateSection);
    if (finding && finding.replacement_search) {
      var generation = accessGeneration;
      card.appendChild(window.PolicySourceReplacements.render(
        finding, element, recordDetails, changesTable,
        function () {
          return authorized && !requestBusy && generation === accessGeneration &&
            currentIdentityKey() === identityKey;
        }
      ));
    }
    return card;
  }

  function renderData(data, live) {
    resultsRoot.replaceChildren();
    var imports = Array.isArray(data && data.imports) ? data.imports : [];
    var repositories = Array.isArray(data && data.repositories) ? data.repositories : [];
    var findings = Array.isArray(data && data.findings) ? data.findings : [];
    var changesCount = findings.reduce(function (total, finding) {
      return total + (Array.isArray(finding && finding.candidates)
        ? finding.candidates.reduce(function (candidateTotal, candidate) {
          return candidateTotal + (Array.isArray(candidate && candidate.changes) ? candidate.changes.length : 0);
        }, 0) : 0);
    }, 0);
    var gapCount = findings.reduce(function (total, finding) {
      total += Array.isArray(finding && finding.import_gaps) ? finding.import_gaps.length : 0;
      total += Array.isArray(finding && finding.limitations) ? finding.limitations.length : 0;
      return total + (Array.isArray(finding && finding.candidates)
        ? finding.candidates.reduce(function (sum, candidate) {
          return sum + (Array.isArray(candidate && candidate.gaps) ? candidate.gaps.length : 0);
        }, 0) : 0);
    }, 0);

    var summary = element("section", null, "comparison-summary");
    summary.setAttribute("aria-labelledby", "comparison-summary-heading");
    summary.appendChild(element("h3", live ? "Live comparison" : "Packaged import scope", null));
    summary.querySelector("h3").id = "comparison-summary-heading";
    summary.appendChild(element("p", live
      ? "The comparison request finished. Check findings for unavailable access or source gaps. No benefit rules were changed."
      : "Packaged scope loaded. This request did not contact source repositories."));
    var facts = element("dl", null, "facts comparison-facts");
    [["Imports", imports.length], ["Repositories", repositories.length], ["Findings", findings.length],
      ["Reported field changes", changesCount], ["Evidence gaps and limitations", gapCount]].forEach(function (pair) {
      var fact = document.createElement("div");
      fact.appendChild(element("dt", pair[0]));
      fact.appendChild(element("dd", pair[1]));
      facts.appendChild(fact);
    });
    summary.appendChild(facts);
    resultsRoot.appendChild(summary);
    resultsRoot.appendChild(element("h3", "Scope"));
    resultsRoot.appendChild(recordDetails("Scope details", data && data.scope));

    var importSection = element("section", null, "comparison-data-section");
    importSection.appendChild(element("h3", "Configured imports (" + imports.length + ")"));
    if (!imports.length) importSection.appendChild(element("p", "No packaged imports are available.", "page-note"));
    imports.forEach(function (item) {
      importSection.appendChild(recordDetails("Import · " + displayStatus(item && item.import_key), item));
    });
    resultsRoot.appendChild(importSection);

    var repoSection = element("section", null, "comparison-data-section");
    repoSection.appendChild(element("h3", "Repositories (" + repositories.length + ")"));
    if (!repositories.length) repoSection.appendChild(element("p", "No repositories are reported.", "page-note"));
    repositories.forEach(function (repository) {
      var row = element("article", null, "repository-row");
      row.appendChild(element("h4", displayStatus(repository && repository.status)));
      var dl = document.createElement("dl");
      [["Repository", repository && repository.repository], ["Pinned revision", repository && repository.pinned_revision],
        ["Target revision", repository && repository.target_revision], ["Detail", repository && repository.detail]]
        .forEach(function (pair) {
          dl.appendChild(element("dt", pair[0]));
          dl.appendChild(element("dd", pair[1] === null || pair[1] === undefined || pair[1] === ""
            ? "Not reported" : pair[1]));
        });
      row.appendChild(dl);
      repoSection.appendChild(row);
    });
    resultsRoot.appendChild(repoSection);

    var findingSection = element("section", null, "comparison-data-section");
    findingSection.appendChild(element("h3", "Source findings (" + findings.length + ")"));
    if (!findings.length) findingSection.appendChild(element("p", "No source findings are reported.", "page-note"));
    findings.forEach(function (finding, index) { findingSection.appendChild(renderFinding(finding, index)); });
    resultsRoot.appendChild(findingSection);
    resultsRoot.hidden = false;
  }

  function showRetryButton() {
    var retry = element("button", "Retry packaged scope", "button-secondary");
    retry.type = "button";
    retry.addEventListener("click", loadPackagedScope);
    workspaceStatus.appendChild(retry);
  }

  async function loadPackagedScope() {
    if (!authorized || requestBusy) return;
    var generation = accessGeneration;
    requestBusy = true;
    runButton.disabled = true;
    resultsRoot.replaceChildren();
    resultsRoot.hidden = true;
    workspaceStatus.replaceChildren(element("p", "Loading packaged import scope…", "loading"));
    workspaceStatus.focus();
    try {
      var data = await authenticatedRequest("/api/v1/studio/imported-sources", "GET", generation);
      if (!data || generation !== accessGeneration || !authorized) return;
      packagedData = data;
      renderData(data, false);
      workspaceStatus.replaceChildren(element("p", "Packaged scope loaded. No repository network request was made."));
      workspaceStatus.focus();
      runButton.disabled = false;
    } catch (error) {
      if (generation !== accessGeneration) return;
      if (authorized) {
        workspaceStatus.replaceChildren(element("p", "The packaged import scope could not be loaded. " + error.message));
        workspaceStatus.focus();
        showRetryButton();
        runButton.disabled = true;
      }
    } finally {
      if (generation === accessGeneration) requestBusy = false;
    }
  }

  async function runLiveComparison() {
    if (!authorized || !packagedData || requestBusy) return;
    var generation = accessGeneration;
    requestBusy = true;
    runButton.disabled = true;
    workspaceStatus.replaceChildren(element("p", "Comparing pinned sources with their targets…", "loading"));
    workspaceStatus.focus();
    resultsRoot.replaceChildren();
    resultsRoot.hidden = true;
    try {
      var repositories = repositoriesInput.value.split(",").map(function (name) {
        return name.trim();
      }).filter(Boolean);
      var data = await authenticatedRequest("/api/v1/studio/imported-sources", "POST", generation, {
        replacement_repositories: repositories
      });
      if (!data || generation !== accessGeneration || !authorized) return;
      packagedData = data;
      renderData(data, true);
      workspaceStatus.replaceChildren(element("p", "Live comparison completed."));
      workspaceStatus.focus();
    } catch (error) {
      if (generation !== accessGeneration) return;
      if (authorized) {
        workspaceStatus.replaceChildren(element("p", "The live comparison did not complete. " + error.message));
        workspaceStatus.focus();
        showRetryButton();
      }
    } finally {
      if (generation === accessGeneration) {
        requestBusy = false;
        runButton.disabled = !authorized || !packagedData;
      }
    }
  }

  async function updateAccess(state) {
    var nextKey = currentIdentityKey(state);
    if (nextKey !== identityKey) {
      identityKey = nextKey;
      ++accessGeneration;
      clearProtectedData(nextKey ? "Checking Owner access…" : "Owner access is required.");
    }
    if (!clerk || !clerk.user) {
      ++accessGeneration;
      identityKey = "";
      clearProtectedData("Sign in with the Owner role to access imported source records.");
      signOutButton.hidden = true;
      signInMount.hidden = false;
      organizationMount.hidden = true;
      showAuthMessage("Sign in to check policy-owner access.", "info");
      if (!signInMount.dataset.mounted) {
        clerk.mountSignIn(signInMount);
        signInMount.dataset.mounted = "true";
      }
      return;
    }
    signInMount.hidden = true;
    organizationMount.hidden = false;
    signOutButton.hidden = false;
    if (!organizationMount.dataset.mounted) {
      clerk.mountOrganizationSwitcher(organizationMount, { hidePersonal: true });
      organizationMount.dataset.mounted = "true";
    }
    if (verifiedKey === nextKey && authorized) return;
    var generation = accessGeneration;
    authorized = false;
    verifiedKey = "";
    clearProtectedData("Checking Owner access. No imported records are currently displayed.");
    showAuthMessage("Checking role and organization access…", "info");
    try {
      var me = await authenticatedRequest("/api/v1/staff/me", "GET", generation);
      if (!me || generation !== accessGeneration || currentIdentityKey(state) !== identityKey) return;
      if (me.can_publish_policy !== true) {
        clearProtectedData("Access is unavailable for this account. The protected comparison requires Owner authorization.");
        showAuthMessage("Owner access was not granted. Choose the configured policy-owner organization or sign in with an authorized account.", "warning");
        verifiedKey = nextKey;
        return;
      }
      authorized = true;
      verifiedKey = nextKey;
      workspace.hidden = false;
      runButton.disabled = true;
      workspaceStatus.replaceChildren(element("p", "Owner access confirmed. Loading packaged import scope…"));
      showAuthMessage("Owner access confirmed for this sign-in and organization.", "success");
      await loadPackagedScope();
    } catch (error) {
      if (generation !== accessGeneration) return;
      clearProtectedData("Protected source data is unavailable until Owner access is confirmed.");
      showAuthMessage(error.message + " Select the configured policy-owner organization if needed.", error.status === 403 ? "warning" : "error");
    }
  }

  runButton.addEventListener("click", runLiveComparison);
  signOutButton.addEventListener("click", async function () {
    ++accessGeneration;
    identityKey = "";
    clearProtectedData("You are signed out. Sign in again to inspect imported sources.");
    showAuthMessage("Signing out. Protected data has been cleared.", "info");
    try { await clerk.signOut(); } catch (error) {
      showAuthMessage(error.message + " Protected source data remains cleared.", "error");
    }
  });

  (async function initialize() {
    try {
      var response = await fetch("/api/v1/staff/config", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error("Sign-in configuration could not be checked.");
      var config = await response.json();
      if (!config.configured) throw new Error("Owner sign-in is not configured.");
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
      clearProtectedData("Protected source data is unavailable. Sign-in setup must be restored before continuing.");
      showAuthMessage(error.message + " Reload to retry sign-in setup.", "error");
      var retry = element("button", "Reload to retry", "button-secondary");
      retry.type = "button";
      retry.addEventListener("click", function () { window.location.reload(); });
      authStatus.appendChild(document.createTextNode(" "));
      authStatus.appendChild(retry);
    }
  })();
})();
