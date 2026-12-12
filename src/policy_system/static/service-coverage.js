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

  var accordionCount = 0;

  /*
    One USWDS accordion item built in script: a button that controls a content region.
    The USWDS script handles clicks on any `.usa-accordion__button`, including ones added later.
  */
  function accordion(buttonContent, contentNodes, extraClass) {
    accordionCount += 1;
    var id = "coverage-accordion-" + accordionCount;
    var wrapper = el("div", null, "usa-accordion usa-accordion--bordered " + (extraClass || ""));
    var heading = el("h4", null, "usa-accordion__heading");
    var button = el("button", null, "usa-accordion__button");
    button.type = "button";
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", id);
    if (typeof buttonContent === "string") {
      button.textContent = buttonContent;
    } else {
      button.append.apply(button, buttonContent);
    }
    heading.appendChild(button);
    var content = el("div", null, "usa-accordion__content usa-prose");
    content.id = id;
    content.hidden = true;
    content.append.apply(content, contentNodes);
    wrapper.append(heading, content);
    return wrapper;
  }

  function coverageNotes(location) {
    var list = el("ul", null, "usa-list");
    (location.evidence_scope_notes || []).forEach(function (note) {
      list.appendChild(el("li", note));
    });
    if (!list.children.length) list.appendChild(el("li", "No additional evidence-scope note is recorded."));
    return accordion("Scope notes", [list], "coverage-notes");
  }

  function locationCard(location, detailed) {
    var article = el("article", null, "coverage-location usa-card__container margin-bottom-2");
    var body = el("div", null, "usa-card__body");
    body.append(el("h4", location.name, "margin-top-2"));
    var level = levelNames[location.level] || location.level;
    body.append(el("p", level + " \u00b7 " + location.code, "coverage-location-type usa-hint"));
    var facts = el("dl", null, "coverage-facts margin-0");
    [
      ["Stored policy chapters", location.active_chapter_count],
      ["Document rules with intact source quotes", location.verified_evidence_rule_count],
      ["Document rules needing integrity review", location.unverified_evidence_rule_count],
    ].forEach(function (pair) {
      var row = el("div", null, "margin-bottom-1");
      row.append(el("dt", pair[0], "usa-hint"), el("dd", String(pair[1]), "margin-left-0 text-bold font-sans-lg"));
      facts.appendChild(row);
    });
    if (detailed) {
      body.appendChild(accordion("View checks and source details", [facts, coverageNotes(location)]));
    }
    article.appendChild(body);
    return article;
  }

  function buildCoverage(data, detailed) {
    var fragment = document.createDocumentFragment();
    var intro = el("p", "Policy scopes recorded for " + PolicyUI.formatDate(data.as_of_date) + ".");
    intro.className = "coverage-date usa-hint";
    fragment.appendChild(intro);
    if (!Array.isArray(data.programs) || data.programs.length === 0) {
      fragment.appendChild(htmlNode(PolicyUI.alertHtml("info", "", "No stored program scopes were returned for this date.")));
      return fragment;
    }
    var list = el(detailed ? "div" : "ul", null,
      detailed ? "coverage-program-list" : "coverage-summary-list usa-card-group");
    data.programs.forEach(function (program) {
      var names = (program.locations || []).map(function (location) {
        return location.level === "federal" ? "Federal rules" : location.name;
      }).join(", ");
      if (!detailed) {
        var item = el("li", null, "usa-card tablet:grid-col-6 desktop:grid-col-4");
        var container = el("div", null, "usa-card__container");
        var header = el("div", null, "usa-card__header");
        header.appendChild(el("h3", PolicyUI.programName(program.program), "usa-card__heading"));
        var cardBody = el("div", null, "usa-card__body");
        cardBody.appendChild(el("p", names));
        container.append(header, cardBody);
        item.appendChild(container);
        list.appendChild(item);
        return;
      }
      var nodes = [];
      if (!Array.isArray(program.locations) || program.locations.length === 0) {
        nodes.push(el("p", "No locations are recorded for this program and date."));
      } else {
        var locations = el("div", null, "coverage-locations");
        program.locations.forEach(function (location) {
          locations.appendChild(locationCard(location, detailed));
        });
        nodes.push(locations);
      }
      var label = el("span", PolicyUI.programName(program.program));
      var section = accordion([label, el("small", names, "display-block text-normal")], nodes, "coverage-program margin-bottom-2");
      list.appendChild(section);
    });
    fragment.appendChild(list);
    var caveat = el("p", "A listed program or location does not mean every requirement is covered. Document checks do not confirm agency acceptance. Open the program details to see available checks and known limits.");
    caveat.className = "coverage-caveat usa-hint";
    fragment.appendChild(caveat);
    return fragment;
  }

  function htmlNode(html) {
    var template = document.createElement("template");
    template.innerHTML = html;
    return template.content;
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
      var message = htmlNode(PolicyUI.alertHtml(
        "error", "Could not load policy scopes for " + PolicyUI.formatDate(asOf) + ".",
        error && error.message ? error.message : String(error))).firstElementChild;
      var button = el("button", "Retry this date", "usa-button usa-button--outline margin-top-2");
      button.type = "button";
      button.addEventListener("click", function () {
        retry();
      });
      message.querySelector(".usa-alert__body").appendChild(button);
      target.replaceChildren(message);
      target.removeAttribute("aria-busy");
      return false;
    }
  }

  window.JAWNCoverage = { render: render };
})();
