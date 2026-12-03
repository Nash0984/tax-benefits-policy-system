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
  var intakeId = crypto.randomUUID().replaceAll("-", "");
  var evidence = [];
  var comparisonReady = true;
  var conflicts = [];
  var comparisonGeneration = 0;
  var appliedWages = null;
  var getUploadScope = PolicyEvidence.scopeFields(
    document.getElementById("public-evidence-scope"), "public-evidence-scope", null,
    function () { return intakeId; }
  );
  var scanMessage = node("p", "");
  var evidenceList = document.createElement("div");
  scanResult.append(scanMessage, evidenceList);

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
  function invalidateEvidenceUse() {
    comparisonReady = false;
    invalidatePay();
    if (appliedWages && appliedWages.element.value === appliedWages.value) {
      appliedWages.element.value = "";
      appliedWages.element.dispatchEvent(new Event("input", { bubbles: true }));
      document.getElementById("pay-application-status").textContent =
        "Related evidence changed. Previously applied document wages were cleared; review them again.";
    }
    appliedWages = null;
    document.getElementById("convert-pay").disabled = true;
  }
  async function compareEvidence() {
    var comparison = ++comparisonGeneration;
    invalidateEvidenceUse();
    var result = await readResponse(await fetch("/api/v1/document-verification/compare", {
      method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ documents: evidence.map(function (entry) {
        return {
          document_id: entry.document_id, document_type: entry.analysis.document_type,
          evidence_scope: entry.evidence_scope,
          candidate_fields: entry.analysis.candidate_fields || {},
          pay_frequency: entry.analysis.pay_candidate.pay_frequency
        };
      }) })
    }));
    if (comparison !== comparisonGeneration) return false;
    conflicts = result.conflicts;
    comparisonReady = true;
    document.getElementById("convert-pay").disabled = conflicts.length > 0;
    renderEvidence();
    if (conflicts.length) {
      scanMessage.textContent = "Conflicting evidence needs review. No scanned pay can be applied until the differences are clarified. Correct recognition or association errors; do not change an accurate value just to make documents agree. Staff can review genuine differences in the protected workspace.";
    } else {
      scanMessage.textContent = "Extraction ready for your review. No differing candidate values were found for the same member, fact reference, and exact period. Missing facts and program acceptance still require review.";
    }
    return true;
  }
  function renderEvidence() {
    evidenceList.replaceChildren();
    evidence.forEach(function (entry, index) {
      var card = document.createElement("article");
      card.className = "section";
      card.id = "public-evidence-" + entry.document_id;
      card.tabIndex = -1;
      card.appendChild(node("h3", "Document " + (index + 1) + " · " + entry.document_id.slice(0, 8)));
      card.appendChild(node("p", "Document categories: " +
        (entry.analysis.document_types || [entry.analysis.document_type]).map(PolicyUI.documentTypeLabel).join(", ") +
        ". Text recognition ran on this service's server without sending the file to an external AI provider."));
      card.appendChild(node("p", "Method: " + PolicyUI.documentMethodLabel(entry.analysis.extraction_method) +
        ". Text check: " + (entry.analysis.extraction_quality.guidance || "Review the original document.")));
      card.appendChild(node("p", entry.context.program + " · " + entry.evidence_scope.member_id +
        " · " + entry.evidence_scope.fact_reference + " · " + entry.evidence_scope.fact_period_start +
        " through " + entry.evidence_scope.fact_period_end));
      PolicyEvidence.renderConflicts(card, {
        conflicts: conflicts.filter(function (conflict) {
          return conflict.sources.some(function (source) { return source.document_id === entry.document_id; });
        })
      });
      renderVerificationAssessment(card, entry.analysis.verification_assessment);
      renderEvidenceRecheck(card, entry.context, entry.analysis, entry);
      var details = document.createElement("details");
      details.appendChild(node("summary", "Inspect extracted text — may include personal information"));
      var text = node("p", entry.analysis.extracted_text || "No text was found.");
      text.style.whiteSpace = "pre-wrap";
      details.appendChild(text);
      card.appendChild(details);
      var choose = node("button", "Review this document's pay");
      choose.type = "button";
      choose.disabled = !comparisonReady || conflicts.length > 0;
      choose.addEventListener("click", function () {
        invalidatePay();
        var candidate = entry.analysis.pay_candidate;
        document.getElementById("confirmed-pay").value = candidate.gross_pay_cents == null
          ? "" : String(candidate.gross_pay_cents / 100);
        document.getElementById("confirmed-frequency").value = candidate.pay_frequency || "";
        document.getElementById("confirmed-pay").focus();
      });
      card.appendChild(choose);
      evidenceList.appendChild(card);
    });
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
    coverageStatus.textContent = "Checking the stored source-linked rule.";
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
        ? "A stored source-linked rule is available: " + rules[0].citation + ". A person must decide whether the document supports it."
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
    if (Array.isArray(assessment.requirements) && assessment.requirements.length) {
      var requirements = document.createElement("ul");
      requirements.setAttribute("aria-label", "Requirements checked");
      assessment.requirements.forEach(function (requirement) {
        var item = document.createElement("li");
        item.appendChild(node("strong", requirement.rule_key + ": "));
        item.appendChild(node("span", String(requirement.status || "").replaceAll("_", " ").toLowerCase()));
        if (requirement.candidate_fields && requirement.candidate_fields.length) {
          item.appendChild(node("p", "Candidate facts: " + requirement.candidate_fields.join(", ")));
        }
        if (requirement.source_scope_note) {
          item.appendChild(node("p", "Source scope: " + requirement.source_scope_note));
        }
        item.appendChild(node("p", "Source: " + requirement.citation));
        if (requirement.effective_from) {
          item.appendChild(node(
            "p",
            "Effective " + PolicyUI.formatPeriod(requirement.effective_from, requirement.effective_to)
          ));
        }
        try {
          var ruleUrl = new URL(requirement.source_url);
          if (ruleUrl.protocol === "https:" && !ruleUrl.username && !ruleUrl.password) {
            var ruleLink = document.createElement("a");
            ruleLink.href = ruleUrl.href;
            ruleLink.target = "_blank";
            ruleLink.rel = "noopener noreferrer";
            ruleLink.textContent = "Open this requirement's source";
            item.appendChild(ruleLink);
          }
        } catch (_error) {}
        if (requirement.source_quote) {
          var sourceDetails = document.createElement("details");
          sourceDetails.appendChild(node("summary", "Read the source text"));
          sourceDetails.appendChild(node("blockquote", requirement.source_quote));
          item.appendChild(sourceDetails);
        }
        requirements.appendChild(item);
      });
      panel.appendChild(requirements);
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
  function renderEvidenceRecheck(container, context, analysis, entry) {
    var section = document.createElement("section");
    section.className = "section";
    section.appendChild(node("h3", "Correct a candidate and recheck"));
    section.appendChild(node(
      "p",
      "Correct recognition or association errors, then rerun the stored rules and compare this intake again. Rechecking invalidates previously applied document pay. Accurate but different values need human review, not editing just to make them match."
    ));
    var form = document.createElement("form");
    var suffix = "-" + entry.document_id;
    var getCorrectedScope = PolicyEvidence.scopeFields(
      form, "public-recheck" + suffix, entry.evidence_scope, intakeId
    );
    var getOtherFacts = PolicyEvidence.otherCandidateFields(
      form, "public-recheck" + suffix, analysis.candidate_fields || {}
    );
    var typeField = document.createElement("div");
    typeField.className = "field";
    var typeLabel = node("label", "Recognized document type");
    var typeSelect = document.createElement("select");
    typeSelect.required = true;
    typeSelect.id = "public-recheck-document-type" + suffix;
    [
      ["paystub", "Pay statement"],
      ["award_notice", "Benefit award notice"],
      ["utility_bill", "Utility bill"],
      ["property_tax_record", "Property tax record"],
      ["rent_certificate", "Rent certificate"],
      ["lease_or_rent_receipt", "Lease or rent receipt"],
      ["medical_expense", "Medical expense record"],
      ["relationship_document", "Relationship document"],
      ["age_record", "Age record"],
      ["identity_document", "Identity document"],
      ["citizenship_immigration_document", "Citizenship or immigration record"],
      ["disability_record", "Disability record"],
      ["business_income_record", "Business income record"],
      ["death_certificate", "Death certificate"],
      ["employer_work_location_record", "Employer or work-location record"],
      ["community_engagement_record", "Community engagement record"],
      ["school_enrollment_record", "School or training enrollment record"],
      ["tax_document", "Tax document"],
      ["unknown", "Not identified"]
    ].forEach(function (entry) {
      typeSelect.add(new Option(entry[1], entry[0]));
    });
    typeSelect.value = analysis.document_type || "unknown";
    typeLabel.htmlFor = typeSelect.id;
    typeField.append(typeLabel, typeSelect);
    form.appendChild(typeField);
    var payField = document.createElement("div");
    payField.className = "field";
    var payLabel = node("label", "Gross pay for one pay period, in dollars");
    var payInput = document.createElement("input");
    payInput.type = "number";
    payInput.min = "0";
    payInput.step = "0.01";
    payInput.inputMode = "decimal";
    payInput.id = "public-recheck-gross-pay" + suffix;
    var payCandidate = analysis.pay_candidate || {};
    if (payCandidate.gross_pay_cents != null) {
      payInput.value = (payCandidate.gross_pay_cents / 100).toFixed(2);
    }
    payLabel.htmlFor = payInput.id;
    payField.append(payLabel, payInput);
    form.appendChild(payField);
    var frequencyField = document.createElement("div");
    frequencyField.className = "field";
    var frequencyLabel = node("label", "Pay frequency");
    var frequencySelect = document.createElement("select");
    frequencySelect.id = "public-recheck-frequency" + suffix;
    frequencySelect.add(new Option("Choose a pay frequency", ""));
    [
      ["weekly", "Weekly"],
      ["biweekly", "Every two weeks"],
      ["semimonthly", "Twice a month"],
      ["monthly", "Monthly"]
    ].forEach(function (entry) {
      frequencySelect.add(new Option(entry[1], entry[0]));
    });
    frequencySelect.value = payCandidate.pay_frequency || "";
    frequencyLabel.htmlFor = frequencySelect.id;
    frequencyField.append(frequencyLabel, frequencySelect);
    form.appendChild(frequencyField);
    var submit = node("button", "Recheck this document");
    form.appendChild(submit);
    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      var candidateFields;
      var correctedScope;
      try {
        candidateFields = getOtherFacts();
        correctedScope = getCorrectedScope();
      } catch (error) {
        section.appendChild(node("p", error.message));
        return;
      }
      if (payInput.value !== "") {
        var cents = Math.round(Number(payInput.value) * 100);
        if (!Number.isSafeInteger(cents) || cents < 0) {
          section.appendChild(node("p", "Enter a nonnegative gross-pay amount or leave it blank."));
          payInput.focus();
          return;
        }
        candidateFields.gross_pay_cents = cents;
      }
      submit.disabled = true;
      var scanGeneration = generation;
      invalidateEvidenceUse();
      section.setAttribute("aria-busy", "true");
      try {
        var response = await fetch("/api/v1/document-verification/assess", {
          method: "POST",
          cache: "no-store",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(Object.assign({}, context, {
            document_type: typeSelect.value,
            candidate_fields: candidateFields,
            pay_frequency: frequencySelect.value || null
          }))
        });
        var assessed = await readResponse(response);
        if (scanGeneration !== generation) return;
        entry.evidence_scope = correctedScope;
        entry.analysis = Object.assign({}, analysis, {
          document_type: typeSelect.value,
          document_types: [typeSelect.value],
          candidate_fields: candidateFields,
          verification_assessment: assessed,
          pay_candidate: {
            gross_pay_cents: candidateFields.gross_pay_cents == null
              ? null : candidateFields.gross_pay_cents,
            pay_frequency: frequencySelect.value || null
          }
        });
        await compareEvidence();
      } catch (error) {
        section.appendChild(node("p", "The recheck did not finish: " + error.message));
      } finally {
        submit.disabled = false;
        section.removeAttribute("aria-busy");
      }
    });
    section.appendChild(form);
    container.appendChild(section);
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
    if (evidence.length >= 25) {
      scanMessage.textContent = "This intake has 25 documents. Clear this intake before starting another.";
      return;
    }
    if (!programSelect.value || !jurisdictionSelect.value || !asOfInput.value ||
        !purposeSelect.value || !stageSelect.value) {
      scanMessage.textContent = "Choose all verification details before scanning.";
      return;
    }
    if (file.size > 12 * 1024 * 1024) {
      scanMessage.textContent = "Choose a document no larger than 12 MiB.";
      return;
    }
    var current = ++generation;
    var uploadScope;
    try { uploadScope = getUploadScope(); }
    catch (error) { scanMessage.textContent = error.message; return; }
    invalidateEvidenceUse();
    var payAtStart = payGeneration;
    payForm.reset();
    var button = document.getElementById("public-scan-button");
    button.disabled = true;
    scanMessage.textContent = "Reading the document locally on this service and checking for evidence relevant to the selected stored rule. The document is not sent to an external AI provider.";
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
      scanMessage.textContent = "Extraction ready for your review. Check the original; no facts have been applied.";
      var recheckContext = Object.fromEntries(params.entries());
      data.candidate_fields = data.pay_candidate.gross_pay_cents == null
        ? {} : { gross_pay_cents: data.pay_candidate.gross_pay_cents };
      evidence.push({
        document_id: crypto.randomUUID().replaceAll("-", ""), context: recheckContext,
        evidence_scope: uploadScope, analysis: data
      });
      if (!await compareEvidence()) return;
      if (current !== generation) return;
      var candidate = data.pay_candidate;
      if (payAtStart + 1 === payGeneration && !conflicts.length) {
        if (candidate.gross_pay_cents !== null) {
          document.getElementById("confirmed-pay").value = (candidate.gross_pay_cents / 100).toFixed(2);
        }
        document.getElementById("confirmed-frequency").value = candidate.pay_frequency || "";
      } else {
        scanMessage.textContent += " Your pay edits were preserved; scan suggestions did not replace them.";
      }
      if (!conflicts.length) scanMessage.textContent += " Review suggested pay below before converting.";
    } catch (error) {
      if (current === generation) {
        renderEvidence();
        scanMessage.textContent = "Document analysis or comparison did not finish: " + error.message +
          ". Pay use remains blocked until a successful recheck or this intake is cleared.";
      }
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
    if (!comparisonReady || conflicts.length) {
      payResult.replaceChildren(node("p", "Review conflicting evidence before using scanned pay."));
      return;
    }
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
    if (converted === null || !comparisonReady || conflicts.length) return;
    var personId = document.getElementById("pay-person").value;
    var wages = document.getElementById(personId + "-wages");
    var status = document.getElementById("pay-application-status");
    if (!personId || !wages) {
      status.textContent = "Choose a current household member before replacing wages.";
      return;
    }
    wages.value = (converted / 100).toFixed(2);
    appliedWages = { element: wages, value: wages.value };
    wages.dispatchEvent(new Event("input", { bubbles: true }));
    status.textContent = "Confirmed monthly pay replaced this person's wages for this calculation only. Run a tool below to evaluate the facts. You can edit the wages in the household form.";
    wages.focus();
  });
  document.getElementById("public-scan-clear").addEventListener("click", function () {
    generation += 1;
    comparisonGeneration += 1;
    invalidateEvidenceUse();
    evidence = [];
    conflicts = [];
    comparisonReady = true;
    intakeId = crypto.randomUUID().replaceAll("-", "");
    scanForm.reset();
    payForm.reset();
    evidenceList.replaceChildren();
    scanMessage.textContent = "";
    document.getElementById("convert-pay").disabled = false;
    invalidatePay();
    document.getElementById("pay-application-status").textContent =
      "This intake, its evidence, and pay-conversion fields were cleared. Any unchanged wages applied from this intake were cleared too.";
  });
})();
