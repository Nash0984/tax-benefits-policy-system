/*
  Shared page code for the Tax and Benefits Policy Navigator.
  Fills the settings bar, formats figures, dates and statuses in plain words,
  calls the API with written loading, error and empty states, and renders the
  source quote that goes with each figure.
*/
(function () {
  "use strict";

  var STORAGE_KEY = "policy_system_ctx_v2";
  var DEFAULT_CONTEXT = { jurisdiction: "pa", audience: "public" };

  function currentLocalDate() {
    var now = new Date();
    var localTime = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
    return localTime.toISOString().slice(0, 10);
  }

  function isValidDate(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return false;
    var date = new Date(value + "T00:00:00Z");
    return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
  }

  /* ---------- Settings kept in this browser ---------- */

  function getStoredContext() {
    var ctx = Object.assign({}, DEFAULT_CONTEXT, { as_of_date: currentLocalDate() });
    try {
      var raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        Object.assign(ctx, JSON.parse(raw));
      }
    } catch (_err) {
      // Private windows can block storage. The defaults still work.
    }
    if (!/^[a-z0-9_-]{2,12}$/i.test(ctx.jurisdiction || "")) {
      ctx.jurisdiction = DEFAULT_CONTEXT.jurisdiction;
    }
    if (!isValidDate(ctx.as_of_date)) {
      ctx.as_of_date = currentLocalDate();
    }
    if (!["public", "caseworker", "navigator", "vita_preparer", "policy_editor"].includes(ctx.audience)) {
      ctx.audience = DEFAULT_CONTEXT.audience;
    }
    return ctx;
  }

  function saveStoredContext(next) {
    var merged = Object.assign(getStoredContext(), next);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(merged));
    } catch (_err) {
      // Ignore storage errors; the page keeps working for this visit.
    }
    return merged;
  }

  function getPageContext() {
    var context = getStoredContext();
    var params = new URLSearchParams(window.location.search);
    var form = document.getElementById("global-context-form");
    var jurisdiction = form && form.elements.namedItem("jurisdiction");
    var asOf = form && form.elements.namedItem("as_of");
    var audience = form && form.elements.namedItem("audience");
    var queryJurisdiction = params.get("jurisdiction");
    var queryDate = params.get("as_of");
    var queryAudience = params.get("audience");
    if (params.has("jurisdiction") && /^[a-z0-9_-]{2,12}$/i.test(queryJurisdiction || "")) {
      context.jurisdiction = queryJurisdiction.toLowerCase();
    }
    else if (jurisdiction && jurisdiction.value) context.jurisdiction = jurisdiction.value;
    if (params.has("as_of") && isValidDate(queryDate)) {
      context.as_of_date = queryDate;
    }
    else if (asOf && asOf.value) context.as_of_date = asOf.value;
    if (params.has("audience") &&
        ["public", "caseworker", "navigator", "vita_preparer", "policy_editor"].includes(queryAudience)) {
      context.audience = queryAudience;
    }
    else if (audience && audience.value) context.audience = audience.value;
    return context;
  }

  function initContextLinkPreservation() {
    if (typeof document === "undefined" || !document.documentElement) return;
    if (document.documentElement.dataset.contextLinksReady === "true") return;
    document.documentElement.dataset.contextLinksReady = "true";
    document.addEventListener("click", function (event) {
      var target = event.target;
      var link = target && typeof target.closest === "function"
        ? target.closest("a[href]") : null;
      if (!link || link.hasAttribute("download")) return;

      var destination;
      try {
        destination = new URL(link.href, window.location.href);
      } catch (_error) {
        return;
      }
      if (destination.origin !== window.location.origin ||
          /^\/(api|auth|static)(\/|$)/.test(destination.pathname) ||
          destination.pathname === "/docs" ||
          destination.pathname === "/openapi.json") return;

      var params = destination.searchParams;
      if (["jurisdiction", "as_of", "audience"].some(function (key) {
        return params.has(key);
      })) return;

      var context = getPageContext();
      if (!context.jurisdiction || !/^\d{4}-\d{2}-\d{2}$/.test(context.as_of_date || "") ||
          !context.audience) return;
      params.set("jurisdiction", context.jurisdiction);
      params.set("as_of", context.as_of_date);
      params.set("audience", context.audience);
      link.href = destination.pathname + "?" + params.toString() + destination.hash;
    }, true);
  }

  /* ---------- Text and number formatting ---------- */

  function escapeHtml(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDollars(cents) {
    var sign = cents < 0 ? "-" : "";
    var abs = Math.abs(cents);
    var dollars = Math.floor(abs / 100).toLocaleString("en-US");
    var rem = abs % 100;
    return sign + "$" + dollars + (rem === 0 ? "" : "." + String(rem).padStart(2, "0"));
  }

  function trimNumber(num, places) {
    return num.toFixed(places).replace(/\.?0+$/, "");
  }

  // Stored units: cents, bps (hundredths of a percent), ppm (parts per
  // million), months and years.
  function formatFigure(valueInt, unit) {
    if (unit === "cents") return formatDollars(valueInt);
    if (unit === "bps") return trimNumber(valueInt / 100, 2) + "%";
    if (unit === "ppm") return trimNumber(valueInt / 10000, 4) + "%";
    if (unit === "months") return valueInt + (valueInt === 1 ? " month" : " months");
    if (unit === "years") return valueInt + (valueInt === 1 ? " year" : " years");
    return String(valueInt) + " " + unit;
  }

  // Earlier helper name, kept for any page script that still calls it.
  function formatUnitValue(valueInt, unit) {
    return formatFigure(valueInt, unit);
  }

  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function parseIsoDate(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
    if (!m) return null;
    return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  }

  function formatDate(iso) {
    var d = parseIsoDate(iso);
    if (!d) return iso ? String(iso) : "";
    return MONTHS[d.getUTCMonth()] + " " + d.getUTCDate() + ", " + d.getUTCFullYear();
  }

  function shiftIsoDate(iso, days) {
    var d = parseIsoDate(iso);
    if (!d) return iso;
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10);
  }

  // The API stores the end date as the first day a rule no longer applies.
  function formatPeriod(fromIso, toExclusiveIso) {
    if (!toExclusiveIso) return "from " + formatDate(fromIso) + ", no end date set";
    return formatDate(fromIso) + " to " + formatDate(shiftIsoDate(toExclusiveIso, -1));
  }

  /* ---------- Plain names ---------- */

  var PROGRAM_NAMES = {
    SNAP: "SNAP food assistance",
    EITC: "Earned Income Tax Credit (EITC)",
    Medicaid: "Medicaid health coverage",
    CHIP: "Children's Health Insurance Program (CHIP)",
    LIHEAP: "Low Income Home Energy Assistance Program (LIHEAP)",
    VITA: "Free tax help (VITA) scope check",
    "Cross Program": "Tax refunds not counted as income",
    "Child Tax Credit": "Child Tax Credit (CTC)",
    "Additional Child Tax Credit": "Additional Child Tax Credit (ACTC)",
    "State Earned Income Tax Credit": "State or city earned income credit",
    "Pennsylvania Property Tax Rent Rebate Program": "Pennsylvania Property Tax/Rent Rebate",
    "Philadelphia Homestead Exemption": "Philadelphia Homestead Exemption",
    "Philadelphia Longtime Owner Occupants Program":
      "Philadelphia Longtime Owner Occupants Program (LOOP)",
    "Philadelphia Wage Tax Refund": "Philadelphia Wage Tax refund",
  };

  function programName(program) {
    return PROGRAM_NAMES[program] || program;
  }

  var FIGURE_NAMES = {
    actc_earned_income_floor_cents: "Earned income the ACTC starts counting above",
    actc_phase_in_bps: "ACTC phase-in rate",
    actc_refundable_cap_cents: "Most ACTC refund per child",
    benefit_reduction_rate_bps: "Benefit reduction rate",
    chip_child_magi_limit_bps: "CHIP income limit for children (share of poverty level)",
    ctc_max_per_child_cents: "Most Child Tax Credit per child",
    earned_income_deduction_bps: "Earned income deduction",
    eitc_completed_phaseout_cents: "Income where the EITC ends",
    eitc_investment_cap_cents: "Investment income limit for the EITC",
    eitc_max_credit_cents: "Largest EITC",
    eitc_phase_in_bps: "EITC phase-in rate",
    eitc_phase_out_bps: "EITC phase-out rate",
    eitc_phase_out_start_no_children_cents: "Income where the EITC starts to shrink, no children",
    eitc_phase_out_start_with_children_cents:
      "Income where the EITC starts to shrink, with children",
    excess_shelter_cap_cents: "Cap on the excess shelter deduction",
    fpl_100_monthly_cents: "Monthly federal poverty level (100%)",
    hcsua_cents: "Heating and cooling utility allowance",
    liheap_income_limit_bps: "LIHEAP income limit (share of poverty level)",
    max_allotment_cents: "Largest monthly SNAP benefit",
    medicaid_adult_magi_limit_bps: "Medicaid income limit for adults (share of poverty level)",
    medicaid_magi_disregard_cents: "Medicaid income disregard",
    medicaid_parent_caretaker_limit_cents: "Medicaid income limit for parents and caretakers",
    min_allotment_1_2_cents: "Smallest monthly SNAP benefit, households of 1 or 2",
    nyc_eitc_band_threshold_cents: "New York City EITC income band",
    nyc_eitc_ramp_slope_ppm: "New York City EITC transition rate",
    nyc_eitc_rate_band_bps: "New York City EITC rate",
    pa1000_income_limit_cents: "Property Tax/Rent Rebate income limit",
    pa1000_max_base_rebate_cents: "Largest Property Tax/Rent Rebate",
    phl_homestead_exemption_cents: "Philadelphia Homestead Exemption amount",
    phl_loop_income_limit_cents: "LOOP income limit",
    phl_loop_min_tenure_years: "Years a LOOP owner must have lived in the home",
    phl_loop_spike_1yr_bps: "LOOP assessment increase over 1 year",
    phl_loop_spike_5yr_bps: "LOOP assessment increase over 5 years",
    phl_real_estate_tax_rate_ppm: "Philadelphia real estate tax rate",
    phl_wage_tax_reduced_rate_bps: "Philadelphia reduced Wage Tax rate",
    snap_gross_limit_bps: "SNAP gross income limit (share of poverty level)",
    snap_qc_error_tolerance_cents: "SNAP quality control error tolerance",
    standard_deduction_cents: "SNAP standard deduction",
    state_eitc_cap_cents: "Cap on the state or city earned income credit",
    state_eitc_match_bps: "State or city match of the federal EITC",
    tax_refund_resource_shield_mos: "Months a tax refund is not counted",
    vita_schedule_c_expense_cap: "Business expense limit for free tax help (VITA)",
  };

  function figureName(paramKey) {
    if (FIGURE_NAMES[paramKey]) return FIGURE_NAMES[paramKey];
    var words = String(paramKey).replace(/_(cents|bps|ppm|mos|years)$/, "").replace(/_/g, " ");
    return words.charAt(0).toUpperCase() + words.slice(1);
  }

  function moneyFromToken(token) {
    var n = Number(token);
    return isNaN(n) ? token : formatDollars(n * 100);
  }

  function dimensionLabel(dimension) {
    if (!dimension || dimension === "default") return "";
    var parts = String(dimension).split(":");
    var out = [];
    for (var i = 0; i < parts.length; i += 1) {
      var key = parts[i];
      var val = parts[i + 1];
      var m;
      if (key === "hh_size") {
        out.push("household of " + val);
        i += 1;
      } else if (key === "children") {
        out.push(val === "0" ? "no children" : val === "1" ? "1 child" : val + " children");
        i += 1;
      } else if (key === "mfj") {
        out.push("married filing jointly");
      } else if (key === "other") {
        out.push("other filing statuses");
      } else if (key === "each_additional") {
        out.push("each additional person");
      } else if (key === "one_parent_hh" || key === "two_parent_hh") {
        out.push((key === "one_parent_hh" ? "one-parent" : "two-parent") + " household of " + val);
        i += 1;
      } else if (key === "band") {
        var band = String(val || "");
        if ((m = /^under_(\d+)$/.exec(band))) out.push("income under " + moneyFromToken(m[1]));
        else if ((m = /^(\d+)_plus$/.exec(band))) out.push("income " + moneyFromToken(m[1]) + " or more");
        else if ((m = /^(\d+)_to_(\d+)$/.exec(band)))
          out.push("income " + moneyFromToken(m[1]) + " to " + moneyFromToken(m[2]));
        else out.push("band " + band);
        i += 1;
      } else if ((m = /^t(\d+)_(\d+)$/.exec(key))) {
        out.push("tier " + m[1] + " (" + moneyFromToken(m[2]) + ")");
      } else {
        out.push(key.replace(/_/g, " ") + (val ? " " + val : ""));
        if (val) i += 1;
      }
    }
    var text = out.join(", ");
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  var STATUS_LABELS = {
    ELIGIBLE: { text: "May qualify", cls: "bg-success-darker" },
    INELIGIBLE: { text: "Does not appear to qualify", cls: "bg-error-dark" },
    MISSING_FACTS: { text: "Needs more information", cls: "bg-info-darker" },
    NO_VERIFIED_AUTHORITY: { text: "Applicable rule could not be verified", cls: "bg-base-dark" },
    CONSENT_REQUIRED: { text: "Tax-information consent needed", cls: "bg-info-darker" },
    OUT_OF_SCOPE: { text: "Outside free tax help scope", cls: "bg-error-dark" },
  };

  function statusLabel(status) {
    return (STATUS_LABELS[status] || { text: String(status).replace(/_/g, " ").toLowerCase() }).text;
  }

  function statusBadge(status) {
    var s = STATUS_LABELS[status] || { text: statusLabel(status), cls: "bg-base-dark" };
    return '<span class="usa-tag ' + s.cls + '">' + escapeHtml(s.text) + "</span>";
  }

  function documentTypeLabel(type) {
    return type && type !== "unknown" ? String(type).replace(/_/g, " ") : "Not identified";
  }

  function documentMethodLabel(method) {
    if (method === "local_ocr") return "Text recognition (OCR) on this server";
    if (method === "pdf_text") return "PDF text extraction";
    return "Method not identified";
  }

  /* ---------- API calls with written error states ---------- */

  var ERROR_FIELD_LABELS = {
    as_of_date: "Rules in effect on",
    as_of_recorded: "Rules recorded by",
    jurisdiction: "Jurisdiction",
    person_id: "Person reference",
    age: "Age in years",
    monthly_wages_cents: "Monthly wages",
    monthly_unearned_income_cents: "Monthly unearned income",
    annual_investment_income_cents: "Annual investment income",
    schedule_c_net_profit_cents: "Annual self-employment net profit",
    schedule_c_expenses_cents: "Annual self-employment expenses",
    primary_applicant_id: "Primary applicant",
    spouse_id: "Spouse in this roster",
    parent_ids: "Parents in this roster",
    claimed_as_dependent_by: "Claimed as a dependent by",
    source_url: "Source link",
    source_quote: "Source quote",
    effective_from: "Rule start date",
    effective_to: "Rule end date",
    irc_7216_consent_signed: "Tax-information consent",
    case_reference: "Case reference",
    evidence_reference: "Evidence reference",
    partner_org_id: "Partner organization",
    agency_org_id: "Approved agency link",
    attested: "Confirmation that the reported facts are accurate",
    retention_months: "Retention period in months",
    retention_basis: "Retention basis",
  };

  function validationMessage(issue) {
    issue = issue && typeof issue === "object" ? issue : {};
    var loc = Array.isArray(issue.loc) ? issue.loc : [];
    var field = loc.filter(function (part) {
      return typeof part === "string" && part !== "body" && part !== "query" && part !== "path";
    }).pop();
    var label = Object.prototype.hasOwnProperty.call(ERROR_FIELD_LABELS, field)
      ? ERROR_FIELD_LABELS[field] : (field || "").replace(/_/g, " ");
    var memberAt = loc.indexOf("members");
    if (memberAt !== -1 && typeof loc[memberAt + 1] === "number") {
      label = "Person " + (loc[memberAt + 1] + 1) + (label ? " — " + label : "");
    }
    var message = issue.type === "missing"
      ? "This information is required."
      : String(issue.msg || "Check this entry and try again.").replace(/^Value error, /, "");
    return (label ? label.charAt(0).toUpperCase() + label.slice(1) + ": " : "") +
      message + (/[.!?]$/.test(message) ? "" : ".");
  }

  function errorFromResponse(status, data) {
    if (data && Array.isArray(data.detail) && data.detail.length) {
      return "Check the following information. " +
        data.detail.map(validationMessage).join(" ") + " Correct these entries and try again.";
    }
    if (data && typeof data.detail === "string" && data.detail.trim()) return data.detail;
    if (status === 401) return "Your sign-in could not be verified. Sign in again to continue.";
    if (status === 403) return "This account does not have access. Choose your assigned organization or ask its administrator to check your role.";
    if (status === 404) return "The requested item could not be found. Return to the task page and refresh the available choices.";
    if (status === 409) return "The record or settings may have changed. Refresh them and check whether your previous request succeeded before trying again.";
    if (status === 413) return "The file or request is too large. Check the size limit shown on this page and try a smaller request.";
    if (status === 415) return "This file type is not supported. Choose one of the file types listed on this page.";
    if (status === 422) return "Check the required information and field formats, then try again.";
    if (status === 429) return "The service is handling too many requests. Wait a moment and try again.";
    if (status >= 500) return "The server had a problem (error " + status + "). Try again in a minute.";
    return "The request was not accepted (error " + status + "). Check your entries and try again.";
  }

  async function request(url, options) {
    var res;
    try {
      res = await fetch(url, options);
    } catch (_err) {
      throw new Error(
        "Could not reach the server. Check your internet connection and try again."
      );
    }
    var data = null;
    try {
      data = await res.json();
    } catch (_err) {
      data = null;
    }
    if (!res.ok) {
      var e = new Error(errorFromResponse(res.status, data));
      e.status = res.status;
      throw e;
    }
    return data;
  }

  function apiGet(url) {
    return request(url, { headers: { Accept: "application/json" } });
  }

  function apiPost(url, payload) {
    return request(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    });
  }

  /* ---------- Shared lookups (cached for this page view) ---------- */

  var cache = {};

  function cached(key, loader) {
    if (!cache[key]) {
      cache[key] = loader().catch(function (err) {
        delete cache[key];
        throw err;
      });
    }
    return cache[key];
  }

  function getJurisdictions() {
    return cached("jurisdictions", function () {
      return apiGet("/api/v1/jurisdictions");
    });
  }

  function getChapters(jurisdiction, asOf) {
    return cached("chapters:" + jurisdiction + ":" + asOf, function () {
      return apiGet(
        "/api/v1/manual/chapters?jurisdiction=" + encodeURIComponent(jurisdiction) +
          "&as_of=" + encodeURIComponent(asOf)
      );
    });
  }

  function getParameters(chapterId, asOf) {
    return cached("params:" + chapterId + ":" + asOf, function () {
      return apiGet(
        "/api/v1/manual/chapters/" + encodeURIComponent(chapterId) +
          "/parameters?as_of=" + encodeURIComponent(asOf)
      );
    });
  }

  function latestCheckedDate(params) {
    var latest = "";
    (params || []).forEach(function (p) {
      if (p.checked_date && p.checked_date > latest) latest = p.checked_date;
    });
    return latest;
  }

  async function jurisdictionName(code) {
    try {
      var list = await getJurisdictions();
      var hit = list.find(function (j) { return j.code === code; });
      return hit ? hit.name : String(code).toUpperCase();
    } catch (_err) {
      return String(code).toUpperCase();
    }
  }

  /* ---------- Rendering helpers ---------- */

  function alertHtml(kind, heading, body) {
    var labels = {
      error: "Error",
      warning: "Warning",
      success: "Success",
      info: "Information",
    };
    var safeKind = Object.prototype.hasOwnProperty.call(labels, kind) ? kind : "info";
    var label = labels[safeKind];
    var message = String(heading || "");
    if (message && message.toLowerCase().indexOf(label.toLowerCase()) !== 0) {
      message = label + ": " + message;
    }
    var role = safeKind === "error" ? ' role="alert"' : ' role="status"';
    return (
      '<div class="usa-alert usa-alert--' + safeKind + '"' + role + '>' +
      '<div class="usa-alert__body">' +
      (message ? '<h4 class="usa-alert__heading">' + escapeHtml(message) + "</h4>" : "") +
      (body ? '<p class="usa-alert__text">' + escapeHtml(body) + "</p>" : "") +
      "</div></div>"
    );
  }

  function showLoading(el, text) {
    el.setAttribute("aria-busy", "true");
    el.innerHTML = '<p class="loading">' + escapeHtml(text) + "</p>";
  }

  function showError(el, heading, err) {
    el.removeAttribute("aria-busy");
    el.innerHTML = alertHtml("error", heading, err && err.message ? err.message : String(err || ""));
  }

  function doneLoading(el) {
    el.removeAttribute("aria-busy");
  }

  function sourceLink(url, label) {
    // Only web links. A rule draft could carry a "javascript:" address.
    if (!url || !/^https?:\/\//i.test(String(url))) return "<span>No web link on file</span>";
    return (
      '<a href="' + escapeHtml(url) + '" target="_blank" rel="noopener">' +
      escapeHtml(label || "Read the source") + " (opens in new tab)</a>"
    );
  }

  /*
    One source receipt: the exact words a figure comes from, the citation, the
    dates the rule applies, when the quote was last checked, and the link.
  */
  function sourceHtml(src) {
    var meta = [];
    if (src.citation) meta.push("<span>" + escapeHtml(src.citation) + "</span>");
    if (src.from) meta.push("<span>In effect " + escapeHtml(formatPeriod(src.from, src.to)) + "</span>");
    if (src.checked) meta.push("<span>Quote checked " + escapeHtml(formatDate(src.checked)) + "</span>");
    meta.push(sourceLink(src.url));
    return (
      '<div class="source">' +
      (src.title ? '<p class="source-title">' + escapeHtml(src.title) + "</p>" : "") +
      (src.quote ? "<blockquote><p>“" + escapeHtml(src.quote) + "”</p></blockquote>" : "") +
      '<p class="source-meta">' + meta.join("") + "</p>" +
      "</div>"
    );
  }

  /* A table of stored figures, each with its own quote, check date and link. */
  function figuresTableHtml(params, caption) {
    if (!params || !params.length) {
      return "<p>This rule has no stored figures. The rule text above is the full rule.</p>";
    }
    var rows = params
      .map(function (p) {
        var who = dimensionLabel(p.dimension);
        return (
          "<tr>" +
          '<td data-label="Figure">' + escapeHtml(figureName(p.param_key)) +
          (who ? '<span class="usa-hint display-block">' + escapeHtml(who) + "</span>" : "") + "</td>" +
          '<td data-label="Amount" class="num"><span class="figure-value">' +
          escapeHtml(formatFigure(p.value_int, p.unit)) + "</span></td>" +
          '<td data-label="Exact words in the source">“' + escapeHtml(p.source_quote) + "”" +
          '<span class="source-meta">' +
          "<span>Checked " + escapeHtml(formatDate(p.checked_date)) + "</span>" +
          sourceLink(p.source_url) + "</span></td>" +
          "</tr>"
        );
      })
      .join("");
    return (
      '<table class="usa-table usa-table--borderless usa-table--stacked">' +
      (caption ? "<caption>" + escapeHtml(caption) + "</caption>" : "") +
      '<thead><tr><th scope="col">Figure</th><th scope="col" class="num">Amount</th>' +
      '<th scope="col">Exact words in the source</th></tr></thead><tbody>' +
      rows + "</tbody></table>"
    );
  }

  /*
    A USWDS accordion item built in script. The USWDS script handles clicks on every
    `.usa-accordion__button`, including buttons added after the page loads. Returns HTML.
  */
  var accordionSequence = 0;
  function accordionHtml(headingText, bodyHtml, extraClass, headingLevel) {
    accordionSequence += 1;
    var id = "accordion-panel-" + accordionSequence;
    var level = headingLevel || 4;
    return (
      '<div class="usa-accordion usa-accordion--bordered ' + (extraClass || "") + '">' +
      "<h" + level + ' class="usa-accordion__heading">' +
      '<button type="button" class="usa-accordion__button" aria-expanded="false" aria-controls="' + id + '">' +
      escapeHtml(headingText) + "</button></h" + level + ">" +
      '<div id="' + id + '" class="usa-accordion__content usa-prose" hidden>' + bodyHtml + "</div></div>"
    );
  }

  /* The same accordion as DOM nodes: content is an array of nodes. */
  function accordionNode(headingText, contentNodes, extraClass, headingLevel) {
    var holder = document.createElement("template");
    holder.innerHTML = accordionHtml(headingText, "", extraClass, headingLevel);
    var root = holder.content.firstElementChild;
    var content = root.querySelector(".usa-accordion__content");
    contentNodes.forEach(function (node) { content.appendChild(node); });
    return root;
  }

  /* Opens the accordion item that holds an element, for example one with a form error. */
  function openAccordionAround(el) {
    var content = el && el.closest(".usa-accordion__content");
    if (!content) return;
    content.hidden = false;
    var button = document.querySelector('[aria-controls="' + content.id + '"]');
    if (button) button.setAttribute("aria-expanded", "true");
  }

  var liveRegion = null;

  function announce(message) {
    if (!liveRegion) {
      liveRegion = document.createElement("div");
      liveRegion.className = "usa-sr-only";
      liveRegion.setAttribute("aria-live", "polite");
      document.body.appendChild(liveRegion);
    }
    liveRegion.textContent = "";
    window.setTimeout(function () {
      liveRegion.textContent = message;
    }, 50);
  }

  function focusHeading(el) {
    if (!el) return;
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
    el.focus();
  }

  async function copyText(text, button) {
    var original = button.textContent;
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copied";
      announce("Case summary copied.");
    } catch (_err) {
      button.textContent = "Copy did not work. Select the text and copy it.";
    }
    window.setTimeout(function () {
      button.textContent = original;
    }, 4000);
  }

  /* ---------- Header menu and settings bar ---------- */

  /* The USWDS script opens the mobile menu by a body class; this mirrors it in aria-expanded. */
  function initMenuState() {
    var btn = document.getElementById("menu-button");
    if (!btn) return;
    function sync() {
      btn.setAttribute(
        "aria-expanded",
        document.body.classList.contains("usa-js-mobile-nav--active") ? "true" : "false"
      );
    }
    new MutationObserver(sync).observe(document.body, { attributes: true, attributeFilter: ["class"] });
    sync();
  }

  function initBrandExplainers() {
    document.querySelectorAll("[data-brand-explainer]").forEach(function (disclosure) {
      if (disclosure.dataset.explainerReady === "true") return;
      disclosure.dataset.explainerReady = "true";
      var hovered = false;
      disclosure.addEventListener("pointerenter", function (event) {
        if (event.pointerType !== "touch") {
          hovered = true;
          disclosure.open = true;
        }
      });
      disclosure.addEventListener("pointerleave", function () {
        hovered = false;
        if (!disclosure.contains(document.activeElement)) disclosure.open = false;
      });
      disclosure.addEventListener("focusin", function (event) {
        if (event.target.matches(":focus-visible")) disclosure.open = true;
      });
      disclosure.addEventListener("focusout", function (event) {
        if (!hovered && !disclosure.contains(event.relatedTarget)) disclosure.open = false;
      });
      disclosure.addEventListener("keydown", function (event) {
        if (event.key !== "Escape" || !disclosure.open) return;
        event.preventDefault();
        disclosure.open = false;
        disclosure.querySelector("summary").focus();
      });
    });
  }

  /* ---------- Wide tables ---------- */

  /*
    A table box that scrolls needs keyboard focus, so a person without a mouse can scroll it
    with the arrow keys. A box that fits on screen should not take a tab stop. The pages
    therefore write no tabindex; this code adds tabindex="0" only while a box overflows and
    takes it away when the box fits again. Each box also carries role="region" and an
    aria-label in the page, so a screen reader names the region it lands on.
  */
  var SCROLL_BOX_SELECTOR = ".usa-table-container--scrollable";

  function markScrollBox(box) {
    var overflows = box.scrollWidth > box.clientWidth || box.scrollHeight > box.clientHeight;
    if (overflows) {
      box.setAttribute("tabindex", "0");
    } else {
      box.removeAttribute("tabindex");
    }
  }

  function initScrollableTables() {
    if (document.body.dataset.scrollBoxesReady === "true") return;
    document.body.dataset.scrollBoxesReady = "true";
    var sizeWatcher = "ResizeObserver" in window
      ? new ResizeObserver(function (entries) {
          entries.forEach(function (entry) { markScrollBox(entry.target); });
        })
      : null;
    function watchBoxes() {
      document.querySelectorAll(SCROLL_BOX_SELECTOR).forEach(function (box) {
        if (box.dataset.scrollBoxWatched === "true") return;
        box.dataset.scrollBoxWatched = "true";
        markScrollBox(box);
        if (sizeWatcher) sizeWatcher.observe(box);
      });
    }
    watchBoxes();
    if (!sizeWatcher) {
      window.addEventListener("resize", function () {
        document.querySelectorAll(SCROLL_BOX_SELECTOR).forEach(markScrollBox);
      });
    }
    // Tables that page code writes later (a refreshed ledger, new result cards) get the same check.
    new MutationObserver(watchBoxes).observe(document.body, { childList: true, subtree: true });
  }

  async function initGlobalHeader(_activePath, onContextChange) {
    initMenuState();
    initBrandExplainers();
    initScrollableTables();
    var ctx = getPageContext();
    var locationParams = new URLSearchParams(window.location.search);
    if (["jurisdiction", "as_of", "audience"].some(function (key) {
      return locationParams.has(key);
    })) {
      saveStoredContext(ctx);
    }
    var jurSel = document.getElementById("ctx-jurisdiction");
    var dateInput = document.getElementById("ctx-as-of");
    var audSel = document.getElementById("ctx-audience");
    var navigatorGuidancePages = ["/", "/navigator", "/chat", "/screener"];

    function changed(next, message) {
      var updated = saveStoredContext(next);
      announce(message);
      if (onContextChange) onContextChange(updated);
    }

    if (dateInput) {
      dateInput.value = ctx.as_of_date;
      dateInput.addEventListener("change", function () {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(dateInput.value)) return;
        changed({ as_of_date: dateInput.value }, "Date changed.");
      });
    }

    if (audSel) {
      audSel.value = ctx.audience;
      audSel.addEventListener("change", function () {
        changed({ audience: audSel.value }, "Explanation style changed.");
      });
    }

    if (jurSel) {
      var jurisdictionField = jurSel.parentElement;
      var jurisdictionStatus = document.createElement("p");
      jurisdictionStatus.className = "usa-hint";
      jurisdictionStatus.id = "ctx-jurisdiction-status";
      jurisdictionStatus.setAttribute("role", "status");
      jurisdictionField.appendChild(jurisdictionStatus);
      jurSel.setAttribute("aria-describedby", jurisdictionStatus.id);

      async function loadJurisdictions() {
        jurSel.disabled = true;
        jurisdictionStatus.textContent = "Loading supported jurisdictions.";
        try {
          var jurs = await getJurisdictions();
          var order = { state: 0, municipal: 1, territory: 2, federal: 3 };
          jurs = jurs.toSorted(function (a, b) {
            var oa = order[a.level] == null ? 9 : order[a.level];
            var ob = order[b.level] == null ? 9 : order[b.level];
            return oa - ob || a.name.localeCompare(b.name);
          });
          var options = jurs.map(function (j) {
            var label = j.level === "federal" ? "Federal rules only" : j.name;
            return new Option(label, j.code);
          });
          if (!jurs.some(function (j) { return j.code === ctx.jurisdiction; })) {
            options.unshift(new Option("Saved selection not in current list", ctx.jurisdiction));
            jurisdictionStatus.textContent =
              "Your saved jurisdiction is not in the current list. Choose a supported jurisdiction before continuing.";
          } else {
            jurisdictionStatus.textContent = "";
          }
          jurSel.replaceChildren.apply(jurSel, options);
          jurSel.value = ctx.jurisdiction;
          jurSel.disabled = false;
        } catch (error) {
          jurSel.replaceChildren(new Option("Saved selection: " + String(ctx.jurisdiction).toUpperCase(), ctx.jurisdiction));
          jurSel.value = ctx.jurisdiction;
          jurisdictionStatus.textContent =
            "Supported jurisdictions could not be loaded. Your saved selection has not changed. " +
            (error && error.message ? error.message + " " : "");
          var retryJurisdictions = document.createElement("button");
          retryJurisdictions.type = "button";
          retryJurisdictions.className = "usa-button usa-button--outline";
          retryJurisdictions.textContent = "Try loading jurisdictions again";
          retryJurisdictions.addEventListener("click", loadJurisdictions);
          jurisdictionStatus.appendChild(document.createTextNode(" "));
          jurisdictionStatus.appendChild(retryJurisdictions);
          jurSel.disabled = false;
        }
      }
      await loadJurisdictions();
      jurSel.addEventListener("change", function () {
        changed({ jurisdiction: jurSel.value }, "Jurisdiction changed.");
      });
    }

    if (audSel && navigatorGuidancePages.includes(window.location.pathname)) {
      var field = document.createElement("div");
      field.className = "usa-form-group tablet:grid-col-4 margin-top-1";
      var label = document.createElement("label");
      label.htmlFor = "ctx-navigator-service";
      label.className = "usa-label";
      label.textContent = "Navigator service";
      var serviceSelect = document.createElement("select");
      serviceSelect.id = "ctx-navigator-service";
      serviceSelect.className = "usa-select";
      var noService = new Option("Choose a service", "");
      serviceSelect.add(noService);
      var serviceHint = document.createElement("p");
      serviceHint.className = "usa-hint";
      serviceHint.id = "ctx-navigator-service-hint";
      serviceHint.textContent = "Select a service for source-linked guidance; this does not determine eligibility or grant a professional role.";
      serviceSelect.setAttribute("aria-describedby", serviceHint.id);
      field.append(label, serviceSelect, serviceHint);
      audSel.parentElement.after(field);
      var guidance = document.createElement("section");
      guidance.className = "margin-top-3";
      guidance.setAttribute("aria-label", "Navigator assistance steps");
      guidance.setAttribute("aria-live", "polite");
      var bar = audSel.closest(".context-bar") || audSel.parentElement.parentElement;
      bar.after(guidance);
      var services = [];
      var servicesLoaded = false;
      function renderService() {
        var current = getStoredContext();
        field.hidden = current.audience !== "navigator";
        guidance.hidden = field.hidden;
        guidance.replaceChildren();
        if (guidance.hidden) return;
        var service = services.find(function (item) { return item.service_area === current.service_area; });
        if (!current.service_area) {
          guidance.textContent = "Choose a service to see its source-linked assistance steps.";
          return;
        }
        if (!service) {
          guidance.textContent = "Guidance for this service is not available yet.";
          return;
        }
        var heading = document.createElement("h2");
        heading.textContent = service.title + ": assistance steps";
        var list = document.createElement("ol");
        service.steps.forEach(function (text) {
          var item = document.createElement("li");
          item.textContent = text;
          list.appendChild(item);
        });
        var link = document.createElement("a");
        link.href = service.source_url;
        link.textContent = service.source_title;
        guidance.append(heading, list, link);
      }
      audSel.addEventListener("change", function () {
        renderService();
        if (audSel.value === "navigator" && !servicesLoaded) loadNavigatorServices();
      });
      serviceSelect.addEventListener("change", function () {
        changed({ service_area: serviceSelect.value || null }, "Navigator service changed.");
        renderService();
      });
      renderService();
      async function loadNavigatorServices() {
        serviceSelect.disabled = true;
        try {
          services = await apiGet("/api/v1/navigator/services");
          servicesLoaded = true;
          serviceSelect.replaceChildren(new Option("Choose a service", ""));
          services.forEach(function (service) {
            serviceSelect.add(new Option(service.title, service.service_area));
          });
          serviceSelect.value = ctx.service_area || "";
          serviceSelect.disabled = false;
          renderService();
        } catch (error) {
          serviceSelect.replaceChildren(new Option("Services could not be loaded", ""));
          guidance.replaceChildren();
          guidance.hidden = getStoredContext().audience !== "navigator";
          if (!guidance.hidden) {
            guidance.appendChild(document.createTextNode(
              "Navigator guidance could not be loaded. " +
              (error && error.message ? error.message : "Check your connection and retry.")
            ));
            var retryServices = document.createElement("button");
            retryServices.type = "button";
            retryServices.className = "usa-button usa-button--outline";
            retryServices.textContent = "Try loading guidance again";
            retryServices.addEventListener("click", loadNavigatorServices);
            guidance.appendChild(document.createTextNode(" "));
            guidance.appendChild(retryServices);
          }
          serviceSelect.disabled = true;
        }
      }
      await loadNavigatorServices();
    }

    return getStoredContext();
  }

  window.PolicyUI = {
    getStoredContext: getStoredContext,
    getPageContext: getPageContext,
    saveStoredContext: saveStoredContext,
    escapeHtml: escapeHtml,
    formatDollars: formatDollars,
    formatFigure: formatFigure,
    formatUnitValue: formatUnitValue,
    formatDate: formatDate,
    formatPeriod: formatPeriod,
    shiftIsoDate: shiftIsoDate,
    programName: programName,
    figureName: figureName,
    dimensionLabel: dimensionLabel,
    statusLabel: statusLabel,
    statusBadge: statusBadge,
    documentTypeLabel: documentTypeLabel,
    documentMethodLabel: documentMethodLabel,
    errorFromResponse: errorFromResponse,
    apiGet: apiGet,
    apiPost: apiPost,
    getJurisdictions: getJurisdictions,
    jurisdictionName: jurisdictionName,
    getChapters: getChapters,
    getParameters: getParameters,
    latestCheckedDate: latestCheckedDate,
    alertHtml: alertHtml,
    showLoading: showLoading,
    showError: showError,
    doneLoading: doneLoading,
    sourceLink: sourceLink,
    sourceHtml: sourceHtml,
    figuresTableHtml: figuresTableHtml,
    accordionHtml: accordionHtml,
    accordionNode: accordionNode,
    openAccordionAround: openAccordionAround,
    announce: announce,
    focusHeading: focusHeading,
    copyText: copyText,
    initMenuState: initMenuState,
    initBrandExplainers: initBrandExplainers,
    initScrollableTables: initScrollableTables,
    initGlobalHeader: initGlobalHeader,
    initContextLinkPreservation: initContextLinkPreservation,
  };
  initContextLinkPreservation();
})();
