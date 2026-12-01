(function () {
  "use strict";
  var result = document.getElementById("monitor-result");
  var windowsButton = document.getElementById("monitor-windows");
  var coverageButton = document.getElementById("monitor-coverage");
  var sourcesButton = document.getElementById("monitor-sources");
  var busy = false;
  document.getElementById("monitor-date").value = PolicyUI.getStoredContext().as_of_date;

  function node(tag, text) {
    var element = document.createElement(tag);
    element.textContent = text;
    return element;
  }

  function updateAccess() {
    var identity = OwnerPublishing.identity;
    var isOwner = identity && identity.role === "owner";
    sourcesButton.disabled = busy || !isOwner;
    windowsButton.disabled = busy;
    coverageButton.disabled = busy;
    document.getElementById("monitor-access").textContent = isOwner
      ? "Owner access confirmed. Live checks report source changes for review, not legal currency."
      : "Owner sign-in is required for live source requests. Stored-date checks remain public.";
  }

  function renderWindows(report) {
    result.appendChild(node("h3", "Stored policy-date results"));
    result.appendChild(node("p", report.verification_scope));
    var counts = document.createElement("ul");
    Object.keys(report.counts).forEach(function (status) {
      counts.appendChild(node("li", status.replace(/_/g, " ") + ": " + report.counts[status]));
    });
    result.appendChild(counts);
    var details = document.createElement("details");
    details.appendChild(node("summary", "Inspect " + report.parameters.length + " parameter versions"));
    var list = document.createElement("ul");
    report.parameters.forEach(function (parameter) {
      list.appendChild(node("li", parameter.jurisdiction + " · " + parameter.key + " · " +
        parameter.dimension + " · " + parameter.effective_from + " to " +
        (parameter.effective_to || "open end") + " (end exclusive) · " +
        parameter.status.replace(/_/g, " ")));
    });
    details.appendChild(list);
    result.appendChild(details);
  }

  async function run(mode) {
    var live = mode === "live";
    var sourceReport = mode !== "windows";
    var date = document.getElementById("monitor-date");
    var days = document.getElementById("monitor-days");
    if (!date.reportValidity() || !days.reportValidity()) return;
    busy = true;
    updateAccess();
    result.replaceChildren(node("p", live ? "Checking official federal APIs…" : "Checking stored dates…"));
    result.setAttribute("aria-busy", "true");
    var query = "?as_of_date=" + encodeURIComponent(date.value) +
      "&warn_days=" + encodeURIComponent(days.value);
    try {
      var report = live
        ? await OwnerPublishing.request("/api/v1/staleness/sources" + query, {})
        : await PolicyUI.apiGet("/api/v1/staleness/" + (sourceReport ? "sources" : "windows") + query);
      result.replaceChildren();
      renderWindows(sourceReport ? report.parameter_windows : report);
      if (sourceReport) {
        result.appendChild(node("h3", "Federal source check: " + report.live_api_status));
        result.appendChild(node("p", report.scope));
        result.appendChild(node("p", "Parameters without a recognized monitored reference: " +
          report.unmonitored_parameter_ids.length + ". Review their sources separately."));
        var list = document.createElement("ul");
        report.findings.forEach(function (finding) {
          list.appendChild(node("li", finding.citation + " · " + finding.status +
            " · " + finding.detail));
        });
        result.appendChild(list);
        var uncovered = document.createElement("details");
        uncovered.appendChild(node("summary", "Inspect unmonitored parameter IDs"));
        var ids = document.createElement("ul");
        report.unmonitored_parameter_ids.forEach(function (id) { ids.appendChild(node("li", id)); });
        uncovered.appendChild(ids);
        result.appendChild(uncovered);
      }
    } catch (error) {
      result.replaceChildren(node("p", "The check was not completed: " + error.message));
    } finally {
      busy = false;
      result.removeAttribute("aria-busy");
      updateAccess();
      result.focus();
    }
  }

  windowsButton.addEventListener("click", function () { run("windows"); });
  coverageButton.addEventListener("click", function () { run("coverage"); });
  sourcesButton.addEventListener("click", function () { run("live"); });
  window.addEventListener("owner-access-changed", updateAccess);
  updateAccess();
})();
