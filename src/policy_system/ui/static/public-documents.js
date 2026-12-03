(function () {
  "use strict";
  var scanForm = document.getElementById("public-scan-form");
  var scanResult = document.getElementById("public-scan-result");
  var payForm = document.getElementById("pay-conversion-form");
  var payResult = document.getElementById("pay-conversion-result");
  var applyButton = document.getElementById("apply-pay");
  var programSelect = document.getElementById("document-program");
  var jurisdictionSelect = document.getElementById("document-jurisdiction");
  var purposeSelect = document.getElementById("document-purpose");
  var stageSelect = document.getElementById("document-case-stage");
  var asOfInput = document.getElementById("document-as-of-date");
  var coverageStatus = document.getElementById("document-rule-coverage");
  var converted = null;
  var generation = 0;
  var payGeneration = 0;
  var scopes = [];

  function node(tag, text) {
    var element = document.createElement(tag);
    element.textContent = text;
    return element;
  }
  function invalidatePay() {
    payGeneration += 1;
    converted = null;
    applyButton.disabled = true;
    payResult.replaceChildren();
    document.getElementById("pay-application-status").textContent = "";
  }
  async function readResponse(response) {
    var body = await response.json();
    if (!response.ok) {
      throw new Error(PolicyUI.errorFromResponse(response.status, body));
    }
    return body;
  }
  function localDateString() {
    var now = new Date();
    var month = String(now.getMonth() + 1).padStart(2, "0");
    var day = String(now.getDate()).padStart(2, "0");
    return now.getFullYear() + "-" + month + "-" + day;
  }
  function selectedScope() {
    return scopes.find(function (scope) {
      return scope.program === programSelect.value &&
        scope.jurisdiction === jurisdictionSelect.value;
    });
  }
  async function updateRuleCoverage() {
    var scope = selectedScope();
    if (!scope || !asOfInput.value || !purposeSelect.value || !stageSelect.value) {
      coverageStatus.textContent =
        "Choose a program, jurisdiction, date, purpose, and review stage to check rule coverage.";
      return;
    }
    coverageStatus.textContent = "Checking the stored source-backed rule.";
    var params = new URLSearchParams({
      program: programSelect.value,
      jurisdiction: jurisdictionSelect.value,
      as_of_date: asOfInput.value,
      verification_purpose: purposeSelect.value,
      case_stage: stageSelect.value
    });
    try {
      var rules = await readResponse(await fetch(
        "/api/v1/document-verification/rules?" + params.toString(),
        { headers: { Accept: "application/json" }, cache: "no-store" }
      ));
      coverageStatus.textContent = rules.length
        ? "A source-backed rule is available: " + rules[0].citation + ". A human must review any document evidence."
        : "No source-backed document rule is stored for this selection. The scan will not mark evidence as verified.";
    } catch (error) {
      coverageStatus.textContent = "Rule coverage could not be checked: " + error.message;
    }
  }
  function renderVerificationAssessment(container, assessment) {
    if (!assessment) {
      container.appendChild(node("p", "Select a program, jurisdiction, policy date, purpose, and stage to run a source check."));
      return;
    }
    var panel = document.createElement("section");
    panel.className = assessment.status === "CANDIDATE_FOUND_REQUIRES_REVIEW"
      ? "alert alert-warning"
      : "alert alert-info";
    panel.setAttribute("aria-label", "Document evidence rule check");
    panel.appendChild(node("h3", "Rule check: " + assessment.status.replaceAll("_", " ").toLowerCase()));
    panel.appendChild(node("p", assessment.summary));
    if (assessment.source_scope_note) {
      panel.appendChild(node("p", "Coverage: " + assessment.source_scope_note));
    }
    if (assessment.human_review_required) {
      panel.appendChild(node("p", "A person must compare the document with the source and decide whether it is acceptable. This is not an eligibility decision."));
    }
    if (assessment.citation) {
      panel.appendChild(node("p", "Source: " + assessment.citation));
    }
    if (assessment.source_url) {
      try {
        var sourceUrl = new URL(assessment.source_url);
        if (sourceUrl.protocol === "https:" && !sourceUrl.username && !sourceUrl.password) {
          var sourceLink = document.createElement("a");
          sourceLink.href = sourceUrl.href;
          sourceLink.target = "_blank";
          sourceLink.rel = "noopener noreferrer";
          sourceLink.textContent = "Open the governing source";
          panel.appendChild(sourceLink);
        }
      } catch (_error) {}
    }
    if (assessment.source_quote) {
      var details = document.createElement("details");
      details.appendChild(node("summary", "Read the source text used by this check"));
      details.appendChild(node("p", assessment.source_quote));
      panel.appendChild(details);
    }
    container.appendChild(panel);
  }
  function loadDocumentVerificationCatalog() {
    asOfInput.value = document.getElementById("as-of-date").value || localDateString();
    fetch("/api/v1/document-verification/catalog", {
      headers: { Accept: "application/json" }, cache: "no-store"
    }).then(function (response) {
      if (!response.ok) throw new Error("Program list could not be loaded.");
      return response.json();
    }).then(function (catalog) {
      scopes = catalog.scopes || [];
      purposeSelect.replaceChildren(new Option("Choose a purpose", ""));
      (catalog.verification_purposes || []).forEach(function (item) {
        purposeSelect.add(new Option(item.label, item.value));
      });
      stageSelect.replaceChildren(new Option("Choose a stage", ""));
      (catalog.case_stages || []).forEach(function (item) {
        stageSelect.add(new Option(item.label, item.value));
      });
      var programs = Array.from(new Set(scopes.map(function (scope) { return scope.program; })))
        .sort(function (a, b) { return a.localeCompare(b); });
      programSelect.replaceChildren(new Option("Choose a program", ""));
      programs.forEach(function (program) { programSelect.add(new Option(program, program)); });
      programSelect.addEventListener("change", function () {
        var jurisdictions = Array.from(new Set(scopes.filter(function (scope) {
          return scope.program === programSelect.value;
        }).map(function (scope) { return scope.jurisdiction; }))).sort();
        jurisdictionSelect.replaceChildren(new Option("Choose a jurisdiction", ""));
        jurisdictions.forEach(function (jurisdiction) {
          jurisdictionSelect.add(new Option(jurisdiction.toUpperCase(), jurisdiction));
        });
        jurisdictionSelect.disabled = jurisdictions.length === 0;
        updateRuleCoverage();
      });
      [jurisdictionSelect, purposeSelect, stageSelect, asOfInput].forEach(function (input) {
        input.addEventListener("change", updateRuleCoverage);
      });
    }).catch(function (error) {
      coverageStatus.textContent = error.message;
    });
  }
  loadDocumentVerificationCatalog();
  scanForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    var file = document.getElementById("public-document-file").files[0];
    if (!file) return;
    if (!programSelect.value || !jurisdictionSelect.value || !asOfInput.value ||
        !purposeSelect.value || !stageSelect.value) {
      scanResult.replaceChildren(node("p", "Choose all verification details before scanning."));
      return;
    }
    if (file.size > 12 * 1024 * 1024) {
      scanResult.replaceChildren(node("p", "Choose a document no larger than 12 MiB."));
      return;
    }
    var current = ++generation;
    invalidatePay();
    var payAtStart = payGeneration;
    payForm.reset();
    var button = document.getElementById("public-scan-button");
    button.disabled = true;
    scanResult.replaceChildren(node("p", "Reading the document locally on this service and checking for evidence relevant to the selected source-backed rule. The document is not sent to an external AI provider."));
    scanResult.setAttribute("aria-busy", "true");
    try {
      var params = new URLSearchParams({
        program: programSelect.value,
        jurisdiction: jurisdictionSelect.value,
        as_of_date: asOfInput.value,
        verification_purpose: purposeSelect.value,
        case_stage: stageSelect.value
      });
      var data = await readResponse(await fetch("/api/v1/documents/analyze?" + params.toString(), {
        method: "POST", body: file, headers: { "Content-Type": file.type },
        cache: "no-store"
      }));
      if (current !== generation) return;
      scanResult.replaceChildren(node("h3", "Extraction ready for your review"),
        node("p", "Document categories: " + (data.document_types || [data.document_type])
          .map(PolicyUI.documentTypeLabel).join(", ") +
          ". Method: " + PolicyUI.documentMethodLabel(data.extraction_method) +
          ". Text recognition ran on this service's server without sending the file to an external AI provider. " +
          "Check the original; no facts have been applied."));
      var quality = data.extraction_quality || {};
      scanResult.appendChild(node(
        "p", "Text check: " + (quality.guidance || "Review the original document.")
      ));
      renderVerificationAssessment(scanResult, data.verification_assessment);
      var details = document.createElement("details");
      details.appendChild(node("summary", "Inspect extracted text — may include personal information"));
      var text = node("p", data.extracted_text || "No text was found.");
      text.style.whiteSpace = "pre-wrap";
      details.appendChild(text);
      scanResult.appendChild(details);
      var candidate = data.pay_candidate;
      if (payAtStart === payGeneration) {
        if (candidate.gross_pay_cents !== null) {
          document.getElementById("confirmed-pay").value = (candidate.gross_pay_cents / 100).toFixed(2);
        }
        document.getElementById("confirmed-frequency").value = candidate.pay_frequency || "";
      } else {
        scanResult.appendChild(node("p", "Your pay edits were preserved; scan suggestions did not replace them."));
      }
      scanResult.appendChild(node("p", "Suggested pay, if found, appears below. Correct both fields and convert only after checking the original."));
    } catch (error) {
      if (current === generation) scanResult.replaceChildren(node("p", "Document analysis did not finish: " + error.message));
    } finally {
      button.disabled = false;
      document.getElementById("public-document-file").value = "";
      scanResult.removeAttribute("aria-busy");
      if (current === generation) scanResult.focus();
    }
  });
  payForm.addEventListener("input", invalidatePay);
  payForm.addEventListener("change", invalidatePay);
  payForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    invalidatePay();
    var current = payGeneration;
    var pay = document.getElementById("confirmed-pay").value;
    var frequency = document.getElementById("confirmed-frequency").value;
    var cents = Math.round(Number(pay) * 100);
    if (!Number.isSafeInteger(cents) || cents < 0 || !frequency || pay === "") return;
    try {
      var data = await readResponse(await fetch("/api/v1/qc/convert-pay", {
        method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ raw_pay_cents: cents, frequency: frequency })
      }));
      if (current !== payGeneration) return;
      converted = data.monthly_converted_cents;
      payResult.replaceChildren(node("p", "Monthly pay: " + PolicyUI.formatDollars(converted) +
        " (" + data.multiplier_display + "). Source: " + data.citation));
      applyButton.disabled = false;
      payResult.focus();
    } catch (error) {
      if (current === payGeneration) payResult.replaceChildren(node("p", "Conversion failed: " + error.message));
    }
  });
  applyButton.addEventListener("click", function () {
    if (converted === null) return;
    var personId = document.getElementById("pay-person").value;
    var wages = document.getElementById(personId + "-wages");
    var status = document.getElementById("pay-application-status");
    if (!personId || !wages) {
      status.textContent = "Choose a current household member before replacing wages.";
      return;
    }
    wages.value = (converted / 100).toFixed(2);
    wages.dispatchEvent(new Event("input", { bubbles: true }));
    status.textContent = "Confirmed monthly pay replaced this person's wages for this calculation only. Run a tool below to evaluate the facts. You can edit the wages in the household form.";
    wages.focus();
  });
  document.getElementById("public-scan-clear").addEventListener("click", function () {
    generation += 1;
    scanForm.reset();
    payForm.reset();
    scanResult.replaceChildren();
    invalidatePay();
    document.getElementById("pay-application-status").textContent =
      "Scan and pay-conversion fields were cleared. Wages already applied to this calculation remain in the household form; edit them there if needed.";
  });
})();
