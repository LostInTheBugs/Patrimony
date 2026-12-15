// ============================================================
// Patrimony Capture — content script Crowdfunding (v1.0, porté du
// Crowdfunding Tracker Sync v1.4 — parseurs Bricks.co / La Première
// Brique éprouvés en production).
// Capture : 1) réponses JSON (fetch + XHR) quand l'app en fait, observées
//              par content-cf-main.js dans le monde de la page ;
//           2) DOM structuré : cards liste (LPB / Bricks), page projet
//              (h1 + montants), en cliquant automatiquement les ONGLETS
//              (Bricks : En cours / Remboursés / Terminés) et les boutons
//              « Charger plus » (LPB).
// NE MODIFIE RIEN de durable sur les pages (clics de navigation).
// Aucun identifiant de compte ; envoi uniquement via le background sur
// l'instance Patrimony configurée (jeton scope « crowdfund »).
// ============================================================

(() => {
  if (window.__patCfContent) return;
  window.__patCfContent = true;
  let jsonSeen = 0;
    let domSent = 0;
  const host = location.hostname;
  const platform = host.includes("bricks") ? "bricks" : "lapremierebrique";

  function notify(type, payload) {
    try {
      chrome.runtime.sendMessage({ type, payload }).catch(() => {});
    } catch (e) {}
  }

  // ---------- réponses JSON de l'application ----------
  // Observées par content-cf-main.js (monde de la page) puis relayées ici :
  // depuis ce monde isolé, remplacer window.fetch ne voit pas les requêtes
  // de l'application.
  window.addEventListener("message", (e) => {
    if (e.source !== window || !e.data || e.data.__patcf_json !== true) return;
    jsonSeen++;
    notify("pat-cf-capture", { url: e.data.url, body: e.data.body, status: e.data.status, platform, ts: Date.now() });
  });

  // ---------- utilitaires ----------
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const normName = (s) => (s || "").replace(/\s+/g, " ").trim();

  async function autoScroll() {
    try {
      for (let i = 0; i < 10; i++) {
        const before = window.scrollY;
        window.scrollTo(0, document.body.scrollHeight);
        await sleep(300);
        if (i > 2 && window.scrollY === before) break;
        if (i > 2 && window.scrollY === document.body.scrollHeight) break;
      }
    } catch (e) {}
  }

  function clickTabs() {
    const els = document.querySelectorAll('[role="tab"], [data-tab], .mantine-Tabs-tab');
    const candidates = [];
    for (const el of els) {
      let node = el;
      let isLink = false;
      while (node && node !== document.documentElement) {
        if (node.tagName === "A" && node.hasAttribute("href")) { isLink = true; break; }
        node = node.parentElement;
      }
      if (isLink) continue;
      const t = normName(el.textContent);
      if (!t || t.length > 40) continue;
      if (/aide|help|support|zendesk|comprendre|mécanisme|mecanisme/i.test(t)) continue;
      let vis = false;
      try { vis = el.offsetParent !== null || el.getClientRects().length > 0; } catch (e) {}
      if (!vis) continue;
      if (/(^|\s)(en cours|actifs?|active|remboursés?|repaid|terminés?|completed|clos|closed|collecte|collecting|funded|financés?|investis?|historique|history|en attente|pending)(\s*\(\d+\))?($|\s)/i.test(t)) {
        candidates.push({ el, t });
      }
    }
    const seen = new Set();
    const clicked = [];
    for (const c of candidates) {
      if (seen.has(c.t)) continue;
      seen.add(c.t);
      const sel = c.el.getAttribute("aria-selected");
      if (sel === "true") continue;
      try { c.el.click(); } catch (e) {}
      clicked.push(c.t);
    }
    return clicked;
  }

  function clickLoadMore() {
    const els = document.querySelectorAll("button, [role='button']");
    for (const el of els) {
      let isLink = false;
      let node = el;
      while (node && node !== document.documentElement) {
        if (node.tagName === "A" && node.hasAttribute("href")) { isLink = true; break; }
        node = node.parentElement;
      }
      if (isLink) continue;
      const t = normName(el.textContent);
      if (!t || t.length > 60) continue;
      if (/charger plus|voir plus|afficher plus|load more|voir davantage|afficher davantage|charger davantage|show more/i.test(t)) {
        try { el.click(); } catch (e) {}
        return true;
      }
    }
    return false;
  }

  function collectLpbCards() {
    const out = [];
    const seen = new Set();
    const links = document.querySelectorAll('a[href*="/fr/investissements/"]');
    for (const a of links) {
      const href = a.getAttribute("href") || "";
      const m = href.match(/\/fr\/investissements\/(\d+)/);
      if (!m) continue;
      if (seen.has(m[1])) continue;
      seen.add(m[1]);
      const h3 = a.querySelector("h3") || a.querySelector("h2") || a.querySelector("[class*='title']");
      const name = h3 ? normName(h3.textContent) : "";
      if (!name) continue;
      const txt = a.innerText || "";
      const card = { name };
      const mi = txt.match(/Montant investi\s*([\d\s.,]+)\s*€/i);
      if (mi) card.invested = parseFloat(mi[1].replace(/\s/g, "").replace(",", "."));
      const badge = a.querySelector(".badge");
      if (badge) card.status = normName(badge.textContent);
      const dt = txt.match(/le\s+(\d{1,2}\s+\w+\s+\d{4})/);
      if (dt) card.date = dt[1];
      const st = card.status || "";
      const endM = st.match(/Terminé le\s+(\d{1,2}\s+\w+\.?\s+\d{4})/i) || st.match(/Remboursé(?: le)?\s*(?:(\d{1,2}\s+\w+\.?\s+\d{4}))?/i);
      if (endM && endM[1]) card.end_date = endM[1];
      const rt = txt.match(/(?:taux|rendement annuel|rendement brut|annuel|par an)\s*:?\s*([\d.,]+)\s*%/i);
      if (rt) card.rate = parseFloat(rt[1].replace(",", "."));
      const dm = txt.match(/(?:durée de vie du contrat|durée du contrat|durée totale|durée prévue|durée du projet|durée)\s*:?\s*(\d{1,3})\s*mois/i);
      if (dm && !/restant|restante|il y a/i.test(txt)) card.duration_months = parseInt(dm[1], 10);
      out.push(card);
    }
    return out;
  }

  function collectBricksCards() {
    const out = [];
    const seen = new Set();
    const links = document.querySelectorAll('a[href*="portfolio-project/"], a[href*="portfolio/properties"]');
    for (const a of links) {
      const href = a.getAttribute("href") || "";
      const m = href.match(/portfolio-project\/([0-9a-f-]{36})/) || href.match(/portfolio\/properties[^"]*propertyId=([0-9a-f-]{36})/);
      if (!m) continue;
      if (seen.has(m[1])) continue;
      seen.add(m[1]);
      const h = a.querySelector("h3") || a.querySelector("h2") || a.querySelector("[class*='title']") || a.querySelector(".fw-semibold");
      const name = h ? normName(h.textContent) : "";
      if (!name) continue;
      const txt = a.innerText || "";
      const card = { name };
      const mi = txt.match(/(?:Investi|Montant investi|investissement)\s*:?\s*([\d][\d\s.,]*)\s*€/i) || txt.match(/([\d][\d\s.,]*)\s*€/);
      if (mi) card.invested = parseFloat(mi[1].replace(/\s/g, "").replace(",", "."));
      const st = normName(a.querySelector(".badge") ? a.querySelector(".badge").textContent : "");
      if (st) card.status = st;
      const rt = txt.match(/(?:taux|rendement annuel|rendement brut|annuel|par an)\s*:?\s*([\d.,]+)\s*%/i);
      if (rt) card.rate = parseFloat(rt[1].replace(",", "."));
      const dm = txt.match(/(?:durée de vie du contrat|durée du contrat|durée totale|durée prévue|durée du projet|durée)\s*:?\s*(\d{1,3})\s*mois/i);
      if (dm && !/restant|restante|il y a/i.test(txt)) card.duration_months = parseInt(dm[1], 10);
      out.push(card);
    }
    // page projet unique : h1/h2 (contenu souvent dans une IFRAME)
    if (!out.length) {
      try {
        for (const f of document.querySelectorAll("iframe")) {
          const doc = f.contentDocument;
          if (!doc) continue;
          const h1 = doc.querySelector("h1") || doc.querySelector("h2");
          const pname = h1 ? normName(h1.textContent) : "";
          if (pname && pname.length > 2 && pname.length < 120 && !/^(mes |mon |portfolio|investissements|accueil)/i.test(pname)) {
            const txt = (doc.body ? doc.body.innerText : "") || "";
            const card = { name: pname, _from_iframe: true };
            if (/royalt/i.test(txt.slice(0, 3000))) card.contract_type = "royalty";
            const invMatch = txt.match(/(?:Investi|Montant investi|Capital investi|investissement)\s*:?\s*([\d][\d\s.,]*)\s*€/i);
            if (invMatch) {
              card.invested = parseFloat(invMatch[1].replace(/\s/g, "").replace(",", "."));
            } else {
              const amounts = [...txt.matchAll(/([\d][\d\s.,]*)\s*€/g)].map(m => parseFloat(m[1].replace(/\s/g, "").replace(",", "."))).filter(v => v >= 1);
              if (amounts.length) {
                card.invested = Math.max(...amounts);
                card._amounts = [...new Set(amounts)].slice(0, 20);
              }
            }
            const rt = txt.match(/(?:taux|rendement annuel|rendement brut|annuel|par an)\s*:?\s*([\d.,]+)\s*%/i);
            if (rt) card.rate = parseFloat(rt[1].replace(",", "."));
            const dm = txt.match(/(?:durée de vie du contrat|durée du contrat|durée totale|durée prévue|durée du projet|durée)\s*:?\s*(\d{1,3})\s*mois/i);
            if (dm && !/restant|restante|il y a/i.test(txt)) card.duration_months = parseInt(dm[1], 10);
            const rc = txt.match(/revenus cumulés\s*:?\s*[+]?([\d][\d\s.,]*)\s*€/i);
            if (rc) card.interest_received = parseFloat(rc[1].replace(/\s/g, "").replace(",", "."));
            const endM = txt.match(/Remboursement final\s*[\d\s.,]*€?\s*([a-zA-Zéû]+\.?)\s+(\d{4})/i)
              || txt.match(/(?:Échéance|écheance|Jusqu'au|jusqu'au|Remboursement prévu|remboursement prévu|Maturité|maturité|Date de fin|date de fin|Terminé le|terminé le)\s*:?\s*(\d{1,2}\s+\w+\s+\d{4}|\d{1,2}\/\d{1,2}\/\d{2,4}|\d{4}-\d{2}-\d{2})/i);
            if (endM) card.end_date = (endM[1] && endM[2]) ? (endM[1] + " " + endM[2]) : endM[1];
            out.push(card);
          }
        }
      } catch (e) {}
      if (!out.length) {
        const h1 = document.querySelector("h1") || document.querySelector("h2");
        const pname = h1 ? normName(h1.textContent) : "";
        if (pname && pname.length > 2 && pname.length < 120 && !/^(mes |mon |portfolio|investissements|accueil)/i.test(pname)) {
          const txt = document.body ? document.body.innerText : "";
          const card = { name: pname };
          if (/royalt/i.test(txt.slice(0, 3000))) card.contract_type = "royalty";
          const invMatch = txt.match(/(?:Investi|Montant investi|Capital investi|investissement)\s*:?\s*([\d][\d\s.,]*)\s*€/i);
          if (invMatch) {
            card.invested = parseFloat(invMatch[1].replace(/\s/g, "").replace(",", "."));
          } else {
            const amounts = [...txt.matchAll(/([\d][\d\s.,]*)\s*€/g)].map(m => parseFloat(m[1].replace(/\s/g, "").replace(",", "."))).filter(v => v >= 1);
            if (amounts.length) {
              card.invested = Math.max(...amounts);
              card._amounts = [...new Set(amounts)].slice(0, 20);
            }
          }
          const rt = txt.match(/(?:taux|rendement annuel|rendement brut|annuel|par an)\s*:?\s*([\d.,]+)\s*%/i);
          if (rt) card.rate = parseFloat(rt[1].replace(",", "."));
          const dm = txt.match(/(?:durée de vie du contrat|durée du contrat|durée totale|durée prévue|durée du projet|durée)\s*:?\s*(\d{1,3})\s*mois/i);
          if (dm && !/restant|restante|il y a/i.test(txt)) card.duration_months = parseInt(dm[1], 10);
          const endM = txt.match(/(?:Échéance|écheance|Jusqu'au|jusqu'au|Remboursement prévu|remboursement prévu|Maturité|maturité|Date de fin|date de fin|Terminé le|terminé le)\s*:?\s*(\d{1,2}\s+\w+\s+\d{4}|\d{1,2}\/\d{1,2}\/\d{2,4}|\d{4}-\d{2}-\d{2})/i);
          if (endM) card.end_date = endM[1];
          out.push(card);
        }
      }
    }
    return out;
  }

  // Liste « Mes projets » Bricks (refonte 2026-12) : plus aucun lien
  // <a href> par projet, des lignes de texte. Chaque ligne se lit ainsi :
  //   <nb briques> / <nom> / « 58/120 échéances perçues » / « 5 ans et 2 mois »
  //   (ou « Terminé ») / « +74,79 € » / « 01/02/2022 » / « Royalties »
  // Ancrage sur la ligne « X/Y échéances perçues » ; le nom la précède.
  function parseRemaining(t) {
    const s = normName(t).toLowerCase();
    if (/^termin/.test(s)) return 0;
    const y = s.match(/(\d+)\s*ans?/);
    const m = s.match(/(\d+)\s*mois/);
    if (!y && !m) return null;
    return (y ? parseInt(y[1], 10) * 12 : 0) + (m ? parseInt(m[1], 10) : 0);
  }
  function collectBricksRows() {
    const out = [];
    const lines = (document.body ? document.body.innerText : "").split("\n").map(normName).filter(Boolean);
    for (let i = 1; i < lines.length; i++) {
      const ech = lines[i].match(/^(\d+)\s*\/\s*(\d+)\s+[ée]ch[ée]ances?\s+per[çc]ues?/i);
      if (!ech) continue;
      const name = lines[i - 1];
      if (!name || name.length < 3 || name.length > 120 || /^\d+$/.test(name)) continue;
      const card = { name, duration_months: parseInt(ech[2], 10) };
      const rest = parseRemaining(lines[i + 1] || "");
      if (rest !== null) {
        card.rest_months = rest;
        if (rest === 0) card.status = "Terminé";
      }
      for (let k = i + 1; k < Math.min(i + 5, lines.length); k++) {
        const inc = lines[k].match(/^\+\s*([\d][\d\s.,]*)\s*€/);
        if (inc && card.interest_received === undefined) card.interest_received = parseFloat(inc[1].replace(/\s/g, "").replace(",", "."));
        const dt = lines[k].match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
        if (dt && !card.date) card.date = `${dt[3]}-${dt[2]}-${dt[1]}`;
      }
      out.push(card);
    }
    return out;
  }

  // ---------- extraction DOM complète (onglets + charger plus + fusion) ----------
  async function extractDom() {
    const body = {};
    try {
      await autoScroll();
      clickTabs(); // Bricks : onglets de statut (déjà éprouvé, jamais de <a href>)
      let allCards = [];
      let allTexts = [];
      const isLpbDetail = /\/fr\/investissements\/\d+/.test(location.pathname);

      const collect = () => {
        if (platform === "bricks" && !isLpbDetail) {
          const rows = collectBricksRows();
          const bc = rows.length ? rows : collectBricksCards();
          allCards = allCards.concat(bc);
        } else if (!isLpbDetail) {
          allCards = allCards.concat(collectLpbCards());
        } else {
          allCards = allCards.concat(collectBricksCards());
        }
        const t = (document.body ? document.body.innerText : "").replace(/\n{3,}/g, "\n\n").slice(0, 60000);
        if (t.length > 50) allTexts.push(t);
      };

      collect();

      for (let i = 0; i < 12; i++) {
        const before = allCards.length;
        const clicked = clickLoadMore();
        if (!clicked) break;
        await sleep(1100);
        await autoScroll();
        collect();
        if (allCards.length === before) break;
      }

      const seenCards = new Set();
      const cards = [];
      for (const c of allCards) {
        const k = normName(c.name).toLowerCase();
        if (!k || seenCards.has(k)) continue;
        seenCards.add(k);
        cards.push(c);
      }

      if (cards.length) {
        if (platform === "bricks") body.cards = cards;
        else body.lpb_cards = cards;
      }
      const isBricksProjectPage = platform === "bricks" && (
        /portfolio-project\/[0-9a-f-]{36}/.test(location.href)
        || /portfolio\/properties\?[^#]*propertyId=/.test(location.href)
      );
      if (allTexts.length && (platform !== "bricks" || cards.length || isBricksProjectPage)) {
        let best = "";
        for (const t of allTexts) if (t.length > best.length) best = t;
        body.inner_text = best.slice(0, 60000);
      }
      if (isBricksProjectPage) body._bricks_project_page = true;
    } catch (e) {}
    if (Object.keys(body).length) {
      domSent++;
      notify("pat-cf-capture", { url: location.href, body: { _dom: body }, status: 200, platform, ts: Date.now() });
    }
  }

  let domTimer = null;
  function scheduleDom() {
    clearTimeout(domTimer);
    domTimer = setTimeout(extractDom, 1800);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", scheduleDom);
  } else {
    scheduleDom();
  }
  let lastUrl = location.href;
  new MutationObserver(() => {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      scheduleDom();
    }
  }).observe(document.documentElement, { subtree: true, childList: true });

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (msg && msg.type === "pat-cf-ping") {
      sendResponse({ ok: true, jsonSeen, domSent, url: location.href, platform });
    }
    if (msg && msg.type === "pat-cf-force") {
      extractDom();
      sendResponse({ ok: true, domSent });
    }
    return true;
  });

  notify("pat-cf-injected", { url: location.href, platform });
})();
