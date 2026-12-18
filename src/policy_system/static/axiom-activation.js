(function (window, document) {
  "use strict";

  function create(config) {
    var storageStatus = document.getElementById("axiom-storage-status");
    var storageResults = document.getElementById("axiom-storage-results");
    var storageRefresh = document.getElementById("axiom-storage-refresh");
    var corpusLoadButton = document.getElementById("axiom-corpus-load");
    var activationPanel = document.getElementById("axiom-activation");
    var activationForm = document.getElementById("axiom-activation-form");
    var activationSource = document.getElementById("axiom-activation-source");
    var activationAuthorities = document.getElementById("activation-authorities");
    var activationBindings = document.getElementById("activation-bindings");
    var activationCheckButton = document.getElementById("activation-check");
    var activationSubmitButton = document.getElementById("activation-submit");
    var activationCheckResult = document.getElementById("activation-check-result");
    var activationConfirmation = document.getElementById("activation-confirmation");
    var activationConfirm = document.getElementById("activation-confirm");
    var activationConfirmSubmit = document.getElementById("activation-confirm-submit");
    var activationConfirmError = document.getElementById("activation-confirm-error");
    var activationDraft = null;
    var activationCheckReport = null;
    var activationDraftVersion = 0;
    var activationSequence = 0;
    var controlCounter = 0;
    var activationPending = false;
    var storageBusy = false;
    var storageSequence = 0;

    function element(tag, text, className) {
      return config.element(tag, text, className);
    }

    function display(value) {
      return config.display(value);
    }

    function accessContext() {
      return config.getAccessContext();
    }

    function requestIsCurrent(generation) {
      var context = accessContext();
      return context.authorized && context.generation === generation;
    }

    function publicationList() {
      var raw = storageResults.dataset.publications;
      if (!raw) return [];
      try {
        var parsed = JSON.parse(raw);
        return Array.isArray(parsed) ? parsed : [];
      } catch (_error) {
        return [];
      }
    }

    function currentPublicationFor(item) {
      return publicationList().find(function (publication) {
        return publication && publication.source_record_id === item.item_id &&
          publication.source_digest === item.source_record_digest;
      }) || null;
    }

    function previousPublicationFor(item) {
      return publicationList().find(function (publication) {
        return publication && publication.source_record_id === item.item_id;
      }) || null;
    }

    function clearDraft(message) {
      ++activationSequence;
      activationDraftVersion = 0;
      activationDraft = null;
      activationCheckReport = null;
      activationPending = false;
      activationPanel.hidden = true;
      delete activationPanel.dataset.completed;
      activationSource.replaceChildren();
      activationForm.reset();
      Array.prototype.forEach.call(
        activationForm.querySelectorAll("input, textarea, select, button"),
        function (control) { control.disabled = false; }
      );
      activationAuthorities.replaceChildren();
      activationBindings.replaceChildren();
      activationCheckResult.replaceChildren();
      activationConfirmation.hidden = true;
      activationConfirm.checked = false;
      activationConfirmSubmit.disabled = true;
      activationConfirmError.hidden = true;
      activationSubmitButton.disabled = true;
      if (message) activationCheckResult.textContent = message;
    }

    function clear(message) {
      ++storageSequence;
      storageBusy = false;
      clearDraft(message);
      storageResults.hidden = true;
      storageResults.replaceChildren();
      delete storageResults.dataset.publications;
      storageStatus.replaceChildren(element("p", message || "Owner access is required."));
      storageRefresh.disabled = true;
      corpusLoadButton.disabled = true;
    }

    function enableStorageControls() {
      var context = accessContext();
      storageRefresh.disabled = !context.authorized;
      corpusLoadButton.disabled = !context.authorized;
    }

    function fieldControl(row, labelText, name, type, maxLength) {
      var field = element("div", null, "field");
      var id = "activation-" + name.replace(/[^a-zA-Z0-9_-]/g, "-") + "-" + (++controlCounter);
      var label = element("label", labelText);
      label.htmlFor = id;
      var input = document.createElement(type === "textarea" ? "textarea" : "input");
      input.id = id;
      input.name = name;
      if (type === "textarea") input.rows = 3;
      else input.type = type || "text";
      if (maxLength) input.maxLength = maxLength;
      field.appendChild(label);
      field.appendChild(input);
      row.appendChild(field);
      return input;
    }

    function invalidateCheck(message) {
      if (!activationDraft) return;
      ++activationDraftVersion;
      activationCheckReport = null;
      activationSubmitButton.disabled = true;
      activationConfirmation.hidden = true;
      activationConfirm.checked = false;
      activationConfirmSubmit.disabled = true;
      activationConfirmError.hidden = true;
      activationCheckResult.textContent = message ||
        "The proposal changed. Run a new check before activation.";
    }

    function addAuthorityRow() {
      if (activationAuthorities.children.length >= 10) return;
      var row = element("div", null, "activation-row authority-row");
      fieldControl(row, "Authority URL (HTTPS)", "authority_url", "url", 2048);
      fieldControl(row, "Exact quotation", "authority_quote", "textarea", 50000);
      var remove = element("button", "Remove authority", "button-secondary");
      remove.type = "button";
      remove.className = "button-secondary activation-remove";
      remove.addEventListener("click", function () {
        row.remove();
        document.getElementById("activation-add-authority").disabled = false;
        invalidateCheck();
      });
      row.appendChild(remove);
      activationAuthorities.appendChild(row);
      document.getElementById("activation-add-authority").disabled = activationAuthorities.children.length >= 10;
      invalidateCheck();
    }

    function selectField(parent, labelText, name, options) {
      var field = element("div", null, "field");
      var id = "activation-" + name + "-" + (++controlCounter);
      var label = element("label", labelText);
      label.htmlFor = id;
      var select = document.createElement("select");
      select.id = id;
      select.name = name;
      options.forEach(function (option) {
        var node = element("option", option[1]);
        node.value = option[0];
        select.appendChild(node);
      });
      field.appendChild(label);
      field.appendChild(select);
      parent.appendChild(field);
      return select;
    }

    function addBindingRow() {
      if (activationBindings.children.length >= 128) return;
      var row = element("fieldset", null, "activation-row binding-row");
      row.appendChild(element("legend", "Binding " + (activationBindings.children.length + 1)));
      var fields = element("div", null, "binding-fields");
      fieldControl(fields, "Symbol", "symbol", "text", 120);
      selectField(fields, "Sort", "sort", [
        ["", "Choose sort"], ["Bool", "Bool"], ["Int", "Int"], ["Real", "Real"]
      ]);
      fieldControl(fields, "Unit", "unit", "text", 80);
      var source = selectField(fields, "Source", "source", [
        ["", "Choose source"], ["program_fact", "Program fact"],
        ["case_fact", "Case fact"], ["parameter", "Parameter"]
      ]);
      var factFields = element("div", null, "binding-source-fields fact-selector");
      fieldControl(factFields, "Fact key", "fact_key", "text", 120);
      var household = fieldControl(factFields, "Household unit", "household_unit", "text", 120);
      var periodStart = fieldControl(factFields, "Period start", "period_start", "date");
      var periodEnd = fieldControl(factFields, "Period end", "period_end", "date");
      var parameterFields = element("div", null, "binding-source-fields parameter-selector");
      fieldControl(parameterFields, "Parameter key", "parameter_key", "text", 120);
      fieldControl(parameterFields, "Parameter dimension", "parameter_dimension", "text", 120);
      var remove = element("button", "Remove binding", "button-secondary activation-remove");
      remove.type = "button";
      remove.addEventListener("click", function () {
        row.remove();
        document.getElementById("activation-add-binding").disabled = false;
        invalidateCheck();
      });
      source.addEventListener("change", function () {
        factFields.hidden = source.value === "parameter" || !source.value;
        parameterFields.hidden = source.value !== "parameter";
        household.closest(".field").hidden = source.value !== "program_fact";
        periodStart.closest(".field").hidden = source.value !== "program_fact";
        periodEnd.closest(".field").hidden = source.value !== "program_fact";
        invalidateCheck();
      });
      factFields.hidden = true;
      parameterFields.hidden = true;
      row.appendChild(fields);
      row.appendChild(factFields);
      row.appendChild(parameterFields);
      row.appendChild(remove);
      activationBindings.appendChild(row);
      document.getElementById("activation-add-binding").disabled = activationBindings.children.length >= 128;
      invalidateCheck();
    }

    function sourceValue(item, key) {
      var sourceKey = key === "effective_from" ? "effectiveDate" : "expirationDate";
      var value = item[key] ||
        (item.period && (item.period[key] || item.period[sourceKey])) ||
        (item.raw_record && (item.raw_record[key] || item.raw_record[sourceKey]));
      if (typeof value !== "string") return "";
      return /^\d{4}-\d{2}-\d{2}(?:T|$)/.test(value) ? value.slice(0, 10) : "";
    }

    function open(item) {
      if (activationPending) return;
      clearDraft();
      activationDraft = {
        collection: item.collection,
        source_item_id: item.item_id,
        expected_source_digest: item.source_record_digest,
        item: item
      };
      activationPanel.hidden = false;
      activationSource.replaceChildren();
      var metadata = element("dl", null, "activation-source-meta");
      [
        ["Source item ID", item.item_id],
        ["Source record ID", item.source_record_id],
        ["Source digest", item.source_record_digest],
        ["Collection", item.collection],
        ["Program", item.program_code],
        ["Jurisdiction", item.jurisdiction_code],
        ["Citation", item.citation]
      ].forEach(function (pair) {
        metadata.appendChild(element("dt", pair[0]));
        metadata.appendChild(element("dd", display(pair[1])));
      });
      activationSource.appendChild(metadata);
      document.getElementById("activation-effective-from").value = sourceValue(item, "effective_from");
      document.getElementById("activation-effective-to").value = sourceValue(item, "effective_to");
      document.getElementById("activation-expression").value =
        typeof item.z3_logic === "string" ? item.z3_logic : "";
      addAuthorityRow();
      activationCheckResult.textContent = "Complete the source-backed proposal, then run a check.";
      activationPanel.scrollIntoView({ block: "start" });
      document.getElementById("activation-effective-from").focus();
    }

    function payloadForDraft() {
      var item = activationDraft.item;
      var previous = previousPublicationFor(item);
      var payload = {
        collection: activationDraft.collection,
        source_item_id: activationDraft.source_item_id,
        expected_source_digest: activationDraft.expected_source_digest,
        expected_previous_revision_id: previous ? previous.local_revision_id : null,
        effective_from: document.getElementById("activation-effective-from").value,
        effective_to: document.getElementById("activation-effective-to").value || null,
        calculation_program: document.getElementById("activation-calculation-program").value.trim() || null,
        executable_expression: document.getElementById("activation-expression").value,
        transformation_explanation: document.getElementById("activation-explanation").value,
        authorities: [],
        bindings: []
      };
      var issues = [];
      if (!payload.effective_from) issues.push("Enter an effective start date.");
      if (payload.effective_to && payload.effective_from && payload.effective_to <= payload.effective_from) {
        issues.push("The effective end date must be later than the start date.");
      }
      if (!payload.executable_expression.trim()) issues.push("Enter the executable expression.");
      if (!payload.transformation_explanation.trim()) {
        issues.push("Explain the transformation from source representation.");
      }
      Array.prototype.forEach.call(activationAuthorities.querySelectorAll(".authority-row"), function (row, index) {
        var url = row.querySelector('[name="authority_url"]').value.trim();
        var quote = row.querySelector('[name="authority_quote"]').value;
        if (!url || !quote.trim()) issues.push("Authority " + (index + 1) + " needs both a URL and exact quotation.");
        else payload.authorities.push({ url: url, quote: quote });
      });
      if (!activationAuthorities.children.length) {
        issues.push("Add at least one authority with an exact quotation.");
      }
      Array.prototype.forEach.call(activationBindings.querySelectorAll(".binding-row"), function (row, index) {
        function value(name) { return row.querySelector('[name="' + name + '"]').value.trim(); }
        var source = value("source");
        var binding = { symbol: value("symbol"), sort: value("sort"), unit: value("unit"), source: source };
        if (!binding.symbol || !binding.sort || !binding.unit || !source) {
          issues.push("Binding " + (index + 1) + " needs a symbol, sort, unit, and source.");
          return;
        }
        if (source === "parameter") {
          binding.parameter_key = value("parameter_key");
          binding.parameter_dimension = value("parameter_dimension");
          if (!binding.parameter_key || !binding.parameter_dimension) {
            issues.push("Binding " + (index + 1) + " needs an exact parameter key and dimension.");
          }
        } else {
          binding.fact_key = value("fact_key");
          if (!binding.fact_key) issues.push("Binding " + (index + 1) + " needs an exact fact key.");
          if (source === "program_fact") {
            binding.household_unit = value("household_unit");
            binding.period_start = value("period_start");
            binding.period_end = value("period_end");
            if (!binding.household_unit || !binding.period_start || !binding.period_end) {
              issues.push("Program fact binding " + (index + 1) + " needs household unit and period dates.");
            } else if (binding.period_end <= binding.period_start) {
              issues.push("Program fact binding " + (index + 1) + " period end must be later than its start.");
            }
          }
        }
        payload.bindings.push(binding);
      });
      return { payload: payload, issues: issues };
    }

    function showIssues(issues) {
      activationCheckResult.replaceChildren(element("p", "The proposal needs attention before it can be checked."));
      var list = element("ul");
      issues.forEach(function (issue) { list.appendChild(element("li", issue)); });
      activationCheckResult.appendChild(list);
    }

    function showReport(report, message) {
      activationCheckResult.replaceChildren(element("p", message));
      if (report.source_item_id || report.source_record_digest) {
        activationCheckResult.appendChild(element("p",
          "Checked source item: " + display(report.source_item_id) +
          " · digest: " + display(report.source_record_digest)));
      }
      if (report.program_code || report.jurisdiction_code) {
        activationCheckResult.appendChild(element("p",
          "Program: " + display(report.program_code) + " · Jurisdiction: " +
          display(report.jurisdiction_code)));
      }
      var issues = Array.isArray(report.issues) ? report.issues : [];
      if (issues.length) {
        var list = element("ul");
        issues.forEach(function (issue) { list.appendChild(element("li", issue)); });
        activationCheckResult.appendChild(list);
      }
    }

    async function check() {
      var context = accessContext();
      if (!context.authorized || !activationDraft || activationPending || storageBusy) return;
      var built = payloadForDraft();
      if (built.issues.length) {
        activationCheckReport = null;
        activationSubmitButton.disabled = true;
        activationConfirmation.hidden = true;
        showIssues(built.issues);
        return;
      }
      var generation = context.generation;
      var version = activationDraftVersion;
      var sequence = ++activationSequence;
      activationCheckButton.disabled = true;
      activationCheckResult.textContent = "Checking source, authority evidence, expression, dates, and bindings…";
      try {
        var report = await config.authenticatedRequest(
          "/api/v1/studio/axiom-corpus/check", "POST", generation, built.payload
        );
        if (!report || !requestIsCurrent(generation) || sequence !== activationSequence ||
            version !== activationDraftVersion) return;
        activationCheckReport = report;
        if (report.valid === true) {
          showReport(report,
            "Preliminary checks passed. Activation will recheck evidence and publication conditions; this check does not guarantee activation.");
          activationSubmitButton.disabled = false;
          activationConfirmation.hidden = false;
        } else {
          showReport(report, "The proposal did not pass its checks. No rule was activated.");
          activationSubmitButton.disabled = true;
        }
      } catch (error) {
        if (!requestIsCurrent(generation) || sequence !== activationSequence) return;
        activationCheckReport = null;
        activationSubmitButton.disabled = true;
        activationCheckResult.replaceChildren(element("p", "The proposal check could not be completed. " + error.message));
      } finally {
        if (requestIsCurrent(generation) && sequence === activationSequence) activationCheckButton.disabled = false;
      }
    }

    async function activate() {
      var context = accessContext();
      if (!context.authorized || !activationDraft || !activationCheckReport ||
          activationCheckReport.valid !== true || !activationConfirm.checked || activationPending || storageBusy) {
        activationConfirmError.hidden = false;
        activationConfirmError.textContent = storageBusy
          ? "Wait for local storage to finish changing, then run a new check."
          : "A successful current check and explicit confirmation are required.";
        return;
      }
      var built = payloadForDraft();
      if (built.issues.length) {
        invalidateCheck();
        showIssues(built.issues);
        return;
      }
      var generation = context.generation;
      var version = activationDraftVersion;
      var sequence = ++activationSequence;
      activationPending = true;
      Array.prototype.forEach.call(
        activationForm.querySelectorAll("input, textarea, select, button"),
        function (control) { control.disabled = true; }
      );
      storageRefresh.disabled = true;
      corpusLoadButton.disabled = true;
      activationCheckResult.textContent = "Rechecking and activating this rule…";
      try {
        var report = await config.authenticatedRequest(
          "/api/v1/studio/axiom-corpus/activate", "POST", generation, built.payload
        );
        if (!report || !requestIsCurrent(generation) || sequence !== activationSequence ||
            version !== activationDraftVersion) return;
        if (!report.valid || !report.published_revision) {
          activationCheckReport = null;
          showReport(report, "Activation was not completed. Review every reported issue.");
          activationSubmitButton.disabled = true;
          activationConfirmation.hidden = true;
          return;
        }
        var revision = report.published_revision;
        activationCheckReport = null;
        showReport(report, "Rule activated as local revision " +
          display(revision.local_revision_id) + ", version " + display(revision.version) + ".");
        activationConfirmation.hidden = true;
        activationSubmitButton.disabled = true;
        activationPanel.dataset.completed = "true";
        await refreshStorageStatus(false);
        config.onInventoryRefresh(config.getInventoryOffset());
      } catch (error) {
        if (!requestIsCurrent(generation) || sequence !== activationSequence) return;
        activationCheckReport = null;
        activationSubmitButton.disabled = true;
        activationConfirmation.hidden = true;
        activationCheckResult.replaceChildren(element("p", "Activation did not complete. " + error.message));
      } finally {
        if (requestIsCurrent(generation) && sequence === activationSequence) {
          activationPending = false;
          Array.prototype.forEach.call(
            activationForm.querySelectorAll("input, textarea, select, button"),
            function (control) { control.disabled = false; }
          );
          activationCheckButton.disabled = false;
          activationSubmitButton.disabled = !activationCheckReport || activationCheckReport.valid !== true;
          activationConfirmSubmit.disabled = !activationConfirm.checked || !activationCheckReport ||
            activationCheckReport.valid !== true;
          document.getElementById("activation-add-authority").disabled = activationAuthorities.children.length >= 10;
          document.getElementById("activation-add-binding").disabled = activationBindings.children.length >= 128;
          enableStorageControls();
        }
      }
    }

    function renderStorageStatus(data, loaded) {
      if (activationDraft && activationCheckReport) {
        invalidateCheck("Local storage changed. Run the proposal check again before activation.");
      }
      storageResults.replaceChildren();
      storageResults.dataset.publications = JSON.stringify(
        Array.isArray(data.current_publications) ? data.current_publications : []
      );
      var facts = element("dl", null, "storage-facts");
      [
        ["Source revision", data.source_revision],
        ["Expected source representations", data.expected_records],
        ["Stored source representations", data.stored_records],
        ["Collections", data.collections],
        ["Storage mode", data.storage_mode],
        ["Current published rules", data.current_published_rules]
      ].forEach(function (pair) {
        facts.appendChild(element("dt", pair[0]));
        facts.appendChild(element("dd", display(pair[1])));
      });
      storageResults.appendChild(facts);
      var publications = Array.isArray(data.current_publications) ? data.current_publications : [];
      var section = element("section", null, "publication-list");
      section.appendChild(element("h4", "Current local publications (" + publications.length + ")"));
      if (!publications.length) section.appendChild(element("p", "No current local publications are reported."));
      publications.forEach(function (publication) {
        var entry = element("article", null, "publication-entry");
        entry.appendChild(element("h5", "Rule " + display(publication.rule_id) + " · " +
          display(publication.program_code) + " · " + display(publication.jurisdiction_code)));
        var metadata = element("dl", null, "publication-meta");
        [
          ["Source record ID", publication.source_record_id],
          ["Source digest", publication.source_digest],
          ["Local revision ID", publication.local_revision_id],
          ["Version", publication.version],
          ["Effective from", publication.effective_from],
          ["Effective to", publication.effective_to]
        ].forEach(function (pair) {
          metadata.appendChild(element("dt", pair[0]));
          metadata.appendChild(element("dd", display(pair[1])));
        });
        entry.appendChild(metadata);
        section.appendChild(entry);
      });
      storageResults.appendChild(section);
      storageResults.appendChild(element("p",
        "Stored representations are not executable rules. Current publications reflect local activation, not an execution count, full eligibility decision, or benefit amount.",
        "page-note"));
      storageResults.hidden = false;
      var stored = Number(data.stored_records || 0);
      var expected = Number(data.expected_records || 0);
      storageStatus.replaceChildren(element("p", loaded
        ? "Corpus load completed: " + stored + " of " + expected +
          " source representations are stored. Loading does not approve or activate rules."
        : "Storage status refreshed: " + stored + " of " + expected +
          " source representations are stored. Only records listed as local publications are activated."));
    }

    async function refreshStorageStatus(invalidateDraft) {
      var context = accessContext();
      if (!context.authorized || storageBusy) return;
      if (invalidateDraft !== false) {
        invalidateCheck("Local storage is being refreshed. Run the proposal check again before activation.");
      }
      var generation = context.generation;
      var sequence = ++storageSequence;
      storageBusy = true;
      storageRefresh.disabled = true;
      corpusLoadButton.disabled = true;
      storageStatus.replaceChildren(element("p", "Checking local policy storage…", "loading"));
      try {
        var data = await config.authenticatedRequest(
          "/api/v1/studio/axiom-corpus/storage", "GET", generation
        );
        if (!data || !requestIsCurrent(generation) || sequence !== storageSequence) return;
        renderStorageStatus(data, false);
      } catch (error) {
        if (!requestIsCurrent(generation) || sequence !== storageSequence) return;
        storageResults.hidden = true;
        storageResults.replaceChildren();
        delete storageResults.dataset.publications;
        storageStatus.replaceChildren(element("p", "Local storage status could not be loaded. " + error.message));
      } finally {
        if (requestIsCurrent(generation) && sequence === storageSequence) {
          storageBusy = false;
          enableStorageControls();
        }
      }
    }

    async function loadAllCorpusRepresentations() {
      var context = accessContext();
      if (!context.authorized || storageBusy || activationPending) return;
      invalidateCheck("Corpus loading started. Run the proposal check again after storage is refreshed.");
      var generation = context.generation;
      var sequence = ++storageSequence;
      storageBusy = true;
      storageRefresh.disabled = true;
      corpusLoadButton.disabled = true;
      storageStatus.replaceChildren(element("p", "Loading every pinned source representation atomically…", "loading"));
      try {
        var data = await config.authenticatedRequest(
          "/api/v1/studio/axiom-corpus/load", "POST", generation
        );
        if (!data || !requestIsCurrent(generation) || sequence !== storageSequence) return;
        renderStorageStatus(data, true);
        config.onInventoryRefresh(config.getInventoryOffset());
      } catch (error) {
        if (!requestIsCurrent(generation) || sequence !== storageSequence) return;
        storageStatus.replaceChildren(element("p", "The corpus load did not complete. " + error.message +
          " No partial import was committed."));
      } finally {
        if (requestIsCurrent(generation) && sequence === storageSequence) {
          storageBusy = false;
          enableStorageControls();
        }
      }
    }

    function renderItemAction(item) {
      var publication = currentPublicationFor(item);
      if ((item.collection !== "registered" && item.collection !== "alternate_rules") ||
          !item.item_id || !item.source_record_digest) return null;
      return config.renderItemAction(item, function () { open(item); }, publication);
    }

    function initialize() {
      storageRefresh.addEventListener("click", function () { void refreshStorageStatus(true); });
      corpusLoadButton.addEventListener("click", loadAllCorpusRepresentations);
      document.getElementById("activation-add-authority").addEventListener("click", addAuthorityRow);
      document.getElementById("activation-add-binding").addEventListener("click", addBindingRow);
      activationForm.addEventListener("input", function (event) {
        if (event.target.id !== "activation-confirm") invalidateCheck();
      });
      activationForm.addEventListener("change", function (event) {
        if (event.target.id !== "activation-confirm") invalidateCheck();
      });
      activationCheckButton.addEventListener("click", check);
      activationSubmitButton.addEventListener("click", function () {
        if (!activationCheckReport || activationCheckReport.valid !== true) return;
        activationConfirmation.hidden = false;
        activationConfirm.focus();
        if (!activationConfirm.checked) {
          activationConfirmError.hidden = false;
          activationConfirmError.textContent = "Tick the confirmation box after reviewing this proposal.";
        }
      });
      activationConfirm.addEventListener("change", function () {
        activationConfirmSubmit.disabled = !activationConfirm.checked || !activationCheckReport ||
          activationCheckReport.valid !== true;
        activationConfirmError.hidden = activationConfirm.checked;
      });
      activationConfirmSubmit.addEventListener("click", activate);
      document.getElementById("activation-cancel").addEventListener("click", function () {
        clearDraft();
        var heading = document.getElementById("axiom-corpus-list-heading");
        heading.setAttribute("tabindex", "-1");
        heading.focus();
      });
      activationForm.addEventListener("submit", function (event) { event.preventDefault(); });
    }

    return {
      initialize: initialize,
      clear: clear,
      enableStorageControls: enableStorageControls,
      refreshStorageStatus: refreshStorageStatus,
      renderItemAction: renderItemAction,
      currentPublicationFor: currentPublicationFor
    };
  }

  window.AxiomActivation = { create: create };
})(window, document);
