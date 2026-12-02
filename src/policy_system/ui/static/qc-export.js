(function () {
  "use strict";

  var form = document.getElementById("qc-export-form");
  if (!form) return;

  var reviewList = document.getElementById("qc-review-list");
  var status = document.getElementById("qc-export-status");
  var caseType = document.getElementById("qc-case-type");
  var fieldCatalog = [];
  var fieldsById = Object.create(null);
  var loadedType = null;
  var reviewNumber = 0;
  var rowNumber = 0;
  var access = null;
  var initialized = false;

  function el(tag, text, className) {
    var node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function setStatus(message, kind) {
    status.replaceChildren();
    if (!message) return;
    status.appendChild(el("p", message, kind || "alert alert-info"));
  }

  function setFieldCatalog(data) {
    fieldCatalog = data.fields || [];
    fieldsById = Object.create(null);
    var datalist = document.getElementById("qc-field-catalog");
    datalist.replaceChildren();
    fieldCatalog.forEach(function (field) {
      fieldsById[field.id] = field;
      var option = document.createElement("option");
      option.value = field.id;
      option.label = field.label + (field.max_length == null
        ? " — no field maximum listed"
        : " — maximum " + field.max_length + " characters");
      datalist.appendChild(option);
    });
    loadedType = data.case_type;
  }

  function requiredFields(review) {
    if (caseType.value === "Active") {
      return [
        "380.A.CaseNumber",
        "380.A.LAC",
        "380.A.SampleMonth",
        "380.D.Disposition",
        "380.D. Allotment"
      ];
    }

    var values = Object.create(null);
    review.querySelectorAll("[data-qc-field-id]").forEach(function (input) {
      if (input.value) values[input.value] = input.closest(".qc-export-field")
        .querySelector("[data-qc-field-value]").value;
    });
    var disposition = values["245.10a"];
    var required = ["245.2", "245.3", "245.4", "245.7", "245.8", "245.9", "245.10a"];
    if (disposition === "2") {
      required.push("245.10b");
    } else if (disposition === "1") {
      required.push(
        "245.11", "245.12a", "245.12b", "245.13",
        "245.14a", "245.14b", "245.14c", "245.14d",
        "245.15a", "245.15b", "245.15c", "245.15d",
        "245.16a", "245.16c",
        "245.19.1", "245.20.1", "245.V"
      );
      if (values["245.11"] === "2") required.push("245.17.1", "245.18.1");
      if (values["245.13"] === "1" || values["245.13"] === "3") required.push("245.6");
      if (values["245.16a"] === "2" || values["245.16a"] === "3") required.push("245.16b");
      if (values["245.16c"] === "2") required.push("245.16d");
    }
    return required;
  }

  function addMissingRequiredFields(review) {
    requiredFields(review).forEach(function (fieldId) {
      var exists = Array.from(review.querySelectorAll("[data-qc-field-id]"))
        .some(function (input) { return input.value === fieldId; });
      if (!exists) addField(review, fieldId);
    });
  }

  function updateApprovalControl(review) {
    var values = Object.create(null);
    review.querySelectorAll("[data-qc-field-id]").forEach(function (input) {
      if (!input.value) return;
      var valueInput = input.closest(".qc-export-field")
        .querySelector("[data-qc-field-value]");
      values[input.value] = valueInput.value;
    });
    var required = values["245.10a"] === "3" || values["245.10b"] === "11";
    var control = review.querySelector("[data-qc-prior-approval-wrap]");
    var checkbox = review.querySelector("[data-qc-prior-approval]");
    control.hidden = !required;
    checkbox.required = required;
    if (!required) checkbox.checked = false;
  }

  function updateFieldRow(row) {
    var fieldInput = row.querySelector("[data-qc-field-id]");
    var valueInput = row.querySelector("[data-qc-field-value]");
    var rowIndexWrap = row.querySelector("[data-qc-row-index-wrap]");
    var rowIndex = row.querySelector("[data-qc-row-index]");
    var hint = row.querySelector("[data-qc-field-hint]");
    var metadata = fieldsById[fieldInput.value.trim()];
    fieldInput.setCustomValidity(
      fieldInput.value && !metadata ? "Choose a field from the USDA field catalog." : ""
    );
    if (metadata && metadata.max_length != null) {
      valueInput.maxLength = metadata.max_length;
    } else {
      valueInput.removeAttribute("maxlength");
    }
    valueInput.setAttribute(
      "aria-describedby",
      hint.id
    );
    rowIndexWrap.hidden = !metadata || !metadata.is_list;
    rowIndex.required = Boolean(metadata && metadata.is_list);
    if (!metadata) {
      hint.textContent = "Choose a field from the USDA catalog.";
    } else {
      var fieldDescription = metadata.label + ". ";
      var lengthHint = metadata.max_length == null
        ? "The USDA catalog publishes no field maximum. The whole request is limited to 1 MiB."
        : "Maximum " + metadata.max_length + " characters.";
      var narrativeHint = metadata.id === "245.V" ||
        metadata.label.toLowerCase().includes("narrative")
        ? " Long narratives may be entered in repeated fields; their parts are joined in order."
        : "";
      hint.textContent = fieldDescription +
        (metadata.is_list
          ? "Repeatable field. Enter its row number from 0 to 99. "
          : "") +
        lengthHint + narrativeHint;
    }
    var review = row.closest(".qc-review");
    if (review) {
      updateApprovalControl(review);
      addMissingRequiredFields(review);
    }
  }

  function addField(review, fieldId) {
    var id = "qc-export-field-" + (++rowNumber);
    var row = el("fieldset", null, "section qc-export-field");
    var legend = el("legend", "SNAP-QCS field");
    var fieldWrap = el("div", null, "field");
    var fieldLabel = el("label", "USDA field ID");
    var fieldInput = document.createElement("input");
    fieldInput.type = "text";
    fieldInput.id = id + "-id";
    fieldInput.maxLength = 120;
    fieldInput.autocomplete = "off";
    fieldInput.setAttribute("list", "qc-field-catalog");
    fieldInput.setAttribute("data-qc-field-id", "");
    fieldInput.required = true;
    fieldLabel.htmlFor = fieldInput.id;
    fieldWrap.append(fieldLabel, fieldInput);
    row.append(legend, fieldWrap);

    var valueWrap = el("div", null, "field");
    var valueLabel = el("label", "Field value");
    var valueInput = document.createElement("textarea");
    valueInput.id = id + "-value";
    valueInput.rows = 2;
    valueInput.required = true;
    valueInput.setAttribute("data-qc-field-value", "");
    valueLabel.htmlFor = valueInput.id;
    var hint = el("span", "Choose a field from the USDA catalog.", "field-hint");
    hint.id = id + "-hint";
    valueInput.setAttribute("aria-describedby", hint.id);
    valueWrap.append(valueLabel, valueInput, hint);
    row.appendChild(valueWrap);

    var rowIndexWrap = el("div", null, "field");
    rowIndexWrap.hidden = true;
    rowIndexWrap.setAttribute("data-qc-row-index-wrap", "");
    var rowIndexLabel = el("label", "Repeat row number");
    var rowIndex = document.createElement("input");
    rowIndex.type = "number";
    rowIndex.min = "0";
    rowIndex.max = "99";
    rowIndex.step = "1";
    rowIndex.inputMode = "numeric";
    rowIndex.id = id + "-row";
    rowIndex.setAttribute("data-qc-row-index", "");
    rowIndexLabel.htmlFor = rowIndex.id;
    rowIndexWrap.append(rowIndexLabel, rowIndex);
    row.appendChild(rowIndexWrap);

    var remove = el("button", "Remove this field", "button-secondary");
    remove.type = "button";
    remove.addEventListener("click", function () {
      row.remove();
      addMissingRequiredFields(review);
    });
    row.appendChild(remove);
    fieldInput.addEventListener("input", function () { updateFieldRow(row); });
    fieldInput.addEventListener("change", function () { updateFieldRow(row); });
    valueInput.addEventListener("input", function () {
      if (review) {
        updateApprovalControl(review);
        addMissingRequiredFields(review);
      }
    });
    review.querySelector("[data-qc-fields]").appendChild(row);
    if (fieldId) {
      fieldInput.value = fieldId;
      updateFieldRow(row);
    }
    return row;
  }

  function addReview() {
    var number = ++reviewNumber;
    var review = el("fieldset", null, "section qc-review");
    review.setAttribute("data-qc-review", "");
    review.appendChild(el("legend", "Review " + number));
    var reviewNumberWrap = el("div", null, "field");
    var numberLabel = el("label", "Six-digit review number");
    var numberInput = document.createElement("input");
    numberInput.type = "text";
    numberInput.inputMode = "numeric";
    numberInput.pattern = "[0-9]{6}";
    numberInput.maxLength = 6;
    numberInput.autocomplete = "off";
    numberInput.required = true;
    numberInput.id = "qc-review-number-" + number;
    numberLabel.htmlFor = numberInput.id;
    reviewNumberWrap.append(numberLabel, numberInput);
    review.appendChild(reviewNumberWrap);

    var fields = el("div");
    fields.setAttribute("data-qc-fields", "");
    review.appendChild(fields);
    var approvalWrap = el("div", null, "check");
    approvalWrap.hidden = true;
    approvalWrap.setAttribute("data-qc-prior-approval-wrap", "");
    var approvalInput = document.createElement("input");
    approvalInput.type = "checkbox";
    approvalInput.id = "qc-prior-fns-approval-" + number;
    approvalInput.setAttribute("data-qc-prior-approval", "");
    var approvalLabel = el(
      "label",
      "I confirm prior FNS approval is on file for this disposition or NSTR reason."
    );
    approvalLabel.htmlFor = approvalInput.id;
    var approvalHint = el(
      "span",
      "This confirmation is not independently verified by this app.",
      "field-hint"
    );
    approvalHint.id = approvalInput.id + "-hint";
    approvalInput.setAttribute("aria-describedby", approvalHint.id);
    approvalWrap.append(approvalInput, approvalLabel, approvalHint);
    review.appendChild(approvalWrap);

    var addFieldButton = el("button", "Add field", "button-secondary");
    addFieldButton.type = "button";
    addFieldButton.addEventListener("click", function () {
      var row = addField(review);
      row.querySelector("[data-qc-field-id]").focus();
    });
    review.appendChild(addFieldButton);

    if (number > 1) {
      var removeReview = el("button", "Remove this review", "button-secondary");
      removeReview.type = "button";
      removeReview.addEventListener("click", function () {
        var hasValues = Array.from(review.querySelectorAll("input, textarea"))
          .some(function (input) { return input.value !== ""; });
        if (hasValues && !window.confirm("Remove this review and its entered fields?")) return;
        review.remove();
        addMissingReviewIfNone();
      });
      review.appendChild(removeReview);
    }

    reviewList.appendChild(review);
    addMissingRequiredFields(review);
    return review;
  }

  function addMissingReviewIfNone() {
    if (!reviewList.querySelector("[data-qc-review]")) addReview();
  }

  function hasEnteredValues() {
    return Array.from(form.querySelectorAll(
      "#qc-fiscal-year, #qc-state-fips, #qc-state-name, " +
      "[id^='qc-review-number-'], [data-qc-field-value], [data-qc-row-index]"
    ))
      .some(function (input) { return input.value !== ""; });
  }

  async function loadSchema(type) {
    if (loadedType === type && fieldCatalog.length) return;
    setStatus("Loading the USDA field list.", "alert alert-info");
    var data = await access.api(
      "/api/v1/staff/qc-exports/schema?case_type=" + encodeURIComponent(type)
    );
    if (type !== caseType.value) return;
    setFieldCatalog(data);
    setStatus(
      "Loaded " + fieldCatalog.length + " USDA fields for " + type +
      " files (schema " + data.database_version + ").",
      "alert alert-success"
    );
    reviewList.replaceChildren();
    reviewNumber = 0;
    addReview();
  }

  function collectRequest() {
    var reviews = Array.from(reviewList.querySelectorAll("[data-qc-review]")).map(function (review) {
      var fields = [];
      review.querySelectorAll(".qc-export-field").forEach(function (row) {
        var fieldId = row.querySelector("[data-qc-field-id]").value.trim();
        var value = row.querySelector("[data-qc-field-value]").value;
        var rowIndexInput = row.querySelector("[data-qc-row-index]");
        var field = { field_id: fieldId, value: value };
        if (!rowIndexInput.closest("[data-qc-row-index-wrap]").hidden) {
          field.row_index = Number(rowIndexInput.value);
        }
        fields.push(field);
      });
      return {
        review_number: review.querySelector("input[type=text]").value,
        prior_fns_approval_confirmed: review.querySelector("[data-qc-prior-approval]").checked,
        fields: fields
      };
    });
    return {
      case_type: caseType.value,
      fiscal_year: document.getElementById("qc-fiscal-year").value,
      state_fips: document.getElementById("qc-state-fips").value,
      state_name: document.getElementById("qc-state-name").value,
      reviews: reviews
    };
  }

  function errorText(body) {
    var detail = body && body.detail;
    if (detail && Array.isArray(detail.issues)) return detail.issues.join(" ");
    if (Array.isArray(detail)) return detail.map(function (issue) {
      return issue.msg || "Correct the highlighted export fields.";
    }).join(" ");
    if (typeof detail === "string") return detail;
    return "The export could not be validated. Check the required fields and try again.";
  }

  async function download(event) {
    event.preventDefault();
    if (!form.reportValidity()) return;
    var button = document.getElementById("qc-export-download");
    var generation = access.getGeneration();
    button.disabled = true;
    setStatus("Checking the export and preparing a download.", "alert alert-info");
    try {
      var bearer = await access.token();
      if (!bearer) throw new Error("Sign in again to continue.");
      var response = await fetch("/api/v1/staff/qc-exports/download", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        headers: {
          Authorization: "Bearer " + bearer,
          "Content-Type": "application/json",
          Accept: "text/plain, application/json"
        },
        body: JSON.stringify(collectRequest())
      });
      if (generation !== access.getGeneration()) {
        throw new Error("Your signed-in identity changed. The download was cancelled.");
      }
      if (!response.ok) {
        var errorBody = await response.json().catch(function () { return {}; });
        throw new Error(errorText(errorBody));
      }
      var blob = await response.blob();
      var disposition = response.headers.get("Content-Disposition") || "";
      var filenameMatch = disposition.match(/filename="([A-Za-z0-9.-]+)"/);
      var filename = filenameMatch ? filenameMatch[1] : "snap-qcs-export.txt";
      var objectUrl = URL.createObjectURL(blob);
      var link = document.createElement("a");
      link.href = objectUrl;
      link.download = filename;
      link.hidden = true;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(function () { URL.revokeObjectURL(objectUrl); }, 60_000);
      setStatus(
        "The file was validated and downloaded as " + filename +
        ". Review it in your authorized process before sending it to USDA.",
        "alert alert-success"
      );
    } catch (error) {
      if (generation === access.getGeneration()) {
        setStatus(error.message || "The export could not be prepared.", "alert alert-error");
      }
    } finally {
      button.disabled = false;
    }
  }

  function clear(confirm) {
    if (confirm && hasEnteredValues() &&
        !window.confirm("Clear all export fields from this page? The entered values cannot be recovered.")) {
      return false;
    }
    form.reset();
    reviewList.replaceChildren();
    reviewNumber = 0;
    setStatus("", "");
    if (loadedType) addReview();
    return true;
  }

  function init(options) {
    if (initialized) return;
    initialized = true;
    access = options;
    form.addEventListener("submit", download);
    document.getElementById("qc-add-review").addEventListener("click", function () {
      var review = addReview();
      review.querySelector("input").focus();
    });
    document.getElementById("qc-export-clear").addEventListener("click", function () {
      clear(true);
    });
    caseType.addEventListener("change", async function () {
      var previous = loadedType;
      if (hasEnteredValues() &&
          !window.confirm("Changing the USDA case type clears the review fields. Continue?")) {
        caseType.value = previous || "Active";
        return;
      }
      reviewList.replaceChildren();
      reviewNumber = 0;
      loadedType = null;
      fieldCatalog = [];
      fieldsById = Object.create(null);
      try {
        await loadSchema(caseType.value);
      } catch (error) {
        setStatus(error.message || "The USDA field list could not be loaded.", "alert alert-error");
      }
    });
  }

  window.PolicyQCExport = {
    init: init,
    load: function (options) {
      access = options;
      return loadSchema(caseType.value).catch(function (error) {
        setStatus(error.message || "The USDA field list could not be loaded.", "alert alert-error");
      });
    },
    clear: function () {
      clear(false);
    }
  };
}());
