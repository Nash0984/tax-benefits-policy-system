(function () {
  "use strict";

  var requestIds = new WeakMap();
  var levelNames = {
    federal: "Federal",
    state: "State",
    municipal: "City",
    territory: "Territory",
  };

  function el(tag, text, className) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function coverageNotes(location) {
    var details = el("details", null, "coverage-notes");
    var summary = el("summary", "Scope notes");
    var list = el("ul");
    (location.evidence_scope_notes || []).forEach(function (note) {
      list.appendChild(el("li", note));
    });
    if (!list.children.length) list.appendChild(el("li", "No additional evidence-scope note is recorded."));
    details.append(summary, list);
    return details;
  }

  function locationCard(location, detailed) {
    var article = el("article", null, "coverage-location");
    var name = el("h4", location.name);
    var level = levelNames[location.level] || location.level;
    article.append(name, el("p", level + " · " + location.code, "coverage-location-type"));
    var facts = el("dl", null, "coverage-facts");
    [
      ["Stored policy chapters", location.active_chapter_count],
      ["Document rules with intact source quotes", location.verified_evidence_rule_count],
      ["Document rules needing integrity review", location.unverified_evidence_rule_count],
    ].forEach(function (pair) {
      var row = el("div");
      row.append(el("dt", pair[0]), el("dd", String(pair[1])));
      facts.appendChild(row);
    });
    if (detailed) {
      var detail = el("details", null, "coverage-notes");
      detail.appendChild(el("summary", "View checks and source details"));
      detail.appendChild(facts);
      detail.appendChild(coverageNotes(location));
      article.appendChild(detail);
    }
    return article;
  }

  function buildCoverage(data, detailed) {
    var fragment = document.createDocumentFragment();
    var intro = el("p", "Policy scopes recorded for " + PolicyUI.formatDate(data.as_of_date) + ".");
    intro.className = "coverage-date";
    fragment.appendChild(intro);
    if (!Array.isArray(data.programs) || data.programs.length === 0) {
      var empty = el("div", null, "alert alert-info");
      empty.append(el("p", "No stored program scopes were returned for this date."));
      fragment.appendChild(empty);
      return fragment;
    }
    var list = el(detailed ? "div" : "ul", null,
      detailed ? "coverage-program-list" : "coverage-summary-list");
    data.programs.forEach(function (program) {
      var names = (program.locations || []).map(function (location) {
        return location.level === "federal" ? "Federal rules" : location.name;
      }).join(", ");
      if (!detailed) {
        var item = el("li");
        item.append(el("strong", PolicyUI.programName(program.program)), el("span", names));
        list.appendChild(item);
        return;
      }
      var section = el("details", null, "coverage-program");
      var summary = el("summary", PolicyUI.programName(program.program));
      summary.appendChild(el("small", names));
      section.appendChild(summary);
      if (!Array.isArray(program.locations) || program.locations.length === 0) {
        section.appendChild(el("p", "No locations are recorded for this program and date."));
      } else {
        var locations = el("div", null, "coverage-locations");
        program.locations.forEach(function (location) {
          locations.appendChild(locationCard(location, detailed));
        });
        section.appendChild(locations);
      }
      list.appendChild(section);
    });
    fragment.appendChild(list);
    var caveat = el("p", "A listed program or location does not mean every requirement is covered. Document checks do not confirm agency acceptance. Open the program details to see available checks and known limits.");
    caveat.className = "coverage-caveat";
    fragment.appendChild(caveat);
    return fragment;
  }

  async function render(target, asOf, retry, detailed) {
    var requestId = (requestIds.get(target) || 0) + 1;
    requestIds.set(target, requestId);
    target.dataset.coverageDate = asOf;
    target.setAttribute("aria-busy", "true");
    target.replaceChildren(el("p", "Loading policy scopes for " + PolicyUI.formatDate(asOf) + ".", "loading"));
    try {
      var data = await PolicyUI.apiGet("/api/v1/service-coverage?as_of=" + encodeURIComponent(asOf));
      if (requestIds.get(target) !== requestId || target.dataset.coverageDate !== asOf) return false;
      if (data.as_of_date !== asOf) throw new Error("The service returned coverage for a different date.");
      target.replaceChildren(buildCoverage(data, Boolean(detailed)));
      target.removeAttribute("aria-busy");
      return true;
    } catch (error) {
      if (requestIds.get(target) !== requestId || target.dataset.coverageDate !== asOf) return false;
      var message = el("div", null, "alert alert-error");
      message.setAttribute("role", "alert");
      message.append(el("p", "Could not load policy scopes for " + PolicyUI.formatDate(asOf) + "."));
      message.append(el("p", error && error.message ? error.message : String(error)));
      var button = el("button", "Retry this date", "button-secondary");
      button.type = "button";
      button.addEventListener("click", function () {
        retry();
      });
      message.appendChild(button);
      target.replaceChildren(message);
      target.removeAttribute("aria-busy");
      return false;
    }
  }

  window.JAWNCoverage = { render: render };
})();
