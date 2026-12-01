(function () {
  "use strict";
  var scanForm = document.getElementById("public-scan-form");
  var scanResult = document.getElementById("public-scan-result");
  var payForm = document.getElementById("pay-conversion-form");
  var payResult = document.getElementById("pay-conversion-result");
  var applyButton = document.getElementById("apply-pay");
  var converted = null;
  var generation = 0;
  var payGeneration = 0;

  function node(tag, text) {
    var element = document.createElement(tag);
    element.textContent = text;
    return element;
  }
  function invalidatePay() {
    payGeneration += 1;
    converted = null;
    applyButton.disabled = true;
    payResult.replaceChildren();
    document.getElementById("pay-application-status").textContent = "";
  }
  async function readResponse(response) {
    var body = await response.json();
    if (!response.ok) {
      throw new Error(typeof body.detail === "string" ? body.detail : "Request not accepted (HTTP " + response.status + ").");
    }
    return body;
  }
  scanForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    var file = document.getElementById("public-document-file").files[0];
    if (!file) return;
    if (file.size > 12 * 1024 * 1024) {
      scanResult.replaceChildren(node("p", "Choose a document no larger than 12 MiB."));
      return;
    }
    var current = ++generation;
    invalidatePay();
    var payAtStart = payGeneration;
    payForm.reset();
    var button = document.getElementById("public-scan-button");
    button.disabled = true;
    scanResult.replaceChildren(node("p", "Extracting locally. Do not close this page until the request finishes."));
    scanResult.setAttribute("aria-busy", "true");
    try {
      var data = await readResponse(await fetch("/api/v1/documents/analyze", {
        method: "POST", body: file, headers: { "Content-Type": file.type }
      }));
      if (current !== generation) return;
      scanResult.replaceChildren(node("h3", "Extraction ready for your review"),
        node("p", "Document type: " + data.document_type + ". Method: " + data.extraction_method +
          ". Check the original; no facts have been applied."));
      var details = document.createElement("details");
      details.appendChild(node("summary", "Inspect extracted text — may include personal information"));
      var text = node("p", data.extracted_text || "No text was found.");
      text.style.whiteSpace = "pre-wrap";
      details.appendChild(text);
      scanResult.appendChild(details);
      var candidate = data.pay_candidate;
      if (payAtStart === payGeneration) {
        if (candidate.gross_pay_cents !== null) {
          document.getElementById("confirmed-pay").value = (candidate.gross_pay_cents / 100).toFixed(2);
        }
        document.getElementById("confirmed-frequency").value = candidate.pay_frequency || "";
      } else {
        scanResult.appendChild(node("p", "Your pay edits were preserved; scan suggestions did not replace them."));
      }
      scanResult.appendChild(node("p", "Suggested pay, if found, appears below. Correct both fields and convert only after checking the original."));
    } catch (error) {
      if (current === generation) scanResult.replaceChildren(node("p", "Document analysis did not finish: " + error.message));
    } finally {
      button.disabled = false;
      document.getElementById("public-document-file").value = "";
      scanResult.removeAttribute("aria-busy");
      if (current === generation) scanResult.focus();
    }
  });
  payForm.addEventListener("input", invalidatePay);
  payForm.addEventListener("change", invalidatePay);
  payForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    invalidatePay();
    var current = payGeneration;
    var pay = document.getElementById("confirmed-pay").value;
    var frequency = document.getElementById("confirmed-frequency").value;
    var cents = Math.round(Number(pay) * 100);
    if (!Number.isSafeInteger(cents) || cents < 0 || !frequency || pay === "") return;
    try {
      var data = await readResponse(await fetch("/api/v1/qc/convert-pay", {
        method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ raw_pay_cents: cents, frequency: frequency })
      }));
      if (current !== payGeneration) return;
      converted = data.monthly_converted_cents;
      payResult.replaceChildren(node("p", "Monthly pay: " + PolicyUI.formatDollars(converted) +
        " (" + data.multiplier_display + "). Source: " + data.citation));
      applyButton.disabled = false;
      payResult.focus();
    } catch (error) {
      if (current === payGeneration) payResult.replaceChildren(node("p", "Conversion failed: " + error.message));
    }
  });
  applyButton.addEventListener("click", function () {
    if (converted === null) return;
    var personId = document.getElementById("pay-person").value;
    var wages = document.getElementById(personId + "-wages");
    var status = document.getElementById("pay-application-status");
    if (!personId || !wages) {
      status.textContent = "Choose a current household member before replacing wages.";
      return;
    }
    wages.value = (converted / 100).toFixed(2);
    wages.dispatchEvent(new Event("input", { bubbles: true }));
    status.textContent = "Confirmed monthly pay replaced this person's wages in this page only. Run a tool below to evaluate the facts.";
    wages.focus();
  });
  document.getElementById("public-scan-clear").addEventListener("click", function () {
    generation += 1;
    scanForm.reset();
    payForm.reset();
    scanResult.replaceChildren();
    invalidatePay();
    document.getElementById("pay-application-status").textContent =
      "Scan and pay fields cleared. Household wages you already applied have not been erased.";
  });
})();
