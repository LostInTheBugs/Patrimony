// Patrimony Capture — options (connexion + mappings CSS)
const $ = (id) => document.getElementById(id);
let ACCOUNTS = [];
const CF_ORIGINS = ['https://app.bricks.co/*', 'https://app-legacy.bricks.co/*', 'https://app.lapremierebrique.fr/*'];

function normalizeUrl(raw) {
  let u;
  try { u = new URL(raw.trim()); } catch { return null; }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
  u.hash = ''; u.pathname = ''; u.search = '';
  return u.origin;
}
function setStatus(msg, cls, el) { const s = el || $('status'); s.className = cls || ''; s.textContent = msg; }
function uid() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 7); }
function esc(s) { return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

async function load() {
  const cfg = await chrome.storage.local.get({ url: '', token: '', note: '', mappings: [], autoLog: {}, cfEnabled: false, cfToken: '', cfCaptures: [], cfDiag: {} });
  $('oUrl').value = cfg.url;
  $('oToken').value = cfg.token;
  $('oNote').value = cfg.note || '';
  $('oCfOn').checked = !!cfg.cfEnabled;
  $('oCfToken').value = cfg.cfToken || '';
  const d = cfg.cfDiag || {};
  const nInj = (d.injected || []).length;
  $('cfStatus').textContent = (cfg.cfEnabled ? '✅ Capture active sur Bricks/LPB — ' : '⏸ Capture désactivée — ') +
    'captures en attente : ' + ((cfg.cfCaptures || []).length) + (nInj ? ' · pages vues : ' + nInj : '') +
    ' · réponses JSON captées : ' + (d.jsonSeen || 0) +
    (d.lastSendAt ? ' · dernier envoi : ' + new Date(d.lastSendAt).toLocaleString('fr-FR') : '') +
    (d.lastError ? ' · ⚠️ ' + d.lastError : '');
  renderMappings(cfg.mappings, cfg.autoLog);
  refreshAccounts();
}

$('oCfSave').onclick = async () => {
  const on = $('oCfOn').checked;
  const token = $('oCfToken').value.trim();
  if (on && token.length < 20) { setStatus('❌ Jeton crowdfunding manquant ou trop court (créez-le dans Patrimony : Paramètres → Accès API → portée « 🧱 Crowdfunding »)', 'err', $('cfStatus')); return; }
  if (on) {
    // Appelé avant tout autre await (geste utilisateur). Chrome n'affiche pas
    // de fenêtre si l'accès est déjà accordé (ex. via chrome://extensions →
    // Détails → Accès aux sites) et répond alors true.
    let okPerm = false, permErr = '';
    try { okPerm = await chrome.permissions.request({ origins: CF_ORIGINS }); }
    catch (e) { permErr = e && e.message ? e.message : String(e); }
    if (!okPerm) {
      const missing = [];
      for (const o of CF_ORIGINS) {
        if (!(await chrome.permissions.contains({ origins: [o] }).catch(() => false))) missing.push(o.replace(/^https:\/\/|\/\*$/g, ''));
      }
      setStatus('❌ Chrome n\'a pas accordé l\'accès à ' + (missing.join(', ') || 'Bricks/LPB') +
        (permErr ? ' (erreur Chrome : ' + permErr + ')' : ' (réponse de Chrome : non accordé)') +
        ' — capture non activée. Recliquez « Enregistrer » et choisissez « Autoriser », ou ajoutez ces sites dans chrome://extensions → Patrimony Capture → Détails → Accès aux sites.', 'err', $('cfStatus'));
      return;
    }
  }
  await chrome.storage.local.set({ cfEnabled: on, cfToken: token });
  await chrome.runtime.sendMessage({ type: 'pat-cf-sync' }).catch(() => {});
  setStatus(on ? '✅ Capture Crowdfunding active — naviguez sur Bricks/LPB puis « Envoyer » dans le popup.' : 'Capture Crowdfunding désactivée.', 'ok', $('cfStatus'));
};

$('oCfClear').onclick = async () => {
  if (!confirm('Vider les captures Crowdfunding en attente ?')) return;
  await chrome.runtime.sendMessage({ type: 'pat-cf-clear' }).catch(() => {});
  setStatus('Captures vidées.', 'ok', $('cfStatus'));
  load();
};

function fmtDate(iso) {
  if (!iso) return '—';
  return new Date(iso + 'T12:00:00').toLocaleDateString('fr-FR', { day: '2-digit', month: 'short' });
}

async function refreshAccounts() {
  const origin = normalizeUrl($('oUrl').value);
  const token = $('oToken').value.trim();
  if (!origin || !token) return;
  try {
    const r = await fetch(origin + '/api/accounts', { credentials: 'omit', headers: { 'Authorization': 'Bearer ' + token } });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    ACCOUNTS = (d.accounts || []).filter(a => a.valuation_mode !== 'auto' && !a.close_date);
    const sel = $('mAcc');
    sel.innerHTML = ACCOUNTS.map(a => '<option value="' + a.id + '">' + esc(a.name) + ' (' + (a.currency || 'EUR') + ')</option>').join('');
    if (!ACCOUNTS.length) sel.innerHTML = '<option value="">— aucun actif manuel —</option>';
  } catch (e) { /* silencieux : le test de connexion dira l'erreur */ }
}

async function getMappings() {
  return (await chrome.storage.local.get({ mappings: [], autoLog: {} }));
}
async function setMappings(mappings) {
  await chrome.storage.local.set({ mappings });
  renderMappings(mappings, (await chrome.storage.local.get('autoLog')).autoLog || {});
}

function renderMappings(mappings, autoLog) {
  const body = $('mapBody');
  if (!mappings.length) {
    body.innerHTML = '<tr><td colspan="5" class="note">Aucun mapping — ajoutez-en un ci-dessous.</td></tr>';
    return;
  }
  body.innerHTML = mappings.map((m, i) => {
    const log = autoLog[m.id];
    const st = log
      ? (log.error ? '<span class="st err">⚠️ ' + esc(log.error) + '</span>'
          : '<span class="st ok">✓ ' + fmtDate(log.date) + ' · ' + esc(log.value || '') + '</span>')
      : '<span class="st">jamais</span>';
    const acc = ACCOUNTS.find(a => a.id === m.accountId);
    return '<tr>' +
      '<td>' + esc(m.host) + (m.active ? '' : ' <span class="st">(off)</span>') + '</td>' +
      '<td class="mono">' + esc(m.selector) + '</td>' +
      '<td>' + esc(acc ? acc.name : ('#' + m.accountId)) + '</td>' +
      '<td>' + st + '</td>' +
      '<td style="white-space:nowrap">' +
        '<button class="mini" style="color:#3fb950;border-color:#3fb95033" title="Capturer maintenant (site ouvert requis)" onclick="testMap(' + i + ')">▶</button> ' +
        '<button class="mini" style="color:#e6edf3;border-color:#555" title="Éditer" onclick="editMap(' + i + ')">✎</button> ' +
        '<button class="mini" title="Supprimer" onclick="delMap(' + i + ')">✕</button></td></tr>';
  }).join('');
}

async function persistAndSync() {
  const { mappings } = await getMappings();
  await chrome.storage.local.set({ mappings });
  chrome.runtime.sendMessage({ type: 'pat-sync' }).catch(() => {});
  renderMappings(mappings, (await chrome.storage.local.get('autoLog')).autoLog || {});
}

async function requestHost(host) {
  const h = host.replace(/^https?:\/\//, '').replace(/\/.*$/, '');
  const origins = [`https://${h}/*`, `https://*.${h}/*`, `http://${h}/*`, `http://*.${h}/*`];
  return chrome.permissions.request({ origins });
}

$('mAdd').onclick = async () => {
  const host = $('mHost').value.trim().toLowerCase().replace(/^https?:\/\//, '').replace(/\/.*$/, '');
  const selector = $('mSel').value.trim();
  const accountId = Number($('mAcc').value || 0);
  if (!host || !selector) { setStatus('⚠️ Site et sélecteur requis', 'err'); return; }
  if (!accountId) { setStatus('⚠️ Actif cible requis (connexion enregistrée ?)', 'err'); return; }
  if (!(await requestHost(host))) { setStatus('⚠️ Autorisation d\'accès à ' + host + ' refusée — mapping non ajouté.', 'err'); return; }
  const { mappings } = await getMappings();
  mappings.push({ id: uid(), host, selector, accountId, active: true });
  await setMappings(mappings);
  $('mHost').value = ''; $('mSel').value = '';
  setStatus('✅ Mapping ajouté — enregistrez la connexion si ce n\'est pas fait.', 'ok');
  chrome.runtime.sendMessage({ type: 'pat-sync' }).catch(() => {});
};

async function editMap(i) {
  const { mappings } = await getMappings();
  const m = mappings[i];
  const host = prompt('Site (hôte)', m.host);
  if (host === null) return;
  const selector = prompt('Sélecteur CSS', m.selector);
  if (selector === null) return;
  m.host = host.trim().toLowerCase().replace(/^https?:\/\//, '').replace(/\/.*$/, '');
  m.selector = selector.trim();
  await setMappings(mappings);
  chrome.runtime.sendMessage({ type: 'pat-sync' }).catch(() => {});
}

async function delMap(i) {
  const { mappings } = await getMappings();
  if (!confirm('Supprimer ce mapping ?')) return;
  mappings.splice(i, 1);
  await setMappings(mappings);
  chrome.runtime.sendMessage({ type: 'pat-sync' }).catch(() => {});
}

async function testMap(i) {
  const { mappings } = await getMappings();
  const res = await chrome.runtime.sendMessage({ type: 'pat-test', id: mappings[i].id }).catch(() => ({}));
  const statuses = document.querySelectorAll('#mapBody tr');
  const st = statuses[i] ? statuses[i].querySelector('.st') : null;
  if (st) {
    st.className = res && res.ok ? 'st ok' : 'st err';
    st.textContent = res && res.ok
      ? '✓ envoyé (' + res.amount + ')'
      : (res && res.error === 'tab_not_open' ? '⚠️ ouvrez le site d\'abord' : '⚠️ ' + ((res && res.error) || 'erreur'));
  }
}

// Autorisation d'accès à l'instance. Sans elle, Chrome applique CORS aux
// requêtes de l'extension et le serveur (sans en-têtes CORS) est injoignable :
// « Failed to fetch ». Elle est propre à chaque origine (schéma + hôte + port) :
// passer de http://…:8020 à https://…:8443 exige une nouvelle autorisation.
// chrome.permissions.request doit être appelé pendant le geste utilisateur,
// donc AVANT tout autre await dans le gestionnaire de clic.
function requestInstancePerm(origin) {
  return chrome.permissions.request({ origins: [origin + '/*'] })
    .then(ok => ({ ok, error: null }))
    .catch(e => ({ ok: false, error: e && e.message ? e.message : String(e) }));
}

async function describeFailure(origin, e) {
  const has = await chrome.permissions.contains({ origins: [origin + '/*'] }).catch(() => false);
  if (!has) return 'autorisation d\'accès à ' + origin + ' non accordée à l\'extension (cliquez à nouveau et acceptez la demande de Chrome)';
  if (origin.startsWith('https:')) {
    return 'serveur injoignable (' + e.message + ') — vérifiez que ' + origin + ' s\'ouvre sans alerte de certificat dans un onglet de ce navigateur, et que le port est le bon';
  }
  return 'serveur injoignable (' + e.message + ') — instance démarrée ? URL et port corrects ?';
}

function describeHttp(status, detail) {
  if (status === 401) return 'jeton refusé (HTTP 401) — jeton invalide, expiré ou révoqué : créez-en un nouveau dans Patrimony → Paramètres → Accès API';
  if (status === 403) return 'accès refusé (HTTP 403' + (detail ? ' : ' + detail : '') + ') — portée du jeton ? (utilisez un jeton « Capture »)';
  return 'HTTP ' + status + (detail ? ' : ' + detail : '');
}

async function testConnection(origin, token) {
  let r;
  try {
    r = await fetch(origin + '/api/accounts', { credentials: 'omit', headers: { 'Authorization': 'Bearer ' + token } });
  } catch (e) {
    return { ok: false, msg: await describeFailure(origin, e) };
  }
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    return { ok: false, msg: describeHttp(r.status, typeof d.detail === 'string' ? d.detail : '') };
  }
  const d = await r.json().catch(() => ({}));
  const n = (d.accounts || []).filter(a => a.valuation_mode !== 'auto').length;
  return { ok: true, msg: n + ' actif(s) manuel(s) capturables' };
}

$('oTest').onclick = async () => {
  const origin = normalizeUrl($('oUrl').value);
  const token = ($('oToken').value || '').trim();
  if (!origin) { setStatus('❌ URL invalide (http/https requise)', 'err'); return; }
  if (token.length < 20) { setStatus('❌ Jeton manquant ou trop court', 'err'); return; }
  const perm = await requestInstancePerm(origin);  // 1er await : geste utilisateur conservé
  if (!perm.ok) {
    setStatus('❌ Autorisation d\'accès à ' + origin + ' refusée' + (perm.error ? ' (' + perm.error + ')' : '') + ' — l\'extension ne peut pas joindre l\'instance sans elle.', 'err');
    return;
  }
  setStatus('Test en cours…');
  const res = await testConnection(origin, token);
  if (res.ok) {
    setStatus('✅ Connexion OK — ' + res.msg + '. Pensez à « Enregistrer ».', 'ok');
    await refreshAccounts();
  } else {
    setStatus('❌ Échec : ' + res.msg, 'err');
  }
};

$('oSave').onclick = async () => {
  const origin = normalizeUrl($('oUrl').value);
  if (!origin) { setStatus('❌ URL invalide', 'err'); return; }
  const perm = await requestInstancePerm(origin);  // avant tout autre await (geste utilisateur)
  await chrome.storage.local.set({
    url: origin,
    token: $('oToken').value.trim(),
    note: $('oNote').value.trim().slice(0, 100),
  });
  if (!perm.ok) {
    setStatus('⚠️ Enregistré, mais autorisation d\'accès à ' + origin + ' refusée' + (perm.error ? ' (' + perm.error + ')' : '') + ' : l\'envoi échouera. Cliquez à nouveau sur « Enregistrer » et acceptez.', 'err');
    return;
  }
  const res = await testConnection(origin, $('oToken').value.trim());
  setStatus(res.ok
    ? '✅ Enregistré — connexion à ' + origin + ' OK (' + res.msg + ').'
    : '⚠️ Enregistré, mais la connexion échoue : ' + res.msg, res.ok ? 'ok' : 'err');
  await load();
};

load();
