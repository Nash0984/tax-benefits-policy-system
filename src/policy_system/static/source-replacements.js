(function () {
  "use strict";

  window.PolicySourceReplacements = {
    render: function (finding, element, recordDetails, changesTable, canExport) {
      var section = element("section", null, "candidate-section");
      var candidates = finding.replacement_candidates || [];
      section.appendChild(element("h4", "Potential moved or renamed records (" + candidates.length + ")"));
      section.appendChild(element("p", "Suggestions are not confirmed links or policy approvals. Original pins are retained. Confirmation only downloads a proposed reference; it does not save or activate anything."));
      if (finding.replacement_search) {
        section.appendChild(recordDetails("Replacement search coverage and unavailable files", finding.replacement_search));
      }
      if (finding.replacement_ambiguity) {
        section.appendChild(element("p", "Multiple records share evidence. No replacement has been selected; compare every candidate and its period."));
      }
      candidates.forEach(function (candidate, index) {
        var item = element("article", null, "candidate-card");
        item.appendChild(element("h4", "Potential replacement " + (index + 1)));
        item.appendChild(element("p", candidate.candidate_kind === "EVIDENCE_FILE_LEAD"
          ? "Evidence file lead only. Rule equivalence, dates, units and conditions remain unresolved."
          : "Structured record comparison. Matches do not establish approval."));
        item.appendChild(element("p", "Repository: " + candidate.repository));
        item.appendChild(element("p", "Path: " + candidate.path));
        item.appendChild(recordDetails("Evidence matches and conflicts", candidate.evidence));
        item.appendChild(changesTable(candidate.changes));
        item.appendChild(recordDetails("Full replacement record, including quotation, dates, conditions, units and period", candidate.record));
        item.appendChild(recordDetails("Primary authority consultation", candidate.authority_check));
        item.appendChild(recordDetails("Evidence gaps", candidate.gaps));
        item.appendChild(recordDetails("Proposed reference; original reference remains unchanged", candidate.proposed_reference));
        var label = element("label", null, "replacement-confirmation");
        var checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        label.appendChild(checkbox);
        label.appendChild(document.createTextNode(" I confirm this specific candidate for a proposed-reference export only. I have reviewed the full evidence, conflicts, search gaps and historical period. This is not policy approval."));
        item.appendChild(label);
        var button = element("button", "Confirm and export proposed reference");
        button.type = "button";
        button.disabled = true;
        var status = element("p");
        status.setAttribute("role", "status");
        checkbox.disabled = !candidate.export_eligible;
        checkbox.addEventListener("change", function () {
          button.disabled = !checkbox.checked || !candidate.export_eligible || !canExport();
        });
        button.addEventListener("click", function () {
          if (!checkbox.checked || !candidate.export_eligible || !canExport()) return;
          var proposal = {
            purpose: "OWNER_CONFIRMED_PROPOSED_REFERENCE_ONLY",
            candidate_kind: candidate.candidate_kind,
            confirmed_at: new Date().toISOString(),
            policy_activation: false,
            persisted: false,
            import_key: finding.import_key,
            original_reference: finding.original_reference,
            pinned_record: finding.pinned_record,
            imported_record: finding.imported_record,
            proposed_reference: candidate.proposed_reference,
            candidate_record: candidate.record,
            evidence: candidate.evidence,
            changes: candidate.changes,
            gaps: candidate.gaps,
            import_gaps: finding.import_gaps,
            limitations: finding.limitations,
            revision_relationship: finding.revision_relationship,
            replacement_search: finding.replacement_search,
            ambiguous: finding.replacement_ambiguity,
            authority_check: candidate.authority_check
          };
          var url = URL.createObjectURL(new Blob([JSON.stringify(proposal, null, 2)], { type: "application/json" }));
          var link = document.createElement("a");
          link.href = url;
          link.download = "proposed-source-reference.json";
          document.body.appendChild(link);
          link.click();
          link.remove();
          setTimeout(function () { URL.revokeObjectURL(url); }, 0);
          status.textContent = "Proposed reference exported. No stored reference, historical pin or policy was changed.";
        });
        item.appendChild(button);
        item.appendChild(status);
        if (!candidate.export_eligible) {
          item.appendChild(element("p", "Export is unavailable for this candidate because its source evidence or reference is incomplete. The source gap remains unresolved."));
        }
        section.appendChild(item);
      });
      return section;
    }
  };
})();
