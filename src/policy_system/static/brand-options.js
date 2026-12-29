(function () {
  "use strict";

  var status = document.getElementById("brand-auth-status");
  var signInMount = document.getElementById("brand-sign-in");
  var signOutButton = document.getElementById("brand-sign-out");
  var editor = document.getElementById("brand-editor");
  var accessMessage = document.getElementById("brand-access-message");
  var form = document.getElementById("brand-form");
  var directionsRoot = document.getElementById("brand-directions");
  var compositionRoot = document.getElementById("brand-composition");
  var storageNote = document.getElementById("brand-storage-note");
  var revisionText = document.getElementById("brand-revision");
  var saveButton = document.getElementById("brand-save");
  var saveStatus = document.getElementById("brand-save-status");
  var conflictButton = document.getElementById("brand-conflict-reload");
  var pageReloadButton = document.getElementById("brand-page-reload");
  var preview = document.getElementById("brand-preview");
  var previewDirection = document.getElementById("preview-direction");
  var previewName = document.getElementById("preview-name");
  var previewTagline = document.getElementById("preview-tagline");
  var previewAgency = document.getElementById("preview-agency");
  var publicBrandName = document.getElementById("public-brand-name");
  var publicBrandStatus = document.getElementById("public-brand-status");
  var publicBrandSummary = document.getElementById("public-brand-summary");
  var publicBrandTagline = document.getElementById("public-brand-tagline");
  var publicBrandAgency = document.getElementById("public-brand-agency");
  var publicBrandRetry = document.getElementById("public-brand-retry");
  var metadata = null;
  var currentConfiguration = null;
  var accessGeneration = 0;
  var saveInProgress = false;
  var directionLabels = { neutral: "Neutral public-service", jawn: "JAWN-led", agency: "Agency co-brand" };
  var areaOrder = ["public", "analysis", "policy", "staff", "partners", "developer"];

  function textNode(tag, text, className) {
    var element = document.createElement(tag);
    if (text !== undefined && text !== null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function setStatus(message, className) {
    status.className = className || "alert alert-info";
    status.textContent = message;
  }

  function clearEditor(message) {
    editor.hidden = true;
    accessMessage.hidden = false;
    directionsRoot.replaceChildren();
    compositionRoot.replaceChildren();
    currentConfiguration = null;
    metadata = null;
    storageNote.hidden = true;
    saveStatus.textContent = "";
    conflictButton.hidden = true;
    pageReloadButton.hidden = true;
    revisionText.textContent = "";
    if (message) accessMessage.querySelector("p").textContent = message;
  }

  async function authorizedRequest(url, options, generation) {
    var requestOptions = Object.assign({ credentials: "same-origin" }, options || {});
    requestOptions.headers = Object.assign({ Accept: "application/json" }, requestOptions.headers || {});
    var response = await window.PolicyAuth.request(url, requestOptions);
    var body = null;
    try { body = await response.json(); } catch (error) { body = {}; }
    if (generation !== accessGeneration) return null;
    if (!response.ok) {
      if (response.status === 401) {
        clearEditor("This sign-in does not have access to brand settings. Choose the configured platform-owner organization or sign in with an authorized account.");
        setStatus("Brand editor access was not granted. Public product pages remain available.", "alert alert-warning");
        signInMount.hidden = false;
      }
      var detail = PolicyUI.errorFromResponse(response.status, body);
      var failure = new Error(detail);
      failure.status = response.status;
      throw failure;
    }
    return body;
  }

  function option(select, value, label) {
    var item = document.createElement("option");
    item.value = value;
    item.textContent = label;
    select.appendChild(item);
  }

  function makeSelect(labelText, name, choices, value, nullable) {
    var field = textNode("div", null, "field");
    var id = "brand-" + name.replace(/[^a-z0-9-]/gi, "-");
    var label = textNode("label", labelText);
    label.htmlFor = id;
    var select = document.createElement("select");
    select.id = id;
    select.name = name;
    if (nullable) option(select, "", "Use identity setting");
    Object.keys(choices).forEach(function (key) { option(select, key, choices[key]); });
    select.value = value === null || value === undefined ? "" : value;
    field.appendChild(label);
    field.appendChild(select);
    return { field: field, select: select };
  }

  function makeCheckboxField(labelText, name, value, help) {
    var field = textNode("div", null, "field brand-checkbox-field");
    var id = "brand-" + name.replace(/[^a-z0-9-]/gi, "-");
    var label = document.createElement("label");
    label.className = "brand-checkbox-label";
    var input = document.createElement("input");
    input.type = "checkbox";
    input.id = id;
    input.name = name;
    input.checked = value === true;
    label.append(input, document.createTextNode(" " + labelText));
    field.appendChild(label);
    if (help) {
      var hint = textNode("span", help, "field-hint brand-field-note");
      hint.id = id + "-hint";
      input.setAttribute("aria-describedby", hint.id);
      field.appendChild(hint);
    }
    return { field: field, input: input };
  }

  function makeTextField(labelText, name, value, maxLength, required, help) {
    var field = textNode("div", null, "field");
    var id = "brand-" + name;
    var label = textNode("label", labelText);
    label.htmlFor = id;
    var input = document.createElement("input");
    input.type = "text";
    input.id = id;
    input.name = name;
    input.maxLength = maxLength;
    input.required = required;
    input.autocomplete = "off";
    input.value = value || "";
    field.appendChild(label);
    field.appendChild(input);
    if (help) {
      var hint = textNode("span", help, "field-hint brand-field-note");
      hint.id = id + "-hint";
      input.setAttribute("aria-describedby", hint.id);
      field.appendChild(hint);
    }
    return { field: field, input: input };
  }

  function makeDescriptionField(labelText, name, value, maxLength, help) {
    var field = textNode("div", null, "field");
    var id = "brand-" + name;
    var label = textNode("label", labelText);
    label.htmlFor = id;
    var input = document.createElement("textarea");
    input.id = id;
    input.name = name;
    input.maxLength = maxLength;
    input.rows = 3;
    input.value = value || "";
    field.appendChild(label);
    field.appendChild(input);
    if (help) {
      var hint = textNode("span", help, "field-hint brand-field-note");
      hint.id = id + "-hint";
      input.setAttribute("aria-describedby", hint.id);
      field.appendChild(hint);
    }
    return { field: field, input: input };
  }

  function renderIdentityName(container, direction) {
    container.replaceChildren();
    if (!direction.acronym || !direction.expanded_name) {
      container.textContent = direction.service_name;
      return;
    }
    var split = direction.service_name.split(direction.acronym);
    container.appendChild(document.createTextNode(split.shift()));
    var disclosure = document.createElement("details");
    disclosure.className = "brand-explainer";
    disclosure.setAttribute("data-brand-explainer", "");
    var summary = textNode("summary", direction.acronym);
    var panel = document.createElement("div");
    panel.className = "brand-explanation";
    var id = "identity-explanation-" + container.id;
    panel.id = id;
    summary.setAttribute("aria-controls", id);
    summary.setAttribute("aria-describedby", id);
    panel.appendChild(textNode("strong", direction.expanded_name));
    if (direction.description) panel.appendChild(textNode("p", direction.description));
    disclosure.append(summary, panel);
    container.appendChild(disclosure);
    if (split.length) container.appendChild(document.createTextNode(split.join(direction.acronym)));
    PolicyUI.initBrandExplainers();
  }

  function renderDirections(configuration) {
    var fragment = document.createDocumentFragment();
    ["neutral", "jawn", "agency"].forEach(function (key) {
      var direction = configuration.directions[key];
      var fieldset = document.createElement("fieldset");
      fieldset.className = "brand-direction-card";
      var legend = textNode("legend", directionLabels[key]);
      fieldset.appendChild(legend);
      var title = textNode("p", key === "agency"
        ? "Optional agency identity; leave the agency name blank for no named co-brand."
        : key === "jawn"
          ? "JAWN-led identity. Text is editable; the identity does not make an affiliation claim."
          : "A neutral public-service identity for the shared product.");
      title.className = "brand-field-note";
      fieldset.appendChild(title);
      fieldset.appendChild(makeTextField("Service name (required)", "directions." + key + ".service_name", direction.service_name, 80, true).field);
      fieldset.appendChild(makeTextField("Tagline (required)", "directions." + key + ".tagline", direction.tagline, 160, true).field);
      fieldset.appendChild(makeTextField(
        "Acronym (optional)", "directions." + key + ".acronym", direction.acronym, 24, false,
        "Leave all explanation fields blank for a name without an acronym.",
      ).field);
      fieldset.appendChild(makeTextField(
        "Expanded name", "directions." + key + ".expanded_name", direction.expanded_name, 160, false,
        "Required when an acronym or description is provided.",
      ).field);
      fieldset.appendChild(makeDescriptionField(
        "Short explanation", "directions." + key + ".description", direction.description, 320,
        "Optional plain text shown with the expanded name.",
      ).field);
      if (key === "agency") {
        fieldset.appendChild(makeTextField(
          "Agency name (optional)", "directions." + key + ".agency_name", direction.agency_name, 80, false,
          "Plain text only. A blank value means no named co-brand.",
        ).field);
      }
      var selects = textNode("div", null, "brand-select-row");
      selects.appendChild(makeSelect("Palette", "directions." + key + ".palette", metadata.palettes, direction.palette).field);
      selects.appendChild(makeSelect("Typography", "directions." + key + ".typography", metadata.typographies, direction.typography).field);
      selects.appendChild(makeSelect("Treatment", "directions." + key + ".treatment", metadata.treatments, direction.treatment).field);
      fieldset.appendChild(selects);
      fragment.appendChild(fieldset);
    });
    directionsRoot.replaceChildren(fragment);
  }

  function renderComposition(configuration) {
    var fragment = document.createDocumentFragment();
    areaOrder.forEach(function (area) {
      var assignment = configuration.composition[area];
      var card = textNode("section", null, "brand-area-card");
      card.appendChild(textNode("h3", metadata.areas[area] || area));
      var direction = makeSelect("Saved identity", "composition." + area + ".direction",
        metadata.directions, assignment.direction);
      card.appendChild(direction.field);
      var selects = textNode("div", null, "brand-select-row");
      selects.appendChild(makeSelect("Palette override", "composition." + area + ".palette",
        metadata.palettes, assignment.palette, true).field);
      selects.appendChild(makeSelect("Typography override", "composition." + area + ".typography",
        metadata.typographies, assignment.typography, true).field);
      selects.appendChild(makeSelect("Treatment override", "composition." + area + ".treatment",
        metadata.treatments, assignment.treatment, true).field);
      card.appendChild(selects);
      card.appendChild(makeCheckboxField(
        "Show the small JAWN mark",
        "composition." + area + ".show_jawn_wordmark",
        assignment.show_jawn_wordmark,
        "Adds the compact JAWN wordmark without replacing this area's product identity.",
      ).field);
      fragment.appendChild(card);
    });
    compositionRoot.replaceChildren(fragment);
  }

  function readForm() {
    var next = structuredClone(currentConfiguration);
    ["neutral", "jawn", "agency"].forEach(function (key) {
      ["service_name", "tagline", "agency_name", "acronym", "expanded_name", "description",
        "palette", "typography", "treatment"].forEach(function (field) {
        var input = form.elements.namedItem("directions." + key + "." + field);
        if (input) next.directions[key][field] = input.value;
      });
    });
    areaOrder.forEach(function (area) {
      ["direction", "palette", "typography", "treatment", "show_jawn_wordmark"].forEach(function (field) {
        var input = form.elements.namedItem("composition." + area + "." + field);
        next.composition[area][field] = field === "show_jawn_wordmark"
          ? input.checked : input.value || null;
      });
    });
    return next;
  }

  function validPlainText(value, max, required) {
    return value.length <= max && value === value.trim() &&
      !/[<>\u0000-\u001f\u007f]/.test(value) && (!required || value.length > 0);
  }

  function updatePreview() {
    if (!currentConfiguration || !metadata) return;
    var selected = readForm();
    var direction = selected.directions[previewDirection.value] || selected.directions.neutral;
    renderIdentityName(previewName, direction);
    previewTagline.textContent = direction.tagline;
    previewAgency.textContent = direction.agency_name;
    previewAgency.hidden = previewDirection.value !== "agency" || !direction.agency_name;
    preview.dataset.brandPalette = direction.palette;
    preview.dataset.brandTypography = direction.typography;
    preview.dataset.brandTreatment = direction.treatment;
  }

  function renderEditor(payload) {
    metadata = payload;
    currentConfiguration = payload.configuration;
    renderDirections(currentConfiguration);
    renderComposition(currentConfiguration);
    revisionText.textContent = "Saved revision " + currentConfiguration.revision;
    storageNote.hidden = payload.persistent;
    storageNote.textContent = payload.persistent
      ? ""
      : "Settings are read-only in this environment because PostgreSQL brand storage is not configured.";
    saveButton.disabled = !payload.persistent;
    saveStatus.textContent = payload.persistent ? "" : "Save is unavailable until persistent storage is configured.";
    editor.hidden = false;
    accessMessage.hidden = true;
    editor.dataset.persistent = payload.persistent ? "true" : "false";
    updatePreview();
  }

  async function loadPublicBranding() {
    publicBrandRetry.hidden = true;
    publicBrandStatus.textContent = "Loading public identity.";
    try {
      var response = await fetch("/api/v1/branding", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error("The public identity could not be loaded.");
      var configuration = await response.json();
      var assignment = configuration.composition.public;
      var direction = configuration.directions[assignment.direction];
      renderIdentityName(publicBrandName, direction);
      publicBrandTagline.textContent = direction.tagline;
      publicBrandAgency.textContent = direction.agency_name;
      publicBrandAgency.hidden = assignment.direction !== "agency" || !direction.agency_name;
      publicBrandSummary.hidden = false;
      publicBrandStatus.textContent = "Read-only public presentation settings.";
    } catch (error) {
      publicBrandSummary.hidden = true;
      publicBrandStatus.textContent = error.message;
      publicBrandRetry.hidden = false;
    }
  }

  async function updateAccess() {
    var generation = ++accessGeneration;
    clearEditor("Checking access with the protected brand settings service.");
    signInMount.href = window.PolicyAuth.loginUrl();
    signInMount.hidden = false;
    signOutButton.hidden = true;
    setStatus("Checking sign-in and organization access.", "alert alert-info");
    try {
      var principal = await authorizedRequest("/api/v1/staff/me", null, generation);
      if (!principal || generation !== accessGeneration) return;
      if (principal.role !== "owner" || !principal.can_publish_policy) {
        clearEditor("Brand settings require Owner access in the platform-owner organization.");
        setStatus("This organization does not have platform-owner access.", "alert alert-warning");
        return;
      }
      signInMount.hidden = true;
      signOutButton.hidden = false;
      var payload = await authorizedRequest("/api/v1/admin/branding", null, generation);
      if (!payload || generation !== accessGeneration) return;
      renderEditor(payload);
      setStatus("Owner access confirmed. Brand settings are available for this shared product.", "alert alert-success");
    } catch (error) {
      if (generation !== accessGeneration) return;
      if (error.status === 401) {
        signInMount.hidden = false;
        signOutButton.hidden = true;
        clearEditor("Sign in with access to the platform-owner organization.");
      } else {
        clearEditor(error.message);
      }
      setStatus(error.message, error.status === 403 ? "alert alert-warning" : "alert alert-error");
    }
  }

  async function reloadSavedSettings() {
    if (!window.confirm("Replace your unsaved form edits with the latest saved brand settings? This cannot be undone.")) return;
    conflictButton.disabled = true;
    saveStatus.textContent = "Loading the latest saved settings.";
    var generation = accessGeneration;
    try {
      var latest = await authorizedRequest("/api/v1/admin/branding", null, generation);
      if (!latest || generation !== accessGeneration) return;
      renderEditor(latest);
      saveStatus.textContent = "Latest saved settings loaded. Earlier edits were discarded.";
      conflictButton.hidden = true;
    } catch (error) {
      if (generation === accessGeneration) saveStatus.textContent = error.message + " Your edits remain in the form.";
    } finally {
      conflictButton.disabled = false;
    }
  }

  form.addEventListener("input", function (event) {
    if (event.target.setCustomValidity) {
      event.target.setCustomValidity("");
      event.target.removeAttribute("aria-invalid");
    }
    updatePreview();
  });
  form.addEventListener("change", updatePreview);
  previewDirection.addEventListener("change", updatePreview);
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (saveInProgress || !currentConfiguration || !metadata || !metadata.persistent) return;
    var next = readForm();
    var invalid = null;
    ["neutral", "jawn", "agency"].forEach(function (key) {
      var direction = next.directions[key];
      [["service_name", 80, true, "Service name"], ["tagline", 160, true, "Tagline"],
        ["agency_name", 80, false, "Agency name"], ["acronym", 24, false, "Acronym"],
        ["expanded_name", 160, false, "Expanded name"], ["description", 320, false, "Short explanation"]]
        .forEach(function (field) {
        if (!invalid && !validPlainText(direction[field[0]], field[1], field[2])) {
          invalid = {
            input: form.elements.namedItem("directions." + key + "." + field[0]),
            message: directionLabels[key] + ": " + field[3] +
              " must be plain text with no outer spaces and fit within " + field[1] + " characters.",
          };
        }
      });
      if (!invalid && (direction.acronym || direction.expanded_name || direction.description)) {
        if (!direction.acronym || !direction.expanded_name) {
          invalid = {
            input: form.elements.namedItem("directions." + key + "." +
              (direction.acronym ? "expanded_name" : "acronym")),
            message: directionLabels[key] +
              ": provide both an acronym and its expanded name, or leave the explanation fields blank.",
          };
        } else if (direction.service_name.indexOf(direction.acronym) === -1) {
          invalid = {
            input: form.elements.namedItem("directions." + key + ".acronym"),
            message: directionLabels[key] + ": the acronym must appear in the service name.",
          };
        }
      }
    });
    if (invalid) {
      saveStatus.textContent = invalid.message;
      invalid.input.setCustomValidity(invalid.message);
      invalid.input.setAttribute("aria-invalid", "true");
      invalid.input.focus();
      invalid.input.reportValidity();
      return;
    }
    next.revision = currentConfiguration.revision;
    saveInProgress = true;
    saveButton.disabled = true;
    conflictButton.hidden = true;
    saveStatus.textContent = "Saving shared brand settings.";
    var generation = accessGeneration;
    try {
      var saved = await authorizedRequest("/api/v1/admin/branding", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(next),
      }, generation);
      if (!saved || generation !== accessGeneration) return;
      currentConfiguration = saved;
      revisionText.textContent = "Saved revision " + saved.revision;
      saveStatus.textContent = "Brand settings saved. Public pages use these settings when they are next loaded.";
      pageReloadButton.hidden = false;
    } catch (error) {
      if (generation !== accessGeneration) return;
      if (error.status === 409) {
        saveStatus.textContent = "These settings changed since this page loaded. Your edits are preserved.";
        conflictButton.hidden = false;
      } else {
        saveStatus.textContent = error.message + " Your edits remain in the form.";
      }
    } finally {
      saveInProgress = false;
      saveButton.disabled = !metadata || !metadata.persistent;
    }
  });
  conflictButton.addEventListener("click", reloadSavedSettings);
  pageReloadButton.addEventListener("click", function () { window.location.reload(); });
  publicBrandRetry.addEventListener("click", loadPublicBranding);
  signOutButton.addEventListener("click", async function () {
    ++accessGeneration;
    clearEditor("You are signed out. Sign in again to check platform-owner access.");
    setStatus("Signing out.", "alert alert-info");
    window.location.assign(window.PolicyAuth.logoutUrl());
  });

  void (async function initialize() {
    void loadPublicBranding();
    try {
      var response = await fetch("/api/v1/staff/config", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error("Sign-in configuration could not be checked.");
      var config = await response.json();
      if (!config.configured) throw new Error("Owner sign-in is not configured. Public product pages remain available.");
      await updateAccess();
    } catch (error) {
      clearEditor("The protected editor could not be opened. Public product pages remain available.");
      setStatus(error.message + " Reload to retry sign-in setup.", "alert alert-error");
      var retry = textNode("button", "Reload to retry");
      retry.type = "button";
      retry.className = "button-secondary";
      retry.addEventListener("click", function () { window.location.reload(); });
      status.appendChild(document.createTextNode(" "));
      status.appendChild(retry);
    }
  })();
})();
