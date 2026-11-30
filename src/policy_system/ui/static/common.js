(function () {
  const STORAGE_KEY = "policy_system_ctx_v2";

  function getStoredContext() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        return JSON.parse(raw);
      }
    } catch (_err) {
      // Ignore storage errors in restricted browsers.
    }
    return {
      jurisdiction: "pa",
      as_of_date: "2026-11-29",
      audience: "caseworker",
    };
  }

  function saveStoredContext(next) {
    const merged = Object.assign({}, getStoredContext(), next);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(merged));
    } catch (_err) {
      // Ignore storage errors.
    }
    return merged;
  }

  function escapeHtml(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatUnitValue(valueInt, unit) {
    if (unit === "cents") {
      const sign = valueInt < 0 ? "-" : "";
      const abs = Math.abs(valueInt);
      const dollars = Math.floor(abs / 100);
      const rem = abs % 100;
      return (
        sign +
        "$" +
        dollars.toLocaleString("en-US") +
        (rem === 0 ? ".00" : "." + String(rem).padStart(2, "0"))
      );
    }
    if (unit === "bps") {
      return (valueInt / 100).toFixed(2).replace(/\.00$/, "") + "% (" + valueInt + " bps)";
    }
    if (unit === "ppm") {
      return (valueInt / 10000).toFixed(4).replace(/0+$/, "").replace(/\.$/, "") + "% (" + valueInt + " ppm)";
    }
    return String(valueInt) + " " + unit;
  }

  async function apiGet(url) {
    const res = await fetch(url, { headers: { Accept: "application/json" } });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Request failed: " + res.status);
    }
    return data;
  }

  async function apiPost(url, payload) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Request failed: " + res.status);
    }
    return data;
  }

  async function initGlobalHeader(activePath, onContextChange) {
    const navLinks = document.querySelectorAll(".nav-links a");
    navLinks.forEach((el) => {
      if (el.getAttribute("href") === activePath) {
        el.classList.add("active");
      }
    });

    const ctx = getStoredContext();
    const jurSel = document.getElementById("ctx-jurisdiction");
    const dateInput = document.getElementById("ctx-as-of");
    const audSel = document.getElementById("ctx-audience");

    if (jurSel) {
      try {
        const jurs = await apiGet("/api/v1/jurisdictions");
        jurSel.innerHTML = jurs
          .map(
            (j) =>
              '<option value="' +
              escapeHtml(j.code) +
              '">' +
              escapeHtml(j.code.toUpperCase() + " - " + j.name + " (" + j.level + ")") +
              "</option>"
          )
          .join("");
      } catch (_e) {
        jurSel.innerHTML = '<option value="pa">PA - Pennsylvania</option>';
      }
      jurSel.value = ctx.jurisdiction;
      jurSel.addEventListener("change", () => {
        const updated = saveStoredContext({ jurisdiction: jurSel.value });
        if (onContextChange) onContextChange(updated);
      });
    }

    if (dateInput) {
      dateInput.value = ctx.as_of_date;
      dateInput.addEventListener("change", () => {
        const updated = saveStoredContext({ as_of_date: dateInput.value });
        if (onContextChange) onContextChange(updated);
      });
    }

    if (audSel) {
      audSel.value = ctx.audience;
      audSel.addEventListener("change", () => {
        const updated = saveStoredContext({ audience: audSel.value });
        if (onContextChange) onContextChange(updated);
      });
    }

    return getStoredContext();
  }

  window.PolicyUI = {
    getStoredContext,
    saveStoredContext,
    escapeHtml,
    formatUnitValue,
    apiGet,
    apiPost,
    initGlobalHeader,
  };
})();
