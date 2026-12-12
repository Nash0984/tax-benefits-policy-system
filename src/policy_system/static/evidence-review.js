(function () {
  "use strict";
  function element(tag, text, className) {
    var item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (className) item.className = className;
    return item;
  }
  function field(container, label, input) {
    var wrap = element("div", null, "usa-form-group");
    var title = element("label", label, "usa-label");
    title.htmlFor = input.id;
    wrap.append(title, input);
    container.appendChild(wrap);
  }
  function scopeFields(container, prefix, scope, intakeId) {
    scope = scope || {};
    var group = element("fieldset", null, "usa-fieldset margin-top-2");
    group.appendChild(element("legend", "Whose evidence and which period?", "usa-legend"));
    group.appendChild(element("p", "Use the same member number and exact evidence period only for facts that describe the same thing. Different employers, assets, or expenses are separate facts, not conflicting values. Do not enter names."));
    var member = element("input", null, "usa-input");
    member.type = "text";
    member.id = prefix + "-member";
    member.required = true;
    member.maxLength = 100;
    member.pattern = "[a-zA-Z0-9_-]+";
    member.value = scope.member_id || "";
    field(group, "Member number or household reference", member);
    var reference = element("input", null, "usa-input");
    reference.type = "text";
    reference.id = prefix + "-reference";
    reference.required = true;
    reference.maxLength = 100;
    reference.pattern = "[a-zA-Z0-9_-]+";
    reference.value = scope.fact_reference || "";
    field(group, "Fact reference, such as job-1 or home-1", reference);
    var start = element("input", null, "usa-input");
    start.id = prefix + "-start";
    start.type = "date";
    start.required = true;
    start.value = scope.fact_period_start || "";
    field(group, "Evidence period starts", start);
    var end = element("input", null, "usa-input");
    end.id = prefix + "-end";
    end.type = "date";
    end.required = true;
    end.value = scope.fact_period_end || "";
    field(group, "Evidence period ends", end);
    group.appendChild(element("p", "Use the dates the fact describes: for example, the statement period, benefit month, or tax year. For an observation on one date, enter that date twice."));
    container.appendChild(group);
    return function () {
      if (end.value < start.value) throw new Error("The evidence period cannot end before it starts.");
      return {
        intake_id: typeof intakeId === "function" ? intakeId() : intakeId,
        member_id: member.value,
        fact_reference: reference.value,
        fact_period_start: start.value,
        fact_period_end: end.value
      };
    };
  }
  function renderConflicts(container, record) {
    if (!record.conflicts || !record.conflicts.length) return;
    var alertBox = element("section", null, "usa-alert usa-alert--warning margin-top-2");
    alertBox.setAttribute("aria-label", "Conflicting document evidence");
    var panel = element("div", null, "usa-alert__body");
    alertBox.appendChild(panel);
    var reviewed = record.conflict_status === "CONFLICT_REVIEWED_BY_STAFF";
    panel.appendChild(element("h5", reviewed ? "Conflicting evidence reviewed by staff" : "Conflicting evidence needs review"));
    panel.appendChild(element("p", "These are differing candidate values, not a finding that a document is false or that a program requirement is unmet."));
    record.conflicts.forEach(function (conflict) {
      var scope = conflict.evidence_scope;
      panel.appendChild(element("p", conflict.fact_key.replaceAll("_", " ") +
        " · " + scope.member_id + " · " + scope.fact_reference +
        " · " + scope.fact_period_start + " through " + scope.fact_period_end));
      var list = element("ul", null, "usa-list");
      conflict.sources.forEach(function (source) {
        var row = element("li");
        var link = element("a", PolicyUI.documentTypeLabel(source.document_type) +
          " " + source.document_id.slice(0, 8) + ": " + String(source.candidate_value));
        if (/^(\/staff#document-|#public-evidence-)[0-9a-f]{32}$/.test(source.href)) {
          link.href = source.href;
        }
        row.appendChild(link);
        list.appendChild(row);
      });
      panel.appendChild(list);
      if (conflict.restricted_source_count > 0) {
        panel.appendChild(element("p", "Another source is outside your document access. Ask a supervisor to review the complete comparison."));
      }
    });
    if (record.conflict_review_reason) {
      panel.appendChild(element("p", "Staff explanation: " + record.conflict_review_reason));
    }
    container.appendChild(alertBox);
  }
  function otherCandidateFields(container, prefix, facts) {
    var controls = [];
    Object.keys(facts || {}).filter(function (key) {
      return key !== "gross_pay_cents" && key !== "pay_frequency";
    }).forEach(function (key, index) {
      var value = facts[key];
      var input;
      if (typeof value === "boolean") {
        input = element("select", null, "usa-select");
        input.add(new Option("Not established", ""));
        input.add(new Option("Yes", "true"));
        input.add(new Option("No", "false"));
      } else {
        input = element("input", null, "usa-input");
        input.type = typeof value === "number" ? "number" : "text";
        if (input.type === "number") input.step = "1";
        else input.maxLength = 300;
      }
      input.id = prefix + "-fact-" + index;
      input.value = value == null ? "" : String(value);
      field(container, key.replaceAll("_", " "), input);
      controls.push({ key: key, input: input, type: typeof value });
    });
    return function () {
      var result = {};
      controls.forEach(function (control) {
        var value = control.input.value;
        if (value === "") return;
        if (control.type === "boolean") result[control.key] = value === "true";
        else if (control.type === "number") {
          if (!Number.isSafeInteger(Number(value))) throw new Error("Enter whole-number candidate values.");
          result[control.key] = Number(value);
        } else result[control.key] = value;
      });
      return result;
    };
  }
  window.PolicyEvidence = {
    scopeFields: scopeFields,
    renderConflicts: renderConflicts,
    otherCandidateFields: otherCandidateFields
  };
})();
