(function () {
  "use strict";

  PolicyUI.initGlobalHeader();
  var API = "/api/v1/partners";
  var statusRegion = document.getElementById("partner-status");
  var signInPanel = document.getElementById("sign-in-panel");
  var workspace = document.getElementById("workspace");
  var clerk = null;
  var principal = null;
  var organizations = [];
  var records = [];
  var dataLoadSequence = 0;
  var pendingSubmission = null;
  var identityKey = "";
  var identityGeneration = 0;
  var organizationMounted = false;

  function updateOrganizationControl() {
    document.getElementById("partner-auth-controls").hidden = !clerk || !clerk.user;
    if (clerk && clerk.user && !organizationMounted) {
      clerk.mountOrganizationSwitcher(document.getElementById("partner-organization"), { hidePersonal: true });
      organizationMounted = true;
    }
  }

  function loadClerkScript(url, attributes) {
    return new Promise(function (resolve, reject) {
      var script = document.createElement("script");
      script.src = url;
      script.crossOrigin = "anonymous";
      Object.entries(attributes || {}).forEach(function (entry) {
        script.setAttribute(entry[0], entry[1]);
      });
      script.onload = resolve;
      script.onerror = function () { reject(new Error("The configured Clerk library could not be loaded.")); };
      document.head.appendChild(script);
    });
  }

  function el(tag, text, className) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function showStatus(message, kind) {
    var alert = el("p", message, "alert " + (kind || "alert-info"));
    statusRegion.replaceChildren(alert);
  }

  function showSignInSetupFailure(message, kind) {
    showStatus(
      message + " Reload to retry sign-in setup; unsaved page entries will be lost.",
      kind || "alert-error"
    );
    var retry = el("button", "Reload to retry", "button-secondary");
    retry.type = "button";
    retry.addEventListener("click", function () { window.location.reload(); });
    statusRegion.appendChild(retry);
  }

  function safeDate(value) {
    if (!value) return "Not provided";
    var date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat("en-US", { dateStyle: "medium" }).format(date);
  }

  function normalizeError(body, fallback) {
    if (body && typeof body.detail === "string") return body.detail;
    if (body && Array.isArray(body.detail)) {
      return body.detail.map(function (item) {
        return (item.loc || []).slice(-1)[0] + ": " + item.msg;
      }).join(" ");
    }
    return fallback;
  }

  function clearWorkspace() {
    identityGeneration += 1;
    principal = null;
    organizations = [];
    records = [];
    pendingSubmission = null;
    var submissionForm = document.getElementById("submission-form");
    if (submissionForm) {
      submissionForm.reset();
      setSubmissionFieldsLocked(false);
      document.getElementById("discard-pending-submission").hidden = true;
      var submitButton = document.getElementById("submit-certification");
      submitButton.textContent = "Submit for independent review";
    }
    workspace.hidden = true;
    document.getElementById("organization-section").hidden = true;
    document.getElementById("registration-section").hidden = true;
    document.getElementById("submission-section").hidden = true;
    document.getElementById("records-section").hidden = true;
    document.getElementById("organization-list").replaceChildren();
    document.getElementById("record-list").replaceChildren();
    document.getElementById("agency-org-id").replaceChildren(new Option("Choose an active agency link", ""));
    document.getElementById("partner-identity").textContent = "";
    document.getElementById("role-explanation").textContent = "";
    document.getElementById("registration-form").reset();
  }

  async function token() {
    if (!clerk || !clerk.session) throw new Error("Your Clerk session is no longer available. Sign in again.");
    var value = await clerk.session.getToken();
    if (!value) throw new Error("Your session token could not be obtained. Sign in again.");
    return value;
  }

  async function api(path, options) {
    var bearer = await token();
    var settings = Object.assign({ credentials: "same-origin", headers: {} }, options || {});
    settings.headers = Object.assign({ Accept: "application/json", Authorization: "Bearer " + bearer }, settings.headers || {});
    var response = await fetch(path, settings);
    var body = {};
    if (response.status !== 204) {
      var text = await response.text();
      if (text) {
        try { body = JSON.parse(text); }
        catch (_error) { body = { detail: text }; }
      }
    }
    if (!response.ok) throw new Error(normalizeError(body, "The server returned HTTP " + response.status + "."));
    return body;
  }

  function jsonOptions(method, body) {
    return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  }

  function setBusy(button, busy, label) {
    if (!button.dataset.idleLabel) button.dataset.idleLabel = label || button.textContent;
    button.disabled = busy;
    button.textContent = busy ? "Working…" : button.dataset.idleLabel;
  }

  function setSubmissionFieldsLocked(locked) {
    document.querySelectorAll("#submission-form input, #submission-form select, #submission-form textarea")
      .forEach(function (control) { control.disabled = locked; });
  }

  function createMeta(items) {
    var dl = el("dl", null, "partner-meta");
    items.forEach(function (item) {
      var wrap = document.createElement("div");
      wrap.append(el("dt", item[0]), el("dd", item[1] == null || item[1] === "" ? "Not provided" : item[1]));
      dl.appendChild(wrap);
    });
    return dl;
  }

  function statusText(record) {
    return String(record.status || "unknown").replace(/_/g, " ");
  }

  function renderOrganizations() {
    var list = document.getElementById("organization-list");
    list.replaceChildren();
    if (!organizations.length) {
      list.appendChild(el("p", principal.role === "partner"
        ? "No agency links are available for this organization."
        : "No partner organizations are registered under this agency.", "partner-empty"));
      return;
    }
    organizations.forEach(function (org) {
      var card = el("article", null, "partner-card");
      card.appendChild(el("h3", org.display_name || org.partner_org_id));
      card.appendChild(el("p", "Link status: " + (org.status || "unknown") + " · Jurisdiction: " + (org.jurisdiction || "not provided")));
      card.appendChild(createMeta([
        ["Partner organization ID", org.partner_org_id],
        ["Agency organization ID", org.agency_org_id],
        ["Retention period", org.retention_months == null ? null : org.retention_months + " months"],
        ["Retention basis", org.retention_basis],
        ["Verification basis", org.verification_basis],
        ["Approved by", org.approved_by]
      ]));
      if (principal.role === "supervisor") {
        var basisField = el("div", null, "field");
        var basisId = "status-basis-" + String(org.partner_org_id).replace(/[^A-Za-z0-9_-]/g, "-");
        var basisLabel = el("label", "Reason or evidence basis for this status change");
        basisLabel.htmlFor = basisId;
        var basisInput = document.createElement("textarea");
        basisInput.id = basisId;
        basisInput.rows = 3;
        basisInput.maxLength = 2000;
        basisInput.required = true;
        basisField.append(basisLabel, basisInput, el("span", "Required for approval or suspension; enter up to 2,000 characters.", "field-hint"));
        var actions = el("div", null, "partner-actions");
        var toggle = el("button", org.status === "active" ? "Suspend partner" : "Approve partner");
        toggle.type = "button";
        toggle.className = "button-secondary";
        toggle.addEventListener("click", function () {
          if (!basisInput.value.trim() || basisInput.value.trim().length > 2000) {
            basisInput.setCustomValidity("Enter a reason or evidence basis of 1 to 2,000 characters.");
            basisInput.reportValidity();
            basisInput.focus();
            return;
          }
          basisInput.setCustomValidity("");
          changeOrganizationStatus(org, org.status === "active" ? "suspended" : "active", basisInput.value.trim(), toggle);
        });
        actions.appendChild(toggle);
        card.append(basisField, actions);
      }
      list.appendChild(card);
    });
  }

  function populateAgencySelect() {
    var select = document.getElementById("agency-org-id");
    var previous = select.value;
    select.replaceChildren(new Option("Choose an active agency link", ""));
    organizations.filter(function (org) { return org.status === "active"; }).forEach(function (org) {
      select.add(new Option((org.display_name || org.partner_org_id) + " — " + org.agency_org_id, org.agency_org_id));
    });
    if (Array.from(select.options).some(function (option) { return option.value === previous; })) select.value = previous;
    select.disabled = select.options.length <= 1;
    if (pendingSubmission) setSubmissionFieldsLocked(true);
  }

  async function changeOrganizationStatus(org, nextStatus, basis, button) {
    setBusy(button, true);
    try {
      await api(API + "/organizations/" + encodeURIComponent(org.partner_org_id) + "/status",
        jsonOptions("POST", { status: nextStatus, basis: basis }));
      await loadData();
      showStatus("Partner link status updated to " + nextStatus + ".", "alert-success");
    } catch (error) {
      showStatus("Could not update partner link: " + error.message, "alert-error");
    } finally {
      setBusy(button, false);
    }
  }

  function appendReviewHistory(parent, history) {
    var details = document.createElement("details");
    details.className = "partner-history";
    details.appendChild(el("summary", "Review and correction history (" + history.length + ")"));
    if (!history.length) {
      details.appendChild(el("p", "No review history is recorded."));
    } else {
      var list = document.createElement("ol");
      history.forEach(function (event) {
        var decision = event.decision || "update";
        var who = event.reviewer || event.by;
        var line = el("li");
        line.appendChild(el("strong", decision.replace(/_/g, " ") + " — "));
        line.appendChild(document.createTextNode("Revision " + (event.reviewed_revision || "not specified") +
          (who ? " · " + who : "") + (event.at ? " · " + safeDate(event.at) : "")));
        if (event.explanation) line.appendChild(el("p", event.explanation));
        list.appendChild(line);
      });
      details.appendChild(list);
    }
    parent.appendChild(details);
  }

  function factValue(record, key) {
    return record.facts && record.facts[key] != null ? String(record.facts[key]) : "";
  }

  function buildFacts(form) {
    var formData = new FormData(form);
    var start = formData.get("start_date");
    var end = formData.get("end_date");
    var periodStart = new Date(start + "T00:00:00Z");
    var periodEnd = new Date(end + "T00:00:00Z");
    if (!start || !end || Number.isNaN(periodStart.getTime()) || Number.isNaN(periodEnd.getTime())) {
      throw new Error("Enter valid start and end dates.");
    }
    if (end < start || start.slice(0, 7) !== end.slice(0, 7)) {
      throw new Error("Use one reporting month, with the end date on or after the start date.");
    }
    var hours = Number(formData.get("hours"));
    var days = Math.floor((periodEnd.getTime() - periodStart.getTime()) / 86400000) + 1;
    if (!Number.isInteger(hours) || hours < 1 || hours > 744 || hours > days * 24) {
      throw new Error("Hours must be a whole number from 1 through the hours in the reported period.");
    }
    var caseReference = String(formData.get("case_reference") || "").trim();
    var evidenceReference = String(formData.get("evidence_reference") || "").trim();
    if (!/^[A-Za-z0-9_-]{1,100}$/.test(caseReference)) {
      throw new Error("Use only letters, numbers, underscore, or hyphen for the non-identifying case reference.");
    }
    if (!evidenceReference || evidenceReference.length > 500) throw new Error("Enter an evidence reference of 1 to 500 characters.");
    if (/\b\d{3}[- ]?\d{2}[- ]?\d{4}\b/.test(caseReference + " " + evidenceReference)) {
      throw new Error("Do not include Social Security numbers in certification references.");
    }
    return {
      case_reference: caseReference,
      activity: String(formData.get("activity")),
      start_date: start,
      end_date: end,
      hours: hours,
      evidence_reference: evidenceReference,
      attested: formData.get("attested") === "on"
    };
  }

  function addFactForm(parent, record) {
    var form = document.createElement("form");
    form.className = "partner-history";
    form.appendChild(el("h4", "Correct certification facts"));
    form.appendChild(el("p", "Review the existing values before editing. Your changes are not sent until you submit this correction."));
    var wrap = el("div", null, "partner-form-grid");
    var fields = [
      ["case_reference", "Internal case reference (sensitive)", "text"],
      ["activity", "Activity", "select"],
      ["start_date", "Start date", "date"],
      ["end_date", "End date", "date"],
      ["hours", "Hours in this reporting period", "number"],
      ["evidence_reference", "Evidence reference (not a file)", "text"]
    ];
    fields.forEach(function (item) {
      var id = "correction-" + record.certification_id + "-" + item[0];
      var field = el("div", null, "field");
      var label = el("label", item[1]);
      label.htmlFor = id;
      var control;
      if (item[2] === "select") {
        control = document.createElement("select");
        control.add(new Option("Choose an activity", ""));
        [
          ["Employment", "employment"], ["Education", "education"], ["Training", "training"],
          ["Work experience", "work_experience"], ["Community service", "community_service"], ["Workfare", "workfare"]
        ].forEach(function (choice) { control.add(new Option(choice[0], choice[1])); });
      } else {
        control = document.createElement("input");
        control.type = item[2];
        if (item[0] === "hours") { control.min = "1"; control.max = "744"; control.step = "1"; }
        if (item[0] === "case_reference") { control.maxLength = 100; control.pattern = "[A-Za-z0-9_-]+"; }
        if (item[0] === "evidence_reference") control.maxLength = 500;
      }
      control.id = id;
      control.name = item[0];
      control.required = true;
      control.value = factValue(record, item[0]);
      field.append(label, control);
      wrap.appendChild(field);
    });
    form.appendChild(wrap);
    var checked = el("div", null, "check");
    var attested = document.createElement("input");
    attested.type = "checkbox";
    attested.id = "correction-attested-" + record.certification_id;
    attested.name = "attested";
    attested.required = true;
    attested.checked = Boolean(record.facts && record.facts.attested);
    var attestedLabel = el("label", "I attest that the corrected activity facts are accurate to the best of my knowledge.");
    attestedLabel.htmlFor = attested.id;
    checked.append(attested, attestedLabel);
    form.appendChild(checked);
    var submit = el("button", "Submit corrected facts");
    submit.type = "submit";
    form.appendChild(submit);
    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      if (!form.reportValidity()) return;
      setBusy(submit, true);
      try {
        var facts = buildFacts(form);
        if (!facts.attested) throw new Error("Confirm the attestation before sending this correction.");
        await api(API + "/certifications/" + encodeURIComponent(record.certification_id),
          jsonOptions("PUT", { revision: Number(record.revision), facts: facts }));
        await loadData();
        showStatus("Correction submitted for independent review.", "alert-success");
      } catch (error) {
        showStatus("Correction was not submitted: " + error.message, "alert-error");
      } finally {
        setBusy(submit, false);
      }
    });
    parent.appendChild(form);
  }

  function addReviewControls(card, record) {
    var reviewForm = document.createElement("form");
    reviewForm.className = "partner-history";
    reviewForm.appendChild(el("h4", "Independent review"));
    var decisionField = el("div", null, "field");
    var decisionLabel = el("label", "Review decision");
    var decision = document.createElement("select");
    decision.id = "decision-" + record.certification_id;
    decision.add(new Option("Choose a decision", ""));
    [["Approve this activity record", "approved"], ["Reject this record", "rejected"], ["Request a correction", "needs_correction"]]
      .forEach(function (item) { decision.add(new Option(item[0], item[1])); });
    decision.required = true;
    decisionLabel.htmlFor = decision.id;
    decisionField.append(decisionLabel, decision);
    var explanationField = el("div", null, "field");
    var explanationLabel = el("label", "Reason for this decision");
    var explanation = document.createElement("textarea");
    explanation.id = "explanation-" + record.certification_id;
    explanation.rows = 3;
    explanation.maxLength = 2000;
    explanation.required = true;
    explanationLabel.htmlFor = explanation.id;
    explanationField.append(explanationLabel, explanation, el("span", "Do not enter a Social Security number or other unnecessary personal details.", "field-hint"));
    reviewForm.append(decisionField, explanationField);
    var submit = el("button", "Save review decision");
    submit.type = "submit";
    reviewForm.appendChild(submit);
    reviewForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      if (!reviewForm.reportValidity()) return;
      var text = explanation.value.trim();
      if (!text || /\b\d{3}[- ]?\d{2}[- ]?\d{4}\b/.test(text)) {
        showStatus("Enter a review explanation without Social Security numbers.", "alert-error");
        explanation.focus();
        return;
      }
      setBusy(submit, true);
      try {
        await api(API + "/certifications/" + encodeURIComponent(record.certification_id) + "/review",
          jsonOptions("POST", { revision: Number(record.revision), decision: decision.value, explanation: text }));
        await loadData();
        showStatus("Review decision saved. This is not an eligibility determination.", "alert-success");
      } catch (error) {
        showStatus("Review was not saved: " + error.message, "alert-error");
      } finally {
        setBusy(submit, false);
      }
    });
    card.appendChild(reviewForm);
  }

  async function changeHold(record, held, button) {
    setBusy(button, true);
    try {
      await api(API + "/certifications/" + encodeURIComponent(record.certification_id) + "/hold",
        jsonOptions("POST", { held: held }));
      await loadData();
      showStatus(held ? "Retention hold placed." : "Retention hold released.", "alert-success");
    } catch (error) {
      showStatus("Retention hold was not changed: " + error.message, "alert-error");
    } finally {
      setBusy(button, false);
    }
  }

  function renderRecords() {
    var list = document.getElementById("record-list");
    list.replaceChildren();
    if (!records.length) {
      list.appendChild(el("p", "No certification records are available for this organization yet.", "partner-empty"));
      return;
    }
    records.forEach(function (record) {
      var card = el("article", null, "partner-card");
      var header = el("div");
      header.append(el("h3", "Certification " + String(record.certification_id || "record")), el("span", statusText(record), "partner-badge"));
      card.appendChild(header);
      card.appendChild(createMeta([
        ["Case reference", record.facts && record.facts.case_reference],
        ["Activity", record.facts && record.facts.activity ? String(record.facts.activity).replace(/_/g, " ") : null],
        ["Activity dates", record.facts ? (record.facts.start_date || "not provided") + " to " + (record.facts.end_date || "not provided") : null],
        ["Hours", record.facts && record.facts.hours],
        ["Evidence reference", record.facts && record.facts.evidence_reference],
        ["Revision", record.revision],
        ["Submitted", safeDate(record.created_at)],
        ["Retention due", safeDate(record.delete_after)],
        ["Retention hold", record.legal_hold ? "In place" : "Not recorded"]
      ]));
      card.appendChild(el("p", "This status describes certification review only. It is not a SNAP eligibility or benefit decision.", "partner-small"));
      appendReviewHistory(card, Array.isArray(record.review_history) ? record.review_history : []);
      if (principal.role === "partner" && record.status === "needs_correction") addFactForm(card, record);
      if (principal.role === "supervisor") {
        if (record.status === "pending" &&
          record.created_by !== principal.subject &&
          record.submitted_by !== principal.subject) {
          addReviewControls(card, record);
        } else if (record.status === "pending") {
          card.appendChild(el("p", "Independent review required: a different supervisor must review this record.", "partner-callout"));
        }
        var holdButton = el("button", record.legal_hold ? "Release retention hold" : "Place retention hold", "button-secondary");
        holdButton.type = "button";
        holdButton.addEventListener("click", function () { changeHold(record, !record.legal_hold, holdButton); });
        var actions = el("div", null, "partner-actions");
        actions.appendChild(holdButton);
        card.appendChild(actions);
      }
      list.appendChild(card);
    });
  }

  async function loadData() {
    if (!principal) return false;
    var requestedPrincipal = principal;
    var requestSequence = ++dataLoadSequence;
    try {
      var results = await Promise.all([
        api(API + "/organizations"),
        api(API + "/certifications")
      ]);
      if (principal !== requestedPrincipal || requestSequence !== dataLoadSequence) return false;
      organizations = Array.isArray(results[0]) ? results[0] : [];
      records = Array.isArray(results[1]) ? results[1] : [];
      renderOrganizations();
      populateAgencySelect();
      renderRecords();
      return true;
    } catch (error) {
      if (principal !== requestedPrincipal || requestSequence !== dataLoadSequence) return false;
      document.getElementById("organization-list").replaceChildren(el("p", "Organization links could not be loaded: " + error.message, "alert alert-error"));
      document.getElementById("record-list").replaceChildren(el("p", "Certification records could not be loaded: " + error.message, "alert alert-error"));
      showStatus("Could not load partner records: " + error.message, "alert-error");
      return false;
    }
  }

  async function activate(identity) {
    clearWorkspace();
    principal = identity;
    identityKey = String(identity && identity.subject || "") + "|" +
      String(clerk && clerk.organization && clerk.organization.id || "");
    if (!identity || !["partner", "supervisor"].includes(identity.role)) {
      signInPanel.hidden = true;
      showStatus("This account does not have a partner or supervisor role. Policy-owner accounts do not receive access to partner case records.", "alert-warning");
      return;
    }
    signInPanel.hidden = true;
    workspace.hidden = false;
    document.getElementById("partner-identity").textContent = "Signed in as " + identity.role + " for this organization.";
    document.getElementById("organization-section").hidden = false;
    document.getElementById("organization-intro").textContent = identity.role === "supervisor"
      ? "Manage partner links for your agency. Approval and suspension are recorded by the server."
      : "These are the agency links available to your partner organization.";
    document.getElementById("registration-section").hidden = identity.role !== "supervisor";
    document.getElementById("submission-section").hidden = identity.role !== "partner";
    document.getElementById("records-section").hidden = false;
    document.getElementById("records-intro").textContent = identity.role === "supervisor"
      ? "Review pending records independently, inspect history, and manage holds for your agency."
      : "Your organization’s submitted records, review history, and requested corrections.";
    document.getElementById("role-explanation").textContent = identity.role === "supervisor"
      ? "Supervisor controls include partner approval, independent review, and retention holds."
      : "You can submit records to active agency links and correct records returned for correction. You cannot review your own records.";
    showStatus("Signed in. Loading organization links and certification records.", "alert-info");
    var loaded = await loadData();
    if (principal === identity && loaded) showStatus("Partner workspace is ready. Certification outcomes are not benefit eligibility decisions.", "alert-success");
  }

  document.getElementById("registration-form").addEventListener("submit", async function (event) {
    event.preventDefault();
    var form = event.currentTarget;
    if (!form.reportValidity()) return;
    var button = document.getElementById("register-button");
    setBusy(button, true);
    try {
      var payload = {
        partner_org_id: document.getElementById("partner-org-id").value.trim(),
        display_name: document.getElementById("partner-display-name").value.trim(),
        jurisdiction: document.getElementById("partner-jurisdiction").value,
        retention_months: Number(document.getElementById("retention-months").value),
        retention_basis: document.getElementById("retention-basis").value.trim(),
        retention_confirmed: document.getElementById("retention-confirmed").checked
      };
      if (!/^org_[A-Za-z0-9]{1,100}$/.test(payload.partner_org_id)) throw new Error("Enter a valid partner organization ID.");
      if (!Number.isInteger(payload.retention_months) || payload.retention_months < 36 || payload.retention_months > 1200) {
        throw new Error("Confirm a whole-number retention period from 36 through 1200 months.");
      }
      if (!payload.retention_basis || !payload.retention_confirmed) throw new Error("Enter and explicitly confirm the applicable retention basis.");
      await api(API + "/organizations", jsonOptions("POST", payload));
      form.reset();
      await loadData();
      showStatus("Partner organization registered as pending. A supervisor must approve it before submissions can use the link.", "alert-success");
    } catch (error) {
      showStatus("Organization was not registered: " + error.message, "alert-error");
    } finally {
      setBusy(button, false);
    }
  });

  document.getElementById("submission-form").addEventListener("submit", async function (event) {
    event.preventDefault();
    var form = event.currentTarget;
    var button = document.getElementById("submit-certification");
    if (!pendingSubmission && !form.reportValidity()) return;
    setBusy(button, true);
    try {
      if (!pendingSubmission) {
        var agencyId = document.getElementById("agency-org-id").value;
        if (!organizations.some(function (org) { return org.agency_org_id === agencyId && org.status === "active"; })) {
          throw new Error("Choose an active approved agency link from your organization.");
        }
        var facts = buildFacts(form);
        if (!facts.attested) throw new Error("Confirm the attestation before submitting.");
        if (!window.crypto || typeof window.crypto.randomUUID !== "function") {
          throw new Error("This browser cannot create a secure request identifier. Use a supported browser and try again.");
        }
        pendingSubmission = {
          request_id: window.crypto.randomUUID(),
          agency_org_id: agencyId,
          facts: facts
        };
        setSubmissionFieldsLocked(true);
        document.getElementById("discard-pending-submission").hidden = false;
        button.textContent = "Retry same submission";
      }
      await api(API + "/certifications", jsonOptions("POST", {
        request_id: pendingSubmission.request_id,
        agency_org_id: pendingSubmission.agency_org_id,
        facts: pendingSubmission.facts
      }));
      pendingSubmission = null;
      form.reset();
      setSubmissionFieldsLocked(false);
      document.getElementById("discard-pending-submission").hidden = true;
      button.textContent = "Submit for independent review";
      await loadData();
      showStatus("Certification submitted for independent review. This submission does not determine benefit eligibility.", "alert-success");
    } catch (error) {
      showStatus((pendingSubmission
        ? "The submission was not confirmed. Its details are frozen; retry sends the same request identifier and facts. "
        : "Certification was not submitted: ") + error.message, "alert-error");
    } finally {
      setBusy(button, false);
      if (pendingSubmission) button.textContent = "Retry same submission";
    }
  });

  document.getElementById("discard-pending-submission").addEventListener("click", function () {
    if (!pendingSubmission) return;
    if (!window.confirm("Discard this unconfirmed attempt and clear its details? If the server already accepted it, starting again may create a separate certification.")) return;
    pendingSubmission = null;
    var form = document.getElementById("submission-form");
    form.reset();
    setSubmissionFieldsLocked(false);
    this.hidden = true;
    document.getElementById("submit-certification").textContent = "Submit for independent review";
    showStatus("Unconfirmed submission discarded. A new request identifier will be created only when you submit again.", "alert-warning");
  });

  document.getElementById("refresh-data").addEventListener("click", async function (event) {
    setBusy(event.currentTarget, true);
    await loadData();
    setBusy(event.currentTarget, false);
  });
  document.getElementById("sign-out").addEventListener("click", async function () {
    clearWorkspace();
    try {
      if (clerk && clerk.signOut) await clerk.signOut();
      signInPanel.hidden = false;
      document.getElementById("clerk-sign-in").replaceChildren();
      if (clerk && clerk.mountSignIn) clerk.mountSignIn(document.getElementById("clerk-sign-in"));
      showStatus("You have signed out. Sign in again to open an organization workspace.", "alert-info");
    } catch (error) {
      showStatus("Workspace data was cleared, but sign-out could not be confirmed: " + error.message, "alert-error");
    }
  });

  async function refreshIdentity() {
    clearWorkspace();
    var generation = identityGeneration;
    if (!clerk || !clerk.user) {
      signInPanel.hidden = false;
      showStatus("Sign in through the configured Clerk organization.", "alert-info");
      return;
    }
    try {
      var me = await api("/api/v1/staff/me");
      if (generation !== identityGeneration) return;
      await activate(me);
    } catch (error) {
      if (generation !== identityGeneration) return;
      showStatus("Your organization identity could not be confirmed: " + error.message, "alert-error");
    }
  }

  async function initialize() {
    try {
      var response = await fetch("/api/v1/staff/config", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error("Partner sign-in configuration could not be checked (HTTP " + response.status + ").");
      var config = await response.json();
      if (!config.configured) {
        showSignInSetupFailure(
          "External Clerk sign-in is not configured for this deployment.",
          "alert-warning"
        );
        return;
      }
      await loadClerkScript(config.clerk_ui_url);
      await loadClerkScript(config.clerk_js_url, {
        "data-clerk-js-script": "true", "data-clerk-publishable-key": config.publishable_key
      });
      clerk = window.Clerk;
      if (!clerk) throw new Error("The pinned Clerk library did not initialize.");
      await clerk.load({ ui: { ClerkUI: window.__internal_ClerkUICtor } });
      if (clerk.addListener) {
        clerk.addListener(function (state) {
          updateOrganizationControl();
          var nextUser = state && state.user;
          var nextIdentityKey = String(nextUser && nextUser.id || "") + "|" +
            String(state && state.organization && state.organization.id || "");
          if (!nextUser) {
            clearWorkspace();
            identityKey = "";
            signInPanel.hidden = false;
            showStatus("Your session ended. Organization data was cleared.", "alert-info");
            return;
          }
          if (nextIdentityKey !== identityKey) {
            identityKey = nextIdentityKey;
            refreshIdentity();
          }
        });
      }
      updateOrganizationControl();
      if (!clerk.user) {
        signInPanel.hidden = false;
        clerk.mountSignIn(document.getElementById("clerk-sign-in"));
        showStatus("Sign in through the configured Clerk organization.", "alert-info");
        return;
      }
      await refreshIdentity();
    } catch (error) {
      clearWorkspace();
      updateOrganizationControl();
      signInPanel.hidden = !clerk || Boolean(clerk.user);
      showSignInSetupFailure(error.message, "alert-error");
    }
  }

  initialize();
}());
