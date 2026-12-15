// Patrimony Capture — Crowdfunding, partie « monde de la page » (MAIN world).
// Un content script ordinaire s'exécute dans un monde ISOLÉ : y remplacer
// window.fetch ne voit PAS les requêtes de l'application (Bricks.co charge
// ses données par fetch/XHR JSON). Ce script, injecté dans le monde de la
// page, observe ces réponses JSON et les transmet par window.postMessage au
// content script isolé (content-cf.js), seul à pouvoir parler à l'extension.
// Lecture seule : aucune requête n'est modifiée.
(() => {
  if (window.__patCfMain) return;
  window.__patCfMain = true;
  const TAG = "__patcf_json";
  const post = (url, body, status) => {
    try { window.postMessage({ [TAG]: true, url: String(url || "").slice(0, 600), body, status }, location.origin); } catch (e) {}
  };

  const _fetch = window.fetch;
  window.fetch = async function (...args) {
    const res = await _fetch.apply(this, args);
    try {
      const ct = res.headers.get("content-type") || "";
      if (ct.includes("json")) {
        let url = "";
        try { url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || ""; } catch (e) {}
        res.clone().json().then(data => { if (data !== null) post(url, data, res.status); }).catch(() => {});
      }
    } catch (e) {}
    return res;
  };

  const _open = XMLHttpRequest.prototype.open;
  const _send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.__patCfUrl = url || "";
    return _open.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.send = function (...args) {
    this.addEventListener("load", function () {
      try {
        const ct = this.getResponseHeader("content-type") || "";
        if (!ct.includes("json")) return;
        let data = null;
        if (this.responseType === "json") data = this.response;
        else if (this.responseType === "" || this.responseType === "text") { try { data = JSON.parse(this.responseText); } catch (e) {} }
        if (data !== null && data !== undefined) post(this.__patCfUrl, data, this.status);
      } catch (e) {}
    });
    return _send.apply(this, args);
  };
})();
