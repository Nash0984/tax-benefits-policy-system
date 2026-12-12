(function () {
  "use strict";

  var axiomSequence = 0;

  /*
    Render only the shared evaluator's approved axiom trace fields. All response
    values are inserted as text; source expressions and snippets are not shown.
  */
  function render(evaluation) {
    var section = document.createElement("section");
    section.className = "axiom-evaluation margin-top-4";
    section.setAttribute("aria-label", "Locally published rule checks");
    var heading = document.createElement("h3");
    heading.textContent = "Locally published rule checks";
    section.appendChild(heading);
    section.appendChild(makeText(
      "p",
      "This trace is part of the same public-benefit and tax rules evaluation. A SAT check is not complete eligibility and does not calculate a benefit amount."
    ));

    if (!evaluation || typeof evaluation !== "object") {
      section.appendChild(makeText("p", "No published_rule_evaluation was included in this evaluation response."));
      return section;
    }

    var statusLabels = {
      NO_PUBLISHED_RULES: "No locally published rules",
      CHECKED: "Published rules checked",
      INCOMPLETE: "Published rule checks are incomplete",
      UNAVAILABLE: "Local rule evaluation unavailable"
    };
    var status = String(evaluation.status == null ? "Not provided" : evaluation.status);
    var overview = document.createElement("div");
    overview.className = "axiom-overview";
    overview.appendChild(makeText("p", "Evaluation status: " + (statusLabels[status] || status), "axiom-status"));
    overview.appendChild(makeText(
      "p",
      "Imported source records: " + safeValue(evaluation.imported_source_records) +
        " · Imported source representations and supporting records: " +
        safeValue(evaluation.imported_source_representations) +
        ". Representations include alternate exports and evidence files; they are not distinct active rules."
    ));
    overview.appendChild(makeText(
      "p",
      "Locally published rules: " + safeValue(evaluation.published_rule_count) +
        " · Executed rule checks: " + safeValue(evaluation.executed_rule_count)
    ));
    overview.appendChild(makeText("p", "Policy date: " + safeValue(evaluation.policy_date)));
    overview.appendChild(makeText("p", "Recorded at: " + safeValue(evaluation.recorded_at)));
    overview.appendChild(makeText("p", "Complete eligibility proof: No"));
    if (evaluation.explanation != null) {
      overview.appendChild(makeText("p", String(evaluation.explanation)));
    }
    section.appendChild(overview);

    var checks = Array.isArray(evaluation.checks) ? evaluation.checks : [];
    if (!checks.length) {
      section.appendChild(makeText("p", "No individual published-rule checks are included."));
      return section;
    }
    section.appendChild(makeText("h4", "Rule-by-rule trace"));
    var list = document.createElement("ol");
    list.className = "axiom-check-list";
    checks.forEach(function (check, index) {
      check = check && typeof check === "object" ? check : {};
      var item = document.createElement("li");
      var details = document.createElement("div");
      details.className = "usa-accordion usa-accordion--bordered";
      axiomSequence += 1;
      var panelId = "axiom-trace-" + axiomSequence;
      var summary = document.createElement("h5");
      summary.className = "usa-accordion__heading";
      var toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "usa-accordion__button";
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-controls", panelId);
      toggle.textContent = (check.program_code || "Rule check " + (index + 1)) +
        " — " + safeValue(check.status) +
        (check.solver_outcome ? " (solver: " + String(check.solver_outcome) + ")" : "");
      summary.appendChild(toggle);
      details.appendChild(summary);
      var body = document.createElement("div");
      body.className = "axiom-trace-body usa-accordion__content usa-prose";
      body.id = panelId;
      body.hidden = true;
      body.appendChild(makeText("p", safeValue(check.explanation)));
      appendDefinitionList(body, [
        ["Local revision ID", check.local_revision_id],
        ["Publication ID", check.publication_id],
        ["Rule ID", check.rule_id],
        ["Version", check.version],
        ["Program code", check.program_code],
        ["Calculation program", check.calculation_program],
        ["Check status", check.status],
        ["Solver outcome", check.solver_outcome],
        ["Complete eligibility proof", "No"],
        ["Source revision", check.source_revision],
        ["Source digest", check.source_digest]
      ]);
      appendTextList(body, "Missing facts", check.missing_facts);
      appendTextList(body, "Missing parameters", check.missing_parameters);
      appendTextList(body, "Citations", check.citations);

      var parameters = Array.isArray(check.parameters) ? check.parameters : [];
      if (parameters.length) {
        body.appendChild(makeText("h6", "Published parameter references"));
        var parameterList = document.createElement("ul");
        parameterList.className = "axiom-parameter-list";
        parameters.forEach(function (parameter) {
          parameter = parameter && typeof parameter === "object" ? parameter : {};
          var parameterItem = document.createElement("li");
          appendDefinitionList(parameterItem, [
            ["Symbol", parameter.symbol],
            ["Parameter ID", parameter.parameter_id],
            ["Parameter key", parameter.parameter_key],
            ["Dimension", parameter.dimension],
            ["Unit", parameter.unit],
            ["Effective from", parameter.effective_from],
            ["Effective to", parameter.effective_to],
            ["Citation", parameter.citation],
            ["Quote SHA-256", parameter.quote_sha256]
          ]);
          parameterList.appendChild(parameterItem);
        });
        body.appendChild(parameterList);
      }
      details.appendChild(body);
      item.appendChild(details);
      list.appendChild(item);
    });
    section.appendChild(list);
    return section;
  }

  function safeValue(value) {
    return value == null || value === "" ? "Not provided" : String(value);
  }

  function makeText(tag, text, className) {
    var node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function appendDefinitionList(parent, pairs) {
    var list = document.createElement("dl");
    list.className = "axiom-trace-fields";
    pairs.forEach(function (pair) {
      var term = document.createElement("dt");
      term.textContent = pair[0];
      var value = document.createElement("dd");
      value.textContent = safeValue(pair[1]);
      list.append(term, value);
    });
    parent.appendChild(list);
  }

  function appendTextList(parent, headingText, values) {
    if (!Array.isArray(values) || !values.length) return;
    parent.appendChild(makeText("h6", headingText));
    var list = document.createElement("ul");
    values.forEach(function (value) {
      list.appendChild(makeText("li", safeValue(value)));
    });
    parent.appendChild(list);
  }

  window.PolicyAxiomEvaluation = { render: render };
})();
