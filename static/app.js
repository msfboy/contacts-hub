const state = {
  page: 1,
  perPage: 50,
  contactChannel: "email",
  hasNameOnly: false,
  activeViewId: null,
  contacts: [],
  selectedContactIds: new Set(),
  campRecipients: [],
  campSelectedIds: new Set(),
  campSelectedEmails: new Map(),
  driveLoaded: false,
  driveStack: [{ id: "", name: "Mon Drive" }],
  driveItems: [],
  driveSelected: new Map(),
  localLoaded: false,
  localPath: "",
  localParent: "",
  localEntries: [],
  localSelected: new Set(),
  uploadFiles: [],
  templates: [],
  teamMembers: [],
  charts: {},
  isAdmin: true,
};

async function ensureTeamMembersLoaded() {
  if (Array.isArray(state.teamMembers) && state.teamMembers.length) return state.teamMembers;
  try {
    const data = await api("/api/crm/leaderboard");
    state.teamMembers = data.team_members || [];
  } catch (_) {
    state.teamMembers = state.teamMembers || [];
  }
  return state.teamMembers;
}

function buildRepOptionsHtml(selectedRep, emptyLabel = "— Non assigné —") {
  const curLow = String(selectedRep || "").trim().toLowerCase();
  const members = Array.isArray(state.teamMembers) ? state.teamMembers : [];
  const opts = [`<option value="">${esc(emptyLabel)}</option>`];
  let matched = !curLow;
  for (const m of members) {
    const u = String(m.username || "").trim();
    if (!u) continue;
    const isSel = curLow && u.toLowerCase() === curLow;
    if (isSel) matched = true;
    opts.push(`<option value="${esc(u)}"${isSel ? " selected" : ""}>${esc(m.display_name || u)} (?rep=${esc(u)})</option>`);
  }
  if (!matched && selectedRep) {
    opts.push(`<option value="${esc(selectedRep)}" selected>${esc(selectedRep)}</option>`);
  }
  return opts.join("");
}

function refreshSalesViews() {
  try { loadSalesLeaderboard(); } catch (_) { }
  try { loadCommissionLedger(); } catch (_) { }
  try { loadDashboard(); } catch (_) { }
  try { loadExecutiveBrief(); } catch (_) { }
  try { checkClientLicenseBanner(); } catch (_) { }
}

const $ = (id) => document.getElementById(id);

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeUrl(raw) {
  const s = String(raw ?? "").trim();
  if (!s) return "#";
  try {
    const u = new URL(s, window.location.origin);
    if (u.protocol === "http:" || u.protocol === "https:") return u.href;
  } catch { }
  return "#";
}

function sanitizeHtml(dirty) {
  const doc = new DOMParser().parseFromString(String(dirty ?? ""), "text/html");
  const blockedTags = new Set(["script", "iframe", "object", "embed", "svg", "math", "form", "style", "link", "meta", "base"]);
  const walk = (node) => {
    for (const child of Array.from(node.childNodes)) {
      if (child.nodeType === Node.ELEMENT_NODE) {
        const tag = child.tagName.toLowerCase();
        if (blockedTags.has(tag)) {
          child.remove();
          continue;
        }
        for (const attr of Array.from(child.attributes)) {
          const name = attr.name.toLowerCase();
          const val = (attr.value || "").trim().toLowerCase();
          if (name.startsWith("on") || name === "srcdoc") {
            child.removeAttribute(attr.name);
          } else if ((name === "href" || name === "src" || name === "action") && /^(javascript|vbscript|data):/i.test(val)) {
            child.removeAttribute(attr.name);
          }
        }
        walk(child);
      }
    }
  };
  walk(doc.body);
  return doc.body.innerHTML;
}

function getCsrfToken() {
  return document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
}

function fmtSize(bytes) {
  const n = Number(bytes);
  if (!n || Number.isNaN(n)) return "—";
  if (n < 1024) return `${n} o`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} Ko`;
  return `${(n / (1024 * 1024)).toFixed(1)} Mo`;
}

function toast(msg, type = "") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  $("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 4400);
}

async function refreshCsrfToken() {
  try {
    const r = await fetch("/api/csrf");
    const d = await r.json();
    if (d && d.csrf_token) {
      let meta = document.querySelector('meta[name="csrf-token"]');
      if (!meta) {
        meta = document.createElement("meta");
        meta.setAttribute("name", "csrf-token");
        document.head.appendChild(meta);
      }
      meta.setAttribute("content", d.csrf_token);
      return d.csrf_token;
    }
  } catch (_) { }
  return "";
}

async function api(url, opts = {}, _retriedCsrf = false) {
  const method = (opts.method || "GET").toUpperCase();
  const headers = new Headers(opts.headers || {});
  if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
    const tok = getCsrfToken();
    if (tok && !headers.has("X-CSRF-Token")) {
      headers.set("X-CSRF-Token", tok);
    }
  }
  const res = await fetch(url, { ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (res.status === 403 && !_retriedCsrf && String(data.error || "").toUpperCase().includes("CSRF")) {
    const fresh = await refreshCsrfToken();
    if (fresh) {
      const retryHeaders = new Headers(opts.headers || {});
      retryHeaders.set("X-CSRF-Token", fresh);
      return api(url, { ...opts, headers: retryHeaders }, true);
    }
  }
  if (!res.ok) throw new Error(data.error || `Erreur HTTP ${res.status}`);
  return data;
}

const STATUS_LABELS = {
  new: ["Nouveau", "badge-st-new"],
  contacted: ["Contacté", "badge-st-contacted"],
  client: ["Client", "badge-st-client"],
  followup: ["À relancer", "badge-st-followup"],
  unsubscribed: ["Ne plus contacter", "badge-st-unsubscribed"],
};

function switchTab(tab) {
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  if (tab === "crm") { loadKanban(); loadTasks(); loadSegments(); loadWorkflows(); }
  if (tab === "conversion") { loadWaTemplates(); loadHotSignals(); loadTrackedLinks(); loadLeadForms(); initWaInbox(); loadWaAutopilot(); }
  else { stopWaPolling(); }
  if (tab === "training-forms") { loadTrainingForms(); loadVipEventAdmin(); loadCatalogAdmin(); loadScorpionDashboard(); loadQuizAndCerts(); loadB2bAndAutopilot(); }
  if (tab === "payments") { loadPayments(); loadQuotes(); loadPaymentGateway(); }
  if (tab === "booking") loadBookingHub();
  if (tab === "dashboard") { loadDashboard(); loadExecutiveBrief(); loadSalesLeaderboard(); loadCommissionLedger(); loadGeoMap(); loadForecastAndAtRisk(); }
  if (tab === "codir") loadCodirHub();
  if (tab === "future-lab") loadFutureLabHub();
  if (tab === "pilotage-exec") loadPilotageExecHub();
  if (tab === "team-ops") loadTeamOpsHub();
  if (tab === "autonomy") loadAutonomyHub();
  if (tab === "academy") loadAcademyHub();
  if (tab === "governance") loadGovernanceHub();
  if (tab === "quality") loadDuplicates();
  if (tab === "gdrive" && !state.driveLoaded) loadDriveFiles();
  if (tab === "local" && !state.localLoaded) initLocalBrowser();
  if (tab === "connectors") loadWebhookInfo();
  if (tab === "emailing") { loadTemplates(); loadSmtp(); loadCampaignRecipients(); loadEmailingFlyers(); }
  if (tab === "growth") loadGrowthHub();
  if (tab === "cba-network") loadCbaNetworkHub();
  if (tab === "history") loadHistory();
  if (tab === "admin") loadAdmin();
}

function closeMobileSidebar() {
  $("appSidebar")?.classList.remove("open");
  $("sidebarBackdrop")?.classList.add("hidden");
}

function openMobileSidebar() {
  $("appSidebar")?.classList.add("open");
  $("sidebarBackdrop")?.classList.remove("hidden");
}

$("mobileMenuBtn")?.addEventListener("click", openMobileSidebar);
$("mobileCloseSidebarBtn")?.addEventListener("click", closeMobileSidebar);
$("sidebarBackdrop")?.addEventListener("click", closeMobileSidebar);
$("mobileAddContactBtn")?.addEventListener("click", () => {
  closeMobileSidebar();
  $("openAddModalBtn")?.click();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeMobileSidebar();
    document.querySelectorAll(".modal-backdrop:not(.hidden)").forEach((m) => m.classList.add("hidden"));
  }
});

// SaaS Mode UI adaptations: enable browser-native folder scanning on Cloud Railway
(function applySaasUiAdaptations() {
  const isSaas = document.querySelector('meta[name="saas-mode"]')?.getAttribute("content") === "1";
  if (!isSaas) return;

  // Keep PC Browser tab visible with a browser-native recursive folder scanner (webkitdirectory)
  const scanBtn = $("localScanAllBtn");
  if (scanBtn) {
    scanBtn.textContent = "📂 Scanner un dossier de mon ordinateur (Bureau, Documents, Téléchargements…)";
  }
  document.querySelectorAll('[data-subtab="pc-watchers"]').forEach((b) => b.classList.add("hidden"));
  $("localUpBtn")?.classList.add("hidden");
  $("localPathInput")?.classList.add("hidden");
  $("localGoBtn")?.classList.add("hidden");
  $("localScanBtn")?.classList.add("hidden");

  const folderInput = document.createElement("input");
  folderInput.type = "file";
  folderInput.id = "browserFolderScanInput";
  folderInput.setAttribute("webkitdirectory", "");
  folderInput.setAttribute("directory", "");
  folderInput.multiple = true;
  folderInput.style.display = "none";
  document.body.appendChild(folderInput);

  let scannedFiles = [];
  const selectedIdx = new Set();
  const STRUCT_EXTS = new Set([".csv", ".xlsx", ".xls", ".vcf", ".vcard", ".json", ".tsv"]);
  const ALL_EXTS = new Set([...STRUCT_EXTS, ".pdf", ".docx", ".doc", ".txt", ".eml"]);

  const renderScannedFiles = () => {
    const tbody = $("localTbody");
    const impBtn = $("localImportBtn");
    if (!tbody) return;
    if (!scannedFiles.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucun fichier de contacts trouvé dans ce dossier.</td></tr>';
      if (impBtn) { impBtn.disabled = true; impBtn.textContent = "Importer la sélection (0)"; }
      return;
    }
    tbody.innerHTML = scannedFiles.map((f, idx) => {
      const ext = (f.name.includes(".") ? "." + f.name.split(".").pop() : "").toLowerCase();
      const rel = f.webkitRelativePath || f.name;
      const kb = f.size >= 1024 * 1024 ? `${(f.size / (1024 * 1024)).toFixed(2)} Mo` : `${Math.max(1, Math.round(f.size / 1024))} Ko`;
      return `<tr>
        <td class="col-check"><input type="checkbox" class="br-scan-chk" data-idx="${idx}" ${selectedIdx.has(idx) ? "checked" : ""} /></td>
        <td><strong>${esc(f.name)}</strong><div class="subtitle" style="font-size:11px;">${esc(rel)}</div></td>
        <td><span class="badge badge-manual">${esc(ext || "fichier")}</span></td>
        <td>${esc(kb)}</td>
        <td class="col-actions">—</td>
      </tr>`;
    }).join("");
    tbody.querySelectorAll(".br-scan-chk").forEach((chk) => {
      chk.addEventListener("change", () => {
        const i = Number(chk.dataset.idx);
        if (chk.checked) selectedIdx.add(i); else selectedIdx.delete(i);
        if (impBtn) {
          impBtn.disabled = selectedIdx.size === 0;
          impBtn.textContent = `Importer la sélection (${selectedIdx.size})`;
        }
      });
    });
    if (impBtn) {
      impBtn.disabled = selectedIdx.size === 0;
      impBtn.textContent = `Importer la sélection (${selectedIdx.size})`;
    }
  };

  folderInput.addEventListener("change", () => {
    const mode = $("localScanMode")?.value || "structured";
    const allowed = mode === "all" ? ALL_EXTS : STRUCT_EXTS;
    scannedFiles = [...(folderInput.files || [])].filter((f) => {
      const ext = (f.name.includes(".") ? "." + f.name.split(".").pop() : "").toLowerCase();
      return allowed.has(ext);
    });
    selectedIdx.clear();
    scannedFiles.forEach((_, idx) => selectedIdx.add(idx));
    renderScannedFiles();
    toast(`${scannedFiles.length} fichier(s) exploitable(s) détecté(s) dans le dossier !`, "success");
  });

  $("localSelectAll")?.addEventListener("change", (e) => {
    if (!scannedFiles.length) return;
    selectedIdx.clear();
    if (e.target.checked) scannedFiles.forEach((_, idx) => selectedIdx.add(idx));
    renderScannedFiles();
  });

  if (scanBtn) {
    scanBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopImmediatePropagation();
      folderInput.value = "";
      folderInput.click();
    }, true);
  }

  const impBtn = $("localImportBtn");
  if (impBtn) {
    impBtn.addEventListener("click", async (e) => {
      if (!scannedFiles.length || !selectedIdx.size) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      impBtn.disabled = true;
      impBtn.textContent = "Importation en cours…";
      try {
        const fd = new FormData();
        [...selectedIdx].forEach((idx) => fd.append("files", scannedFiles[idx], scannedFiles[idx].name));
        fd.append("tag", ($("localTagInput")?.value || "").trim());
        const res = await fetch("/api/upload", {
          method: "POST",
          headers: { "X-CSRF-Token": getCsrfToken() || "" },
          body: fd,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || "Erreur d'importation.");
        toast(`Import dossier terminé (${selectedIdx.size} fichier(s)) !`, "success");
        selectedIdx.clear();
        renderScannedFiles();
        refreshAll();
      } catch (err) {
        toast(err.message || "Erreur d'importation.", "error");
      } finally {
        impBtn.disabled = selectedIdx.size === 0;
        impBtn.textContent = `Importer la sélection (${selectedIdx.size})`;
      }
    }, true);
  }
})();

// Direct Workspace Logo Upload (stored in /data/uploads/)
function updateWsLogoPreview(url) {
  const box = $("wsLogoPreview");
  const img = $("wsLogoPreviewImg");
  if (!box || !img) return;
  const safe = url && safeUrl(url) !== "#" ? safeUrl(url) : "";
  if (safe) {
    img.src = safe;
    box.style.display = "flex";
  } else {
    img.removeAttribute("src");
    box.style.display = "none";
  }
}

$("wsLogoUrl")?.addEventListener("input", (e) => updateWsLogoPreview(e.target.value.trim()));
$("uploadWsLogoBtn")?.addEventListener("click", () => $("wsLogoFileInput")?.click());
$("wsLogoFileInput")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  const btn = $("uploadWsLogoBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/admin/workspace/logo", { method: "POST", body: fd });
    if ($("wsLogoUrl")) $("wsLogoUrl").value = res.logo_url;
    updateWsLogoPreview(res.logo_url);
    toast("Logo importé et appliqué avec succès !", "success");
    loadWorkspaces();
    loadStats();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    if (btn) btn.disabled = false;
    e.target.value = "";
  }
});

// Printable QR Code Modal Helper for /landing, /rdv, /f/<slug>
function openQrPopup(title, path) {
  const base = ($("wsPublicBaseUrl")?.value || window.location.origin).replace(/\/+$/, "");
  const fullUrl = path.startsWith("http") ? path : `${base}${path}`;
  const qrSrc = `https://api.qrserver.com/v1/create-qr-code/?size=280x280&data=${encodeURIComponent(fullUrl)}`;
  const win = window.open("", "_blank", "width=420,height=520");
  if (!win) return toast("Autorisez les popups pour afficher le QR Code.", "error");
  win.document.write(
    `<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>QR Code — ${esc(title)}</title>` +
    `<style>body{font-family:Segoe UI,sans-serif;text-align:center;padding:28px;color:#0f172a;}img{border:1px solid #cbd5e1;border-radius:12px;padding:10px;background:#fff;}code{display:block;margin:12px 0;font-size:12px;word-break:break-all;color:#334155;}button{padding:10px 18px;border:0;border-radius:8px;background:#2563eb;color:#fff;font-weight:700;cursor:pointer;}@media print{button{display:none;}}</style></head>` +
    `<body><h2>${esc(title)}</h2><img src="${qrSrc}" alt="QR Code" width="260" height="260" /><code>${esc(fullUrl)}</code><button onclick="window.print()">🖨️ Imprimer / PDF</button></body></html>`
  );
  win.document.close();
}
$("showLandingQrBtn")?.addEventListener("click", () => openQrPopup("Page Vitrine ContactsHub", "/landing"));
function clientPublicUrl(path) {
  const clean = path.startsWith("/") ? path : `/${path}`;
  if (state.isSuperAdmin === false && state.workspaceSlug) {
    return `${window.location.origin}/c/${state.workspaceSlug}${clean}`;
  }
  return `${window.location.origin}${clean}`;
}

$("showRdvQrBtn")?.addEventListener("click", () => openQrPopup("Prise de RDV / Test Niveau", clientPublicUrl("/rdv")));

function openContactsByTag(tag, channel = "all") {
  const tg = String(tag || "").trim();
  switchTab("contacts");
  state.contactChannel = channel || "all";
  state.page = 1;
  const sel = $("filterTag");
  if (sel && tg) {
    if (!Array.from(sel.options).some((o) => o.value === tg)) {
      const opt = document.createElement("option");
      opt.value = tg;
      opt.textContent = tg;
      sel.appendChild(opt);
    }
    sel.value = tg;
  }
  loadContacts();
}

// Click on any tag badge in Contacts table to filter by that tag instantly
$("contactsTbody")?.addEventListener("click", (e) => {
  const el = e.target.closest(".clickable-tag");
  if (!el) return;
  const tg = el.dataset.tag || "";
  if (!tg) return;
  openContactsByTag(tg, state.contactChannel || "all");
  toast(`Filtre tag appliqué : ${tg}`, "info");
});

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    closeMobileSidebar();
    switchTab(btn.dataset.tab);
  });
});

document.querySelectorAll(".subtab").forEach((btn) => {
  btn.addEventListener("click", () => {
    const parent = btn.closest(".tab-panel");
    parent.querySelectorAll(".subtab").forEach((b) => b.classList.remove("active"));
    parent.querySelectorAll(".subtab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    $(`subtab-${btn.dataset.subtab}`).classList.add("active");
    if (btn.dataset.subtab === "pc-watchers") loadWatchers();
    if (btn.dataset.subtab === "em-sequences") loadSequences();
    if (btn.dataset.subtab === "em-deliverability") loadMultiSmtp();
    if (btn.dataset.subtab === "em-analytics") loadEmailLogs();
    if (btn.dataset.subtab === "gr-dialer") loadDialerQueue();
    if (btn.dataset.subtab === "gr-funnel") loadFunnelRoi();
    if (btn.dataset.subtab === "gr-react") loadReactivationRadar();
    if (btn.dataset.subtab === "gr-referrals") loadReferralHub();
    if (btn.dataset.subtab === "gr-playbook") loadPlaybooks();
    if (btn.dataset.subtab === "pe-finance") loadPilotagePnl();
    if (btn.dataset.subtab === "pe-okrs") loadPilotageOkrs();
    if (btn.dataset.subtab === "pe-minutes") loadPilotageMinutes();
    if (btn.dataset.subtab === "pe-health") loadPilotageHealth();
    if (btn.dataset.subtab === "pe-copilot") runWhatIfSimulation();
    if (btn.dataset.subtab === "crm-kanban") loadKanban();
    if (btn.dataset.subtab === "crm-tasks") loadTasks();
    if (btn.dataset.subtab === "crm-segments") loadSegments();
    if (btn.dataset.subtab === "crm-workflows") loadWorkflows();
    if (btn.dataset.subtab === "conv-wa") { loadWaTemplates(); loadHotSignals(); initWaInbox(); loadWaAutopilot(); }
    if (btn.dataset.subtab === "conv-broadcast") { loadBroadcastHub(); }
    if (btn.dataset.subtab === "conv-social") { loadSocialHub(); }
    if (btn.dataset.subtab === "conv-radar") { loadRadarAndAiSettings(); if (typeof loadGoAfricaDirectory === "function") loadGoAfricaDirectory(); }
    if (btn.dataset.subtab === "conv-links") { loadTrackedLinks(); loadHotSignals(); }
    if (btn.dataset.subtab === "conv-forms") loadLeadForms();
    if (btn.dataset.subtab === "conv-b2b") loadClosingSettings();
    if (btn.dataset.subtab === "dash-forecast") loadForecastAndAtRisk();
    if (btn.dataset.subtab === "dash-team") {
      loadSalesLeaderboard();
      loadCommissionLedger();
      setTimeout(() => { if (_geoMap) _geoMap.invalidateSize(); else loadGeoMap(); }, 120);
    }
    if (btn.dataset.subtab === "pay-quotes") loadQuotes();
    if (btn.dataset.subtab === "pay-gateway") loadPaymentGateway();
    if (btn.dataset.subtab === "evt-vip") loadVipEventAdmin();
    if (btn.dataset.subtab === "evt-catalog") loadCatalogAdmin();
    if (btn.dataset.subtab === "evt-scorpion") loadScorpionDashboard();
    if (btn.dataset.subtab === "evt-certs") loadQuizAndCerts();
    if (btn.dataset.subtab === "evt-b2b") loadB2bAndAutopilot();
  });
});

// ---------------- STATS & DASHBOARD ----------------

async function loadStats() {
  try {
    const s = await api("/api/stats");
    const totalAll = Number(s.total_contacts || 0);
    const emailTotal = Number(s.email_contacts_total ?? totalAll);
    const emailPro = Number(s.email_pro_count ?? s.by_email_type?.pro ?? 0);
    const emailPerso = Number(s.email_perso_count ?? s.by_email_type?.perso ?? 0);
    const waTotal = Number(s.whatsapp_contacts_total ?? 0);
    const waOnly = Number(s.whatsapp_only_count ?? 0);
    const bothTotal = Number(s.multichannel_count ?? 0);
    const dirtyCnt = Number(s.dirty_contacts_count ?? 0);

    if ($("navTotalBadge")) $("navTotalBadge").textContent = emailTotal.toLocaleString("fr-FR");
    if ($("chCountEmail")) $("chCountEmail").textContent = emailTotal.toLocaleString("fr-FR");
    if ($("chCountWa")) $("chCountWa").textContent = waTotal.toLocaleString("fr-FR");
    if ($("chCountBoth")) $("chCountBoth").textContent = bothTotal.toLocaleString("fr-FR");
    if ($("chCountAll")) $("chCountAll").textContent = totalAll.toLocaleString("fr-FR");

    if ($("statTotal")) $("statTotal").textContent = totalAll.toLocaleString("fr-FR");
    if ($("statPro")) $("statPro").textContent = emailPro.toLocaleString("fr-FR");
    if ($("statGdrive")) $("statGdrive").textContent = Number(s.by_source?.gdrive || 0).toLocaleString("fr-FR");
    if ($("statLocal")) $("statLocal").textContent = Number((s.by_source?.pc || 0) + (s.by_source?.upload || 0)).toLocaleString("fr-FR");

    if ($("statEmailTotal")) $("statEmailTotal").textContent = emailTotal.toLocaleString("fr-FR");
    if ($("statEmailSub")) $("statEmailSub").textContent = `${emailPro.toLocaleString("fr-FR")} Pro · ${emailPerso.toLocaleString("fr-FR")} Perso`;
    if ($("statWaTotal")) $("statWaTotal").textContent = waTotal.toLocaleString("fr-FR");
    if ($("statWaSub")) $("statWaSub").textContent = `${waOnly.toLocaleString("fr-FR")} WA seuls · ${bothTotal.toLocaleString("fr-FR")} Multi-canal`;
    if ($("statBothTotal")) $("statBothTotal").textContent = bothTotal.toLocaleString("fr-FR");

    const estHealth = dirtyCnt === 0 ? 100 : Math.max(12, Math.round(100 - Math.min(75, (dirtyCnt / Math.max(1, totalAll)) * 120)));
    if ($("statHealthScore")) {
      $("statHealthScore").textContent = `${estHealth}%`;
      $("statHealthScore").style.color = estHealth >= 90 ? "#15803d" : estHealth >= 65 ? "#d97706" : "#dc2626";
    }
    if ($("statHealthSub")) {
      $("statHealthSub").textContent = dirtyCnt === 0
        ? "✅ Base certifiée sans anomalie"
        : `${dirtyCnt.toLocaleString("fr-FR")} anomalie(s) à purifier`;
    }
    const dirtyBadge = $("dirtyBadgeCount");
    if (dirtyBadge) {
      if (dirtyCnt > 0) {
        dirtyBadge.textContent = dirtyCnt.toLocaleString("fr-FR");
        dirtyBadge.classList.remove("hidden");
      } else {
        dirtyBadge.classList.add("hidden");
      }
    }

    const tagOpts =
      '<option value="">Tous les tags</option>' +
      s.top_tags.map((t) => `<option value="${esc(t.tag)}">${esc(t.tag)} (${t.count})</option>`).join("");
    const curTag = $("filterTag").value;
    $("filterTag").innerHTML = tagOpts;
    $("filterTag").value = curTag;
    const curCampTag = $("campTag").value;
    $("campTag").innerHTML = tagOpts;
    $("campTag").value = curCampTag;
    if ($("bcTagsDatalist")) {
      $("bcTagsDatalist").innerHTML = (s.top_tags || [])
        .map((t) => `<option value="${esc(t.tag)}">${esc(t.tag)} (${t.count})</option>`)
        .join("");
    }

    const curDom = $("filterDomain").value;
    $("filterDomain").innerHTML =
      '<option value="">Tous les domaines</option>' +
      s.top_domains.map((d) => `<option value="${esc(d.domain)}">@${esc(d.domain)} (${d.count})</option>`).join("");
    $("filterDomain").value = curDom;

    const curCountry = $("filterCountry").value;
    $("filterCountry").innerHTML =
      '<option value="">Tous les pays</option>' +
      (s.top_countries || []).map((c) => `<option value="${esc(c.country)}">${esc(c.country)} (${c.count})</option>`).join("");
    $("filterCountry").value = curCountry;

    return s;
  } catch (e) {
    console.error(e);
    return null;
  }
}

async function loadDashboard() {
  try {
    const data = await api("/api/dashboard/executive");
    const s = data.stats || {};
    const k = data.kpis || {};
    const cur = data.workspace?.currency || "FCFA";
    const fmtM = (v) => `${Math.round(Number(v || 0)).toLocaleString("fr-FR")} ${cur}`;

    if ($("dashCollected")) $("dashCollected").textContent = fmtM(k.total_collected);
    if ($("dashRemaining")) $("dashRemaining").textContent = `Reste à recouvrer : ${fmtM(k.total_remaining)}`;
    if ($("dashPayCount")) $("dashPayCount").textContent = `${k.payments_count || 0} reçu(s)`;
    const momEl = $("dashMomBadge");
    if (momEl) {
      if (k.mom_growth_pct === null || k.mom_growth_pct === undefined) {
        momEl.textContent = "Mois 1";
      } else {
        const sign = k.mom_growth_pct >= 0 ? "+" : "";
        momEl.textContent = `${sign}${k.mom_growth_pct}% vs M-1`;
        momEl.style.color = k.mom_growth_pct >= 0 ? "#16a34a" : "#dc2626";
      }
    }
    if ($("dashPipeline")) $("dashPipeline").textContent = fmtM(k.pipeline_value);
    if ($("dashConvRate")) $("dashConvRate").textContent = `${k.conversion_rate || 0}% closing`;
    if ($("dashClientsSub")) $("dashClientsSub").textContent = `${k.clients_count || 0} client(s) actif(s)`;
    if ($("dashHotLeads")) $("dashHotLeads").textContent = String(k.hot_leads || 0);
    if ($("dashTotalPill")) $("dashTotalPill").textContent = `${k.total_contacts || 0} contacts`;
    if ($("dashUpcomingAppts")) $("dashUpcomingAppts").textContent = String(k.upcoming_appts_count || 0);
    const totalAct = (k.wa_messages_7d || 0) + (k.calls_7d || 0) + (k.emails_7d || 0);
    if ($("dashActivity7d")) $("dashActivity7d").textContent = String(totalAct);
    if ($("dashActivityBreak")) $("dashActivityBreak").textContent = `${k.wa_messages_7d || 0} WA · ${k.calls_7d || 0} appels · ${k.emails_7d || 0} emails`;
    if ($("dashMxValid")) $("dashMxValid").textContent = String((s.by_mx || {}).valid || 0);
    if ($("dashDomainsSub")) $("dashDomainsSub").textContent = `MX valides · ${s.unique_domains || 0} domaines`;
    if ($("dashImportsPill")) $("dashImportsPill").textContent = `${s.imports_count || 0} imports`;

    // Actionable Hot Leads List
    const hotBox = $("dashHotLeadsList");
    const hotItems = data.top_hot_leads || [];
    if (hotBox) {
      hotBox.innerHTML = hotItems.length
        ? hotItems
          .map(
            (c) => `
              <div class="dash-action-row">
                <div style="min-width:0;">
                  <div style="font-weight:600;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(c.full_name || c.email)} ${scoreBadge(c.lead_score)}</div>
                  <div class="contact-role">${esc([c.company, c.phone || c.email, c.deal_value > 0 ? fmtM(c.deal_value) : ""].filter(Boolean).join(" · "))}</div>
                </div>
                <div style="display:flex;gap:4px;flex-shrink:0;">
                  ${c.phone ? `<button class="icon-btn dash-hot-call" data-idx="${c.id}" title="Appeler">📞</button>` : ""}
                  ${c.phone ? `<button class="icon-btn dash-hot-wa" data-idx="${c.id}" title="WhatsApp interne">💬</button>` : ""}
                  <button class="icon-btn dash-hot-prof" data-idx="${c.id}" title="Fiche 360°">👁</button>
                </div>
              </div>
            `
          )
          .join("")
        : '<div class="empty-cell">Aucun prospect chaud en attente.</div>';

      hotBox.querySelectorAll(".dash-hot-call").forEach((b) => {
        b.addEventListener("click", () => {
          const c = hotItems.find((x) => x.id === Number(b.dataset.idx));
          if (c) callContact(c);
        });
      });
      hotBox.querySelectorAll(".dash-hot-wa").forEach((b) => {
        b.addEventListener("click", () => {
          const c = hotItems.find((x) => x.id === Number(b.dataset.idx));
          if (c) openWhatsAppForContact(c);
        });
      });
      hotBox.querySelectorAll(".dash-hot-prof").forEach((b) => {
        b.addEventListener("click", () => openProfileModal(Number(b.dataset.idx)));
      });
    }

    // Actionable Agenda & Reminders List
    const agBox = $("dashAgendaList");
    if (agBox) {
      const rows = [];
      (data.upcoming_appointments || []).forEach((a) => {
        rows.push(`
          <div class="dash-action-row">
            <div>
              <div style="font-weight:600;font-size:13px;">📅 ${esc(a.appointment_date)} à ${esc(a.appointment_time)} — ${esc(a.full_name)}</div>
              <div class="contact-role">${esc(a.topic)} · ${esc(a.mode)} · ${esc(a.phone)}</div>
            </div>
            <button class="btn btn-ghost btn-sm" onclick="switchTab('booking')">Voir</button>
          </div>
        `);
      });
      (data.pending_tasks || []).forEach((t) => {
        rows.push(`
          <div class="dash-action-row">
            <div>
              <div style="font-weight:600;font-size:13px;">⏰ ${esc(t.due_date)} — ${esc(t.title)}</div>
              <div class="contact-role">${esc(t.full_name || t.email || "Rappel CRM")}</div>
            </div>
            <button class="btn btn-ghost btn-sm" onclick="switchTab('crm')">CRM</button>
          </div>
        `);
      });
      agBox.innerHTML = rows.length ? rows.join("") : '<div class="empty-cell">Aucun rendez-vous ni rappel en attente.</div>';
    }

    $("topDomainsList").innerHTML = (s.top_domains || []).length
      ? s.top_domains
        .slice(0, 5)
        .map((d) => `<div class="domain-row"><span>@${esc(d.domain)}</span><strong>${d.count}</strong></div>`)
        .join("")
      : '<div class="empty-cell">Aucun domaine pour le moment.</div>';

    if (typeof Chart === "undefined") return;

    const renderChart = (key, canvasId, config) => {
      if (state.charts[key]) state.charts[key].destroy();
      const el = $(canvasId);
      if (el) state.charts[key] = new Chart(el, config);
    };

    // 1. Conversion Funnel (Horizontal Bar)
    const funnel = data.funnel || [];
    renderChart("funnel", "chartFunnel", {
      type: "bar",
      data: {
        labels: funnel.map((f) => f.label),
        datasets: [{
          label: "Contacts",
          data: funnel.map((f) => f.count),
          backgroundColor: funnel.map((f) => f.color),
          borderRadius: 6,
        }],
      },
      options: {
        indexAxis: "y",
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
      },
    });

    // 2. Acquisition by Channel (All channels)
    const chanLabelsMap = {
      whatsapp: "WhatsApp",
      facebook: "Facebook",
      tiktok: "TikTok",
      maps_radar: "Radar Maps",
      form: "Formulaires",
      booking: "Page RDV",
      gdrive: "Google Drive",
      pc: "PC Local",
      upload: "Upload",
      manual: "Manuel",
    };
    const chEntries = Object.entries(data.by_channel || {}).slice(0, 8);
    renderChart("source", "chartSource", {
      type: "bar",
      data: {
        labels: chEntries.length ? chEntries.map(([k]) => chanLabelsMap[k] || k) : ["Aucune donnée"],
        datasets: [{
          label: "Contacts",
          data: chEntries.length ? chEntries.map(([, v]) => v) : [0],
          backgroundColor: ["#22c55e", "#3b82f6", "#ec4899", "#f59e0b", "#8b5cf6", "#06b6d4", "#14b8a6", "#94a3b8"],
          borderRadius: 6,
        }],
      },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } } },
    });

    // 3. Payments by Method (Doughnut)
    const pmEntries = Object.entries(k.by_payment_method || {});
    renderChart("payMethods", "chartPayMethods", {
      type: "doughnut",
      data: {
        labels: pmEntries.length ? pmEntries.map(([m]) => m) : ["Aucun paiement"],
        datasets: [{
          data: pmEntries.length ? pmEntries.map(([, v]) => v) : [1],
          backgroundColor: pmEntries.length ? ["#f59e0b", "#2563eb", "#16a34a", "#8b5cf6", "#06b6d4"] : ["#e2e8f0"],
        }],
      },
      options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } } },
    });

    // 4. Email Quality Doughnut
    renderChart("type", "chartEmailType", {
      type: "doughnut",
      data: {
        labels: ["Professionnel", "Personnel", "Générique"],
        datasets: [{
          data: [(s.by_email_type || {}).pro || 0, (s.by_email_type || {}).perso || 0, (s.by_email_type || {}).generic || 0],
          backgroundColor: ["#6366f1", "#0ea5e9", "#f59e0b"],
        }],
      },
      options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } } },
    });

    // 5. 6-Month Revenue Trend (Line)
    const rev6 = data.revenue_trend_6m || [];
    renderChart("rev6m", "chartRevenue6m", {
      type: "line",
      data: {
        labels: rev6.map((r) => r.month),
        datasets: [{
          label: `CA encaissé (${cur})`,
          data: rev6.map((r) => r.total),
          borderColor: "#d4af37",
          backgroundColor: "rgba(212, 175, 55, 0.16)",
          fill: true,
          tension: 0.35,
          pointRadius: 4,
          pointBackgroundColor: "#d4af37",
        }],
      },
      options: {
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: { y: { beginAtZero: true } },
      },
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

$("dashRefreshBtn")?.addEventListener("click", () => {
  loadDashboard();
  loadExecutiveBrief();
  loadSalesLeaderboard();
  loadForecastAndAtRisk();
  loadGeoMap();
});

// ---------------- #1 PRESIDENTIAL EXECUTIVE BRIEF (+ VOCAL DEBRIEFING) ----------------
let _lastExecBrief = null;

async function loadExecutiveBrief() {
  try {
    const b = await api("/api/executive/brief");
    _lastExecBrief = b;
    const k = b.kpis || {};
    if ($("execTargetInput") && k.monthly_target !== undefined) $("execTargetInput").value = String(Math.round(k.monthly_target));
    if ($("execTargetBar")) $("execTargetBar").style.width = `${Math.min(100, Number(k.target_pct || 0))}%`;
    if ($("execBriefSub")) {
      $("execBriefSub").textContent = `${fmtFcfa(k.month_revenue)} / ${fmtFcfa(k.monthly_target)} (${k.target_pct || 0}% de l'objectif ${b.month}) · Taux closing : ${k.conversion_rate || 0}%`;
    }
    const ul = $("execRecList");
    if (ul) {
      ul.innerHTML = (b.recommendations || []).map((r) => `<li>${esc(r)}</li>`).join("");
    }
  } catch { }
}

function _stripEmojisForSpeech(txt) {
  return String(txt || "")
    .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}]/gu, "")
    .replace(/\s+/g, " ")
    .trim();
}

async function toggleSpeakExecutiveBrief() {
  const btn = $("speakExecBriefBtn");
  if (!("speechSynthesis" in window)) {
    toast("La synthèse vocale n'est pas supportée par ce navigateur.", "error");
    return;
  }
  if (window.speechSynthesis.speaking) {
    window.speechSynthesis.cancel();
    if (btn) btn.textContent = "🔊 Écouter le Débriefing";
    return;
  }
  if (!_lastExecBrief) {
    await loadExecutiveBrief();
  }
  const b = _lastExecBrief;
  if (!b) {
    toast("Impossible de charger le briefing exécutif.", "error");
    return;
  }
  const k = b.kpis || {};
  const wsName = b.workspace?.name || "votre entreprise";
  const cur = (b.currency || "FCFA") === "FCFA" ? "francs CFA" : (b.currency || "");
  const lines = [
    `Bonjour. Voici votre débriefing exécutif du jour pour ${wsName}.`,
    `Chiffre d'affaires encaissé ce mois-ci : ${Math.round(k.month_revenue || 0)} ${cur}, soit ${k.target_pct || 0} pour cent de votre objectif mensuel de ${Math.round(k.monthly_target || 0)} ${cur}.`,
    `Vous comptez ${k.total_contacts || 0} contacts au total, dont ${k.clients_count || 0} clients actifs, avec un taux de conversion de ${k.conversion_rate || 0} pour cent.`,
  ];
  if (Number(k.unpaid_total || 0) > 0) {
    lines.push(`Attention : ${k.unpaid_count || 0} dossier en attente représentent ${Math.round(k.unpaid_total)} ${cur} à recouvrer.`);
  }
  const recs = (b.recommendations || []).slice(0, 4).map(_stripEmojisForSpeech).filter(Boolean);
  if (recs.length) {
    lines.push("Voici vos priorités stratégiques du jour.");
    recs.forEach((r) => lines.push(r));
  }
  const fullText = lines.join(" ");
  const utter = new SpeechSynthesisUtterance(fullText);
  utter.lang = "fr-FR";
  utter.rate = 1.02;
  utter.pitch = 1.0;
  const voices = window.speechSynthesis.getVoices() || [];
  const frVoice = voices.find((v) => v.lang && v.lang.toLowerCase().startsWith("fr"));
  if (frVoice) utter.voice = frVoice;
  utter.onstart = () => { if (btn) btn.textContent = "⏹️ Arrêter le Débriefing"; };
  utter.onend = () => { if (btn) btn.textContent = "🔊 Écouter le Débriefing"; };
  utter.onerror = () => { if (btn) btn.textContent = "🔊 Écouter le Débriefing"; };
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(utter);
  toast("🔊 Lecture du débriefing exécutif en cours…", "info");
}

$("speakExecBriefBtn")?.addEventListener("click", toggleSpeakExecutiveBrief);
$("sendBriefWaBtn")?.addEventListener("click", async () => {
  try {
    const cur = await api("/api/executive/director-wa");
    const phone = prompt("Numéro WhatsApp du Directeur (ex: +22890000000) :", cur.phone || "");
    if (!phone || !phone.trim()) return;
    const res = await api("/api/executive/send-wa", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone: phone.trim() }),
    });
    toast(`📲 Briefing Exécutif envoyé sur WhatsApp (${res.phone}) !`, "success");
  } catch (e) {
    toast(e.message, "error");
  }
});
$("saveExecTargetBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/executive/target", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ monthly_target: Number($("execTargetInput")?.value || 0) }),
    });
    toast("Objectif mensuel mis à jour !", "success");
    loadExecutiveBrief();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- #2 WHATSAPP AI 24/7 AUTOPILOT ----------------
async function loadWaAutopilot() {
  try {
    const cfg = await api("/api/wa/autopilot");
    if ($("waAutopilotToggle")) $("waAutopilotToggle").checked = Boolean(cfg.enabled);
    if ($("waAutopilotEscInput")) $("waAutopilotEscInput").value = cfg.escalation_keywords || "";
  } catch { }
}
$("saveWaAutopilotBtn")?.addEventListener("click", async () => {
  try {
    const cfg = await api("/api/wa/autopilot", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        enabled: Boolean($("waAutopilotToggle")?.checked),
        escalation_keywords: $("waAutopilotEscInput")?.value || "",
      }),
    });
    toast(cfg.enabled ? "🤖 Pilote Automatique WhatsApp IA ACTIVÉ 24h/24 !" : "Pilote Automatique WhatsApp désactivé.", "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- #3 WORKFLOWS SI -> ALORS ----------------
async function loadWorkflows() {
  const tbody = $("wfTbody");
  if (!tbody) return;
  const trigLabels = {
    payment_received: "💳 Paiement encaissé",
    form_submitted: "🎓 Inscription formation",
    booking_created: "📅 RDV réservé",
    contact_created: "👤 Contact créé",
    contact_hot: "🔥 Lead Chaud",
    relationship_cooling: "🟠 Relation refroidie",
    wa_replied: "💬 Réponse WA",
    event_registered: "🎟️ Événement VIP",
  };
  const actLabels = {
    send_whatsapp: "💬 Message WA",
    add_tag: "🏷️ Taguer",
    create_task: "⏰ Tâche",
    update_status: "🔄 Statut",
    assign_rep: "👤 Assigner Rep",
    log_activity: "📝 Note CRM",
  };
  try {
    const data = await api("/api/workflows");
    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucune règle configurée.</td></tr>';
      return;
    }
    tbody.innerHTML = items
      .map((r) => {
        const cond = r.condition || {};
        const condTxt = cond.min_score ? `Score ≥ ${Number(cond.min_score)}` : "Toujours";
        const actVal = Object.values(r.action_config || {})[0] || "";
        return `
        <tr>
          <td><input type="checkbox" class="wf-toggle" data-id="${r.id}" ${r.enabled ? "checked" : ""} /></td>
          <td><strong>${esc(r.name)}</strong></td>
          <td><div class="attio-wf-flow"><span class="attio-wf-pill">⚡ ${esc(trigLabels[r.trigger_event] || r.trigger_event)}</span><span class="subtitle">→ ${esc(condTxt)}</span></div></td>
          <td><div class="attio-wf-flow"><span class="attio-wf-pill">🎯 ${esc(actLabels[r.action_type] || r.action_type)}</span>${actVal ? `<span class="subtitle">${esc(String(actVal).slice(0, 42))}</span>` : ""}</div></td>
          <td><span class="badge badge-tag">${Number(r.runs_count || 0)}×</span></td>
          <td class="col-actions" style="white-space:nowrap;">
            <button class="btn btn-secondary btn-sm wf-dry-btn" data-id="${r.id}" title="Simuler (Dry-Run)">🧪</button>
            <button class="btn btn-primary btn-sm wf-run-btn" data-id="${r.id}" title="Exécuter maintenant">▶</button>
            <button class="icon-btn danger wf-del-btn" data-id="${r.id}" title="Supprimer">🗑</button>
          </td>
        </tr>`;
      })
      .join("");
    tbody.querySelectorAll(".wf-toggle").forEach((cb) => {
      cb.addEventListener("change", async () => {
        await api(`/api/workflows/${cb.dataset.id}/toggle`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: cb.checked }),
        });
        toast(cb.checked ? "Automatisation activée" : "Automatisation mise en pause", "info");
      });
    });
    tbody.querySelectorAll(".wf-dry-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/workflows/${btn.dataset.id}/run`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: true }),
          });
          toast(`Simulation Attio : ${res.matched_count} contact(s) ciblé(s).`, "info");
        } catch (err) { toast(err.message, "error"); }
      });
    });
    tbody.querySelectorAll(".wf-run-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/workflows/${btn.dataset.id}/run`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: false }),
          });
          toast(`Workflow exécuté sur ${res.executed_count} contact(s) !`, "success");
          loadWorkflows();
        } catch (err) { toast(err.message, "error"); }
      });
    });
    tbody.querySelectorAll(".wf-del-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/workflows/${btn.dataset.id}`, { method: "DELETE" });
        toast("Règle supprimée", "info");
        loadWorkflows();
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}
$("wfRefreshBtn")?.addEventListener("click", loadWorkflows);
document.querySelectorAll(".wf-tpl-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    if ($("wfName")) $("wfName").value = btn.dataset.name || "";
    if ($("wfTrigger")) $("wfTrigger").value = btn.dataset.trig || "contact_hot";
    if ($("wfAction")) $("wfAction").value = btn.dataset.act || "add_tag";
    if ($("wfActionParam")) $("wfActionParam").value = btn.dataset.param || "";
    if ($("wfMinScore")) $("wfMinScore").value = btn.dataset.min || "0";
    toast("Modèle Attio chargé ! Vérifiez puis cliquez sur Créer.", "info");
  });
});
$("wfCreateBtn")?.addEventListener("click", async () => {
  const name = ($("wfName")?.value || "").trim();
  const trigger_event = $("wfTrigger")?.value || "form_submitted";
  const rawAction = $("wfAction")?.value || "add_tag";
  const action_type = rawAction === "set_status" ? "update_status" : rawAction;
  const val = ($("wfActionParam")?.value || "").trim();
  const minScore = Number($("wfMinScore")?.value || 0);
  if (!name || !val) return toast("Nom de la règle et valeur d'action requis.", "error");
  const action_config =
    action_type === "add_tag" ? { tag: val }
      : action_type === "create_task" ? { title: val, due_days: 0 }
        : action_type === "update_status" ? { status: val }
          : action_type === "assign_rep" ? { rep: val }
            : action_type === "log_activity" ? { note: val }
              : { message: val };
  const condition = minScore > 0 ? { min_score: minScore } : {};
  try {
    await api("/api/workflows", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, trigger_event, condition, action_type, action_config }),
    });
    if ($("wfName")) $("wfName").value = "";
    if ($("wfActionParam")) $("wfActionParam").value = "";
    if ($("wfMinScore")) $("wfMinScore").value = "0";
    toast("Automatisation créée et activée !", "success");
    loadWorkflows();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("backupDriveBtn").addEventListener("click", async () => {
  $("backupDriveBtn").disabled = true;
  $("backupDriveBtn").textContent = "Sauvegarde en cours…";
  try {
    const res = await api("/api/backup/gdrive", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ account: $("driveAccountInput").value.trim() }),
    });
    toast(`Base sauvegardée sur Google Drive : ${res.filename}`, "success");
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("backupDriveBtn").disabled = false;
    $("backupDriveBtn").textContent = "☁️ Sauvegarder sur Google Drive";
  }
});

// ---------------- CONTACTS ----------------

let nlHasPhone = false;

function isRealEmailClient(email) {
  const em = String(email || "").trim().toLowerCase();
  if (!em || !em.includes("@")) return false;
  if (
    em.endsWith(".local") ||
    em.endsWith("@s.whatsapp.net") ||
    em.endsWith("@c.us") ||
    em.endsWith("@g.us") ||
    em.endsWith("@lid") ||
    em.endsWith("@newsletter")
  ) return false;
  const dom = em.split("@")[1] || "";
  if (!dom.includes(".")) return false;
  const tld = dom.split(".").pop() || "";
  if (["csv", "xlsx", "xls", "docx", "doc", "pdf", "db", "png", "jpg", "jpeg", "local"].includes(tld)) return false;
  return true;
}

function formatPhonePretty(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  const d = s.replace(/\D+/g, "");
  if (!d) return s;
  if (/^(228|229|226|223|221|227)\d{8}$/.test(d)) {
    const cc = d.slice(0, 3);
    const rest = d.slice(3);
    return `+${cc} ${rest.slice(0, 2)} ${rest.slice(2, 4)} ${rest.slice(4, 6)} ${rest.slice(6, 8)}`;
  }
  if (/^225\d{10}$/.test(d)) {
    const rest = d.slice(3);
    return `+225 ${rest.slice(0, 2)} ${rest.slice(2, 4)} ${rest.slice(4, 6)} ${rest.slice(6, 8)} ${rest.slice(8, 10)}`;
  }
  if (/^33\d{9}$/.test(d)) {
    return `+33 ${d[2]} ${d.slice(3, 5)} ${d.slice(5, 7)} ${d.slice(7, 9)} ${d.slice(9, 11)}`;
  }
  if (/^1\d{10}$/.test(d)) {
    return `+1 (${d.slice(1, 4)}) ${d.slice(4, 7)}-${d.slice(7, 11)}`;
  }
  return `+${d}`;
}

function countryFlag(country, phone) {
  const c = String(country || "").trim().toLowerCase();
  const byName = {
    "togo": "🇹🇬", "bénin": "🇧🇯", "benin": "🇧🇯", "côte d'ivoire": "🇨🇮", "cote d'ivoire": "🇨🇮",
    "sénégal": "🇸🇳", "senegal": "🇸🇳", "mali": "🇲🇱", "burkina faso": "🇧🇫", "cameroun": "🇨🇲",
    "gabon": "🇬🇦", "congo": "🇨🇬", "rd congo": "🇨🇩", "france": "🇫🇷", "canada": "🇨🇦",
    "usa / canada": "🇺🇸", "états-unis": "🇺🇸", "belgique": "🇧🇪", "suisse": "🇨🇭",
    "maroc": "🇲🇦", "tunisie": "🇹🇳", "algérie": "🇩🇿", "royaume-uni": "🇬🇧", "allemagne": "🇩🇪",
    "italie": "🇮🇹", "espagne": "🇪🇸", "luxembourg": "🇱🇺", "émirats arabes unis": "🇦🇪",
  };
  if (byName[c]) return byName[c];
  const d = String(phone || "").replace(/\D+/g, "");
  if (d.startsWith("228")) return "🇹🇬";
  if (d.startsWith("229")) return "🇧🇯";
  if (d.startsWith("225")) return "🇨🇮";
  if (d.startsWith("221")) return "🇸🇳";
  if (d.startsWith("223")) return "🇲🇱";
  if (d.startsWith("226")) return "🇧🇫";
  if (d.startsWith("237")) return "🇨🇲";
  if (d.startsWith("241")) return "🇬🇦";
  if (d.startsWith("33")) return "🇫🇷";
  if (d.startsWith("1")) return "🇺🇸";
  return "";
}

function renderCompactTags(rawTags) {
  const rawList = String(rawTags || "").split(",").map((t) => t.trim()).filter(Boolean);
  if (!rawList.length) return '<span style="color:#cbd5e1">—</span>';
  const hasNamedWa = rawList.some((t) => t.toLowerCase().startsWith("groupe wa:"));
  const cleaned = [];
  const seen = new Set();
  for (const t of rawList) {
    const low = t.toLowerCase();
    if (hasNamedWa && low === "groupe wa") continue;
    if (!seen.has(low)) {
      seen.add(low);
      cleaned.push(t);
    }
  }
  const shown = cleaned.slice(0, 2);
  const rest = cleaned.slice(2);
  let html = shown.map((clean) => {
    const shortTxt = clean.length > 26 ? clean.slice(0, 24) + "…" : clean;
    return `<span class="badge badge-tag clickable-tag" data-tag="${esc(clean)}" style="cursor:pointer;" title="${esc(clean)} — Cliquer pour filtrer">${esc(shortTxt)}</span>`;
  }).join("");
  if (rest.length) {
    html += ` <span class="badge tag-overflow-pill" title="${esc(cleaned.join(" · "))}">+${rest.length}</span>`;
  }
  return html;
}

function updateChannelChrome() {
  const ch = state.contactChannel || "email";
  document.querySelectorAll("#contactChannelSwitcher .channel-tab").forEach((btn) => {
    const active = btn.dataset.channel === ch;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  const isWa = ch === "whatsapp";
  $("filterEmailType")?.classList.toggle("hidden", isWa);
  $("filterMx")?.classList.toggle("hidden", isWa);
  $("filterDomain")?.classList.toggle("hidden", isWa);
  if ($("copyEmailsBtn")) {
    $("copyEmailsBtn").textContent = isWa ? "📋 Copier numéros WA" : "📋 Copier emails";
    $("copyEmailsBtn").title = isWa
      ? "Copier tous les numéros WhatsApp éligibles"
      : "Copier les emails éligibles (hors désinscrits)";
  }
  const thead = $("contactsThead");
  const modeKey = isWa ? "wa" : "email";
  if (thead && thead.dataset.renderedChannel !== modeKey) {
    thead.dataset.renderedChannel = modeKey;
    if (isWa) {
      thead.innerHTML = `
        <tr>
          <th class="col-check"><input type="checkbox" id="selectAllContacts" /></th>
          <th>Contact</th>
          <th>Numéro WhatsApp &amp; Pays</th>
          <th>Email associé</th>
          <th>Groupes &amp; Tags</th>
          <th>Statut</th>
          <th class="col-actions">Actions</th>
        </tr>`;
    } else {
      thead.innerHTML = `
        <tr>
          <th class="col-check"><input type="checkbox" id="selectAllContacts" /></th>
          <th>Identité</th>
          <th>Adresse Email</th>
          <th>Organisation &amp; Pays</th>
          <th>Score &amp; Statut</th>
          <th>Tags</th>
          <th class="col-actions">Actions</th>
        </tr>`;
    }
    const selAll = $("selectAllContacts");
    if (selAll) {
      selAll.addEventListener("change", (e) => {
        document.querySelectorAll(".contact-check").forEach((cb) => {
          cb.checked = e.target.checked;
          const id = Number(cb.dataset.id);
          if (cb.checked) state.selectedContactIds.add(id);
          else state.selectedContactIds.delete(id);
        });
        updateBulkBar();
      });
    }
  }
}

function getFilterParams() {
  const params = new URLSearchParams();
  params.set("channel", state.contactChannel || "email");
  if (state.hasNameOnly) params.set("has_name", "1");
  if ($("searchInput").value.trim()) params.set("q", $("searchInput").value.trim());
  if ($("filterStatus").value) params.set("status", $("filterStatus").value);
  if (state.contactChannel !== "whatsapp") {
    if ($("filterEmailType").value) params.set("email_type", $("filterEmailType").value);
    if ($("filterMx").value) params.set("mx_status", $("filterMx").value);
    if ($("filterDomain").value) params.set("domain", $("filterDomain").value);
  }
  if ($("filterSource").value) params.set("source_type", $("filterSource").value);
  if ($("filterTag").value) params.set("tag", $("filterTag").value);
  if ($("filterCountry").value) params.set("country", $("filterCountry").value);
  if (Number($("filterMinScore").value) > 0) params.set("min_score", $("filterMinScore").value);
  if ($("filterStrength")?.value) params.set("strength", $("filterStrength").value);
  if ($("sortBy").value) params.set("sort_by", $("sortBy").value);
  if (nlHasPhone) params.set("has_phone", "1");
  return params;
}

function strengthBadgeHtml(cs) {
  if (!cs || !cs.label) return "";
  const repInfo = cs.strongest_rep ? ` · Proche : ${cs.strongest_rep}` : "";
  const title = `Force relation : ${cs.label} (${cs.score || 0}/100) · ${cs.touchpoints || 0} interaction(s)${repInfo}`;
  return `<span class="attio-strength-badge" style="color:${esc(cs.color || "#64748b")};" title="${esc(title)}">${esc(cs.icon || "⚪")} ${esc(cs.label)}</span>`;
}

function inlineStatusHtml(c) {
  const cur = c.status || "new";
  return `<select class="attio-inline-status" data-id="${c.id}" title="Changement rapide style Attio">
    <option value="new" ${cur === "new" ? "selected" : ""}>Nouveau</option>
    <option value="contacted" ${cur === "contacted" ? "selected" : ""}>Contacté</option>
    <option value="followup" ${cur === "followup" ? "selected" : ""}>À relancer</option>
    <option value="client" ${cur === "client" ? "selected" : ""}>Client</option>
    <option value="unsubscribed" ${cur === "unsubscribed" ? "selected" : ""}>Ne plus contacter</option>
  </select>`;
}

let _attioViewsCache = [];
async function loadAttioViews() {
  const box = $("attioViewsList");
  if (!box) return;
  try {
    const res = await api("/api/attio/views");
    _attioViewsCache = res.items || [];
    if (!_attioViewsCache.length) {
      box.innerHTML = '<span class="subtitle" style="font-size:12px;">Aucune vue enregistrée.</span>';
      return;
    }
    box.innerHTML = _attioViewsCache
      .map(
        (v) => `
        <button type="button" class="attio-view-pill ${state.activeViewId === v.id ? "active" : ""}" data-vid="${v.id}" title="${esc(v.description || v.name)}">
          <span>${esc(v.icon || "📑")} ${esc(v.name)}</span>
          <span class="attio-view-count">${Number(v.count || 0)}</span>
          ${!v.is_system ? `<span class="attio-view-del" data-del-vid="${v.id}" title="Supprimer cette vue">×</span>` : ""}
        </button>`
      )
      .join("");
    box.querySelectorAll(".attio-view-del").forEach((delBtn) => {
      delBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const vid = Number(delBtn.dataset.delVid);
        await api(`/api/attio/views/${vid}`, { method: "DELETE" });
        if (state.activeViewId === vid) state.activeViewId = null;
        toast("Vue supprimée", "info");
        loadAttioViews();
      });
    });
    box.querySelectorAll(".attio-view-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        const vid = Number(pill.dataset.vid);
        const view = _attioViewsCache.find((x) => x.id === vid);
        if (!view) return;
        applyAttioView(view);
      });
    });
  } catch (_) { }
}

function applyAttioView(view) {
  if (state.activeViewId === view.id) {
    $("resetFiltersBtn")?.click();
    return;
  }
  state.activeViewId = view.id;
  const f = view.filters || {};
  ["searchInput", "nlSearchInput", "filterCountry", "filterStatus", "filterEmailType", "filterMx", "filterSource", "filterTag", "filterDomain", "filterStrength"].forEach((id) => {
    if ($(id)) $(id).value = "";
  });
  if ($("filterMinScore")) $("filterMinScore").value = String(f.min_score || 0);
  if (f.channel) state.contactChannel = f.channel;
  state.hasNameOnly = Boolean(f.has_name);
  $("filterHasNameBtn")?.classList.toggle("active", state.hasNameOnly);
  if (f.status && $("filterStatus")) $("filterStatus").value = f.status;
  if (f.email_type && $("filterEmailType")) $("filterEmailType").value = f.email_type;
  if (f.strength && $("filterStrength")) $("filterStrength").value = f.strength;
  if (f.tag && $("filterTag")) $("filterTag").value = f.tag;
  if (f.country && $("filterCountry")) $("filterCountry").value = f.country;
  if (f.q && $("searchInput")) $("searchInput").value = f.q;
  if (view.sort_by && $("sortBy")) $("sortBy").value = view.sort_by;
  state.page = 1;
  switchTab("contacts");
  loadAttioViews();
  loadContacts();
}

function scoreBadge(score) {
  const s = Number(score || 0);
  if (s >= 65) return `<span class="score-pill score-hot">🔥 ${s}</span>`;
  if (s >= 40) return `<span class="score-pill score-warm">⚡ ${s}</span>`;
  return `<span class="score-pill score-cold">${s}</span>`;
}

function sourceBadge(type) {
  const map = {
    gdrive: ["Google Drive", "badge-gdrive"],
    whatsapp: ["WhatsApp", "badge-st-client"],
    whatsapp_group: ["Groupe WA", "badge-st-client"],
    form: ["Formulaire", "badge-tag"],
    pc: ["PC", "badge-pc"],
    upload: ["Upload", "badge-upload"],
    imap: ["Boîte Email", "badge-perso"],
    ocr: ["OCR", "badge-pro"],
    webhook: ["Webhook", "badge-tag"],
    manual: ["Manuel", "badge-manual"],
  };
  const [label, cls] = map[type] || [type, "badge-manual"];
  return `<span class="badge ${cls}">${label}</span>`;
}

function emailTypeBadge(t) {
  if (t === "pro") return '<span class="badge badge-pro">Pro</span>';
  if (t === "perso") return '<span class="badge badge-perso">Perso</span>';
  if (t === "generic") return '<span class="badge badge-generic">Générique</span>';
  return "";
}

function mxBadge(m) {
  if (m === "valid") return '<span class="badge badge-mx-valid">MX ✓</span>';
  if (m === "invalid") return '<span class="badge badge-mx-invalid">MX ✕</span>';
  return "";
}

function statusBadge(st) {
  const [lbl, cls] = STATUS_LABELS[st] || STATUS_LABELS.new;
  return `<span class="badge ${cls}">${lbl}</span>`;
}

function getContactDirectEmail(c) {
  if (!c) return "";
  if (isRealEmailClient(c.email)) return String(c.email).trim();
  const notes = String(c.notes || "");
  const m = notes.match(/Email principal:\s*([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})/i);
  if (m && isRealEmailClient(m[1])) return m[1].trim().toLowerCase();
  return "";
}

function getContactExtraPhones(c) {
  if (!c) return [];
  const primary = cleanTelPhone(c.phone || "");
  const notes = String(c.notes || "");
  const matches = notes.match(/\+228\d{8}/g) || [];
  const out = [];
  for (const ph of matches) {
    if (ph && ph !== primary && !out.includes(ph)) out.push(ph);
  }
  return out;
}

async function loadContacts() {
  updateChannelChrome();
  if (typeof updateAdvFilterBadge === "function") updateAdvFilterBadge();
  let ch = state.contactChannel || "email";
  const params = getFilterParams();
  params.set("page", state.page);
  params.set("per_page", state.perPage);

  try {
    let data = await api(`/api/contacts?${params.toString()}`);
    const activeFilterTag = ($("filterTag")?.value || "").trim();
    const activeFilterSrc = ($("filterSource")?.value || "").trim();
    const activeSearch = ($("searchInput")?.value || "").trim();

    if (
      ch !== "all" &&
      !(data.items || []).length &&
      (activeFilterTag || activeFilterSrc || activeSearch)
    ) {
      const fbParams = getFilterParams();
      fbParams.set("channel", "all");
      fbParams.delete("email_type");
      fbParams.delete("mx_status");
      fbParams.delete("domain");
      fbParams.set("page", "1");
      fbParams.set("per_page", state.perPage);
      const allData = await api(`/api/contacts?${fbParams.toString()}`);
      if (Number(allData.total || 0) > 0) {
        state.contactChannel = "all";
        state.page = 1;
        ch = "all";
        data = allData;
        updateChannelChrome();
        toast("Bascule automatique sur « Tous les contacts » : ce filtre contient des contacts WhatsApp (sans email).", "info");
      }
    }

    const isWaView = ch === "whatsapp";
    state.contacts = data.items || [];
    state.selectedContactIds.clear();
    updateBulkBar();
    if ($("selectAllContacts")) $("selectAllContacts").checked = false;

    const tbody = $("contactsTbody");
    if (!state.contacts.length) {
      tbody.innerHTML =
        '<tr><td colspan="7" class="empty-cell">Aucun contact trouvé dans cette vue. Essayez de réinitialiser les filtres.</td></tr>';
    } else {
      let partialBannerHtml = "";
      if (ch === "email" && activeFilterTag) {
        const tagSel = $("filterTag");
        const optTxt = tagSel?.selectedOptions?.[0]?.textContent || "";
        const mCnt = optTxt.match(/\((\d+)\)\s*$/);
        const totalInTag = mCnt ? Number(mCnt[1]) : 0;
        const shownTotal = Number(data.total || 0);
        if (totalInTag > shownTotal) {
          const hiddenWa = totalInTag - shownTotal;
          partialBannerHtml = `
            <tr style="background:#f0f9ff;">
              <td colspan="7" style="padding:10px 14px;font-size:12.5px;color:#0c4a6e;">
                💡 <strong>${hiddenWa}</strong> autre(s) contact(s) de ce tag sont uniquement sur WhatsApp (sans email) —
                <button type="button" class="btn btn-primary btn-xs" data-switch-channel="all" style="margin-left:6px;">Afficher les ${totalInTag} contacts</button>
              </td>
            </tr>`;
        }
      }
      tbody.innerHTML = partialBannerHtml + state.contacts
        .map((c) => {
          const hasRealEm = isRealEmailClient(c.email);
          const rawName = (c.full_name || "").trim();
          const hasHumanName = Boolean(rawName && !/^\+?\d[\d\s\-]{5,}$/.test(rawName));
          const displayName = hasHumanName
            ? rawName
            : isWaView
              ? "Contact WhatsApp"
              : "Sans nom";
          const initials = hasHumanName
            ? rawName.split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase() || "?"
            : isWaView ? "WA" : (c.email || "?").slice(0, 2).toUpperCase();
          const avatarCls = c.status === "client"
            ? "avatar avatar-vip"
            : isWaView || !hasRealEm
              ? "avatar avatar-wa"
              : c.email_type === "pro"
                ? "avatar avatar-pro"
                : "avatar";

          const flag = countryFlag(c.country, c.phone);
          const prettyPhone = formatPhonePretty(c.phone);
          const tagsHtml = renderCompactTags(c.tags);
          const webLink = c.website && !String(c.website).includes(".local") && !String(c.website).includes("whatsapp.net")
            ? `<a href="${esc(safeUrl(c.website))}" target="_blank" rel="noopener noreferrer" title="${esc(c.website)}" style="font-size:11.5px;color:#4f46e5;text-decoration:none;margin-left:4px;">🌐</a>`
            : "";

          const directEmail = getContactDirectEmail(c);
          if (isWaView) {
            return `
              <tr>
                <td class="col-check"><input type="checkbox" class="contact-check" data-id="${c.id}" /></td>
                <td>
                  <div class="contact-cell">
                    <div class="${avatarCls}">${esc(initials)}</div>
                    <div>
                      <div class="contact-name" style="${hasHumanName ? "" : "color:#64748b;font-weight:500;"}">${esc(displayName)}</div>
                      <div class="contact-role">${esc(c.company || c.role || "") || sourceBadge(c.source_type)}</div>
                    </div>
                  </div>
                </td>
                <td>
                  ${prettyPhone
                ? `<button type="button" class="wa-phone-pill wa-copy-phone" data-copy="${esc(c.phone)}" title="Cliquer pour copier ${esc(prettyPhone)}">💬 ${esc(prettyPhone)}</button>`
                : '<span style="color:#94a3b8;">—</span>'}
                  ${c.country ? `<div class="contact-role" style="margin-top:3px;">${flag} ${esc(c.country)}</div>` : ""}
                </td>
                <td>
                  ${hasRealEm
                ? `<div><a class="email-link" data-copy="${esc(c.email)}" title="Cliquer pour copier">${esc(c.email)}</a></div><div>${emailTypeBadge(c.email_type)}</div>`
                : directEmail
                  ? `<div style="font-size:11.5px;color:#006e89;"><a class="email-link" data-copy="${esc(directEmail)}" title="Email principal associé">${esc(directEmail)}</a></div><div class="contact-role" style="font-size:10.5px;">WhatsApp dédié · email lié</div>`
                  : '<span class="contact-role" style="color:#94a3b8;">WhatsApp uniquement</span>'}
                </td>
                <td>${tagsHtml}</td>
                <td>
                  <div style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;">${inlineStatusHtml(c)}${strengthBadgeHtml(c.connection_strength)}</div>
                  <div style="margin-top:3px;">${scoreBadge(c.lead_score)}</div>
                </td>
                <td class="col-actions">
                  ${c.phone ? `<button class="icon-btn" data-wa="${c.id}" title="Envoyer message WhatsApp">💬</button>` : ""}
                  ${directEmail ? `<button class="icon-btn" data-direct-mail="${c.id}" title="Envoyer un email direct à ${esc(directEmail)}">✉️</button>` : ""}
                  ${c.phone ? `<button class="icon-btn" data-call="${c.id}" title="Appeler ${esc(prettyPhone)}">📞</button>` : ""}
                  <button class="icon-btn" data-prof="${c.id}" title="Fiche 360° &amp; Historique">👁</button>
                  <button class="icon-btn" data-edit="${c.id}" title="Modifier">✎</button>
                  <button class="icon-btn danger" data-del="${c.id}" title="Supprimer">🗑</button>
                </td>
              </tr>
            `;
          }

          return `
            <tr>
              <td class="col-check"><input type="checkbox" class="contact-check" data-id="${c.id}" /></td>
              <td>
                <div class="contact-cell">
                  <div class="${avatarCls}">${esc(initials)}</div>
                  <div>
                    <div class="contact-name" style="${hasHumanName ? "" : "color:#64748b;font-weight:500;"}">${esc(displayName)}</div>
                    <div class="contact-role">${esc(c.role || "")}${!c.role && prettyPhone ? `${flag ? flag + " " : ""}${esc(prettyPhone)}` : ""}</div>
                  </div>
                </div>
              </td>
              <td>
                ${hasRealEm
              ? `<div><a class="email-link" data-copy="${esc(c.email)}" title="Cliquer pour copier">${esc(c.email)}</a></div>
                     <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:2px;">${emailTypeBadge(c.email_type)}${mxBadge(c.mx_status)}</div>`
              : `<div style="color:#64748b;font-size:12px;">💬 ${esc(prettyPhone || "Contact WhatsApp")}</div>`}
              </td>
              <td>
                <div><strong>${esc(c.company || "—")}</strong>${webLink} ${c.industry ? `<span class="badge badge-manual">${esc(c.industry)}</span>` : ""}</div>
                <div class="contact-role">${[c.country ? `${flag ? flag + " " : ""}${c.country}` : "", (c.role && prettyPhone) ? prettyPhone : ""].filter(Boolean).map(esc).join(" · ") || ""}</div>
              </td>
              <td>
                <div style="display:flex;gap:5px;align-items:center;flex-wrap:wrap;">${scoreBadge(c.lead_score)}${inlineStatusHtml(c)}${strengthBadgeHtml(c.connection_strength)}</div>
              </td>
              <td>
                <div>${tagsHtml}</div>
                <div class="contact-role" style="margin-top:2px;">${sourceBadge(c.source_type)}</div>
              </td>
              <td class="col-actions">
                ${directEmail ? `<button class="icon-btn" data-direct-mail="${c.id}" title="Envoyer un email direct à ${esc(directEmail)}">✉️</button>` : ""}
                ${c.phone ? `<button class="icon-btn" data-wa="${c.id}" title="Contacter sur WhatsApp">💬</button>` : ""}
                ${c.phone ? `<button class="icon-btn" data-call="${c.id}" title="Appeler ${esc(prettyPhone)}">📞</button>` : ""}
                <button class="icon-btn" data-prof="${c.id}" title="Fiche 360° &amp; Rappels">👁</button>
                <button class="icon-btn" data-edit="${c.id}" title="Modifier">✎</button>
                <button class="icon-btn danger" data-del="${c.id}" title="Supprimer">🗑</button>
              </td>
            </tr>
          `;
        })
        .join("");
    }

    $("paginationBar").innerHTML = `
      <span>Affichage de ${state.contacts.length} sur ${Number(data.total || 0).toLocaleString("fr-FR")} contact(s) — Page ${data.page} / ${data.pages}</span>
      <div class="pagination-btns">
        <button class="btn btn-secondary btn-sm" id="prevPageBtn" ${data.page <= 1 ? "disabled" : ""}>← Précédent</button>
        <button class="btn btn-secondary btn-sm" id="nextPageBtn" ${data.page >= data.pages ? "disabled" : ""}>Suivant →</button>
      </div>
    `;
    $("prevPageBtn").onclick = () => { state.page--; loadContacts(); };
    $("nextPageBtn").onclick = () => { state.page++; loadContacts(); };

    tbody.querySelectorAll("[data-switch-channel]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.contactChannel = btn.dataset.switchChannel || "all";
        state.page = 1;
        loadContacts();
      });
    });
    tbody.querySelectorAll(".contact-check").forEach((cb) => {
      cb.addEventListener("change", () => {
        const id = Number(cb.dataset.id);
        if (cb.checked) state.selectedContactIds.add(id);
        else state.selectedContactIds.delete(id);
        updateBulkBar();
      });
    });
    tbody.querySelectorAll(".email-link").forEach((a) => {
      a.addEventListener("click", () => {
        navigator.clipboard.writeText(a.dataset.copy);
        toast(`Email copié : ${a.dataset.copy}`, "success");
      });
    });
    tbody.querySelectorAll(".wa-copy-phone").forEach((b) => {
      b.addEventListener("click", () => {
        navigator.clipboard.writeText(b.dataset.copy);
        toast(`Numéro WhatsApp copié : ${b.dataset.copy}`, "success");
      });
    });
    tbody.querySelectorAll("[data-direct-mail]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const c = state.contacts.find((x) => x.id === Number(btn.dataset.directMail));
        if (c && typeof openDirectEmailModal === "function") {
          const addr = getContactDirectEmail(c);
          openDirectEmailModal({ email: addr, name: c.full_name || "", contactId: c.id, contact: { ...c, email: addr } });
        }
      });
    });
    tbody.querySelectorAll("[data-call]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const c = state.contacts.find((x) => x.id === Number(btn.dataset.call));
        if (c) callContact(c);
      });
    });
    tbody.querySelectorAll("[data-wa]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const c = state.contacts.find((x) => x.id === Number(btn.dataset.wa));
        if (c) openWhatsAppForContact(c);
      });
    });
    tbody.querySelectorAll("[data-prof]").forEach((btn) => {
      btn.addEventListener("click", () => openProfileModal(Number(btn.dataset.prof)));
    });
    tbody.querySelectorAll("[data-edit]").forEach((btn) => {
      btn.addEventListener("click", () => openEditModal(Number(btn.dataset.edit)));
    });
    tbody.querySelectorAll(".attio-inline-status").forEach((sel) => {
      sel.addEventListener("change", async () => {
        try {
          const cid = Number(sel.dataset.id);
          await api(`/api/attio/contacts/${cid}/quick`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: sel.value }),
          });
          toast("Statut enregistré instantanément", "success");
          loadAttioViews();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
    tbody.querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Supprimer ce contact ?")) return;
        await api(`/api/contacts/${btn.dataset.del}`, { method: "DELETE" });
        toast("Contact supprimé", "success");
        refreshAll();
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

function updateBulkBar() {
  const n = state.selectedContactIds.size;
  $("bulkCount").textContent = n;
  $("bulkBar").classList.toggle("hidden", n === 0);
}

$("selectAllContacts")?.addEventListener("change", (e) => {
  document.querySelectorAll(".contact-check").forEach((cb) => {
    cb.checked = e.target.checked;
    const id = Number(cb.dataset.id);
    if (cb.checked) state.selectedContactIds.add(id);
    else state.selectedContactIds.delete(id);
  });
  updateBulkBar();
});

$("bulkDeleteBtn").addEventListener("click", async () => {
  const ids = [...state.selectedContactIds];
  if (!confirm(`Supprimer ${ids.length} contact(s) ?`)) return;
  await api("/api/contacts/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "delete", ids }),
  });
  toast(`${ids.length} contact(s) supprimé(s)`, "success");
  refreshAll();
});

$("bulkTagBtn").addEventListener("click", async () => {
  const tag = $("bulkTagInput").value.trim();
  if (!tag) return toast("Saisissez un nom de tag.", "error");
  const ids = [...state.selectedContactIds];
  await api("/api/contacts/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "add_tag", ids, tag }),
  });
  $("bulkTagInput").value = "";
  toast(`Tag "${tag}" ajouté à ${ids.length} contact(s)`, "success");
  refreshAll();
});

$("bulkStatusBtn").addEventListener("click", async () => {
  const status = $("bulkStatusSelect").value;
  if (!status) return toast("Choisissez un statut.", "error");
  const ids = [...state.selectedContactIds];
  await api("/api/contacts/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "set_status", ids, status }),
  });
  toast(`Statut mis à jour pour ${ids.length} contact(s)`, "success");
  refreshAll();
});

$("bulkAssignBtn")?.addEventListener("click", async () => {
  const rep = $("bulkAssignSelect")?.value ?? "";
  if (!rep) return toast("Choisissez un commercial à assigner.", "error");
  const ids = [...state.selectedContactIds];
  await api("/api/contacts/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "assign", ids, assigned_to: rep }),
  });
  toast(`${ids.length} contact(s) assigné(s) à ${rep} !`, "success");
  refreshAll();
});

let searchTimer;
$("searchInput").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.page = 1; loadContacts(); }, 220);
});
["sortBy", "filterMinScore", "filterStrength", "filterCountry", "filterStatus", "filterEmailType", "filterMx", "filterSource", "filterTag", "filterDomain"].forEach((id) => {
  $(id)?.addEventListener("change", () => {
    if (id === "filterTag" && state.contactChannel === "email") {
      const v = ($("filterTag")?.value || "").toLowerCase();
      if (v.startsWith("groupe:") || v.includes("whatsapp")) {
        state.contactChannel = "all";
      }
    }
    if (id === "filterSource" && state.contactChannel === "email") {
      const v = ($("filterSource")?.value || "").toLowerCase();
      if (v === "whatsapp" || v === "whatsapp_group") {
        state.contactChannel = "all";
      }
    }
    state.activeViewId = null;
    state.page = 1;
    loadAttioViews();
    loadContacts();
  });
});
$("resetFiltersBtn").addEventListener("click", () => {
  ["searchInput", "nlSearchInput", "filterCountry", "filterStatus", "filterEmailType", "filterMx", "filterSource", "filterTag", "filterDomain", "filterStrength"].forEach((id) => {
    if ($(id)) $(id).value = "";
  });
  $("filterMinScore").value = "0";
  nlHasPhone = false;
  state.hasNameOnly = false;
  state.activeViewId = null;
  $("filterHasNameBtn")?.classList.remove("active");
  $("nlBadges").classList.add("hidden");
  state.page = 1;
  loadAttioViews();
  loadContacts();
});
$("attioSaveViewBtn")?.addEventListener("click", async () => {
  const name = window.prompt("Nom de votre nouvelle vue Attio :", "Ma vue ciblée");
  if (!name || !name.trim()) return;
  const filters = {
    channel: state.contactChannel || "email",
    has_name: state.hasNameOnly ? 1 : 0,
    q: $("searchInput")?.value.trim() || "",
    status: $("filterStatus")?.value || "",
    email_type: $("filterEmailType")?.value || "",
    strength: $("filterStrength")?.value || "",
    tag: $("filterTag")?.value || "",
    country: $("filterCountry")?.value || "",
    min_score: Number($("filterMinScore")?.value || 0),
  };
  try {
    await api("/api/attio/views", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: name.trim(), icon: "⭐", filters, sort_by: $("sortBy")?.value || "score_desc" }),
    });
    toast(`Vue Attio "${name.trim()}" sauvegardée !`, "success");
    loadAttioViews();
    loadContacts();
  } catch (err) {
    toast(err.message, "error");
  }
});

// ---------------- BEAUTY SHELL: COLLAPSIBLE SIDEBAR, ACCORDION & FILTERS ----------------
function updateAdvFilterBadge() {
  const badge = $("advFilterCount");
  if (!badge) return;
  const ids = ["filterCountry", "filterStatus", "filterEmailType", "filterMx", "filterSource", "filterTag", "filterDomain", "filterStrength"];
  let cnt = ids.reduce((acc, id) => acc + ($(id)?.value ? 1 : 0), 0);
  if (Number($("filterMinScore")?.value || 0) > 0) cnt += 1;
  badge.textContent = String(cnt);
  badge.classList.toggle("hidden", cnt === 0);
}

(function initBeautyShell() {
  try {
    if (localStorage.getItem("msf_sidebar_collapsed") === "1") {
      document.body.classList.add("sidebar-collapsed");
    }
  } catch (_) { }

  document.querySelectorAll(".nav-item").forEach((btn) => {
    const lbl = btn.querySelector("span:not(.nav-icon):not(.nav-badge):not(.badge)")?.textContent?.trim();
    if (lbl && !btn.title) btn.title = lbl;
  });

  $("toggleSidebarCollapseBtn")?.addEventListener("click", () => {
    const on = document.body.classList.toggle("sidebar-collapsed");
    try { localStorage.setItem("msf_sidebar_collapsed", on ? "1" : "0"); } catch (_) { }
  });

  try {
    const savedGroups = JSON.parse(localStorage.getItem("msf_nav_groups") || "{}");
    document.querySelectorAll(".nav-group[data-nav-group]").forEach((grp) => {
      const k = grp.dataset.navGroup;
      if (typeof savedGroups[k] === "boolean") {
        grp.classList.toggle("collapsed", !savedGroups[k]);
      }
    });
  } catch (_) { }

  document.querySelectorAll(".nav-section-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const grp = btn.closest(".nav-group");
      if (!grp) return;
      const isCol = grp.classList.toggle("collapsed");
      try {
        const cur = JSON.parse(localStorage.getItem("msf_nav_groups") || "{}");
        cur[grp.dataset.navGroup] = !isCol;
        localStorage.setItem("msf_nav_groups", JSON.stringify(cur));
      } catch (_) { }
    });
  });

  $("toggleAdvFiltersBtn")?.addEventListener("click", () => {
    $("advFiltersWrap")?.classList.toggle("collapsed");
  });
  ["filterMinScore", "filterStrength", "filterCountry", "filterStatus", "filterEmailType", "filterMx", "filterSource", "filterTag", "filterDomain"].forEach((id) => {
    $(id)?.addEventListener("change", updateAdvFilterBadge);
  });
  $("resetFiltersBtn")?.addEventListener("click", () => setTimeout(updateAdvFilterBadge, 10));
  updateAdvFilterBadge();
})();

document.querySelectorAll("#contactChannelSwitcher .channel-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.contactChannel = btn.dataset.channel || "email";
    state.page = 1;
    loadContacts();
  });
});

$("filterHasNameBtn")?.addEventListener("click", () => {
  state.hasNameOnly = !state.hasNameOnly;
  $("filterHasNameBtn").classList.toggle("active", state.hasNameOnly);
  state.page = 1;
  loadContacts();
});

// Natural Language Smart Search
async function runNaturalSearch(promptText) {
  const prompt = (promptText ?? $("nlSearchInput").value).trim();
  if (!prompt) return;
  $("nlSearchInput").value = prompt;
  try {
    const res = await api("/api/search/natural", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt }),
    });
    const f = res.filters || {};
    ["searchInput", "filterCountry", "filterStatus", "filterEmailType", "filterMx", "filterSource", "filterTag", "filterDomain"].forEach((id) => ($(id).value = ""));
    $("filterMinScore").value = "0";
    nlHasPhone = Boolean(f.has_phone);
    if (f.email_type || f.mx_status || f.domain) {
      state.contactChannel = nlHasPhone ? "both" : "email";
    }

    if (f.q) $("searchInput").value = f.q;
    if (f.email_type) $("filterEmailType").value = f.email_type;
    if (f.mx_status) $("filterMx").value = f.mx_status;
    if (f.status) $("filterStatus").value = f.status;
    if (f.source_type) $("filterSource").value = f.source_type;
    if (f.domain) $("filterDomain").value = f.domain;
    if (f.country) $("filterCountry").value = f.country;
    if (f.min_score) $("filterMinScore").value = String(f.min_score >= 70 ? 70 : f.min_score >= 50 ? 50 : 30);
    if (f.sort_by) $("sortBy").value = f.sort_by;

    const badges = res.badges || [];
    if (badges.length) {
      $("nlBadges").classList.remove("hidden");
      $("nlBadges").innerHTML =
        '<span style="font-size:12px;color:#64748b;">Filtres détectés :</span>' +
        badges.map((b) => `<span class="badge badge-tag">${esc(b)}</span>`).join("");
    }
    state.page = 1;
    loadContacts();
  } catch (e) {
    toast(e.message, "error");
  }
}

$("nlSearchBtn").addEventListener("click", () => runNaturalSearch());
$("nlSearchInput").addEventListener("keydown", (e) => { if (e.key === "Enter") runNaturalSearch(); });
document.querySelectorAll(".chip-btn[data-nl]").forEach((btn) => {
  btn.addEventListener("click", () => runNaturalSearch(btn.dataset.nl));
});

$("copyEmailsBtn").addEventListener("click", async () => {
  try {
    if (state.contactChannel === "whatsapp") {
      let phones = [];
      if (state.selectedContactIds.size > 0) {
        phones = state.contacts
          .filter((c) => state.selectedContactIds.has(c.id) && c.status !== "unsubscribed" && c.phone)
          .map((c) => c.phone);
      } else {
        const data = await api(`/api/contacts/phones?${getFilterParams().toString()}`);
        phones = data.phones || [];
      }
      if (!phones.length) return toast("Aucun numéro WhatsApp éligible à copier.", "error");
      await navigator.clipboard.writeText(phones.join("\n"));
      toast(`${phones.length} numéro(s) WhatsApp copié(s) !`, "success");
      return;
    }

    let emails = [];
    if (state.selectedContactIds.size > 0) {
      emails = state.contacts
        .filter((c) => state.selectedContactIds.has(c.id) && c.status !== "unsubscribed" && isRealEmailClient(c.email))
        .map((c) => c.email);
    } else {
      const data = await api(`/api/contacts/emails?${getFilterParams().toString()}`);
      emails = data.emails || [];
    }
    if (!emails.length) return toast("Aucun email éligible à copier.", "error");
    await navigator.clipboard.writeText(emails.join(", "));
    toast(`${emails.length} email(s) réel(s) copié(s) !`, "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

$("exportMenuBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  $("exportMenuBtn").parentElement.classList.toggle("open");
});
document.addEventListener("click", () => $("exportMenuBtn").parentElement.classList.remove("open"));
document.querySelectorAll("[data-export]").forEach((a) => {
  a.addEventListener("click", (e) => {
    e.preventDefault();
    const params = getFilterParams();
    params.set("format", a.dataset.export);
    window.location.href = `/api/export?${params.toString()}`;
  });
});

// ---------------- MODAL ADD/EDIT ----------------

function openAddModal() {
  $("modalTitle").textContent = "Nouveau contact";
  $("editContactId").value = "";
  $("contactForm").reset();
  $("fStatus").value = "new";
  $("contactModal").classList.remove("hidden");
}

function openEditModal(id) {
  const c = state.contacts.find((x) => x.id === id);
  if (!c) return;
  $("modalTitle").textContent = "Modifier le contact";
  $("editContactId").value = c.id;
  $("fEmail").value = isRealEmailClient(c.email) ? c.email : "";
  $("fStatus").value = c.status || "new";
  $("fFirstName").value = c.first_name || "";
  $("fLastName").value = c.last_name || "";
  $("fPhone").value = c.phone || "";
  $("fCompany").value = c.company || "";
  $("fRole").value = c.role || "";
  if ($("fDealValue")) $("fDealValue").value = c.deal_value || "";
  $("fTags").value = c.tags || "";
  $("fNotes").value = c.notes || "";
  $("contactModal").classList.remove("hidden");
}

function closeModal() { $("contactModal").classList.add("hidden"); }
$("openAddModalBtn").addEventListener("click", openAddModal);
$("closeModalBtn").addEventListener("click", closeModal);
$("cancelModalBtn").addEventListener("click", closeModal);

$("contactForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = $("editContactId").value;
  const payload = {
    email: $("fEmail").value.trim(),
    status: $("fStatus").value,
    first_name: $("fFirstName").value.trim(),
    last_name: $("fLastName").value.trim(),
    phone: $("fPhone").value.trim(),
    company: $("fCompany").value.trim(),
    role: $("fRole").value.trim(),
    deal_value: Number($("fDealValue")?.value || 0),
    tags: $("fTags").value.trim(),
    notes: $("fNotes").value.trim(),
  };
  try {
    if (id) {
      await api(`/api/contacts/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Contact mis à jour", "success");
    } else {
      await api("/api/contacts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Contact ajouté", "success");
    }
    closeModal();
    refreshAll();
  } catch (err) {
    toast(err.message, "error");
  }
});

// ---------------- QUALITY, ENRICHMENT & DUPLICATES ----------------

$("runAutoEnrichBtn").addEventListener("click", async () => {
  $("runAutoEnrichBtn").disabled = true;
  $("runAutoEnrichBtn").textContent = "Enrichissement en cours…";
  try {
    const res = await api("/api/enrich/auto", { method: "POST" });
    $("autoEnrichBox").classList.remove("hidden");
    $("autoEnrichBox").innerHTML = `<strong>${res.total_processed}</strong> contacts analysés et scorés : <strong>+${res.enriched_names}</strong> noms déduits, <strong>+${res.enriched_companies}</strong> entreprises, <strong>+${res.enriched_countries}</strong> pays détectés.`;
    toast("Enrichissement & Lead Scoring terminés !", "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("runAutoEnrichBtn").disabled = false;
    $("runAutoEnrichBtn").textContent = "⚡ Enrichir & Scorer toute la base";
  }
});

$("showHotLeadsBtn").addEventListener("click", () => {
  $("filterMinScore").value = "50";
  $("sortBy").value = "score_desc";
  state.page = 1;
  switchTab("contacts");
  loadContacts();
});

$("runWebEnrichBtn").addEventListener("click", async () => {
  $("runWebEnrichBtn").disabled = true;
  $("runWebEnrichBtn").textContent = "Analyse des sites web en cours…";
  try {
    const res = await api("/api/enrich/web", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ limit_domains: 40 }),
    });
    $("webEnrichBox").classList.remove("hidden");
    $("webEnrichBox").innerHTML = `<strong>${res.domains_scanned}</strong> domaines Pro scannés -> <strong>${res.domains_enriched}</strong> sites enrichis (<strong>${res.contacts_updated}</strong> contacts mis à jour avec secteur/description).`;
    toast("Enrichissement Web terminé !", "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("runWebEnrichBtn").disabled = false;
    $("runWebEnrichBtn").textContent = "🌐 Enrichir 40 domaines Pro depuis le Web";
  }
});

$("runMxCheckBtn").addEventListener("click", async () => {
  $("runMxCheckBtn").disabled = true;
  $("runMxCheckBtn").textContent = "Vérification MX en cours…";
  try {
    const res = await api("/api/quality/verify-mx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ limit: 500 }),
    });
    $("mxResultBox").classList.remove("hidden");
    $("mxResultBox").innerHTML = `<strong>${res.checked_contacts}</strong> contact(s) vérifié(s) (${res.checked_domains} domaines) : <span style="color:#15803d"><strong>${res.valid} valides</strong></span>, <span style="color:#dc2626"><strong>${res.invalid} invalides</strong></span>.`;
    toast("Vérification MX terminée !", "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("runMxCheckBtn").disabled = false;
    $("runMxCheckBtn").textContent = "⚡ Vérifier les domaines MX";
  }
});

$("showInvalidMxBtn").addEventListener("click", () => {
  $("filterMx").value = "invalid";
  state.page = 1;
  switchTab("contacts");
  loadContacts();
});

$("reclassifyBtn").addEventListener("click", async () => {
  const res = await api("/api/quality/reclassify", { method: "POST" });
  toast(`Classification mise à jour (${res.updated} contact(s) actualisé(s)).`, "success");
  refreshAll();
});

$("showGenericBtn").addEventListener("click", () => {
  $("filterEmailType").value = "generic";
  state.page = 1;
  switchTab("contacts");
  loadContacts();
});

let cachedDupGroups = [];

async function loadQualityHealth() {
  try {
    const h = await api("/api/quality/health");
    if ($("qualHealthScore")) {
      $("qualHealthScore").textContent = `${h.health_score ?? 100}%`;
      $("qualHealthScore").style.color = h.health_score >= 80 ? "#15803d" : h.health_score >= 55 ? "#d97706" : "#dc2626";
    }
    if ($("qualPhoneDups")) $("qualPhoneDups").textContent = String(h.phone_duplicates || 0);
    if ($("qualOtherDups")) $("qualOtherDups").textContent = String((h.name_duplicates || 0) + (h.email_duplicates || 0));
    if ($("qualInvalidMx")) $("qualInvalidMx").textContent = `${h.invalid_mx || 0} / ${h.generic_emails || 0}`;
  } catch { }
}

function renderDuplicateGroups() {
  const kind = $("dupKindFilter")?.value || "";
  const groups = kind ? cachedDupGroups.filter((g) => g.kind === kind) : cachedDupGroups;
  $("dupCountBadge").textContent = `${groups.length} groupe(s)`;
  if (!groups.length) {
    $("duplicatesContainer").innerHTML = '<div class="empty-cell">Aucun doublon potentiel détecté dans cette catégorie. Votre base est propre !</div>';
    return;
  }
  $("duplicatesContainer").innerHTML = groups
    .map(
      (g, idx) => `
      <div class="dup-group" data-group="${idx}">
        <div class="dup-header">
          <strong>${esc(g.reason)}</strong>
          <button class="btn btn-primary btn-sm merge-group-btn" data-group="${idx}">Fusionner vers le contact principal</button>
        </div>
        <div class="dup-list">
          ${g.contacts
          .map(
            (c, ci) => `
            <label class="dup-item">
              <input type="radio" name="primary-${idx}" value="${c.id}" ${ci === 0 ? "checked" : ""} />
              <strong>${esc(c.email)}</strong>
              ${ci === 0 ? '<span class="badge badge-st-client">Recommandé</span>' : ""}
              <span>${esc(c.full_name || "")}</span>
              <span class="subtitle">${esc(c.phone || "")} ${esc(c.company || "")}</span>
            </label>
          `
          )
          .join("")}
        </div>
      </div>
    `
    )
    .join("");

  $("duplicatesContainer").querySelectorAll(".merge-group-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const gIdx = Number(btn.dataset.group);
      const group = groups[gIdx];
      const checked = document.querySelector(`input[name="primary-${gIdx}"]:checked`);
      if (!group || !checked) return;
      const primaryId = Number(checked.value);
      const secondaryIds = group.contacts.map((c) => c.id).filter((id) => id !== primaryId);
      btn.disabled = true;
      btn.textContent = "⏳ Fusion…";
      try {
        await api("/api/quality/merge", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ primary_id: primaryId, secondary_ids: secondaryIds }),
        });
        toast("Doublons fusionnés avec succès !", "success");
        loadDuplicates();
        refreshAll();
      } catch (e) {
        toast(e.message, "error");
        btn.disabled = false;
        btn.textContent = "Fusionner vers le contact principal";
      }
    });
  });
}

async function loadDuplicates() {
  loadQualityHealth();
  $("duplicatesContainer").innerHTML = '<div class="empty-cell">Recherche des doublons…</div>';
  try {
    const data = await api("/api/quality/duplicates");
    cachedDupGroups = data.groups || [];
    renderDuplicateGroups();
  } catch (e) {
    toast(e.message, "error");
  }
}

$("refreshDuplicatesBtn")?.addEventListener("click", loadDuplicates);
$("dupKindFilter")?.addEventListener("change", renderDuplicateGroups);

async function runAutoMerge(btn, endpoint, kinds, confirmMsg) {
  if (!confirm(confirmMsg)) return;
  const origLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ Fusion en cours…";
  try {
    const res = await api(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kinds }),
    });
    const summary = `✅ ${res.merged_groups || 0} groupe(s) fusionné(s) (${res.merged_contacts || 0} doublon(s) supprimé(s)). Restant : ${res.remaining_groups ?? 0} groupe(s).`;
    const box = $("normalizeResultBox");
    if (box) {
      box.classList.remove("hidden");
      box.textContent = summary;
    }
    toast(summary, "success");
    await loadDuplicates();
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = origLabel;
  }
}

$("autoMergePhonesBtn")?.addEventListener("click", () => {
  runAutoMerge(
    $("autoMergePhonesBtn"),
    "/api/quality/auto-merge-phones",
    ["phone", "email_norm"],
    "Fusionner automatiquement tous les doublons par téléphone et par email similaire ? (Tags, notes, paiements et historiques seront tous conservés.)"
  );
});

$("autoMergeAllBtn")?.addEventListener("click", () => {
  const filterKind = $("dupKindFilter")?.value || "";
  const kinds = filterKind ? [filterKind] : ["phone", "email_norm", "name"];
  runAutoMerge(
    $("autoMergeAllBtn"),
    "/api/quality/auto-merge-all",
    kinds,
    "Fusionner TOUS les groupes de doublons affichés (téléphone, email similaire et même nom) ? Toutes les données et historiques seront conservés."
  );
});

$("normalizeBaseBtn")?.addEventListener("click", async () => {
  const btn = $("normalizeBaseBtn");
  btn.disabled = true;
  try {
    const res = await api("/api/quality/normalize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ default_country_code: "+228" }),
    });
    const box = $("normalizeResultBox");
    if (box) {
      box.classList.remove("hidden");
      box.textContent = `✅ ${res.updated || 0} fiche(s) normalisée(s) (numéros +228/+, noms, tags dédoublonnés).`;
    }
    toast(`${res.updated || 0} fiche(s) normalisée(s) !`, "success");
    loadDuplicates();
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
  }
});

async function executeDeepClean(previewOnly = false) {
  const btns = [$("openDeepCleanBtn"), $("runDeepCleanBtn"), $("runDeepCleanPreviewBtn")].filter(Boolean);
  btns.forEach((b) => (b.disabled = true));
  try {
    const prev = await api("/api/quality/deep-clean", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dry_run: true }),
    });
    const summaryText = [
      `• Emails collés réparés : ${prev.repaired_glued_emails || 0}`,
      `• Identifiants @s.whatsapp.net convertis en WhatsApp : ${prev.converted_wa_jids || 0}`,
      `• Numéros invalides (>15 chiffres) nettoyés : ${prev.cleaned_invalid_phones || 0}`,
      `• Fausses entreprises ("Gmail", "Whatsapp") vidées : ${prev.cleaned_fake_companies || 0}`,
      `• Tags WhatsApp redondants nettoyés : ${prev.cleaned_tags || 0}`,
      `• Doublons fusionnés (historique 100% conservé) : ${prev.merged_duplicates || 0}`,
      `• Résidus inexploitables purgés : ${prev.purged_unrecoverable || 0}`,
      `→ Résultat estimé : ${prev.total_before} → ${prev.total_after} contacts (${prev.email_contacts_after} Emails · ${prev.whatsapp_contacts_after} WhatsApp)`,
    ].join("\n");

    const box = $("deepCleanReportBox");
    if (box) {
      box.classList.remove("hidden");
      box.innerHTML = summaryText.split("\n").map((l) => `<div>${esc(l)}</div>`).join("");
    }
    if (previewOnly) {
      toast("Audit de purification prêt !", "info");
      return;
    }
    if (!confirm(`Lancer la purification complète de la base ?\n\n${summaryText}`)) {
      return;
    }
    const res = await api("/api/quality/deep-clean", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dry_run: false }),
    });
    const doneHtml = [
      `<strong>✅ Base purifiée avec succès !</strong>`,
      `• Emails collés réparés : <strong>${res.repaired_glued_emails || 0}</strong> · JIDs WhatsApp convertis : <strong>${res.converted_wa_jids || 0}</strong>`,
      `• Faux numéros / entreprises / tags nettoyés : <strong>${(res.cleaned_invalid_phones || 0) + (res.cleaned_fake_companies || 0) + (res.cleaned_tags || 0)}</strong> · Doublons fusionnés : <strong>${res.merged_duplicates || 0}</strong>`,
      `• Base finale : <strong>${res.total_after}</strong> fiches uniques (<strong>${res.email_contacts_after}</strong> Emails propres · <strong>${res.whatsapp_contacts_after}</strong> WhatsApp · <strong>${res.multichannel_after}</strong> Multi-canal)`,
    ].join("<br>");
    if (box) {
      box.classList.remove("hidden");
      box.innerHTML = doneHtml;
    }
    toast(`Base purifiée : ${res.email_contacts_after} Emails propres · ${res.whatsapp_contacts_after} WhatsApp !`, "success");
    await refreshAll();
    if ($("tab-quality")?.classList.contains("active")) loadDuplicates();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btns.forEach((b) => (b.disabled = false));
  }
}

$("openDeepCleanBtn")?.addEventListener("click", () => executeDeepClean(false));
$("runDeepCleanBtn")?.addEventListener("click", () => executeDeepClean(false));
$("runDeepCleanPreviewBtn")?.addEventListener("click", () => executeDeepClean(true));

$("purgeInvalidMxBtn")?.addEventListener("click", async () => {
  if (!confirm("Supprimer définitivement tous les contacts dont le domaine MX est invalide ?")) return;
  try {
    const res = await api("/api/quality/purge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: "invalid_mx" }),
    });
    toast(`${res.deleted || 0} contact(s) MX invalide(s) supprimé(s).`, "success");
    loadDuplicates();
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("purgeNoreplyBtn")?.addEventListener("click", async () => {
  if (!confirm("Supprimer définitivement toutes les adresses automatiques noreply@ / no-reply@ / donotreply@ ?")) return;
  try {
    const res = await api("/api/quality/purge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: "generic_noreply" }),
    });
    toast(`${res.deleted || 0} adresse(s) noreply@ supprimée(s).`, "success");
    loadDuplicates();
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- PREVIEW MODAL ----------------

function closePreview() { $("previewModal").classList.add("hidden"); }
$("closePreviewBtn").addEventListener("click", closePreview);
$("closePreviewBtn2").addEventListener("click", closePreview);

function showPreviewModal(data) {
  $("previewTitle").textContent = `Aperçu : ${data.name}`;
  $("previewSummary").innerHTML = `<strong>${data.total}</strong> contact(s) détecté(s) dans ce fichier (affichage des ${data.sample.length} premiers).`;
  $("previewTbody").innerHTML = data.sample.length
    ? data.sample
      .map(
        (r) => `
        <tr>
          <td>${esc(r.email)}</td>
          <td>${esc(r.full_name || `${r.first_name || ""} ${r.last_name || ""}`.trim() || "—")}</td>
          <td>${esc(r.phone || "—")}</td>
          <td>${esc(r.company || "—")}</td>
        </tr>
      `
      )
      .join("")
    : '<tr><td colspan="4" class="empty-cell">Aucune adresse email détectée dans ce fichier.</td></tr>';
  $("previewModal").classList.remove("hidden");
}

// ---------------- GOOGLE DRIVE ----------------

async function checkDriveStatus() {
  const pill = $("driveStatusPill");
  const titleEl = $("driveOauthStatusTitle");
  const subEl = $("driveOauthStatusSub");
  const connBtn = $("driveConnectOauthBtn");
  const discBtn = $("driveDisconnectOauthBtn");
  try {
    const s = await api("/api/gdrive/status");
    if (s.connected) {
      pill?.classList.remove("err");
      pill?.classList.add("ok");
      if (pill) pill.innerHTML = `<span class="dot"></span><span>Drive connecté${s.email ? ` (${esc(s.email)})` : ""}</span>`;
      if (titleEl) titleEl.textContent = s.mode === "oauth" ? `🟢 Google Drive connecté (${s.email || "OAuth2"})` : "🟢 Google Drive connecté (CLI local)";
      if (subEl) subEl.textContent = "Vous pouvez parcourir vos dossiers, importer vos Google Sheets/Excel/CSV et sauvegarder votre base sur Drive.";
      connBtn?.classList.add("hidden");
      if (s.mode === "oauth") discBtn?.classList.remove("hidden");
      else discBtn?.classList.add("hidden");
    } else {
      pill?.classList.remove("ok");
      pill?.classList.add("err");
      if (pill) pill.innerHTML = '<span class="dot"></span><span>Drive non connecté</span>';
      discBtn?.classList.add("hidden");
      if (s.oauth_configured) {
        if (titleEl) titleEl.textContent = "🔗 Connectez votre compte Google Drive";
        if (subEl) subEl.textContent = "Cliquez sur le bouton pour autoriser l'accès à vos Google Sheets et fichiers Drive.";
        connBtn?.classList.remove("hidden");
      } else {
        if (titleEl) titleEl.textContent = "⚙️ Connexion OAuth2 Google Drive non configurée";
        if (subEl) {
          subEl.innerHTML = s.is_super_admin
            ? `Collez vos identifiants Google OAuth2 ci-dessous pour activer la connexion directe (URI de redirection : <code>${esc(s.redirect_uri || "")}</code>), ou utilisez l'<strong>import par lien</strong> juste dessous.`
            : `La connexion Google Drive directe n'est pas encore activée par l'administrateur serveur. Utilisez l'<strong>import par lien Google Sheets / Drive</strong> juste dessous.`;
        }
        connBtn?.classList.add("hidden");
        const bar = $("driveOauthBar");
        if (bar && s.is_super_admin && !$("driveOauthInlineCfg")) {
          const wrap = document.createElement("div");
          wrap.id = "driveOauthInlineCfg";
          wrap.style.cssText = "width:100%;display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;padding-top:10px;border-top:1px dashed #cbd5e1;";
          wrap.innerHTML = `
            <input type="text" id="gOauthCidInput" class="input input-sm" style="flex:1;min-width:220px;" placeholder="GOOGLE_CLIENT_ID (xxx.apps.googleusercontent.com)" />
            <input type="password" id="gOauthCsecInput" class="input input-sm" style="flex:1;min-width:200px;" placeholder="GOOGLE_CLIENT_SECRET (GOCSPX-...)" />
            <button type="button" class="btn btn-primary btn-sm" id="saveGoauthCfgBtn">💾 Activer Google Drive</button>
          `;
          bar.appendChild(wrap);
          $("saveGoauthCfgBtn")?.addEventListener("click", async () => {
            const client_id = ($("gOauthCidInput")?.value || "").trim();
            const client_secret = ($("gOauthCsecInput")?.value || "").trim();
            if (!client_id || !client_secret) {
              toast("Client ID et Client Secret requis.", "error");
              return;
            }
            try {
              await api("/api/gdrive/oauth/config", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ client_id, client_secret }),
              });
              toast("✅ Google Drive OAuth2 activé ! Cliquez maintenant sur Connecter.", "success");
              $("driveOauthInlineCfg")?.remove();
              checkDriveStatus();
            } catch (err) {
              toast(err.message, "error");
            }
          });
        }
      }
    }
  } catch {
    pill?.classList.add("err");
    if (pill) pill.innerHTML = '<span class="dot"></span><span>Drive indisponible</span>';
  }
}

$("driveDisconnectOauthBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/gdrive/oauth/disconnect", { method: "POST" });
    toast("Compte Google Drive déconnecté.", "info");
    checkDriveStatus();
    state.driveLoaded = false;
  } catch (e) {
    toast(e.message, "error");
  }
});

$("driveLinkImportBtn")?.addEventListener("click", async () => {
  const url = ($("driveLinkInput")?.value || "").trim();
  const tag = ($("driveLinkTagInput")?.value || "").trim();
  if (!url) return toast("Collez d'abord un lien Google Sheets ou Google Drive.", "error");
  const btn = $("driveLinkImportBtn");
  btn.disabled = true;
  btn.textContent = "Importation…";
  try {
    const res = await api("/api/gdrive/import-link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, tag }),
    });
    const s = res.summary || {};
    toast(`Import réussi (${res.filename}) : ${s.added || 0} nouveau(x), ${s.updated || 0} mis à jour !`, "success");
    $("driveLinkInput").value = "";
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ Importer ce lien";
  }
});

function renderDriveBreadcrumbs() {
  $("driveBreadcrumbs").innerHTML = state.driveStack
    .map((c, idx) => `<button class="crumb-btn" data-idx="${idx}">${esc(c.name)}</button>`)
    .join(" <span>/</span> ");
  $("driveBreadcrumbs").querySelectorAll(".crumb-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.driveStack = state.driveStack.slice(0, Number(btn.dataset.idx) + 1);
      $("driveSearchInput").value = "";
      loadDriveFiles();
    });
  });
}

async function loadDriveFiles() {
  state.driveLoaded = true;
  state.driveSelected.clear();
  updateDriveImportBtn();
  renderDriveBreadcrumbs();

  const curFolder = state.driveStack[state.driveStack.length - 1].id;
  const q = $("driveSearchInput").value.trim();
  const type = $("driveTypeFilter").value;
  const account = $("driveAccountInput").value.trim();

  const params = new URLSearchParams();
  if (curFolder && !q && !type) params.set("folder_id", curFolder);
  if (q) params.set("q", q);
  if (type) params.set("type", type);
  if (account) params.set("account", account);

  $("driveTbody").innerHTML = '<tr><td colspan="5" class="empty-cell">Chargement depuis Google Drive…</td></tr>';
  try {
    const data = await api(`/api/gdrive/files?${params.toString()}`);
    state.driveItems = data.items || [];
    if (!state.driveItems.length) {
      $("driveTbody").innerHTML = '<tr><td colspan="5" class="empty-cell">Aucun fichier trouvé.</td></tr>';
      return;
    }
    $("driveTbody").innerHTML = state.driveItems
      .map((f) => {
        const icon = f.isFolder ? "📁" : f.mimeType.includes("spreadsheet") ? "📊" : "📄";
        return `
          <tr>
            <td class="col-check">${f.isFolder ? "" : `<input type="checkbox" class="drive-check" data-id="${esc(f.id)}" />`}</td>
            <td>
              ${f.isFolder
            ? `<button class="folder-link" data-folder-id="${esc(f.id)}" data-folder-name="${esc(f.name)}">${icon} ${esc(f.name)}</button>`
            : `<span>${icon} ${esc(f.name)}</span>`
          }
            </td>
            <td><span class="badge badge-manual">${esc(f.mimeType.replace("application/vnd.google-apps.", "Google "))}</span></td>
            <td>${fmtSize(f.size)}</td>
            <td class="col-actions">
              ${f.isFolder ? "" : `<button class="btn btn-ghost btn-sm drive-preview-btn" data-id="${esc(f.id)}">👁 Aperçu</button>`}
            </td>
          </tr>
        `;
      })
      .join("");

    $("driveTbody").querySelectorAll(".folder-link").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.driveStack.push({ id: btn.dataset.folderId, name: btn.dataset.folderName });
        $("driveSearchInput").value = "";
        $("driveTypeFilter").value = "";
        loadDriveFiles();
      });
    });
    $("driveTbody").querySelectorAll(".drive-check").forEach((cb) => {
      cb.addEventListener("change", () => {
        const item = state.driveItems.find((x) => x.id === cb.dataset.id);
        if (cb.checked && item) state.driveSelected.set(item.id, item);
        else state.driveSelected.delete(cb.dataset.id);
        updateDriveImportBtn();
      });
    });
    $("driveTbody").querySelectorAll(".drive-preview-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const item = state.driveItems.find((x) => x.id === btn.dataset.id);
        if (!item) return;
        btn.disabled = true;
        btn.textContent = "…";
        try {
          const data = await api("/api/preview/gdrive", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ...item, account: $("driveAccountInput").value.trim() }),
          });
          showPreviewModal(data);
        } catch (e) {
          toast(e.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "👁 Aperçu";
        }
      });
    });
  } catch (e) {
    $("driveTbody").innerHTML = `<tr><td colspan="5" class="empty-cell">Erreur : ${esc(e.message)}</td></tr>`;
  }
}

function updateDriveImportBtn() {
  const n = state.driveSelected.size;
  $("driveImportBtn").disabled = n === 0;
  $("driveImportBtn").textContent = `Importer la sélection (${n})`;
}

$("driveSelectAll").addEventListener("change", (e) => {
  $("driveTbody").querySelectorAll(".drive-check").forEach((cb) => {
    cb.checked = e.target.checked;
    const item = state.driveItems.find((x) => x.id === cb.dataset.id);
    if (cb.checked && item) state.driveSelected.set(item.id, item);
    else state.driveSelected.delete(cb.dataset.id);
  });
  updateDriveImportBtn();
});

$("driveSearchBtn").addEventListener("click", loadDriveFiles);
$("driveRefreshBtn").addEventListener("click", loadDriveFiles);
$("driveSearchInput").addEventListener("keydown", (e) => { if (e.key === "Enter") loadDriveFiles(); });

$("driveImportBtn").addEventListener("click", async () => {
  const files = [...state.driveSelected.values()];
  if (!files.length) return;
  $("driveImportBtn").disabled = true;
  $("driveImportBtn").textContent = "Importation…";
  try {
    const res = await api("/api/gdrive/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        files,
        tag: $("driveTagInput").value.trim(),
        account: $("driveAccountInput").value.trim(),
      }),
    });
    const inserted = res.results.reduce((s, r) => s + r.inserted, 0);
    const updated = res.results.reduce((s, r) => s + r.updated, 0);
    toast(`Import Drive terminé : +${inserted} nouveaux, ${updated} mis à jour.`, "success");
    state.driveSelected.clear();
    $("driveSelectAll").checked = false;
    $("driveTbody").querySelectorAll(".drive-check").forEach((c) => (c.checked = false));
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    updateDriveImportBtn();
  }
});

// ---------------- LOCAL PC BROWSER & WATCHERS ----------------

async function initLocalBrowser() {
  state.localLoaded = true;
  try {
    const data = await api("/api/local/shortcuts");
    $("localShortcuts").innerHTML = data.shortcuts
      .map((s) => `<button class="shortcut-btn" data-path="${esc(s.path)}">📁 ${esc(s.label)}</button>`)
      .join("");
    $("localShortcuts").querySelectorAll(".shortcut-btn").forEach((btn) => {
      btn.addEventListener("click", () => browseLocal(btn.dataset.path));
    });
    if (data.shortcuts.length) {
      const docs = data.shortcuts.find((s) => s.label === "Documents") || data.shortcuts[0];
      browseLocal(docs.path);
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

async function browseLocal(path) {
  state.localSelected.clear();
  updateLocalImportBtn();
  $("localSelectAll").checked = false;
  $("localTbody").innerHTML = '<tr><td colspan="5" class="empty-cell">Lecture du dossier…</td></tr>';

  try {
    const data = await api(`/api/local/browse?path=${encodeURIComponent(path)}`);
    state.localPath = data.path;
    state.localParent = data.parent;
    $("localPathInput").value = data.path;
    $("localUpBtn").disabled = !data.parent;

    if (!data.entries.length) {
      $("localTbody").innerHTML = '<tr><td colspan="5" class="empty-cell">Dossier vide.</td></tr>';
      return;
    }

    $("localTbody").innerHTML = data.entries
      .map((e) => {
        if (e.isDir) {
          return `
            <tr>
              <td class="col-check"></td>
              <td><button class="folder-link" data-path="${esc(e.path)}">📁 ${esc(e.name)}</button></td>
              <td><span class="badge badge-manual">Dossier</span></td>
              <td>—</td>
              <td></td>
            </tr>
          `;
        }
        return `
          <tr>
            <td class="col-check">${e.supported ? `<input type="checkbox" class="local-check" data-path="${esc(e.path)}" />` : ""}</td>
            <td>📄 ${esc(e.name)}</td>
            <td>${e.supported ? `<span class="badge badge-supported">${esc(e.ext)}</span>` : `<span class="badge badge-manual">${esc(e.ext || "fichier")}</span>`}</td>
            <td>${fmtSize(e.size)}</td>
            <td class="col-actions">${e.supported ? `<button class="btn btn-ghost btn-sm local-preview-btn" data-path="${esc(e.path)}">👁 Aperçu</button>` : ""}</td>
          </tr>
        `;
      })
      .join("");
    bindLocalRows();
  } catch (e) {
    $("localTbody").innerHTML = `<tr><td colspan="5" class="empty-cell">${esc(e.message)}</td></tr>`;
  }
}

async function scanLocalFolder() {
  const root = $("localPathInput").value.trim() || state.localPath;
  const mode = $("localScanMode").value;
  if (!root) return;
  state.localSelected.clear();
  updateLocalImportBtn();
  $("localSelectAll").checked = false;
  $("localTbody").innerHTML = '<tr><td colspan="5" class="empty-cell">Scan récursif en cours…</td></tr>';
  try {
    const data = await api(`/api/local/scan?path=${encodeURIComponent(root)}&mode=${encodeURIComponent(mode)}`);
    renderScannedFiles(data.files || [], "Aucun fichier compatible trouvé dans ce dossier.");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function scanAllKeyZones() {
  const mode = $("localScanMode").value;
  state.localSelected.clear();
  updateLocalImportBtn();
  $("localSelectAll").checked = false;
  $("localTbody").innerHTML = '<tr><td colspan="5" class="empty-cell">Scan global en cours (Bureau, Documents, Téléchargements, Disque D)…</td></tr>';
  try {
    const data = await api(`/api/local/scan-all?mode=${encodeURIComponent(mode)}`);
    renderScannedFiles(data.files || [], "Aucun fichier compatible trouvé dans vos 4 dossiers clés.");
  } catch (e) {
    toast(e.message, "error");
  }
}

function renderScannedFiles(files, emptyMsg) {
  if (!files.length) {
    $("localTbody").innerHTML = `<tr><td colspan="5" class="empty-cell">${esc(emptyMsg)}</td></tr>`;
    return;
  }
  $("localTbody").innerHTML = files
    .map(
      (f) => `
      <tr>
        <td class="col-check"><input type="checkbox" class="local-check" data-path="${esc(f.path)}" /></td>
        <td>
          <div>📄 ${esc(f.name)} ${f.zone ? `<span class="badge badge-pc">${esc(f.zone)}</span>` : ""}</div>
          <div class="source-detail" style="max-width:520px" title="${esc(f.path)}">${esc(f.path)}</div>
        </td>
        <td><span class="badge badge-supported">${esc(f.ext)}</span></td>
        <td>${fmtSize(f.size)}</td>
        <td class="col-actions"><button class="btn btn-ghost btn-sm local-preview-btn" data-path="${esc(f.path)}">👁 Aperçu</button></td>
      </tr>
    `
    )
    .join("");
  bindLocalRows();
  toast(`${files.length} fichier(s) détecté(s) !`, "success");
}

function bindLocalRows() {
  $("localTbody").querySelectorAll(".folder-link").forEach((btn) => {
    btn.addEventListener("click", () => browseLocal(btn.dataset.path));
  });
  $("localTbody").querySelectorAll(".local-check").forEach((cb) => {
    cb.addEventListener("change", () => {
      if (cb.checked) state.localSelected.add(cb.dataset.path);
      else state.localSelected.delete(cb.dataset.path);
      updateLocalImportBtn();
    });
  });
  $("localTbody").querySelectorAll(".local-preview-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      btn.textContent = "…";
      try {
        const data = await api("/api/preview/local", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: btn.dataset.path }),
        });
        showPreviewModal(data);
      } catch (e) {
        toast(e.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "👁 Aperçu";
      }
    });
  });
}

function updateLocalImportBtn() {
  const n = state.localSelected.size;
  $("localImportBtn").disabled = n === 0;
  $("localImportBtn").textContent = `Importer la sélection (${n})`;
}

$("localSelectAll").addEventListener("change", (e) => {
  $("localTbody").querySelectorAll(".local-check").forEach((cb) => {
    cb.checked = e.target.checked;
    if (cb.checked) state.localSelected.add(cb.dataset.path);
    else state.localSelected.delete(cb.dataset.path);
  });
  updateLocalImportBtn();
});

$("localUpBtn").addEventListener("click", () => { if (state.localParent) browseLocal(state.localParent); });
$("localGoBtn").addEventListener("click", () => browseLocal($("localPathInput").value.trim()));
$("localPathInput").addEventListener("keydown", (e) => { if (e.key === "Enter") browseLocal($("localPathInput").value.trim()); });
$("localScanBtn").addEventListener("click", scanLocalFolder);
$("localScanAllBtn").addEventListener("click", scanAllKeyZones);

$("localImportBtn").addEventListener("click", async () => {
  const paths = [...state.localSelected];
  if (!paths.length) return;
  $("localImportBtn").disabled = true;
  $("localImportBtn").textContent = "Importation…";
  try {
    const res = await api("/api/local/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paths, tag: $("localTagInput").value.trim() }),
    });
    const inserted = res.results.reduce((s, r) => s + r.inserted, 0);
    const updated = res.results.reduce((s, r) => s + r.updated, 0);
    toast(`Import PC terminé : +${inserted} nouveaux, ${updated} mis à jour.`, "success");
    state.localSelected.clear();
    $("localSelectAll").checked = false;
    $("localTbody").querySelectorAll(".local-check").forEach((c) => (c.checked = false));
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    updateLocalImportBtn();
  }
});

// Watchers
async function loadWatchers() {
  const data = await api("/api/watchers");
  const tbody = $("watchersTbody");
  if (!data.items.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucun dossier surveillé pour le moment.</td></tr>';
    return;
  }
  tbody.innerHTML = data.items
    .map(
      (w) => `
      <tr>
        <td><code>${esc(w.path)}</code></td>
        <td>${w.tag ? `<span class="badge badge-tag">${esc(w.tag)}</span>` : "—"}</td>
        <td>${w.mode === "structured" ? "CSV/Excel/vCard/JSON" : "Tous (+ PDF/Word/Txt)"}</td>
        <td>${esc(w.last_scan_at ? w.last_scan_at.replace("T", " ") : "En attente")}</td>
        <td class="col-actions"><button class="icon-btn danger del-watcher-btn" data-id="${w.id}">🗑</button></td>
      </tr>
    `
    )
    .join("");
  tbody.querySelectorAll(".del-watcher-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/watchers/${btn.dataset.id}`, { method: "DELETE" });
      toast("Surveillance supprimée", "success");
      loadWatchers();
    });
  });
}

$("addWatcherBtn").addEventListener("click", async () => {
  const path = $("watchPathInput").value.trim();
  if (!path) return toast("Saisissez le chemin d'un dossier.", "error");
  try {
    await api("/api/watchers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        path,
        tag: $("watchTagInput").value.trim(),
        mode: $("watchModeSelect").value,
      }),
    });
    $("watchPathInput").value = "";
    toast("Surveillance automatique activée (scan toutes les 60s) !", "success");
    loadWatchers();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("runWatchersNowBtn").addEventListener("click", async () => {
  const res = await api("/api/watchers/run", { method: "POST" });
  toast(`Scan auto terminé : ${res.files_imported} fichier(s), +${res.inserted} nouveaux.`, "success");
  loadWatchers();
  refreshAll();
});

// ---------------- DRAG & DROP UPLOAD ----------------

const dropzone = $("dropzone");
const SUPPORTED_UPLOAD_EXTS = new Set([".csv", ".tsv", ".xlsx", ".xls", ".vcf", ".vcard", ".json", ".pdf", ".docx", ".txt", ".eml"]);

$("browseFilesBtn")?.addEventListener("click", () => $("fileInput")?.click());
$("browseFolderBtn")?.addEventListener("click", () => $("folderInput")?.click());
$("fileInput")?.addEventListener("change", (e) => setUploadFiles(e.target.files, false));
$("folderInput")?.addEventListener("change", (e) => setUploadFiles(e.target.files, true));
dropzone.addEventListener("dragover", (e) => { e.preventDefault(); dropzone.classList.add("dragover"); });
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  setUploadFiles(e.dataTransfer.files, false);
});

function setUploadFiles(fileList, fromFolderScan = false) {
  const all = [...fileList];
  let chosen = all;
  if (fromFolderScan) {
    chosen = all.filter((f) => {
      const rel = (f.webkitRelativePath || f.name || "").toLowerCase();
      if (rel.includes("/node_modules/") || rel.includes("/.git/") || rel.includes("/__pycache__/") || rel.includes("/windows/")) {
        return false;
      }
      if (f.size === 0 || f.size > 10 * 1024 * 1024) return false;
      const dot = f.name.lastIndexOf(".");
      const ext = dot >= 0 ? f.name.slice(dot).toLowerCase() : "";
      return SUPPORTED_UPLOAD_EXTS.has(ext);
    });
    const box = $("folderScanSummary");
    if (box) {
      box.classList.remove("hidden");
      box.textContent = chosen.length
        ? `✅ Scan automatique terminé : ${chosen.length} fichier(s) de contacts détecté(s) dans tous les sous-dossiers (sur ${all.length} fichiers parcourus). Cliquez sur « Importer » pour tout centraliser et dédoublonner.`
        : `Aucun fichier exploitable (CSV, Excel, PDF, vCard, Word, TXT) trouvé dans les ${all.length} fichiers de ce dossier.`;
    }
  } else {
    $("folderScanSummary")?.classList.add("hidden");
  }

  state.uploadFiles = chosen;
  $("startUploadBtn").disabled = state.uploadFiles.length === 0;
  $("startUploadBtn").textContent = state.uploadFiles.length
    ? `Importer ${state.uploadFiles.length} fichier(s)`
    : "Importer les fichiers choisis";
  $("uploadFileList").innerHTML = state.uploadFiles
    .slice(0, 80)
    .map((f) => `<li><span>📄 ${esc(f.webkitRelativePath || f.name)}</span><span>${fmtSize(f.size)}</span></li>`)
    .join("") + (state.uploadFiles.length > 80 ? `<li><span>… et ${state.uploadFiles.length - 80} autre(s) fichier(s)</span><span></span></li>` : "");
}

$("startUploadBtn").addEventListener("click", async () => {
  if (!state.uploadFiles.length) return;
  const tag = $("uploadTagInput").value.trim();
  const batchSize = 5;
  const totalBatches = Math.ceil(state.uploadFiles.length / batchSize);
  let totalInserted = 0;
  let totalUpdated = 0;
  let totalErrors = 0;

  $("startUploadBtn").disabled = true;
  try {
    for (let i = 0; i < state.uploadFiles.length; i += batchSize) {
      const batch = state.uploadFiles.slice(i, i + batchSize);
      const batchNum = Math.floor(i / batchSize) + 1;
      $("startUploadBtn").textContent = totalBatches > 1 ? `Importation lot ${batchNum}/${totalBatches}…` : "Importation…";
      const fd = new FormData();
      batch.forEach((f) => fd.append("files", f));
      fd.append("tag", tag);
      const res = await api("/api/upload", { method: "POST", body: fd });
      totalInserted += (res.results || []).reduce((s, r) => s + (r.inserted || 0), 0);
      totalUpdated += (res.results || []).reduce((s, r) => s + (r.updated || 0), 0);
      totalErrors += (res.errors || []).length;
    }
    toast(
      `Import terminé : +${totalInserted} nouveau(x), ${totalUpdated} mis à jour` + (totalErrors ? ` (${totalErrors} ignoré(s))` : "") + ".",
      "success"
    );
    state.uploadFiles = [];
    $("uploadFileList").innerHTML = "";
    $("folderScanSummary")?.classList.add("hidden");
    if ($("fileInput")) $("fileInput").value = "";
    if ($("folderInput")) $("folderInput").value = "";
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("startUploadBtn").textContent = "Importer les fichiers choisis";
    $("startUploadBtn").disabled = state.uploadFiles.length === 0;
  }
});

// ---------------- CONNECTORS: IMAP, OCR, WEBHOOK ----------------

const IMAP_PRESETS = {
  gmail: { host: "imap.gmail.com", folder: "INBOX" },
  outlook: { host: "outlook.office365.com", folder: "INBOX" },
  yahoo: { host: "imap.mail.yahoo.com", folder: "INBOX" },
  custom: { host: "", folder: "INBOX" },
};

$("imapPreset").addEventListener("change", (e) => {
  const p = IMAP_PRESETS[e.target.value];
  if (p) {
    $("imapHost").value = p.host;
    $("imapFolder").value = p.folder;
  }
});

$("runImapImportBtn").addEventListener("click", async () => {
  $("runImapImportBtn").disabled = true;
  $("runImapImportBtn").textContent = "Connexion & scan IMAP…";
  try {
    const res = await api("/api/connectors/imap/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        host: $("imapHost").value.trim(),
        port: 993,
        username: $("imapUser").value.trim(),
        password: $("imapPass").value,
        folder: $("imapFolder").value.trim() || "INBOX",
        limit: Number($("imapLimit").value || 150),
        parse_signatures: $("imapParseSigs").checked,
        tag: $("imapTag").value.trim(),
      }),
    });
    $("imapResultBox").classList.remove("hidden");
    $("imapResultBox").innerHTML = `<strong>${res.emails_scanned}</strong> emails analysés : <strong>+${res.inserted}</strong> nouveaux contacts, <strong>${res.updated}</strong> mis à jour.`;
    toast("Import IMAP terminé !", "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("runImapImportBtn").disabled = false;
    $("runImapImportBtn").textContent = "🚀 Aspirer les contacts IMAP";
  }
});

$("runOcrBtn").addEventListener("click", async () => {
  const files = $("ocrFileInput").files;
  if (!files || !files.length) return toast("Sélectionnez au moins une image.", "error");
  const fd = new FormData();
  [...files].forEach((f) => fd.append("files", f));
  fd.append("tag", $("ocrTagInput").value.trim());
  fd.append("auto_import", $("ocrAutoImport").checked ? "true" : "false");

  $("runOcrBtn").disabled = true;
  $("runOcrBtn").textContent = "Lecture OCR en cours…";
  try {
    const res = await api("/api/connectors/ocr/scan", { method: "POST", body: fd });
    const box = $("ocrResultBox");
    box.classList.remove("hidden");
    const linesHtml = (res.previews || [])
      .map(
        (p) =>
          `<div style="margin-bottom:8px;"><strong>${esc(p.filename)}</strong> — ${p.contacts.length} contact(s) : ${p.contacts.map((c) => esc(c.email)).join(", ") || "aucun email"}<br><small style="color:#64748b;">${esc(p.raw_text.slice(0, 220))}</small></div>`
      )
      .join("");
    box.innerHTML = linesHtml || "Aucun texte détecté.";
    if (res.import_summary) {
      toast(`OCR terminé : +${res.import_summary.inserted} nouveaux contacts !`, "success");
      refreshAll();
    } else {
      toast(`OCR terminé : ${res.total_contacts} contact(s) détecté(s).`, "success");
    }
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("runOcrBtn").disabled = false;
    $("runOcrBtn").textContent = "🔍 Lancer le scan OCR";
  }
});

async function loadWebhookInfo() {
  try {
    const data = await api("/api/webhooks/info");
    $("webhookUrl").value = data.url;
    $("webhookToken").value = data.token;
    $("webhookExample").textContent =
      `curl -X POST "${data.url}" \\\n` +
      `  -H "Content-Type: application/json" \\\n` +
      `  -H "X-API-Key: ${data.token}" \\\n` +
      `  -d '{"email":"client@entreprise.com","full_name":"Amadou Diallo","company":"Tech Afrique","phone":"+22507000000","tag":"n8n"}'`;
  } catch { }
}

$("regenWebhookBtn").addEventListener("click", async () => {
  if (!confirm("Régénérer la clé API Webhook ? L'ancienne clé ne fonctionnera plus.")) return;
  await api("/api/webhooks/regenerate", { method: "POST" });
  toast("Nouvelle clé API générée", "success");
  loadWebhookInfo();
});

$("testWebhookBtn").addEventListener("click", async () => {
  const url = $("webhookUrl").value;
  const token = $("webhookToken").value;
  try {
    const res = await api(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-API-Key": token },
      body: JSON.stringify({
        email: "webhook.test@contactshub.local",
        full_name: "Test Webhook",
        company: "ContactsHub",
        tag: "Webhook-Test",
      }),
    });
    toast(`Webhook OK ! (+${res.inserted} nouveau, ${res.updated} mis à jour)`, "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- EMAILING & TEMPLATES ----------------

$("toggleSmtpBtn").addEventListener("click", () => $("smtpCard").classList.toggle("hidden"));

function syncMailTransportUi() {
  const mode = $("mailTransportMode")?.value || "http";
  const prov = $("httpMailProvider")?.value || "brevo";
  const fromEm = ($("httpMailFrom")?.value || "").trim().toLowerCase();
  $("httpMailFields")?.classList.toggle("hidden", mode !== "http");
  $("classicSmtpFields")?.classList.toggle("hidden", mode !== "smtp");
  $("httpMailWebhookWrap")?.classList.toggle("hidden", mode !== "http" || prov !== "gas_webhook");
  const keyLbl = $("httpMailApiKeyLabel");
  if (keyLbl) {
    keyLbl.textContent = prov === "gas_webhook" ? "Mot secret du script (optionnel mais conseillé)" : "Clé API (laisser vide pour conserver) *";
  }
  const isFreeDomain = /@(gmail|googlemail|yahoo|hotmail|outlook|live)\./i.test(fromEm);
  $("dmarcFreeEmailWarn")?.classList.toggle("hidden", !(mode === "http" && prov !== "gas_webhook" && isFreeDomain));
}

$("mailTransportMode")?.addEventListener("change", syncMailTransportUi);
$("httpMailProvider")?.addEventListener("change", syncMailTransportUi);
$("httpMailFrom")?.addEventListener("input", syncMailTransportUi);
$("switchToGasBtn")?.addEventListener("click", () => {
  if ($("mailTransportMode")) $("mailTransportMode").value = "http";
  if ($("httpMailProvider")) $("httpMailProvider").value = "gas_webhook";
  syncMailTransportUi();
  toast("Relais Gmail Apps Script sélectionné ! Copiez le code, déployez-le et collez l'URL.", "success");
});

const _isOwnerWs = () => !state.workspace || Number(state.workspace.id || 1) === 1;

$("copyGasScriptBtn")?.addEventListener("click", async () => {
  const brand = (_isOwnerWs() ? "MSF GROUP" : (state.workspace?.name || "Mon Entreprise")).replace(/"/g, "");
  const defSecret = _isOwnerWs() ? "MSF_SECRET_2026" : "MON_SECRET_2026";
  const secretHint = (($("httpMailApiKey")?.value || "").trim() || defSecret).replace(/"/g, "");
  const code = [
    "/**",
    " * Relais Gmail Google Apps Script pour ContactsHub (Anti-Spam + Mise en forme Pro)",
    " * Support : HTML responsive, CID inline images, Flyers/PDF, quota Gmail & nettoyage URLs locales",
    " */",
    "var CONFIG = {",
    '  SECRET: "' + secretHint + '",',
    '  DEFAULT_BRAND: "' + brand + '",',
    '  BRAND_SUBTITLE: "ContactsHub · Communication Officielle",',
    '  PRIMARY_COLOR: "#02283d",',
    '  SECONDARY_COLOR: "#006e89",',
    '  ACCENT_COLOR: "#facc15",',
    '  BG_COLOR: "#f1f5f9",',
    '  TEXT_COLOR: "#1e293b",',
    '  MUTED_COLOR: "#64748b"',
    "};",
    "",
    "function doGet() {",
    '  return jsonResponse({ ok: true, service: "ContactsHub Gmail Relay", remainingQuota: MailApp.getRemainingDailyQuota() });',
    "}",
    "",
    "function doPost(e) {",
    "  try {",
    '    var raw = (e && e.postData && e.postData.contents) ? e.postData.contents : "{}";',
    "    var d = JSON.parse(raw);",
    '    if (!d.secret || d.secret !== CONFIG.SECRET) return jsonResponse({ ok: false, error: "Secret invalide" });',
    '    var to = String(d.to || "").trim();',
    '    var subject = String(d.subject || "").trim();',
    '    if (!to || to.indexOf("@") === -1) return jsonResponse({ ok: false, error: "Destinataire invalide" });',
    '    if (!subject) return jsonResponse({ ok: false, error: "Objet manquant" });',
    "    var remaining = MailApp.getRemainingDailyQuota();",
    '    if (remaining <= 0) return jsonResponse({ ok: false, error: "Quota journalier Gmail atteint" });',
    "    var brandName = String(d.from_name || CONFIG.DEFAULT_BRAND).trim() || CONFIG.DEFAULT_BRAND;",
    '    var replyTo = String(d.reply_to || "").trim();',
    '    var plainText = sanitizeLocalUrls(String(d.text || "").trim());',
    '    var rawHtml = sanitizeLocalUrls(String(d.html || "").trim());',
    '    var listUnsub = String(d.list_unsubscribe || "").trim();',
    "    var styledHtml = buildFormattedHtml({ rawHtml: rawHtml, plainText: plainText, subject: subject, brandName: brandName, replyTo: replyTo, listUnsub: listUnsub });",
    "    var opts = { htmlBody: styledHtml, name: brandName };",
    '    if (replyTo && replyTo.indexOf("@") !== -1) opts.replyTo = replyTo;',
    "    var inlineImages = {};",
    "    var fileAttachments = [];",
    "    if (Array.isArray(d.attachments) && d.attachments.length) {",
    "      d.attachments.forEach(function(a) {",
    "        if (!a || !a.contentBase64) return;",
    '        var blob = Utilities.newBlob(Utilities.base64Decode(a.contentBase64), a.mimeType || "application/octet-stream", a.filename || "piece_jointe");',
    '        var cid = String(a.cid || "").replace(/[<>]/g, "").trim();',
    '        if (cid && String(a.mimeType || "").indexOf("image/") === 0) {',
    "          inlineImages[cid] = blob;",
    "        } else {",
    "          fileAttachments.push(blob);",
    "        }",
    "      });",
    "    }",
    "    if (Object.keys(inlineImages).length) opts.inlineImages = inlineImages;",
    "    if (fileAttachments.length) opts.attachments = fileAttachments;",
    "    GmailApp.sendEmail(to, subject, plainText || stripHtml(styledHtml), opts);",
    "    return jsonResponse({ ok: true, to: to, remainingQuota: Math.max(0, remaining - 1) });",
    "  } catch (err) {",
    "    return jsonResponse({ ok: false, error: (err && err.message) ? err.message : String(err) });",
    "  }",
    "}",
    "",
    "function sanitizeLocalUrls(s) {",
    '  return String(s || "").replace(/<img[^>]*https?:\\/\\/(?:127\\.0\\.0\\.1|localhost)[^>]*>/gi, "").replace(/https?:\\/\\/(?:127\\.0\\.0\\.1|localhost)(?::\\d+)?[^\\s"<)]*/gi, "");',
    "}",
    "",
    "function buildFormattedHtml(p) {",
    '  var rawHtml = p.rawHtml || "", plainText = p.plainText || "", brandName = p.brandName || CONFIG.DEFAULT_BRAND, replyTo = p.replyTo || "", listUnsub = p.listUnsub || "";',
    '  if (/data-styled-email/i.test(rawHtml) || /max-width:\\s*600px/i.test(rawHtml)) return rawHtml;',
    '  var contentHtml = "", pixel = "";',
    "  if (rawHtml) {",
    "    var bm = rawHtml.match(/<body[^>]*>([\\s\\S]*?)<\\/body>/i);",
    "    contentHtml = bm ? bm[1] : rawHtml;",
    "    var pm = contentHtml.match(/<img[^>]*\\/t\\/open\\/[^>]*>/i);",
    '    if (pm) { pixel = pm[0]; contentHtml = contentHtml.replace(pm[0], ""); }',
    '    contentHtml = contentHtml.replace(/(<br\\s*\\/?>\\s*){2,}/gi, \'</p><p style="margin:0 0 14px 0;">\');',
    '    if (!/^<(p|div|table|h[1-6]|ul|ol)/i.test(contentHtml.trim())) contentHtml = \'<p style="margin:0 0 14px 0;">\' + contentHtml + "</p>";',
    "  } else {",
    "    contentHtml = formatPlainTextToHtml(plainText);",
    "  }",
    '  var unsubHtml = "";',
    "  if (listUnsub && !/unsubscribe|d[ée]sinscrire|stop/i.test(contentHtml)) {",
    "    var um = listUnsub.match(/<(https:\\/\\/[^>]+)>/i);",
    '    if (um) unsubHtml = \'<p style="margin:8px 0 0 0;font-size:11px;color:#94a3b8;">Pour ne plus recevoir nos messages, <a href="\' + escAttr(um[1]) + \'" style="color:#64748b;text-decoration:underline;">se d&eacute;sinscrire</a>.</p>\';',
    "  }",
    "  var safeBrand = escHtml(brandName);",
    '  var replyBlock = replyTo ? \' &middot; <a href="mailto:\' + escAttr(replyTo) + \'" style="color:\' + CONFIG.MUTED_COLOR + \';text-decoration:none;">\' + escHtml(replyTo) + "</a>" : "";',
    '  var pre = escHtml((plainText || stripHtml(contentHtml)).replace(/\\s+/g, " ").slice(0, 110));',
    "  var yr = new Date().getFullYear();",
    '  return \'<!DOCTYPE html><html lang="fr"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"></head>\' +',
    '    \'<body data-styled-email="1" style="margin:0;padding:0;background:\' + CONFIG.BG_COLOR + \';font-family:Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:\' + CONFIG.TEXT_COLOR + \';">\' +',
    '    \'<div style="display:none;max-height:0;overflow:hidden;opacity:0;">\' + pre + "</div>" +',
    '    \'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:\' + CONFIG.BG_COLOR + \';padding:24px 12px;"><tr><td align="center">\' +',
    '    \'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:620px;background:#fff;border-radius:14px;overflow:hidden;border:1px solid #e2e8f0;">\' +',
    '    \'<tr><td style="background:\' + CONFIG.PRIMARY_COLOR + \';padding:20px 26px;border-bottom:4px solid \' + CONFIG.ACCENT_COLOR + \';"><div style="font-size:18px;font-weight:700;color:#fff;">\' + safeBrand + \'</div><div style="font-size:12px;color:#cbd5e1;margin-top:3px;">\' + escHtml(CONFIG.BRAND_SUBTITLE) + "</div></td></tr>" +',
    '    \'<tr><td style="padding:26px 26px 20px;font-size:15px;line-height:1.65;color:\' + CONFIG.TEXT_COLOR + \';">\' + contentHtml + "</td></tr>" +',
    '    \'<tr><td style="background:#f8fafc;padding:14px 26px;border-top:1px solid #e2e8f0;text-align:center;font-size:12px;color:\' + CONFIG.MUTED_COLOR + \';"><strong style="color:\' + CONFIG.PRIMARY_COLOR + \';">&copy; \' + yr + " " + safeBrand + "</strong>" + replyBlock + unsubHtml + "</td></tr>" +',
    "    \"</table></td></tr></table>\" + pixel + \"</body></html>\";",
    "}",
    "",
    "function formatPlainTextToHtml(t) {",
    '  if (!t) return "<p></p>";',
    '  return t.split(/\\r?\\n\\s*\\r?\\n/).map(function(b) {',
    '    var e = escHtml(b.trim()).replace(/(https?:\\/\\/[^\\s<]+)/g, \'<a href="$1" style="color:\' + CONFIG.SECONDARY_COLOR + \';text-decoration:underline;font-weight:600;">$1</a>\').replace(/\\r?\\n/g, "<br>");',
    '    return \'<p style="margin:0 0 14px 0;">\' + e + "</p>";',
    '  }).join("\\n");',
    "}",
    'function stripHtml(h) { return String(h || "").replace(/<style[\\s\\S]*?<\\/style>/gi, " ").replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim(); }',
    'function escHtml(s) { return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/\'/g, "&#39;"); }',
    'function escAttr(s) { return escHtml(s).replace(/`/g, "&#96;"); }',
    "function jsonResponse(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }",
  ].join("\n");
  try {
    await navigator.clipboard.writeText(code);
    toast("Code Google Apps Script (Anti-Spam + Mise en forme Pro + Flyers/CID) copié !", "success");
  } catch (_) {
    window.prompt("Copiez ce script sur script.google.com :", code);
  }
});

async function loadSmtp() {
  try {
    const cfg = await api("/api/smtp");
    if ($("smtpHost")) $("smtpHost").value = cfg.host || "smtp.gmail.com";
    if ($("smtpPort")) $("smtpPort").value = cfg.port || 587;
    if ($("smtpUser")) $("smtpUser").value = cfg.username || "";
    if ($("smtpFromName")) $("smtpFromName").value = cfg.from_name || "";
    const hm = cfg.http_mail || {};
    if ($("httpMailProvider")) $("httpMailProvider").value = hm.provider || "gas_webhook";
    if ($("httpMailFrom")) $("httpMailFrom").value = hm.from_email || cfg.username || (_isOwnerWs() ? "micro.optima.workshops@gmail.com" : "");
    if ($("httpMailFromName")) $("httpMailFromName").value = hm.from_name || cfg.from_name || (_isOwnerWs() ? "MSF GROUP" : (state.workspace?.name || ""));
    if ($("httpMailWebhookUrl")) $("httpMailWebhookUrl").value = hm.webhook_url || "";
    if ($("httpMailApiKey")) {
      $("httpMailApiKey").value = "";
      $("httpMailApiKey").placeholder = hm.secret_configured ? "•••••• (clé déjà enregistrée — laisser vide pour conserver)" : "xkeysib-... ou secret Apps Script";
    }
    if ($("mailTransportMode")) {
      $("mailTransportMode").value = hm.enabled || (!cfg.configured) ? "http" : "smtp";
    }
    syncMailTransportUi();
  } catch { }
}

async function saveMailSettings(hideCard = true) {
  const mode = $("mailTransportMode")?.value || "http";
  const payload = {
    host: $("smtpHost")?.value.trim() || "",
    port: Number($("smtpPort")?.value || 587),
    username: $("smtpUser")?.value.trim() || "",
    password: $("smtpPass")?.value || "",
    from_name: $("smtpFromName")?.value.trim() || "",
    use_tls: true,
    http_mail: {
      enabled: mode === "http",
      provider: $("httpMailProvider")?.value || "brevo",
      from_email: ($("httpMailFrom")?.value || "").trim() || (_isOwnerWs() ? "micro.optima.workshops@gmail.com" : ""),
      from_name: ($("httpMailFromName")?.value || "").trim() || (_isOwnerWs() ? "MSF GROUP" : (state.workspace?.name || "")),
      webhook_url: ($("httpMailWebhookUrl")?.value || "").trim(),
      api_key: ($("httpMailApiKey")?.value || "").trim(),
    },
  };
  await api("/api/smtp", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if ($("smtpPass")) $("smtpPass").value = "";
  if ($("httpMailApiKey")) $("httpMailApiKey").value = "";
  await loadSmtp();
  if (hideCard) $("smtpCard")?.classList.add("hidden");
}

$("saveSmtpBtn")?.addEventListener("click", async () => {
  try {
    await saveMailSettings(true);
    toast("Configuration Email enregistrée !", "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

$("testSmtpBtn")?.addEventListener("click", async () => {
  const defTo = ($("httpMailFrom")?.value || $("smtpUser")?.value || (_isOwnerWs() ? "micro.optima.workshops@gmail.com" : "")).trim();
  const to = (window.prompt("Adresse email pour recevoir le test d'envoi :", defTo) || "").trim();
  if (!to) return;
  const btn = $("testSmtpBtn");
  if (btn) btn.disabled = true;
  try {
    await saveMailSettings(false);
    const res = await api("/api/smtp/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ to_email: to }),
    });
    toast(`✅ Email test envoyé avec succès à ${res.to_email || to} !`, "success");
  } catch (e) {
    toast(e.message, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
});

async function loadTemplates() {
  const data = await api("/api/templates");
  state.templates = data.items || [];
  $("templateSelect").innerHTML =
    '<option value="">— Choisir un modèle —</option>' +
    state.templates.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  if (state.templates.length && !$("tplId").value) {
    const def = getDefaultGenericTemplate(state.templates) || state.templates[0];
    selectTemplate(def.id);
  }
}

function selectTemplate(id) {
  const t = state.templates.find((x) => String(x.id) === String(id));
  if (!t) return;
  $("templateSelect").value = t.id;
  $("tplId").value = t.id;
  $("tplName").value = t.name;
  $("tplSubject").value = t.subject;
  $("tplBody").value = t.body;
  if ($("tplBodyVisual")) {
    $("tplBodyVisual").innerHTML = /<[a-z][\s\S]*>/i.test(t.body || "")
      ? sanitizeHtml(t.body)
      : esc(t.body || "").replace(/\n/g, "<br>");
  }
}

$("templateSelect").addEventListener("change", (e) => selectTemplate(e.target.value));
$("newTemplateBtn").addEventListener("click", () => {
  $("tplId").value = "";
  $("templateSelect").value = "";
  $("tplName").value = "";
  $("tplSubject").value = "";
  $("tplBody").value = "";
  if ($("tplBodyVisual")) $("tplBodyVisual").innerHTML = "";
});

$("saveTemplateBtn").addEventListener("click", async () => {
  const id = $("tplId").value;
  const payload = {
    name: $("tplName").value.trim(),
    subject: $("tplSubject").value.trim(),
    body: $("tplBody").value.trim(),
  };
  try {
    if (id) {
      await api(`/api/templates/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } else {
      const res = await api("/api/templates", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      $("tplId").value = res.id;
    }
    toast("Modèle enregistré !", "success");
    loadTemplates();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("deleteTemplateBtn").addEventListener("click", async () => {
  const id = $("tplId").value;
  if (!id || !confirm("Supprimer ce modèle ?")) return;
  await api(`/api/templates/${id}`, { method: "DELETE" });
  $("newTemplateBtn").click();
  toast("Modèle supprimé", "success");
  loadTemplates();
});

function parseCustomCampaignEmails() {
  const raw = ($("campCustomEmails")?.value || "").trim();
  const out = [];
  const seen = new Set();
  if (raw) {
    raw.split(/[\s,;]+/).forEach((tok) => {
      const em = tok.trim().toLowerCase();
      if (em && /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(em) && !em.endsWith(".local") && !seen.has(em)) {
        seen.add(em);
        out.push(em);
      }
    });
  }
  if ($("campCustomCount")) $("campCustomCount").textContent = String(out.length);
  return out;
}

function updateCampaignSelectedCount() {
  const custom = parseCustomCampaignEmails();
  const total = state.campSelectedIds.size + custom.length;
  if ($("campSelectedCount")) $("campSelectedCount").textContent = String(total);
  return { custom, total };
}

function renderCampaignRecipients() {
  const box = $("campRecipientList");
  if (!box) return;
  const items = state.campRecipients || [];
  if ($("campEligibleCount")) $("campEligibleCount").textContent = String(items.length);
  if (!items.length) {
    box.innerHTML = '<div class="empty-cell">Aucune adresse email trouvée avec ces filtres.</div>';
    updateCampaignSelectedCount();
    return;
  }
  box.innerHTML = items.map((c) => {
    const idNum = Number(c.id);
    const checked = state.campSelectedIds.has(idNum) ? "checked" : "";
    const badge = c.email_type === "pro" ? '<span class="badge badge-pro" style="font-size:10px;padding:1px 6px;">Pro</span>' : '<span class="badge" style="font-size:10px;padding:1px 6px;">Perso</span>';
    return `
      <label style="display:flex;align-items:center;gap:8px;padding:6px 8px;border-bottom:1px solid #f1f5f9;cursor:pointer;">
        <input type="checkbox" class="camp-rec-cb" data-id="${idNum}" data-email="${esc(c.email)}" ${checked} />
        <div style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;">
          <div style="font-weight:600;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(c.full_name || c.email)} ${badge}</div>
          <div style="font-size:11.5px;color:#475569;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(c.email)}${c.company ? " · " + esc(c.company) : ""}</div>
        </div>
      </label>`;
  }).join("");

  box.querySelectorAll(".camp-rec-cb").forEach((cb) => {
    cb.addEventListener("change", () => {
      const idNum = Number(cb.dataset.id);
      const em = (cb.dataset.email || "").trim().toLowerCase();
      if (cb.checked) {
        state.campSelectedIds.add(idNum);
        if (em) state.campSelectedEmails.set(idNum, em);
      } else {
        state.campSelectedIds.delete(idNum);
        state.campSelectedEmails.delete(idNum);
      }
      updateCampaignSelectedCount();
    });
  });
  updateCampaignSelectedCount();
}

async function loadCampaignRecipients() {
  const box = $("campRecipientList");
  if (!box) return;
  const params = new URLSearchParams();
  if ($("campTag")?.value) params.set("tag", $("campTag").value);
  if ($("campStatus")?.value) params.set("status", $("campStatus").value);
  if ($("campType")?.value) params.set("email_type", $("campType").value);
  const q = ($("campRecipientSearch")?.value || "").trim();
  if (q) params.set("q", q);
  params.set("limit", "250");
  try {
    const data = await api(`/api/campaigns/recipients?${params.toString()}`);
    state.campRecipients = data.items || [];
    state.campRecipients.forEach((c) => {
      if (state.campSelectedIds.has(Number(c.id)) && c.email) {
        state.campSelectedEmails.set(Number(c.id), c.email.toLowerCase());
      }
    });
    renderCampaignRecipients();
  } catch (e) {
    box.innerHTML = `<div class="empty-cell">${esc(e.message)}</div>`;
  }
}

$("campTag")?.addEventListener("change", loadCampaignRecipients);
$("campStatus")?.addEventListener("change", loadCampaignRecipients);
$("campType")?.addEventListener("change", loadCampaignRecipients);
$("campRecipientSearch")?.addEventListener("input", () => {
  clearTimeout(window._campRecTimer);
  window._campRecTimer = setTimeout(loadCampaignRecipients, 200);
});
$("campCustomEmails")?.addEventListener("input", updateCampaignSelectedCount);

$("campSelectAllBtn")?.addEventListener("click", () => {
  (state.campRecipients || []).forEach((c) => {
    const idNum = Number(c.id);
    state.campSelectedIds.add(idNum);
    if (c.email) state.campSelectedEmails.set(idNum, c.email.toLowerCase());
  });
  renderCampaignRecipients();
});

$("campClearAllBtn")?.addEventListener("click", () => {
  state.campSelectedIds.clear();
  state.campSelectedEmails.clear();
  if ($("campCustomEmails")) $("campCustomEmails").value = "";
  renderCampaignRecipients();
});

$("bulkEmailSelectedBtn")?.addEventListener("click", () => {
  const ids = [...state.selectedContactIds];
  if (!ids.length) return toast("Sélectionnez d'abord des contacts.", "error");
  let added = 0;
  (state.contacts || []).forEach((c) => {
    const idNum = Number(c.id);
    const em = (c.email || "").trim().toLowerCase();
    if (state.selectedContactIds.has(idNum) && em && !em.endsWith(".local")) {
      state.campSelectedIds.add(idNum);
      state.campSelectedEmails.set(idNum, em);
      added++;
    }
  });
  if (!added) return toast("Aucun contact sélectionné n'a d'adresse email valide.", "error");
  switchTab("emailing");
  toast(`${added} adresse(s) email pré-sélectionnée(s) pour votre mailing !`, "success");
});

$("openMailtoBtn").addEventListener("click", async () => {
  const custom = parseCustomCampaignEmails();
  let emails = [];
  if (state.campSelectedIds.size > 0 || custom.length > 0) {
    const seen = new Set();
    state.campSelectedEmails.forEach((em) => { if (em && !seen.has(em)) { seen.add(em); emails.push(em); } });
    custom.forEach((em) => { if (em && !seen.has(em)) { seen.add(em); emails.push(em); } });
    emails = emails.slice(0, Number($("campMax").value || 50));
  } else {
    const params = new URLSearchParams();
    if ($("campTag").value) params.set("tag", $("campTag").value);
    if ($("campStatus").value) params.set("status", $("campStatus").value);
    if ($("campType").value) params.set("email_type", $("campType").value);
    const data = await api(`/api/contacts/emails?${params.toString()}`);
    emails = (data.emails || []).slice(0, Number($("campMax").value || 50));
  }
  if (!emails.length) return toast("Aucun contact éligible trouvé.", "error");
  const subj = encodeURIComponent($("tplSubject").value.trim());
  const body = encodeURIComponent($("tplBody").value.trim());
  window.location.href = `mailto:?bcc=${encodeURIComponent(emails.join(","))}&subject=${subj}&body=${body}`;
});

let _emailingFlyers = [];

function _updateCampFlyerPreview() {
  const fn = $("campFlyerSelect")?.value || "";
  const wrap = $("campFlyerPreviewWrap");
  if (!wrap) return;
  if (!fn) {
    wrap.classList.add("hidden");
    wrap.style.display = "none";
    return;
  }
  const meta = _emailingFlyers.find((x) => x.filename === fn);
  const url = meta ? meta.url : `/static/flyers/${fn}`;
  const isImg = meta ? meta.is_image : /\.(jpe?g|png|webp)$/i.test(fn);
  if ($("campFlyerName")) $("campFlyerName").textContent = meta ? `${meta.label} (${meta.size_kb} Ko)` : fn;
  const thumb = $("campFlyerThumb");
  if (thumb) {
    if (isImg) { thumb.src = url; thumb.style.display = "block"; }
    else { thumb.style.display = "none"; }
  }
  wrap.classList.remove("hidden");
  wrap.style.display = "flex";
}

async function loadEmailingFlyers(selectFilename = "") {
  const sel = $("campFlyerSelect");
  if (!sel) return;
  try {
    const data = await api("/api/emailing/flyers");
    _emailingFlyers = data.items || [];
    const cur = selectFilename || sel.value || "";
    sel.innerHTML =
      '<option value="">— Aucun flyer (email sobre sans pièce jointe) —</option>' +
      _emailingFlyers.map((f) => `<option value="${esc(f.filename)}">${f.is_image ? "🖼️" : "📄"} ${esc(f.label)} (${f.size_kb} Ko)</option>`).join("");
    if (cur && _emailingFlyers.some((x) => x.filename === cur)) sel.value = cur;
    _updateCampFlyerPreview();
  } catch (_) { }
}

$("campFlyerSelect")?.addEventListener("change", _updateCampFlyerPreview);
$("campFlyerClearBtn")?.addEventListener("click", () => {
  if ($("campFlyerSelect")) $("campFlyerSelect").value = "";
  _updateCampFlyerPreview();
});
$("campFlyerUploadBtn")?.addEventListener("click", () => $("campFlyerFile")?.click());
$("campFlyerFile")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/emailing/flyers/upload", {
      method: "POST",
      headers: { "X-CSRF-Token": state.csrfToken || "" },
      body: fd,
    });
    const d = await res.json();
    if (!res.ok || !d.ok) throw new Error(d.error || "Erreur d'import");
    toast(`Flyer « ${d.label} » importé et sélectionné !`, "success");
    await loadEmailingFlyers(d.filename);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    e.target.value = "";
  }
});

$("loadMsfPresentationBtn")?.addEventListener("click", async () => {
  if (!state.templates.length) {
    try { await loadTemplates(); } catch (_) { }
  }
  const tpl = state.templates.find((t) => /Présentation Officielle.*MSF GROUP/i.test(t.name || ""));
  if (!tpl) return toast("Modèle introuvable — actualisez la page.", "error");
  selectTemplate(tpl.id);
  toast("Modèle officiel MSF GROUP chargé ! Ajoutez un flyer si souhaité.", "success");
});

$("previewEmailBtn")?.addEventListener("click", () => {
  const subjRaw = ($("tplSubject")?.value || "").trim() || "(Sans objet)";
  const bodyRaw = ($("tplBody")?.value || "").trim();
  const sampleReplace = (s) => s
    .replace(/\{prenom\}|\{prénom\}/gi, "Jean")
    .replace(/\{nom\}/gi, "Dupont")
    .replace(/\{nom_complet\}/gi, "Jean Dupont")
    .replace(/\{entreprise\}/gi, "Votre Entreprise");
  const subj = sampleReplace(subjRaw);
  const bodyRendered = sampleReplace(bodyRaw);
  const isHtml = /<[a-z][\s\S]*>/i.test(bodyRendered);
  let htmlContent = isHtml ? sanitizeHtml(bodyRendered) : esc(bodyRendered).replace(/\n/g, "<br>");
  const flyerFn = $("campFlyerSelect")?.value || "";
  const inline = Boolean($("campFlyerInline")?.checked);
  if (flyerFn && inline && /\.(jpe?g|png|webp)$/i.test(flyerFn)) {
    htmlContent += `<div style="margin:20px auto 8px;max-width:560px;text-align:center;"><img src="/static/flyers/${encodeURIComponent(flyerFn)}" style="max-width:100%;height:auto;border-radius:10px;border:1px solid #e2e8f0;" /></div>`;
  }
  if ($("epSubject")) $("epSubject").textContent = subj;
  if ($("epFlyerStatus")) $("epFlyerStatus").textContent = flyerFn ? `${flyerFn}${inline ? " (pièce jointe + visuel)" : " (pièce jointe uniquement)"}` : "Aucune (email sobre)";
  const frame = $("emailPreviewFrame");
  if (frame) {
    const localPreviewHtml = htmlContent.replace(/https:\/\/web-production-c827d2f7\.up\.railway\.app\/static\//gi, "/static/");
    frame.srcdoc = `<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"/></head><body style="margin:0;padding:12px;font-family:Arial,sans-serif;background:#f8fafc;">${localPreviewHtml}</body></html>`;
  }
  $("emailPreviewModal")?.classList.remove("hidden");
});
$("closeEmailPreviewBtn")?.addEventListener("click", () => $("emailPreviewModal")?.classList.add("hidden"));

$("checkSpamBtn")?.addEventListener("click", async () => {
  const box = $("spamCheckResult");
  if (!box) return;
  box.classList.remove("hidden");
  box.innerHTML = "Analyse anti-spam en cours…";
  try {
    const r = await api("/api/emailing/spam-check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        subject: ($("tplSubject")?.value || "").trim(),
        body: ($("tplBody")?.value || "").trim(),
        flyer_filename: $("campFlyerSelect")?.value || "",
      }),
    });
    const color = r.level === "excellent" ? "#15803d" : (r.level === "warning" ? "#b45309" : "#b91c1c");
    const lbl = r.level === "excellent" ? "Excellent (Boîte de réception)" : (r.level === "warning" ? "À optimiser" : "Risque SPAM élevé");
    const rows = (r.checks || []).map((c) => {
      const ico = c.level === "critical" ? "🚨" : (c.level === "warn" ? "⚠️" : "✅");
      return `<div style="padding:6px 0;border-top:1px solid #e2e8f0;"><strong>${ico} ${esc(c.title)}</strong><div style="color:#475569;margin-top:2px;">${esc(c.detail)}</div>${c.fix ? `<div style="color:#02283d;font-weight:600;margin-top:2px;">→ ${esc(c.fix)}</div>` : ""}</div>`;
    }).join("");
    box.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;"><strong style="color:${color};font-size:14px;">Score Anti-Spam : ${r.score}/100</strong><span style="font-weight:700;color:${color};">${esc(lbl)}</span></div>${rows}`;
  } catch (e) {
    box.innerHTML = `<span style="color:#b91c1c;">${esc(e.message)}</span>`;
  }
});

$("sendCampaignBtn").addEventListener("click", async () => {
  const { custom, total } = updateCampaignSelectedCount();
  if (total === 0) {
    return toast("Cochez au moins une adresse email ou saisissez un email manuel avant d'envoyer.", "error");
  }
  const subj = $("tplSubject").value.trim();
  const body = $("tplBody").value.trim();
  if (!subj || !body) {
    return toast("Veuillez renseigner l'objet et le message.", "error");
  }
  const flyerFn = $("campFlyerSelect")?.value || "";
  const confirmMsg = flyerFn
    ? `Envoyer cet email avec le flyer « ${flyerFn} » à ${total} adresse(s) sélectionnée(s) ?`
    : `Envoyer cet email sobre (sans flyer) à ${total} adresse(s) sélectionnée(s) ?`;
  if (!confirm(confirmMsg)) return;
  $("sendCampaignBtn").disabled = true;
  $("sendCampaignBtn").textContent = "Envoi en cours…";
  try {
    const res = await api("/api/campaigns/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        subject: subj,
        body: body,
        tag: $("campTag").value,
        status: $("campStatus").value,
        email_type: $("campType").value,
        max_recipients: Number($("campMax").value || 50),
        selected_ids: [...state.campSelectedIds],
        custom_emails: custom,
        flyer_filename: flyerFn,
        embed_flyer_inline: Boolean($("campFlyerInline")?.checked),
      }),
    });
    toast(`Campagne envoyée : ${res.sent} email(s) envoyé(s)${res.flyer_attached ? " (avec flyer)" : ""}, ${res.errors.length} erreur(s).`, "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("sendCampaignBtn").disabled = false;
    $("sendCampaignBtn").textContent = "🚀 Envoyer la campagne (SMTP)";
  }
});

// ---------------- SEQUENCES, MULTI-SMTP, DELIVERABILITY & ANALYTICS ----------------

async function loadSequences() {
  try {
    const data = await api("/api/sequences");
    const items = data.items || [];
    const box = $("sequencesList");
    if (!items.length) {
      box.innerHTML = '<div class="empty-cell">Aucune séquence créée pour le moment.</div>';
      return;
    }
    box.innerHTML = items
      .map(
        (s) => `
        <div class="dup-group">
          <div class="dup-header">
            <div>
              <strong>${esc(s.name)}</strong>
              <span class="badge ${s.status === "active" ? "badge-st-client" : "badge-st-followup"}" style="margin-left:6px;">${s.status === "active" ? "Active" : "En pause"}</span>
              <span class="subtitle" style="margin-left:8px;">${s.steps.length} étape(s) · Délai ${s.delay_min_sec}-${s.delay_max_sec}s · Actifs: ${s.enrollments.active}, Terminés: ${s.enrollments.completed}, 💬 Réponses: ${s.enrollments.replied || 0}, ⚠️ Bounces: ${s.enrollments.bounced || 0}</span>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button class="btn btn-primary btn-sm seq-enroll-btn" data-id="${s.id}">+ Inscrire contacts</button>
              <button class="btn btn-secondary btn-sm seq-toggle-btn" data-id="${s.id}">${s.status === "active" ? "⏸ Pause" : "▶ Reprendre"}</button>
              <button class="icon-btn danger seq-del-btn" data-id="${s.id}">🗑</button>
            </div>
          </div>
          <div class="dup-list">
            ${s.steps.map((st) => `<div class="dup-item"><strong>Étape ${st.step_order} (J+${st.delay_days})</strong><span>${esc(st.subject)}</span></div>`).join("")}
          </div>
        </div>
      `
      )
      .join("");

    box.querySelectorAll(".seq-toggle-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/sequences/${btn.dataset.id}/toggle`, { method: "POST" });
        loadSequences();
      });
    });
    box.querySelectorAll(".seq-del-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Supprimer cette séquence ?")) return;
        await api(`/api/sequences/${btn.dataset.id}`, { method: "DELETE" });
        loadSequences();
      });
    });
    box.querySelectorAll(".seq-enroll-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const tag = prompt("Tag des contacts à inscrire (laisser vide = tous les contacts Pro non désinscrits) :", "") ?? "";
        const maxStr = prompt("Nombre maximum de contacts à inscrire :", "30");
        if (maxStr === null) return;
        const res = await api(`/api/sequences/${btn.dataset.id}/enroll`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            tag: tag.trim(),
            email_type: tag.trim() ? "" : "pro",
            max_count: Number(maxStr) || 30,
          }),
        });
        toast(`${res.enrolled} contact(s) inscrit(s) dans la séquence !`, "success");
        loadSequences();
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

$("createSequenceBtn").addEventListener("click", async () => {
  const name = $("seqName").value.trim();
  const s1Subj = $("seqStep1Subj").value.trim();
  const s1Body = $("seqStep1Body").value.trim();
  if (!name || !s1Subj || !s1Body) return toast("Nom, objet et message de l'étape 1 requis.", "error");
  const steps = [{ delay_days: 0, subject: s1Subj, body: s1Body }];
  const s2Subj = $("seqStep2Subj").value.trim();
  const s2Body = $("seqStep2Body").value.trim();
  if (s2Subj && s2Body) {
    steps.push({ delay_days: Number($("seqStep2Days").value || 3), subject: s2Subj, body: s2Body });
  }
  try {
    await api("/api/sequences", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        delay_min_sec: Number($("seqDelayMin").value || 20),
        delay_max_sec: Number($("seqDelayMax").value || 45),
        include_unsubscribe: $("seqIncludeUnsub").checked,
        steps,
      }),
    });
    $("seqName").value = "";
    $("seqStep1Subj").value = "";
    $("seqStep1Body").value = "";
    $("seqStep2Subj").value = "";
    $("seqStep2Body").value = "";
    toast("Séquence automatisée créée !", "success");
    loadSequences();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("refreshSequencesBtn").addEventListener("click", loadSequences);
$("runSequencesNowBtn").addEventListener("click", async () => {
  const res = await api("/api/sequences/run-now", { method: "POST" });
  toast(`Séquences exécutées : ${res.sent} envoyé(s), ${res.errors} erreur(s), ${res.completed} terminé(s).`, "success");
  loadSequences();
});

$("checkDelivBtn").addEventListener("click", async () => {
  const dom = $("delivDomainInput").value.trim();
  if (!dom) return toast("Saisissez un domaine ou email.", "error");
  $("checkDelivBtn").disabled = true;
  try {
    const res = await api("/api/emailing/deliverability", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain: dom }),
    });
    const box = $("delivResultBox");
    box.classList.remove("hidden");
    box.innerHTML =
      `<div><strong>Domaine : ${esc(res.domain)} — Score DNS : ${res.score}/100</strong></div>` +
      `<div style="margin-top:6px;">MX : ${res.mx.ok ? "✅ OK" : "❌ Absent"} · SPF : ${res.spf.ok ? "✅ OK" : "❌ Absent"} · DMARC : ${res.dmarc.ok ? "✅ OK" : "❌ Absent"}</div>` +
      `<ul style="margin:6px 0 0 18px;padding:0;">${res.advice.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>`;
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("checkDelivBtn").disabled = false;
  }
});

async function loadMultiSmtp() {
  const data = await api("/api/smtp-accounts");
  const tbody = $("multiSmtpTbody");
  if (!data.items.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucune boîte SMTP ajoutée à la rotation.</td></tr>';
    return;
  }
  tbody.innerHTML = data.items
    .map(
      (a) => `
      <tr>
        <td><strong>${esc(a.label)}</strong></td>
        <td>${esc(a.host)}:${a.port}</td>
        <td>${esc(a.username)}</td>
        <td>${a.sent_today}</td>
        <td>${a.daily_limit}</td>
        <td class="col-actions"><button class="icon-btn danger del-msmtp-btn" data-id="${a.id}">🗑</button></td>
      </tr>
    `
    )
    .join("");
  tbody.querySelectorAll(".del-msmtp-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/smtp-accounts/${btn.dataset.id}`, { method: "DELETE" });
      loadMultiSmtp();
    });
  });
}

$("addMultiSmtpBtn").addEventListener("click", async () => {
  try {
    await api("/api/smtp-accounts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        label: $("mSmtpLabel").value.trim(),
        host: $("mSmtpHost").value.trim(),
        port: 587,
        username: $("mSmtpUser").value.trim(),
        password: $("mSmtpPass").value,
        from_name: $("mSmtpFrom").value.trim(),
        daily_limit: Number($("mSmtpLimit").value || 100),
      }),
    });
    $("mSmtpPass").value = "";
    toast("Boîte SMTP ajoutée à la rotation !", "success");
    loadMultiSmtp();
  } catch (e) {
    toast(e.message, "error");
  }
});

async function loadEmailLogs() {
  const data = await api("/api/emailing/logs");
  $("emStatSent").textContent = data.summary.sent;
  $("emStatOpened").textContent = data.summary.opened;
  $("emStatRate").textContent = `${data.summary.open_rate}%`;
  $("emStatFailed").textContent = data.summary.failed;
  const tbody = $("emailLogsTbody");
  if (!data.items.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucun envoi enregistré pour le moment.</td></tr>';
    return;
  }
  tbody.innerHTML = data.items
    .map(
      (l) => `
      <tr>
        <td>${esc(l.sent_at.replace("T", " "))}</td>
        <td>${esc(l.email)}</td>
        <td>${esc(l.subject)}</td>
        <td><span class="badge ${l.status === "sent" ? "badge-st-client" : "badge-st-unsubscribed"}">${esc(l.status)}</span></td>
        <td>${l.opened_count > 0 ? `<span class="badge badge-st-contacted">👁 ${l.opened_count}</span>` : "—"}</td>
      </tr>
    `
    )
    .join("");
}
$("refreshEmailLogsBtn").addEventListener("click", loadEmailLogs);

// ---------------- CRM: KANBAN, TASKS, SEGMENTS & 360 PROFILE ----------------

$("saveSegmentBtn").addEventListener("click", async () => {
  const name = prompt("Nom du segment dynamique à sauvegarder :");
  if (!name || !name.trim()) return;
  const filters = {};
  if ($("searchInput").value.trim()) filters.q = $("searchInput").value.trim();
  if ($("filterStatus").value) filters.status = $("filterStatus").value;
  if ($("filterEmailType").value) filters.email_type = $("filterEmailType").value;
  if ($("filterMx").value) filters.mx_status = $("filterMx").value;
  if ($("filterSource").value) filters.source_type = $("filterSource").value;
  if ($("filterTag").value) filters.tag = $("filterTag").value;
  if ($("filterDomain").value) filters.domain = $("filterDomain").value;
  if ($("filterCountry").value) filters.country = $("filterCountry").value;
  if (Number($("filterMinScore").value) > 0) filters.min_score = Number($("filterMinScore").value);
  if (nlHasPhone) filters.has_phone = true;

  await api("/api/crm/segments", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: name.trim(), filters }),
  });
  toast(`Segment "${name.trim()}" sauvegardé !`, "success");
});

async function loadKanban() {
  const params = new URLSearchParams();
  if ($("kanbanSearch").value.trim()) params.set("q", $("kanbanSearch").value.trim());
  if (Number($("kanbanMinScore").value) > 0) params.set("min_score", $("kanbanMinScore").value);

  try {
    const data = await api(`/api/crm/pipeline?${params.toString()}`);
    const cur = data.currency || "FCFA";
    const fmtMoney = (v) => `${Number(v || 0).toLocaleString("fr-FR")} ${cur}`;
    if ($("kanbanTotalValue")) $("kanbanTotalValue").textContent = fmtMoney(data.pipeline_value_total);
    if ($("kanbanWonValue")) $("kanbanWonValue").textContent = fmtMoney(data.columns?.client?.value_total || 0);
    if ($("kanbanActiveValue")) {
      const act = (data.columns?.contacted?.value_total || 0) + (data.columns?.followup?.value_total || 0);
      $("kanbanActiveValue").textContent = fmtMoney(act);
    }
    ["new", "contacted", "followup", "client"].forEach((stage) => {
      const colData = data.columns[stage] || { items: [], total: 0, value_total: 0 };
      $(`kCount-${stage}`).textContent = colData.total;
      if ($(`kVal-${stage}`)) $(`kVal-${stage}`).textContent = fmtMoney(colData.value_total);
      const box = $(`kCol-${stage}`);
      if (!colData.items.length) {
        box.innerHTML = '<div class="empty-cell" style="padding:18px 8px!important;font-size:12px;">Glissez un contact ici</div>';
        return;
      }
      box.innerHTML = colData.items
        .map((c) => {
          const updatedAt = c.updated_at ? new Date(c.updated_at) : null;
          const staleDays = updatedAt && !Number.isNaN(updatedAt.getTime())
            ? Math.floor((Date.now() - updatedAt.getTime()) / 86400000)
            : 0;
          const staleBadge = stage !== "client" && staleDays >= 7
            ? `<span class="badge badge-st-followup" style="font-size:10.5px;">⏳ ${staleDays}j sans suivi</span>`
            : "";
          return `
          <div class="kanban-card" draggable="true" data-cid="${c.id}">
            <div class="kanban-card-title">${esc(c.full_name || "Sans nom")}</div>
            <div class="kanban-card-email">${esc(c.email)}</div>
            <div class="kanban-card-meta">
              <span>${esc(c.company || c.country || "—")}</span>
              ${scoreBadge(c.lead_score)}
            </div>
            ${c.assigned_to ? `<div class="subtitle" style="font-size:11px;margin-top:4px;">👤 ${esc(c.assigned_to)}</div>` : ""}
            <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:4px;">
              ${Number(c.deal_value) > 0 ? `<span class="kanban-deal-pill">💰 ${fmtMoney(c.deal_value)}</span>` : ""}
              ${staleBadge}
            </div>
          </div>
        `;
        })
        .join("");

      box.querySelectorAll(".kanban-card").forEach((card) => {
        card.addEventListener("dragstart", (e) => {
          e.dataTransfer.setData("text/plain", card.dataset.cid);
        });
        card.addEventListener("click", () => openProfileModal(Number(card.dataset.cid)));
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

document.querySelectorAll(".kanban-col").forEach((col) => {
  col.addEventListener("dragover", (e) => { e.preventDefault(); col.classList.add("dragover"); });
  col.addEventListener("dragleave", () => col.classList.remove("dragover"));
  col.addEventListener("drop", async (e) => {
    e.preventDefault();
    col.classList.remove("dragover");
    const cid = Number(e.dataTransfer.getData("text/plain"));
    const stage = col.dataset.stage;
    if (!cid || !stage) return;
    try {
      await api("/api/crm/pipeline/move", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ contact_id: cid, status: stage }),
      });
      toast("Contact déplacé dans le pipeline !", "success");
      loadKanban();
      refreshAll();
    } catch (err) {
      toast(err.message, "error");
    }
  });
});

$("kanbanApplyBtn").addEventListener("click", loadKanban);
$("kanbanSearch").addEventListener("keydown", (e) => { if (e.key === "Enter") loadKanban(); });
$("refreshCrmBtn").addEventListener("click", () => { loadKanban(); loadTasks(); loadSegments(); });

async function loadTasks() {
  try {
    const data = await api("/api/crm/tasks");
    const tbody = $("tasksTbody");
    const today = new Date().toISOString().slice(0, 10);
    if (!data.items.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucun rappel planifié. Ouvrez une fiche 360° (👁) pour en créer un.</td></tr>';
      return;
    }
    tbody.innerHTML = data.items
      .map((t) => {
        const overdue = !t.done && t.due_date < today;
        const isToday = !t.done && t.due_date === today;
        const dateBadge = overdue
          ? `<span class="badge badge-st-unsubscribed">En retard (${esc(t.due_date)})</span>`
          : isToday
            ? `<span class="badge badge-st-followup">Aujourd'hui</span>`
            : `<span class="badge badge-manual">${esc(t.due_date)}</span>`;
        return `
          <tr style="${t.done ? "opacity:0.55;text-decoration:line-through;" : ""}">
            <td class="col-check"><input type="checkbox" class="task-toggle" data-id="${t.id}" ${t.done ? "checked" : ""} /></td>
            <td><strong>${esc(t.title)}</strong></td>
            <td><a href="#" class="email-link task-open-prof" data-cid="${t.contact_id}">${esc(t.contact_name || t.contact_email || "Contact")}</a></td>
            <td>${dateBadge}</td>
            <td class="col-actions"><button class="icon-btn danger task-del" data-id="${t.id}">🗑</button></td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll(".task-toggle").forEach((cb) => {
      cb.addEventListener("change", async () => {
        await api(`/api/crm/tasks/${cb.dataset.id}/toggle`, { method: "POST" });
        loadTasks();
      });
    });
    tbody.querySelectorAll(".task-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/crm/tasks/${btn.dataset.id}`, { method: "DELETE" });
        loadTasks();
      });
    });
    tbody.querySelectorAll(".task-open-prof").forEach((a) => {
      a.addEventListener("click", (e) => { e.preventDefault(); openProfileModal(Number(a.dataset.cid)); });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

async function loadSegments() {
  try {
    const data = await api("/api/crm/segments");
    const grid = $("segmentsGrid");
    if (!data.items.length) {
      grid.innerHTML = '<div class="empty-cell">Aucun segment dynamique.</div>';
      return;
    }
    grid.innerHTML = data.items
      .map(
        (s) => `
        <div class="segment-card">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
            <strong>${esc(s.name)}</strong>
            <button class="icon-btn danger seg-del-btn" data-id="${s.id}">🗑</button>
          </div>
          <div style="font-size:28px;font-weight:700;color:var(--primary);">${s.count} <span style="font-size:13px;font-weight:500;color:var(--muted);">contact(s)</span></div>
          <div style="display:flex;gap:8px;">
            <button class="btn btn-primary btn-sm seg-open-btn" data-idx="${s.id}">Voir les contacts →</button>
          </div>
        </div>
      `
      )
      .join("");

    grid.querySelectorAll(".seg-del-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/crm/segments/${btn.dataset.id}`, { method: "DELETE" });
        loadSegments();
      });
    });
    grid.querySelectorAll(".seg-open-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const seg = data.items.find((x) => String(x.id) === btn.dataset.idx);
        if (!seg) return;
        const f = seg.filters || {};
        ["searchInput", "filterCountry", "filterStatus", "filterEmailType", "filterMx", "filterSource", "filterTag", "filterDomain"].forEach((id) => ($(id).value = ""));
        $("filterMinScore").value = "0";
        nlHasPhone = Boolean(f.has_phone);
        if (f.q) $("searchInput").value = f.q;
        if (f.status) $("filterStatus").value = f.status;
        if (f.email_type) $("filterEmailType").value = f.email_type;
        if (f.mx_status) $("filterMx").value = f.mx_status;
        if (f.source_type) $("filterSource").value = f.source_type;
        if (f.tag) $("filterTag").value = f.tag;
        if (f.domain) $("filterDomain").value = f.domain;
        if (f.country) $("filterCountry").value = f.country;
        if (f.min_score) $("filterMinScore").value = String(f.min_score >= 70 ? 70 : f.min_score >= 50 ? 50 : 30);
        state.page = 1;
        switchTab("contacts");
        loadContacts();
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

// 360 Contact Profile Modal
$("closeProfileBtn").addEventListener("click", () => $("profileModal").classList.add("hidden"));

let _currentProfileTimeline = [];
function renderProfileTimeline(channelFilter = "all") {
  const box = $("profTimeline");
  if (!box) return;
  const filtered = channelFilter === "all"
    ? _currentProfileTimeline
    : _currentProfileTimeline.filter((x) => (x.channel || "notes") === channelFilter);
  box.innerHTML = filtered.length
    ? filtered.map((i) => `<div class="timeline-item">${i.html}</div>`).join("")
    : '<div class="empty-cell">Aucune activité enregistrée dans cette catégorie.</div>';
}

document.querySelectorAll("#profTimelineFilters .attio-tl-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#profTimelineFilters .attio-tl-tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    renderProfileTimeline(btn.dataset.ch || "all");
  });
});

$("profAiBriefBtn")?.addEventListener("click", async () => {
  const cid = Number($("profContactId")?.value || 0);
  const box = $("profAiBriefBox");
  if (!cid || !box) return;
  box.classList.remove("hidden");
  box.innerHTML = '<div class="subtitle">Génération du brief IA Attio…</div>';
  try {
    const res = await api(`/api/attio/contacts/${cid}/brief`);
    const nba = res.next_best_action || {};
    box.innerHTML = `
      <div style="font-weight:700;font-size:13.5px;margin-bottom:6px;">✨ ${esc(res.headline || "")}</div>
      <ul style="margin:0 0 8px 18px;font-size:12.5px;color:#334155;">
        ${(res.highlights || []).map((h) => `<li>${esc(h)}</li>`).join("")}
      </ul>
      <div style="background:#fff;border:1px solid #cbd5e1;border-radius:8px;padding:8px 10px;">
        <div style="font-size:12px;font-weight:700;color:#1d4ed8;">🎯 ${esc(nba.title || "Prochaine action")} · ${esc((nba.channel || "").toUpperCase())}</div>
        <div class="subtitle" style="font-size:11.5px;margin:2px 0 6px;">${esc(nba.reason || "")}</div>
        <div style="font-size:12px;color:#0f172a;white-space:pre-line;">${esc(nba.draft_message || "")}</div>
        <button type="button" class="btn btn-secondary btn-sm" id="copyNbaMsgBtn" style="margin-top:6px;">📋 Copier le message</button>
      </div>`;
    $("copyNbaMsgBtn")?.addEventListener("click", () => {
      navigator.clipboard.writeText(nba.draft_message || "");
      toast("Message suggéré copié !", "success");
    });
  } catch (err) {
    box.innerHTML = `<div class="subtitle" style="color:#dc2626;">${esc(err.message)}</div>`;
  }
});

async function openProfileModal(cid) {
  try {
    const data = await api(`/api/contacts/${cid}/profile`);
    const c = data.contact;
    const cs = data.connection_strength || {};
    const m = data.metrics || {};
    const directEmail = getContactDirectEmail(c);
    const extraPhones = getContactExtraPhones(c);
    $("profContactId").value = c.id;
    $("profName").textContent = c.full_name || directEmail || c.phone || c.email;
    $("profSub").textContent = [directEmail, c.company, c.country, c.phone].filter(Boolean).join(" · ");
    $("profTaskDate").value = new Date(Date.now() + 86400000 * 2).toISOString().slice(0, 10);
    if ($("profAiBriefBox")) { $("profAiBriefBox").classList.add("hidden"); $("profAiBriefBox").innerHTML = ""; }

    const hero = $("attioProfileHero");
    if (hero) {
      hero.classList.remove("hidden");
      const spentTxt = `${Number(m.total_spent || cs.total_spent || 0).toLocaleString("fr-FR")} FCFA`;
      const lastTxt = cs.last_interaction_at ? String(cs.last_interaction_at).slice(0, 10) : "Aucun";
      hero.innerHTML = `
        <div><div class="attio-360-kpi-lbl">Force de relation</div><div class="attio-360-kpi-val">${strengthBadgeHtml(cs)} <span class="subtitle" style="font-size:11.5px;">(${Number(cs.score || 0)}/100)</span></div></div>
        <div><div class="attio-360-kpi-lbl">Référent le plus proche</div><div class="attio-360-kpi-val">${esc(cs.strongest_rep || c.assigned_to || "Équipe")}</div></div>
        <div><div class="attio-360-kpi-lbl">CA / Paiements cumulés</div><div class="attio-360-kpi-val">${esc(spentTxt)}</div></div>
        <div><div class="attio-360-kpi-lbl">Dernier échange</div><div class="attio-360-kpi-val">${esc(lastTxt)}</div></div>`;
    }

    const extraPhonesHtml = extraPhones
      .map(
        (ph, idx) =>
          ` <span class="badge badge-manual" style="display:inline-flex;align-items:center;gap:4px;">` +
          `Ligne ${idx + 2}: ${esc(formatPhonePretty(ph))} ` +
          `<button type="button" class="icon-btn prof-extra-call" data-phone="${esc(ph)}" title="Appeler ${esc(ph)}" style="padding:0 3px;font-size:12px;">📞</button>` +
          `<button type="button" class="icon-btn prof-extra-wa" data-phone="${esc(ph)}" title="WhatsApp ${esc(ph)}" style="padding:0 3px;font-size:12px;">💬</button>` +
          `</span>`
      )
      .join("");

    $("profMetaBar").innerHTML =
      `${scoreBadge(c.lead_score)} ${emailTypeBadge(c.email_type)} ${mxBadge(c.mx_status)} ${statusBadge(c.status)} ${strengthBadgeHtml(cs)}` +
      (c.phone ? ` <button class="btn btn-primary btn-sm" id="profCallBtn" title="Appeler ${esc(c.phone)}">📞 Appeler</button>` : "") +
      (c.phone ? ` <button class="btn btn-secondary btn-sm" id="profWaBtn" title="Ouvrir WhatsApp interne">💬 WhatsApp</button>` : "") +
      (directEmail ? ` <button class="btn btn-secondary btn-sm" id="profEmailBtn" title="Envoyer un email direct à ${esc(directEmail)}">✉️ Email</button>` : "") +
      extraPhonesHtml +
      (c.website ? ` <a href="${esc(safeUrl(c.website))}" target="_blank" rel="noopener noreferrer" class="badge badge-manual">🌐 ${esc(c.website)}</a>` : "") +
      (c.industry ? ` <span class="badge badge-tag">${esc(c.industry)}</span>` : "");

    const profCallBtn = $("profCallBtn");
    if (profCallBtn) {
      profCallBtn.addEventListener("click", () => callContact(c, { refreshProfile: true }));
    }
    const profWaBtn = $("profWaBtn");
    if (profWaBtn) {
      profWaBtn.addEventListener("click", () => {
        $("profileModal").classList.add("hidden");
        openWhatsAppForContact(c);
      });
    }
    const profEmailBtn = $("profEmailBtn");
    if (profEmailBtn) {
      profEmailBtn.addEventListener("click", () => {
        openDirectEmailModal({
          email: directEmail,
          name: c.full_name || "",
          contactId: c.id,
          contact: { ...c, email: directEmail },
        });
      });
    }
    $("profMetaBar").querySelectorAll(".prof-extra-call").forEach((b) => {
      b.addEventListener("click", () => callContact({ ...c, phone: b.dataset.phone }, { refreshProfile: true }));
    });
    $("profMetaBar").querySelectorAll(".prof-extra-wa").forEach((b) => {
      b.addEventListener("click", () => {
        $("profileModal").classList.add("hidden");
        openWhatsAppForContact({ ...c, phone: b.dataset.phone });
      });
    });

    const unified = Array.isArray(data.unified_timeline) ? data.unified_timeline : [];
    const items = [];
    if (unified.length) {
      unified.forEach((u) => {
        items.push({
          date: u.at || "",
          channel: u.channel || "notes",
          html: `<span>${esc(u.icon || "📌")} <strong>${esc(u.title || "")}</strong> — ${esc(u.detail || "")}</span><span class="subtitle">${esc(String(u.at || "").replace("T", " ").slice(0, 16))}</span>`,
        });
      });
    } else {
      (data.tasks || []).forEach((t) => {
        items.push({
          date: t.created_at,
          channel: "notes",
          html: `<span>⏰ <strong>Rappel (${esc(t.due_date)}) :</strong> ${esc(t.title)} ${t.done ? "✅" : ""}</span><span class="subtitle">${esc(t.created_at.slice(0, 10))}</span>`,
        });
      });
      (data.activities || []).forEach((a) => {
        const icon = a.kind === "call" ? "📞" : a.kind === "meeting" ? "🤝" : a.kind === "status_change" ? "📌" : "📝";
        items.push({
          date: a.created_at,
          channel: "notes",
          html: `<span>${icon} ${esc(a.content)}</span><span class="subtitle">${esc(a.created_at.replace("T", " "))}</span>`,
        });
      });
      (data.emails || []).forEach((em) => {
        items.push({
          date: em.sent_at,
          channel: "emails",
          html: `<span>✉️ <strong>Email :</strong> ${esc(em.subject)} ${em.opened_count > 0 ? `(👁 ${em.opened_count})` : ""}</span><span class="subtitle">${esc(em.sent_at.replace("T", " "))}</span>`,
        });
      });
      items.sort((a, b) => (b.date || "").localeCompare(a.date || ""));
    }
    _currentProfileTimeline = items;
    document.querySelectorAll("#profTimelineFilters .attio-tl-tab").forEach((b) => b.classList.toggle("active", b.dataset.ch === "all"));
    renderProfileTimeline("all");

    $("profileModal").classList.remove("hidden");
  } catch (e) {
    toast(e.message, "error");
  }
}

$("profAddActBtn").addEventListener("click", async () => {
  const cid = Number($("profContactId").value);
  const content = $("profActText").value.trim();
  if (!content) return;
  await api(`/api/contacts/${cid}/activities`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind: $("profActKind").value, content }),
  });
  $("profActText").value = "";
  toast("Activité ajoutée", "success");
  openProfileModal(cid);
});

$("profAddTaskBtn").addEventListener("click", async () => {
  const cid = Number($("profContactId").value);
  const title = $("profTaskTitle").value.trim();
  if (!title) return;
  await api("/api/crm/tasks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ contact_id: cid, title, due_date: $("profTaskDate").value }),
  });
  $("profTaskTitle").value = "";
  toast("Rappel de relance créé !", "success");
  openProfileModal(cid);
  loadTasks();
});

// ---------------- HISTORY ----------------

async function loadHistory() {
  try {
    const data = await api("/api/imports");
    const tbody = $("historyTbody");
    if (!data.items.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">Aucun import enregistré pour le moment.</td></tr>';
      return;
    }
    tbody.innerHTML = data.items
      .map(
        (h) => `
        <tr>
          <td>${esc(h.imported_at.replace("T", " "))}</td>
          <td>${sourceBadge(h.source_type)}</td>
          <td><strong>${esc(h.source_name)}</strong></td>
          <td>${h.total_found}</td>
          <td style="color:#15803d;font-weight:600">+${h.inserted}</td>
          <td style="color:#4f46e5;font-weight:600">${h.updated}</td>
          <td>${h.skipped}</td>
        </tr>
      `
      )
      .join("");
  } catch (e) {
    toast(e.message, "error");
  }
}
$("refreshHistoryBtn").addEventListener("click", loadHistory);

// ---------------- PACK CONVERSION: WHATSAPP, TRACKED LINKS & LEAD FORMS ----------------

let waTemplatesCache = [];

function isPersonalizedTemplateName(name) {
  return /^\[Enqu[êe]te\]\s*\d+\s*[-–—]/i.test(String(name || "").trim());
}

function normalizeTemplateTokens(str) {
  return String(str || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .split(/\s+/)
    .filter((tok) => tok.length >= 2);
}

function findPersonalizedTemplate(templates, contact) {
  if (!Array.isArray(templates) || !contact || contact.status === "unsubscribed") {
    return null;
  }
  if (typeof contact.tags === "string" && !/\benqu[êe]t?te\b/i.test(contact.tags)) {
    return null;
  }
  const contactNameTokens = new Set();
  [contact.full_name, contact.first_name, contact.last_name, contact.display_name].forEach((val) => {
    normalizeTemplateTokens(val).forEach((tok) => contactNameTokens.add(tok));
  });
  if (!contactNameTokens.size) return null;

  const contactAllTokens = new Set(contactNameTokens);
  normalizeTemplateTokens(contact.company).forEach((tok) => contactAllTokens.add(tok));

  let best = null;
  let bestScore = 0;

  for (const t of templates) {
    if (!isPersonalizedTemplateName(t.name)) continue;
    const rawLabel = t.name.replace(/^\[Enqu[êe]te\]\s*\d+\s*[-–—]\s*/i, "").trim();
    const primaryLabel = rawLabel.replace(/\([^)]*\)/g, " ").trim();
    const parenMatch = rawLabel.match(/\(([^)]+)\)/);
    const parenTokens = parenMatch ? normalizeTemplateTokens(parenMatch[1]) : [];
    const primaryTokens = normalizeTemplateTokens(primaryLabel);
    if (!primaryTokens.length) continue;

    let matched = false;
    let parenMatched = false;
    if (primaryTokens.length === 1) {
      parenMatched = parenTokens.length > 0 && parenTokens.every((tok) => contactAllTokens.has(tok));
      matched =
        contactNameTokens.has(primaryTokens[0]) &&
        (contactNameTokens.size === 1 || parenMatched);
    } else {
      matched = primaryTokens.every((tok) => contactNameTokens.has(tok));
      if (matched && parenTokens.length > 0) {
        parenMatched = parenTokens.every((tok) => contactAllTokens.has(tok));
      }
    }

    if (matched) {
      const score = primaryTokens.length + (parenMatched ? 1 : 0);
      if (score > bestScore) {
        best = t;
        bestScore = score;
      }
    }
  }
  return best;
}

function getDefaultGenericTemplate(templates) {
  return (templates || []).find((t) => !isPersonalizedTemplateName(t.name)) || null;
}

function renderWaMessage(tpl, contact) {
  const first = contact.first_name || (contact.full_name || "").split(" ")[0] || "";
  return (tpl || "")
    .replace(/\{prenom\}|\{prénom\}/gi, first)
    .replace(/\{nom\}/gi, contact.last_name || "")
    .replace(/\{entreprise\}/gi, contact.company || "votre entreprise");
}

function cleanWaPhone(phone) {
  const raw = String(phone || "").trim();
  if (!raw) return "";
  const parts = raw.split(/[\/,;|\\\r\n]+/).map((s) => s.trim()).filter(Boolean);
  let chosen = parts[0] || raw;
  if (parts.length > 1) {
    const valid = parts.find((p) => p.replace(/\D+/g, "").length >= 7);
    if (valid) chosen = valid;
  }
  let d = chosen.replace(/\D+/g, "");
  if (d.startsWith("00")) d = d.slice(2);
  if (d.length === 8 && ["2", "7", "9"].includes(d[0])) {
    d = `228${d}`;
  }
  return d;
}

function cleanTelPhone(phone) {
  const raw = String(phone || "").trim();
  const hasPlus = raw.startsWith("+");
  const digits = raw.replace(/\D+/g, "");
  if (!digits) return "";
  return hasPlus ? `+${digits}` : digits;
}

async function callContact(contact, opts = {}) {
  const tel = cleanTelPhone(contact.phone);
  if (!tel) return toast("Numéro de téléphone invalide.", "error");
  const link = document.createElement("a");
  link.href = `tel:${tel}`;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  try {
    await api("/api/call/log", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ contact_id: contact.id, phone: tel }),
    });
    toast(`Appel lancé & enregistré pour ${contact.full_name || contact.email} (${tel})`, "success");
    refreshAll();
    if (opts.refreshProfile) openProfileModal(contact.id);
  } catch { }
}

// ---------------- INTERNAL WHATSAPP INBOX (QR BRIDGE) ----------------
let waActiveChat = null;
let waPollTimer = null;
let waStatusRetryTimer = null;
let waPollingActive = false;
let waLastState = "offline";
let waConnectMode = "qr";
let waManualPhoneOpen = false;

function setWaConnectMode(mode) {
  waConnectMode = mode === "phone" ? "phone" : "qr";
  const qrPane = $("waQrPane");
  const phonePane = $("waPhonePairPane");
  const qrBtn = $("waModeQrBtn");
  const phoneBtn = $("waModePhoneBtn");
  qrPane?.classList.toggle("hidden", waConnectMode !== "qr");
  phonePane?.classList.toggle("hidden", waConnectMode !== "phone");
  if (qrBtn) {
    qrBtn.classList.toggle("btn-primary", waConnectMode === "qr");
    qrBtn.classList.toggle("btn-secondary", waConnectMode !== "qr");
  }
  if (phoneBtn) {
    phoneBtn.classList.toggle("btn-primary", waConnectMode === "phone");
    phoneBtn.classList.toggle("btn-secondary", waConnectMode !== "phone");
  }
}
let waConversationsCache = [];

function stopWaPolling() {
  waPollingActive = false;
  if (waPollTimer) {
    clearTimeout(waPollTimer);
    waPollTimer = null;
  }
  if (waStatusRetryTimer) {
    clearTimeout(waStatusRetryTimer);
    waStatusRetryTimer = null;
  }
}

function initWaInbox() {
  stopWaPolling();
  waPollingActive = true;
  const tick = async () => {
    if (!waPollingActive) return;
    if (!document.hidden) {
      await Promise.allSettled([
        refreshWaStatus(true),
        loadWaConversations(true),
        waActiveChat ? loadWaMessages(waActiveChat, true) : Promise.resolve(),
      ]);
    }
    if (waPollingActive) {
      waPollTimer = setTimeout(tick, 4500);
    }
  };
  tick();
}

async function refreshWaStatus(silent = false) {
  if (waStatusRetryTimer) {
    clearTimeout(waStatusRetryTimer);
    waStatusRetryTimer = null;
  }
  try {
    const st = await api("/api/wa/status");
    waLastState = st.state || "offline";
    const pill = $("waStatusPill");
    const meta = $("waStatusMeta");
    const qrCard = $("waQrCard");
    const qrImg = $("waQrImg");
    const connectBtn = $("waConnectBtn");
    const pairPhoneBtn = $("waPairPhoneBtn");
    const syncBtn = $("waSyncBtn");
    const logoutBtn = $("waLogoutBtn");
    const resetQrBtn = $("waResetQrBtn");
    const pairCodeBox = $("waPairCodeBox");
    const pairCodeDisplay = $("waPairCodeDisplay");
    const pairPhoneDisplay = $("waPairPhoneDisplay");
    if (!pill) return;

    const canManageSession = Boolean(state.isAdmin);
    const dbCounts = st.db_counts || { contacts: 0, messages: 0 };
    if (st.state === "connected") {
      waManualPhoneOpen = false;
      pill.className = "wa-status-pill connected";
      pill.textContent = `🟢 Connecté ${st.me?.phone || ""} · Permanent`;
      meta.textContent = `${st.me?.name ? st.me.name + " · " : ""}${dbCounts.contacts} contact(s) WA · ${dbCounts.messages} message(s)`;
      qrCard.classList.add("hidden");
      pairCodeBox?.classList.add("hidden");
      connectBtn.classList.add("hidden");
      pairPhoneBtn?.classList.add("hidden");
      syncBtn.classList.remove("hidden");
      logoutBtn?.classList.toggle("hidden", !canManageSession);
      resetQrBtn?.classList.toggle("hidden", !canManageSession);
    } else if (st.state === "pairing" || st.pairingCode) {
      pill.className = "wa-status-pill qr";
      pill.textContent = "🟡 Code d'appairage prêt";
      meta.textContent = `En attente de validation sur ${st.pairingPhone || "le téléphone"}…`;
      if (st.qr) qrImg.src = st.qr;
      if (pairCodeDisplay) pairCodeDisplay.textContent = st.pairingCode || "----";
      if (pairPhoneDisplay) pairPhoneDisplay.textContent = st.pairingPhone || "";
      pairCodeBox?.classList.remove("hidden");
      qrCard.classList.remove("hidden");
      setWaConnectMode("phone");
      connectBtn.classList.add("hidden");
      pairPhoneBtn?.classList.add("hidden");
      syncBtn.classList.add("hidden");
      logoutBtn?.classList.add("hidden");
      resetQrBtn?.classList.add("hidden");
      if (!waPollingActive) {
        waStatusRetryTimer = setTimeout(() => refreshWaStatus(true), 3000);
      }
    } else if (st.state === "qr" && st.qr) {
      pill.className = "wa-status-pill qr";
      pill.textContent = waManualPhoneOpen ? "🟡 Saisissez le numéro du collaborateur" : "🟡 Scannez le QR Code";
      meta.textContent = "En attente de validation depuis votre téléphone…";
      qrImg.src = st.qr;
      qrCard.classList.remove("hidden");
      setWaConnectMode(waManualPhoneOpen ? "phone" : "qr");
      connectBtn.classList.add("hidden");
      pairPhoneBtn?.classList.add("hidden");
      syncBtn.classList.add("hidden");
      logoutBtn?.classList.add("hidden");
      resetQrBtn?.classList.add("hidden");
    } else if (st.state === "connecting" || (st.hasSavedSession && !st.manualLogout)) {
      pill.className = "wa-status-pill qr";
      pill.textContent = "🔄 Reconnexion automatique…";
      meta.textContent = st.lastError || "Session WhatsApp enregistrée — reconnexion en cours…";
      qrCard.classList.toggle("hidden", !waManualPhoneOpen);
      if (waManualPhoneOpen) setWaConnectMode("phone");
      connectBtn.classList.add("hidden");
      pairPhoneBtn?.classList.add("hidden");
      syncBtn.classList.add("hidden");
      logoutBtn?.classList.add("hidden");
      resetQrBtn?.classList.toggle("hidden", !canManageSession);
      if (!waPollingActive) {
        waStatusRetryTimer = setTimeout(() => refreshWaStatus(true), 3500);
      }
    } else {
      pill.className = "wa-status-pill offline";
      pill.textContent = "⚪ Non connecté";
      meta.textContent = st.lastError || st.error || `${dbCounts.contacts} contact(s) WA · ${dbCounts.messages} message(s) en archive`;
      qrCard.classList.toggle("hidden", !waManualPhoneOpen);
      if (waManualPhoneOpen) setWaConnectMode("phone");
      connectBtn.classList.remove("hidden");
      pairPhoneBtn?.classList.remove("hidden");
      syncBtn.classList.add("hidden");
      logoutBtn?.classList.add("hidden");
      resetQrBtn?.classList.add("hidden");
    }
  } catch (e) {
    if (!silent) toast(e.message, "error");
  }
}

async function loadWaConversations(silent = false) {
  try {
    const q = ($("waConvSearch")?.value || "").trim();
    const data = await api(`/api/wa/conversations?q=${encodeURIComponent(q)}`);
    waConversationsCache = data.items || [];
    if (!q) {
      const unreadCnt = waConversationsCache.filter((c) => !c.last_from_me).length;
      [$("waUnreadBadge"), $("waUnreadNavBadge")].forEach((b) => {
        if (!b) return;
        b.textContent = unreadCnt > 99 ? "99+" : String(unreadCnt);
        b.classList.toggle("hidden", unreadCnt <= 0);
      });
    }
    const box = $("waConvList");
    if (!box) return;
    const unreadOnly = Boolean($("waUnreadOnlyToggle")?.checked);
    const listToShow = unreadOnly ? waConversationsCache.filter((c) => !c.last_from_me) : waConversationsCache;
    if (!listToShow.length) {
      box.innerHTML = `<div class="empty-cell" style="padding:24px 12px;">${unreadOnly ? "Toutes vos discussions ont reçu une réponse 🎉" : "Aucune discussion synchronisée.<br/>Connectez WhatsApp ou cliquez sur 💬 sur un contact."}</div>`;
      return;
    }
    box.innerHTML = listToShow
      .map((conv) => {
        const isActive = waActiveChat && (waActiveChat.jid === conv.jid || (waActiveChat.phone && waActiveChat.phone === conv.phone));
        const timeStr = (conv.last_sent_at || "").slice(11, 16) || (conv.last_sent_at || "").slice(0, 10);
        const crmBadge = conv.contact_id ? `<span class="badge badge-pro" style="font-size:10px;padding:1px 5px;">CRM</span>` : "";
        const unreadDot = !conv.last_from_me ? '<span title="En attente de réponse" style="font-size:10px;">🔵</span> ' : "";
        return `
          <div class="wa-conv-item ${isActive ? "active" : ""}" data-jid="${esc(conv.jid)}">
            <div class="wa-conv-top">
              <span class="wa-conv-name">${unreadDot}${esc(conv.display_name)} ${crmBadge}</span>
              <span class="wa-conv-time">${esc(timeStr)}</span>
            </div>
            <div class="wa-conv-preview">${conv.last_from_me ? "Vous : " : ""}${esc(conv.last_body || conv.phone)}</div>
          </div>
        `;
      })
      .join("");
    box.querySelectorAll(".wa-conv-item").forEach((el) => {
      el.addEventListener("click", () => {
        const conv = waConversationsCache.find((x) => x.jid === el.dataset.jid);
        if (conv) openInternalWaChat(conv);
      });
    });
  } catch (e) {
    if (!silent) toast(e.message, "error");
  }
}

async function loadWaMessages(chat, silent = false) {
  if (!chat) return;
  try {
    const params = new URLSearchParams();
    if (chat.jid) params.set("jid", chat.jid);
    if (chat.phone) params.set("phone", chat.phone);
    if (chat.contact_id) params.set("contact_id", String(chat.contact_id));
    const data = await api(`/api/wa/messages?${params.toString()}`);
    const msgs = data.items || [];
    const box = $("waChatMessages");
    if (!box) return;
    const wasAtBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    if (!msgs.length) {
      box.innerHTML = `
        <div class="wa-empty-chat">
          <div style="font-size:26px;margin-bottom:6px;">💬</div>
          <div><strong>${esc(chat.display_name || chat.phone)}</strong></div>
          <div class="subtitle" style="margin-top:4px;">Aucun message synchronisé pour ce contact. Écrivez votre premier message ci-dessous !</div>
        </div>
      `;
      return;
    }
    box.innerHTML = msgs
      .map((m) => {
        const dt = (m.sent_at || "").replace("T", " ").slice(0, 16);
        let mediaHtml = "";
        const mUrl = String(m.media_url || "").trim();
        if (mUrl.startsWith("/uploads/")) {
          if (m.media_type === "image") {
            mediaHtml = `<a href="${esc(mUrl)}" target="_blank" rel="noopener"><img src="${esc(mUrl)}" alt="Image WhatsApp" style="max-width:220px;max-height:190px;border-radius:8px;display:block;margin-bottom:6px;object-fit:cover;" /></a>`;
          } else if (m.media_type === "audio") {
            mediaHtml = `<audio controls src="${esc(mUrl)}" style="max-width:230px;height:36px;display:block;margin-bottom:6px;"></audio>`;
          } else {
            mediaHtml = `<div style="margin-bottom:5px;"><a href="${esc(mUrl)}" target="_blank" rel="noopener" style="font-weight:700;text-decoration:underline;color:inherit;">📎 Ouvrir la pièce jointe</a></div>`;
          }
        }
        return `
          <div class="wa-bubble ${m.from_me ? "out" : "in"}">
            ${mediaHtml}
            <div>${esc(m.body)}</div>
            <div class="wa-bubble-meta">${esc(dt)} ${m.from_me ? "✓" : ""}</div>
          </div>
        `;
      })
      .join("");
    if (!silent || wasAtBottom) {
      box.scrollTop = box.scrollHeight;
    }
  } catch { }
}

function openInternalWaChat(chat, prefillText = "") {
  const prevJid = waActiveChat?.jid || "";
  const digits = cleanWaPhone(chat.phone || "");
  waActiveChat = {
    jid: chat.jid || (digits ? `${digits}@s.whatsapp.net` : ""),
    phone: chat.phone || (digits ? `+${digits}` : ""),
    contact_id: chat.contact_id || chat.id || null,
    display_name: chat.display_name || chat.full_name || chat.crm_name || chat.phone || "Contact",
    first_name: chat.first_name || "",
    last_name: chat.last_name || "",
    full_name: chat.full_name || chat.display_name || "",
    company: chat.company || chat.crm_company || "",
    email: chat.email || chat.crm_email || "",
  };
  const waRealEmail = isRealEmailClient(waActiveChat.email) ? waActiveChat.email : "";
  $("waChatTitle").textContent = waActiveChat.display_name;
  $("waChatSub").textContent = [waActiveChat.phone, waActiveChat.company, waRealEmail].filter(Boolean).join(" · ");

  const actions = $("waChatHeaderActions");
  actions.innerHTML = `
    ${waActiveChat.phone ? `<button class="btn btn-secondary btn-sm" id="waHeadCallBtn">📞 Appeler</button>` : ""}
    ${waRealEmail ? `<button class="btn btn-secondary btn-sm" id="waHeadEmailBtn" title="Envoyer un email direct à ${esc(waRealEmail)}">✉️ Email</button>` : ""}
    ${digits ? `<button class="btn btn-secondary btn-sm" id="waHeadExternalBtn" title="Ouvrir WhatsApp Web / App en secours (wa.me)">↗ wa.me</button>` : ""}
    ${waActiveChat.contact_id ? `<button class="btn btn-secondary btn-sm" id="waHeadSumBtn" title="Résumer cette discussion dans la Fiche 360°">📋 Résumer</button>` : ""}
    ${waActiveChat.contact_id ? `<button class="btn btn-secondary btn-sm" id="waHeadProfBtn">👁 Fiche 360°</button>` : ""}
  `;
  const waEmailBtn = $("waHeadEmailBtn");
  if (waEmailBtn) {
    waEmailBtn.addEventListener("click", () => {
      openDirectEmailModal({
        email: waRealEmail,
        name: waActiveChat.display_name,
        contactId: waActiveChat.contact_id,
        contact: { id: waActiveChat.contact_id, email: waRealEmail, full_name: waActiveChat.display_name, company: waActiveChat.company },
      });
    });
  }
  const waExtBtn = $("waHeadExternalBtn");
  if (waExtBtn) {
    waExtBtn.addEventListener("click", () => {
      const msg = ($("waComposerInput")?.value || "").trim();
      window.open(`https://wa.me/${digits}${msg ? `?text=${encodeURIComponent(msg)}` : ""}`, "_blank", "noopener,noreferrer");
    });
  }
  const sumBtn = $("waHeadSumBtn");
  if (sumBtn) {
    sumBtn.addEventListener("click", async () => {
      try {
        await api("/api/ai/summarize-wa", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            contact_id: waActiveChat.contact_id,
            phone: waActiveChat.phone,
            jid: waActiveChat.jid,
            contact_name: waActiveChat.display_name,
          }),
        });
        toast("Résumé IA enregistré dans la Fiche 360° !", "success");
      } catch (e) {
        toast(e.message, "error");
      }
    });
  }
  const callBtn = $("waHeadCallBtn");
  if (callBtn) {
    callBtn.addEventListener("click", () => {
      if (waActiveChat.contact_id) {
        callContact({ id: waActiveChat.contact_id, phone: waActiveChat.phone, full_name: waActiveChat.display_name, email: waActiveChat.email });
      } else {
        const tel = cleanTelPhone(waActiveChat.phone);
        if (tel) window.location.href = `tel:${tel}`;
      }
    });
  }
  const profBtn = $("waHeadProfBtn");
  if (profBtn) {
    profBtn.addEventListener("click", () => openProfileModal(waActiveChat.contact_id));
  }

  if (prefillText) {
    $("waComposerInput").value = prefillText;
  } else if (prevJid && prevJid !== waActiveChat.jid) {
    $("waComposerInput").value = "";
  }
  loadWaConversations(true);
  loadWaMessages(waActiveChat);
  $("waComposerInput").focus();
}

async function openWhatsAppForContact(contact, customTpl = null) {
  const digits = cleanWaPhone(contact.phone);
  if (!digits) return toast("Numéro de téléphone invalide pour WhatsApp.", "error");
  // Switch to Conversion -> WhatsApp Interne without opening any external browser tab
  switchTab("conversion");
  const convTab = $("tab-conversion");
  convTab.querySelectorAll(".subtab").forEach((b) => b.classList.toggle("active", b.dataset.subtab === "conv-wa"));
  convTab.querySelectorAll(".subtab-panel").forEach((p) => p.classList.toggle("active", p.id === "subtab-conv-wa"));
  await loadWaTemplates();
  let tpl = customTpl;
  if (tpl == null) {
    const matched = findPersonalizedTemplate(waTemplatesCache, contact);
    if (matched) {
      tpl = matched.body;
      toast(`Modèle personnalisé chargé : ${matched.name}`, "info");
    } else {
      const selectedTpl = waTemplatesCache.find((x) => String(x.id) === String($("waTemplateSelect")?.value || ""));
      if (!selectedTpl || isPersonalizedTemplateName(selectedTpl.name) || !$("waTplBody")?.value) {
        tpl = getDefaultGenericTemplate(waTemplatesCache)?.body || "Bonjour {prenom} 👋";
      } else {
        tpl = $("waTplBody").value;
      }
    }
  }
  const msg = renderWaMessage(tpl, contact);
  openInternalWaChat(
    {
      contact_id: contact.id,
      phone: contact.phone,
      display_name: contact.full_name || contact.email || contact.phone,
      first_name: contact.first_name,
      last_name: contact.last_name,
      full_name: contact.full_name,
      company: contact.company,
      email: contact.email,
    },
    msg
  );
  $("waInbox")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function sendInternalWaMessage() {
  if (!waActiveChat) return toast("Sélectionnez d'abord une conversation.", "error");
  const input = $("waComposerInput");
  const text = input.value.trim();
  if (!text) return;
  const btn = $("waSendMsgBtn");
  btn.disabled = true;
  try {
    await api("/api/wa/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contact_id: waActiveChat.contact_id,
        phone: waActiveChat.phone,
        jid: waActiveChat.jid,
        text,
      }),
    });
    input.value = "";
    await loadWaMessages(waActiveChat);
    await loadWaConversations(true);
    toast("Message WhatsApp envoyé !", "success");
  } catch (e) {
    toast(e.message, "error");
    if (waLastState !== "connected") {
      refreshWaStatus();
    }
  } finally {
    btn.disabled = false;
  }
}

$("waSendMsgBtn")?.addEventListener("click", sendInternalWaMessage);
$("waComposerInput")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendInternalWaMessage();
  }
});
$("waQuickTplSelect")?.addEventListener("change", (e) => {
  const t = waTemplatesCache.find((x) => String(x.id) === e.target.value);
  if (t && waActiveChat) {
    $("waComposerInput").value = renderWaMessage(t.body, waActiveChat);
    $("waComposerInput").focus();
  } else if (t) {
    $("waComposerInput").value = t.body;
  }
  e.target.value = "";
});
$("waConvSearch")?.addEventListener("input", () => loadWaConversations(true));
$("waConnectBtn")?.addEventListener("click", async () => {
  try {
    waManualPhoneOpen = false;
    setWaConnectMode("qr");
    $("waStatusPill").className = "wa-status-pill qr";
    $("waStatusPill").textContent = "🟡 Démarrage du pont WhatsApp…";
    await api("/api/wa/connect", { method: "POST" });
    setTimeout(() => refreshWaStatus(), 1000);
    setTimeout(() => refreshWaStatus(), 2500);
    setTimeout(() => refreshWaStatus(), 5000);
  } catch (e) {
    toast(e.message, "error");
  }
});

$("waPairPhoneBtn")?.addEventListener("click", () => {
  waManualPhoneOpen = true;
  $("waQrCard")?.classList.remove("hidden");
  setWaConnectMode("phone");
  $("waPairPhoneInput")?.focus();
});

$("waModeQrBtn")?.addEventListener("click", async () => {
  waManualPhoneOpen = false;
  setWaConnectMode("qr");
  if (waLastState === "offline" || waLastState === "disconnected" || !$("waQrImg")?.src) {
    try {
      await api("/api/wa/connect", { method: "POST" });
      setTimeout(() => refreshWaStatus(true), 1200);
      setTimeout(() => refreshWaStatus(true), 3000);
    } catch (_) { }
  }
});

$("waModePhoneBtn")?.addEventListener("click", () => {
  waManualPhoneOpen = true;
  setWaConnectMode("phone");
  $("waPairPhoneInput")?.focus();
});

async function requestWaPairingCode() {
  const input = $("waPairPhoneInput");
  const btn = $("waRequestPairCodeBtn");
  const phone = (input?.value || "").trim();
  if (!phone || phone.replace(/\D+/g, "").length < 8) {
    toast("Saisissez un numéro WhatsApp valide avec indicatif pays (ex: +228 90 12 34 56).", "error");
    input?.focus();
    return;
  }
  const origTxt = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Génération du code…";
  }
  if ($("waStatusPill")) {
    $("waStatusPill").className = "wa-status-pill qr";
    $("waStatusPill").textContent = "🟡 Génération du code d'appairage…";
  }
  try {
    const res = await api("/api/wa/pairing-code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone, reset: waLastState === "connected" }),
    });
    if ($("waPairCodeDisplay")) $("waPairCodeDisplay").textContent = res.code || "----";
    if ($("waPairPhoneDisplay")) $("waPairPhoneDisplay").textContent = res.phone || phone;
    $("waPairCodeBox")?.classList.remove("hidden");
    $("waQrCard")?.classList.remove("hidden");
    setWaConnectMode("phone");
    if ($("waStatusPill")) {
      $("waStatusPill").className = "wa-status-pill qr";
      $("waStatusPill").textContent = "🟡 Code d'appairage prêt";
    }
    toast(`Code d'appairage généré : ${res.code}`, "success");
    setTimeout(() => refreshWaStatus(true), 2500);
    setTimeout(() => refreshWaStatus(true), 6000);
  } catch (e) {
    toast(e.message || "Impossible de générer le code d'appairage.", "error");
    refreshWaStatus(true);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = origTxt || "🔑 Générer le code à 8 caractères";
    }
  }
}

$("waRequestPairCodeBtn")?.addEventListener("click", requestWaPairingCode);
$("waPairPhoneInput")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    requestWaPairingCode();
  }
});

$("waCopyPairCodeBtn")?.addEventListener("click", async () => {
  const code = ($("waPairCodeDisplay")?.textContent || "").trim();
  if (!code || code === "----") return;
  try {
    await navigator.clipboard.writeText(code);
    toast(`Code ${code} copié !`, "success");
  } catch (_) {
    window.prompt("Copiez ce code d'appairage :", code);
  }
});

$("waSharePairCodeBtn")?.addEventListener("click", async () => {
  const code = ($("waPairCodeDisplay")?.textContent || "").trim();
  const phone = ($("waPairPhoneDisplay")?.textContent || "").trim();
  if (!code || code === "----") return;
  const msg = [
    `Bonjour, voici le code pour connecter votre WhatsApp (${phone}) à ContactsHub :`,
    "",
    `Code d'appairage : ${code}`,
    "",
    "Marche à suivre :",
    "1. Ouvrez WhatsApp sur votre téléphone",
    "2. Menu ⋮ (ou Réglages) → Appareils connectés → Connecter un appareil",
    "3. Appuyez sur « Connecter avec le numéro de téléphone à la place »",
    `4. Saisissez le code : ${code}`,
  ].join("\n");
  try {
    await navigator.clipboard.writeText(msg);
    toast("Instructions + code copiés ! Envoyez-les à votre collaborateur.", "success");
  } catch (_) {
    window.prompt("Copiez ces instructions :", msg);
  }
});
$("waLogoutBtn")?.addEventListener("click", async () => {
  if (!confirm("Déconnecter votre session WhatsApp de ContactsHub ?")) return;
  try {
    await api("/api/wa/logout", { method: "POST" });
    toast("Session WhatsApp déconnectée.", "info");
    refreshWaStatus();
  } catch (e) {
    toast(e.message, "error");
  }
});
$("waResetQrBtn")?.addEventListener("click", async () => {
  if (!confirm("Réinitialiser la session WhatsApp et générer un nouveau QR Code ?")) return;
  try {
    $("waStatusPill").className = "wa-status-pill qr";
    $("waStatusPill").textContent = "🟡 Génération d'un nouveau QR…";
    await api("/api/wa/connect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reset: true }),
    });
    setTimeout(() => refreshWaStatus(true), 1200);
    setTimeout(() => refreshWaStatus(true), 3000);
  } catch (e) {
    toast(e.message, "error");
  }
});
$("waAttachBtn")?.addEventListener("click", () => {
  if (!waActiveChat) return toast("Sélectionnez d'abord une discussion WhatsApp.", "error");
  $("waAttachFile")?.click();
});

$("waAttachFile")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file || !waActiveChat) return;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("phone", waActiveChat.phone || "");
  fd.append("jid", waActiveChat.jid || "");
  fd.append("caption", ($("waComposerInput")?.value || "").trim());
  const btn = $("waAttachBtn");
  if (btn) btn.disabled = true;
  try {
    await api("/api/wa/send-media", { method: "POST", body: fd });
    if ($("waComposerInput")) $("waComposerInput").value = "";
    toast(`Fichier « ${file.name} » envoyé sur WhatsApp !`, "success");
    loadWaMessages(waActiveChat, true);
    loadWaConversations(true);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    if (btn) btn.disabled = false;
    e.target.value = "";
  }
});

const WA_FLYER_CATALOG = {
  cba: {
    label: "Recrutement CBA 500 — Job Étudiant (MSF GROUP)",
    url: "/static/flyers/cba-ambassadors.jpg",
    filename: "cba-ambassadors.jpg",
    tplPattern: /recrutement\s*cba\s*500/i,
    fallbackCaption:
      "🚀 *JOB ÉTUDIANT — CAMPUS BUSINESS AMBASSADORS (CBA 500 · MSF GROUP)*\n" +
      "Développez vos compétences business et générez des revenus à Lomé !\n" +
      "✅ Formation commerciale offerte (2 jours) · 💰 Commissions : 1 000 à 5 000 FCFA / vente · 🆓 100 % gratuit.\n" +
      "📝 *Postulez en 1 min et recevez votre Code CBA :*\n" +
      "https://web-production-c827d2f7.up.railway.app/cba/rejoindre\n" +
      "📞 +228 78 26 10 96 / +228 71 80 12 64",
  },
  formation: {
    label: "Formation Anglais Pratique (12 Déc. 2026)",
    url: "/static/flyers/formation-anglais-pratique-dec2026.jpg",
    filename: "formation-anglais-pratique-dec2026.jpg",
    tplPattern: /formation anglais pratique/i,
    fallbackCaption:
      "🎓 Formation Anglais Pratique — Rentrée le 12 Décembre 2026 (MSF'S English Learning Academy)\n" +
      "📝 Inscription : https://web-production-c827d2f7.up.railway.app/f/msf-rentree-dec-2026",
  },
  bootcamp: {
    label: "Bootcamp IA & Anglais (12 & 19 Déc. 2026)",
    url: "/static/flyers/bootcamp-ia-anglais-dec2026.jpg",
    filename: "bootcamp-ia-anglais-dec2026.jpg",
    tplPattern: /bootcamp ia\s*&\s*anglais/i,
    fallbackCaption:
      "🚀 Bootcamp IA & Anglais — Samedis 12 & 19 Décembre 2026 • 6h pratiques (MSF GROUP)\n" +
      "💰 Étudiants : 10 000 FCFA · Pros : 25 000 FCFA\n" +
      "🎟️ Inscription : https://web-production-c827d2f7.up.railway.app/event/bootcamp-ia-anglais",
  },
  kid: {
    label: "MSF Kid Program (20 Juil. – 05 Sept.)",
    url: "/static/flyers/msf-kid-program.jpg",
    filename: "msf-kid-program.jpg",
    tplPattern: /msf\s*kid\s*program/i,
    fallbackCaption:
      "👧 MSF Kid Program — Vacances Utiles (20 Juillet – 05 Septembre) · 25 Places Limitées !\n" +
      "📚 Au programme : Anglais Parlé Ludique, Initiation Informatique, Éveil IA & Robotique.\n" +
      "💰 Tarifs : 1 Enfant 25 000 F · 2 Enfants 40 000 F · 3 Enfants+ 55 000 F\n" +
      "📍 Avédji Limousine · Carrefour Adroukpapé (+228 78 26 10 96)",
  },
  aspire: {
    label: "Program Aspire (36 Soirs · Spécial Étudiants)",
    url: "/static/flyers/program-aspire.jpg",
    filename: "program-aspire.jpg",
    tplPattern: /program\s*aspire/i,
    fallbackCaption:
      "🔥 Program Aspire — Parcours Combattant · Spécial Étudiants (MSF GROUP)\n" +
      "📅 36 Soirs Consécutifs · Rentrée : 10 Janv. 2027 (4 Phases Intensives : Déblocage Oral, Fluidité & IA, CV & Entretiens, Sprint & Pitch)\n" +
      "💰 Tarif Étudiant : 30 000 FCFA (Attestation incluse) · 📍 Avédji Limousine (+228 78 26 10 96)",
  },
};

$("waQuickFlyerSelect")?.addEventListener("change", async (e) => {
  const key = e.target.value;
  e.target.value = "";
  const cfg = WA_FLYER_CATALOG[key];
  if (!cfg) return;
  if (!waActiveChat) return toast("Sélectionnez d'abord une discussion WhatsApp.", "error");

  const input = $("waComposerInput");
  let caption = (input?.value || "").trim();
  if (!caption) {
    if (!waTemplatesCache.length) {
      await loadWaTemplates();
    }
    const promoTpl = waTemplatesCache.find((t) => cfg.tplPattern.test(t.name || ""));
    if (promoTpl && input) {
      input.value = renderWaMessage(promoTpl.body, waActiveChat);
      input.focus();
      toast(
        `Message « ${cfg.label} » pré-rempli ! Relisez-le puis sélectionnez à nouveau ce flyer pour envoyer l'image + le texte.`,
        "info"
      );
      return;
    }
    caption = cfg.fallbackCaption;
  }
  if (!confirm(`Envoyer le flyer « ${cfg.label} » avec votre message à ${waActiveChat.display_name} ?`)) {
    return;
  }
  const sel = $("waQuickFlyerSelect");
  if (sel) sel.disabled = true;
  try {
    const resp = await fetch(cfg.url);
    if (!resp.ok) throw new Error("Impossible de charger le flyer officiel.");
    const blob = await resp.blob();
    const fd = new FormData();
    fd.append("file", blob, cfg.filename);
    fd.append("phone", waActiveChat.phone || "");
    fd.append("jid", waActiveChat.jid || "");
    fd.append("caption", caption);
    await api("/api/wa/send-media", { method: "POST", body: fd });
    if (input) input.value = "";
    toast(`Flyer « ${cfg.label} » envoyé sur WhatsApp !`, "success");
    loadWaMessages(waActiveChat, true);
    loadWaConversations(true);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    if (sel) sel.disabled = false;
  }
});

$("waComposerInput")?.addEventListener("input", (e) => {
  const val = e.target.value || "";
  if (val === "/") {
    $("waQuickTplSelect")?.focus();
  }
});

$("waUnreadOnlyToggle")?.addEventListener("change", () => loadWaConversations(true));

$("waSyncBtn")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/wa/sync", { method: "POST" });
    toast(`Synchronisé : ${res.contacts || 0} contact(s), ${res.messages || 0} message(s)`, "success");
    await loadWaConversations();
    if (waActiveChat) await loadWaMessages(waActiveChat);
    refreshWaStatus(true);
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- WHATSAPP GROUPS INSPECTOR & 1-CLICK CRM IMPORT ----------------
let waGroupsCache = [];
let waActiveGroupIdx = null;

function renderWaGroupsTable() {
  const tbody = $("waGroupsTbody");
  if (!tbody) return;
  const q = ($("waGroupsSearch")?.value || "").trim().toLowerCase();
  const filtered = waGroupsCache
    .map((g, idx) => ({ g, idx }))
    .filter(({ g }) => !q || (g.subject || "").toLowerCase().includes(q));

  if (!filtered.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucun groupe trouvé.</td></tr>';
    return;
  }
  tbody.innerHTML = filtered
    .map(
      ({ g, idx }) => `
      <tr>
        <td><strong>${esc(g.subject)}</strong>${g.description ? `<div class="contact-role">${esc(g.description.slice(0, 90))}</div>` : ""}</td>
        <td>${Number(g.size || 0)}</td>
        <td><span class="badge ${g.phoneCount > 0 ? "badge-st-client" : "badge-manual"}">${Number(g.phoneCount || 0)} numéro(s)</span></td>
        <td><input type="text" class="input input-sm wa-group-tag" data-idx="${idx}" value="${esc(`Groupe: ${g.subject.replace(/\s*,\s*/g, " - ").slice(0, 45)}`)}" style="min-width:170px;" /></td>
        <td class="col-actions">
          <button class="btn btn-secondary btn-sm wa-grp-view-btn" data-idx="${idx}">👁 Voir</button>
          <button class="btn btn-primary btn-sm wa-grp-imp-btn" data-idx="${idx}" ${g.phoneCount ? "" : "disabled"}>📥 Importer (${g.phoneCount})</button>
          ${g._importedTag ? `<button class="btn btn-secondary btn-sm wa-grp-contacts-btn" data-idx="${idx}" title="Ouvrir ces contacts dans l'onglet Contacts">👥 Voir dans Contacts</button>` : ""}
          <button class="btn btn-secondary btn-sm wa-grp-bc-btn" data-idx="${idx}" ${g.phoneCount ? "" : "disabled"} title="Importer ce groupe puis ouvrir le Broadcast pré-ciblé">📣 Diffuser</button>
        </td>
      </tr>
    `
    )
    .join("");

  tbody.querySelectorAll(".wa-grp-view-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.idx);
      const g = waGroupsCache[idx];
      if (!g) return;
      waActiveGroupIdx = idx;
      $("waGroupMembersCard")?.classList.remove("hidden");
      if ($("waGroupMembersTitle")) $("waGroupMembersTitle").textContent = `👥 ${g.subject}`;
      if ($("waGroupMembersSub")) {
        const masked = Math.max(0, Number(g.maskedCount ?? ((g.size || 0) - (g.phoneCount || 0))));
        const commHint = g.isCommunityAnnounce ? " · groupe d'annonces Communauté" : "";
        const maskHint = masked > 0 ? ` · ${masked} masqué(s) par WhatsApp (@lid)` : "";
        $("waGroupMembersSub").textContent = `${g.phoneCount} vrai(s) numéro(s) exploitable(s) sur ${g.size} membre(s)${maskHint}${commHint}.`;
      }
      const mtbody = $("waGroupMembersTbody");
      if (mtbody) {
        mtbody.innerHTML = (g.participants || []).length
          ? g.participants
            .map(
              (p) => `
                <tr>
                  <td>${esc(p.name || "—")}</td>
                  <td><strong>${esc(p.phone)}</strong></td>
                  <td>${p.isAdmin ? '<span class="badge badge-st-followup">Admin</span>' : '<span class="badge badge-manual">Membre</span>'}</td>
                </tr>`
            )
            .join("")
          : '<tr><td colspan="3" class="empty-cell">Aucun numéro non masqué disponible dans ce groupe. WhatsApp masque par confidentialité les numéros (@lid) des membres non enregistrés dans certains groupes ou Communautés tant qu’il n’y a pas eu d’échange direct.</td></tr>';
      }
      $("waGroupMembersCard")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  });

  tbody.querySelectorAll(".wa-grp-imp-btn").forEach((btn) => {
    btn.addEventListener("click", () => importWaGroupByIdx(Number(btn.dataset.idx), btn));
  });
  tbody.querySelectorAll(".wa-grp-contacts-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const g = waGroupsCache[Number(btn.dataset.idx)];
      if (g?._importedTag) openContactsByTag(g._importedTag, "all");
    });
  });
  tbody.querySelectorAll(".wa-grp-bc-btn").forEach((btn) => {
    btn.addEventListener("click", () => launchBroadcastForWaGroup(Number(btn.dataset.idx), btn));
  });
}

async function importWaGroupByIdx(idx, btnEl = null) {
  const g = waGroupsCache[idx];
  if (!g || !g.participants?.length) return toast("Aucun numéro exploitable à importer.", "error");
  const tagInput = document.querySelector(`.wa-group-tag[data-idx="${idx}"]`);
  const tag = (tagInput?.value || `Groupe: ${g.subject.replace(/\s*,\s*/g, " - ")}`).trim();
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api("/api/wa/groups/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subject: g.subject, participants: g.participants, tag, workspace_id: state.workspaceId || 1 }),
    });
    g._importedTag = res.tag;
    renderWaGroupsTable();
    await loadStats();
    refreshAll();
    loadBcWaTags();
    toast(`Groupe « ${g.subject} » : ${res.inserted} ajouté(s), ${res.linked} mis à jour (tag « ${res.tag} »). Cliquez sur « Voir dans Contacts » !`, "success");
    return res;
  } catch (e) {
    toast(e.message, "error");
    return null;
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function launchBroadcastForWaGroup(idx, btnEl = null) {
  const res = await importWaGroupByIdx(idx, btnEl);
  if (!res || !res.tag) return;
  document.querySelector('#tab-conversion .subtab[data-subtab="conv-broadcast"]')?.click();
  _bcSelectedTags = new Set([res.tag]);
  if ($("bcFilterTag")) $("bcFilterTag").value = "";
  if ($("bcFilterSource")) $("bcFilterSource").value = "";
  const needed = Math.min(2000, Math.max(500, Number(res.inserted || 0) + Number(res.linked || 0) + 50));
  if ($("bcFilterLimit")) $("bcFilterLimit").value = String(needed);
  await loadBcWaTags();
  await loadBcAudiencePreview();
  toast(`Cible groupe « ${res.tag} » chargée avec tous ses membres !`, "success");
}

async function loadWaGroups() {
  const tbody = $("waGroupsTbody");
  if (tbody) tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Chargement de vos groupes WhatsApp…</td></tr>';
  try {
    const data = await api("/api/wa/groups");
    waGroupsCache = data.items || [];
    renderWaGroupsTable();
  } catch (e) {
    if (tbody) tbody.innerHTML = `<tr><td colspan="5" class="empty-cell">${esc(e.message)}</td></tr>`;
  }
}

$("waGroupsRefreshBtn")?.addEventListener("click", loadWaGroups);
$("waGroupsSearch")?.addEventListener("input", renderWaGroupsTable);
$("waGroupImportSelectedBtn")?.addEventListener("click", () => {
  if (waActiveGroupIdx !== null) importWaGroupByIdx(waActiveGroupIdx, $("waGroupImportSelectedBtn"));
});
document.querySelector('[data-subtab="conv-wa-groups"]')?.addEventListener("click", () => {
  if (!waGroupsCache.length) loadWaGroups();
});
$("waImportContactsBtn")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/wa/import-contacts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ workspace_id: state.workspaceId || 1 }),
    });
    toast(`Import WhatsApp terminé : ${res.inserted} ajouté(s), ${res.linked} relié(s) au CRM !`, "success");
    refreshAll();
    loadWaConversations(true);
  } catch (e) {
    toast(e.message, "error");
  }
});

async function loadWaTemplates() {
  try {
    const prevId = $("waTemplateSelect")?.value || "";
    const data = await api("/api/whatsapp/templates");
    waTemplatesCache = data.items || [];
    $("waTemplateSelect").innerHTML = waTemplatesCache
      .map((t) => `<option value="${t.id}">${esc(t.name)}</option>`)
      .join("");
    const quickSel = $("waQuickTplSelect");
    if (quickSel) {
      quickSel.innerHTML =
        '<option value="">✨ Modèle…</option>' +
        waTemplatesCache.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
    }
    const bcQuickSel = $("bcQuickTplSelect");
    if (bcQuickSel) {
      bcQuickSel.innerHTML =
        '<option value="">— Rédaction libre ou choisir un modèle —</option>' +
        waTemplatesCache.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
    }
    if (waTemplatesCache.length) {
      const prevGeneric = waTemplatesCache.find(
        (x) => String(x.id) === String(prevId) && !isPersonalizedTemplateName(x.name)
      );
      const chosen = prevGeneric || getDefaultGenericTemplate(waTemplatesCache) || waTemplatesCache[0];
      $("waTemplateSelect").value = String(chosen.id);
      $("waTplName").value = chosen.name;
      $("waTplBody").value = chosen.body;
    }
  } catch { }
}

$("waTemplateSelect").addEventListener("change", (e) => {
  const t = waTemplatesCache.find((x) => String(x.id) === e.target.value);
  if (t) {
    $("waTplName").value = t.name;
    $("waTplBody").value = t.body;
  }
});

$("saveWaTplBtn").addEventListener("click", async () => {
  try {
    await api("/api/whatsapp/templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("waTplName").value.trim(), body: $("waTplBody").value.trim() }),
    });
    toast("Modèle WhatsApp enregistré !", "success");
    loadWaTemplates();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("delWaTplBtn").addEventListener("click", async () => {
  const id = $("waTemplateSelect").value;
  if (!id || !confirm("Supprimer ce modèle WhatsApp ?")) return;
  await api(`/api/whatsapp/templates/${id}`, { method: "DELETE" });
  loadWaTemplates();
});

async function loadHotSignals() {
  try {
    const data = await api("/api/conversion/hot-signals");
    const ready = data.whatsapp_ready || [];
    const wTbody = $("waReadyTbody");
    wTbody.innerHTML = ready.length
      ? ready
        .map(
          (c) => `
          <tr>
            <td><strong>${esc(c.full_name || c.email)}</strong><div class="contact-role">${esc(c.company || c.country || "")}</div></td>
            <td>${esc(c.phone)}</td>
            <td>${scoreBadge(c.lead_score)}</td>
            <td class="col-actions"><button class="btn btn-primary btn-sm wa-send-one" data-id="${c.id}">💬 WhatsApp</button></td>
          </tr>
        `
        )
        .join("")
      : '<tr><td colspan="4" class="empty-cell">Aucun contact avec numéro de téléphone.</td></tr>';

    wTbody.querySelectorAll(".wa-send-one").forEach((btn) => {
      btn.addEventListener("click", () => {
        const c = ready.find((x) => x.id === Number(btn.dataset.id));
        if (c) openWhatsAppForContact(c);
      });
    });

    const sigs = data.signals || [];
    $("hotSignalsList").innerHTML = sigs.length
      ? sigs
        .map(
          (s) => `
          <div class="timeline-item">
            <div>
              <strong>${esc(s.full_name || s.email)}</strong> ${scoreBadge(s.lead_score)}
              <div class="subtitle" style="font-size:12px;">${esc(s.signal_text)}</div>
            </div>
            <div style="display:flex;gap:4px;align-items:center;">
              <button class="icon-btn sig-prof-btn" data-id="${s.id}" title="Fiche 360°">👁</button>
            </div>
          </div>
        `
        )
        .join("")
      : '<div class="empty-cell">Partagez une page de capture ou un lien tracké pour voir vos prospects chauds apparaître ici !</div>';

    $("hotSignalsList").querySelectorAll(".sig-prof-btn").forEach((btn) => {
      btn.addEventListener("click", () => openProfileModal(Number(btn.dataset.id)));
    });
  } catch { }
}

async function loadTrackedLinks() {
  const data = await api("/api/links");
  const tbody = $("linksTbody");
  if (!data.items.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Aucun lien tracké créé.</td></tr>';
    return;
  }
  tbody.innerHTML = data.items
    .map(
      (l) => `
      <tr>
        <td><strong>${esc(l.title)}</strong></td>
        <td><a href="${esc(l.short_url)}" target="_blank" class="email-link">${esc(l.short_url)}</a></td>
        <td><span class="badge badge-st-client">${l.clicks_count}</span></td>
        <td class="col-actions"><button class="icon-btn danger del-link-btn" data-id="${l.id}">🗑</button></td>
      </tr>
    `
    )
    .join("");
  tbody.querySelectorAll(".del-link-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/links/${btn.dataset.id}`, { method: "DELETE" });
      loadTrackedLinks();
    });
  });
}

$("createLinkBtn").addEventListener("click", async () => {
  try {
    const res = await api("/api/links", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: $("linkTitleInput").value.trim(), target_url: $("linkUrlInput").value.trim() }),
    });
    $("linkTitleInput").value = "";
    $("linkUrlInput").value = "";
    navigator.clipboard.writeText(res.short_url).catch(() => { });
    toast(`Lien tracké créé et copié : ${res.short_url}`, "success");
    loadTrackedLinks();
  } catch (e) {
    toast(e.message, "error");
  }
});

async function loadLeadForms() {
  const data = await api("/api/forms");
  const tbody = $("formsTbody");
  if (!data.items.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucune page de capture.</td></tr>';
    return;
  }
  tbody.innerHTML = data.items
    .map(
      (f) => `
      <tr>
        <td><strong>${esc(f.title)}</strong></td>
        <td><a href="${esc(f.public_url)}" target="_blank" class="email-link">${esc(f.public_url)}</a></td>
        <td><span class="badge badge-tag">${esc(f.tag)}</span></td>
        <td><strong>${f.submissions_count}</strong></td>
        <td class="col-actions">
          <button class="icon-btn copy-form-btn" data-url="${esc(f.public_url)}" title="Copier le lien">📋</button>
          <button class="icon-btn danger del-form-btn" data-id="${f.id}" title="Supprimer">🗑</button>
        </td>
      </tr>
    `
    )
    .join("");
  tbody.querySelectorAll(".copy-form-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      navigator.clipboard.writeText(btn.dataset.url);
      toast("Lien de la page copié !", "success");
    });
  });
  tbody.querySelectorAll(".del-form-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("Supprimer cette page de capture ?")) return;
      await api(`/api/forms/${btn.dataset.id}`, { method: "DELETE" });
      loadLeadForms();
    });
  });
}

$("createFormBtn").addEventListener("click", async () => {
  try {
    const res = await api("/api/forms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: $("formTitleInput").value.trim(),
        slug: $("formSlugInput").value.trim(),
        subtitle: $("formSubInput").value.trim(),
        cta_text: $("formCtaInput").value.trim(),
        tag: $("formTagInput").value.trim(),
      }),
    });
    $("formTitleInput").value = "";
    $("formSlugInput").value = "";
    $("formSubInput").value = "";
    toast(`Page créée : ${res.public_url}`, "success");
    loadLeadForms();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("refreshConvBtn").addEventListener("click", () => {
  loadWaTemplates();
  loadHotSignals();
  loadTrackedLinks();
  loadLeadForms();
});

// ---------------- B2B PROSPECTING, CLOSING LINKS & COPY GENERATOR ----------------

let lastB2bProspects = [];

$("runB2bCrawlBtn").addEventListener("click", async () => {
  const urls = $("b2bUrlsInput").value.trim();
  if (!urls) return toast("Collez au moins un site web d'entreprise.", "error");
  $("runB2bCrawlBtn").disabled = true;
  $("runB2bCrawlBtn").textContent = "Scan des sites en cours…";
  $("b2bResultsTbody").innerHTML = '<tr><td colspan="4" class="empty-cell">Visite des sites & extraction des contacts…</td></tr>';
  try {
    const res = await api("/api/prospecting/crawl", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls }),
    });
    lastB2bProspects = res.prospects || [];
    const impBtn = $("importB2bBtn");
    impBtn.classList.toggle("hidden", lastB2bProspects.length === 0);
    impBtn.textContent = `+ Importer tous (${lastB2bProspects.length})`;

    $("b2bResultsTbody").innerHTML = lastB2bProspects.length
      ? lastB2bProspects
        .map(
          (p) => `
          <tr>
            <td><strong>${esc(p.email)}</strong></td>
            <td>${esc(p.company || "—")}</td>
            <td>${esc(p.phone || "—")}</td>
            <td>${p.industry ? `<span class="badge badge-tag">${esc(p.industry)}</span>` : "—"}</td>
          </tr>
        `
        )
        .join("")
      : `<tr><td colspan="4" class="empty-cell">${res.sites_scanned} site(s) scanné(s), aucun email public détecté.</td></tr>`;
    toast(`${lastB2bProspects.length} prospect(s) extrait(s) sur ${res.sites_scanned} site(s) !`, "success");
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("runB2bCrawlBtn").disabled = false;
    $("runB2bCrawlBtn").textContent = "🔍 Extraire les prospects";
  }
});

$("importB2bBtn").addEventListener("click", async () => {
  if (!lastB2bProspects.length) return;
  $("importB2bBtn").disabled = true;
  try {
    const res = await api("/api/prospecting/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prospects: lastB2bProspects, tag: $("b2bTagInput").value.trim() }),
    });
    toast(`Import B2B terminé : +${res.inserted} nouveaux, ${res.updated} mis à jour (enrichis & scorés) !`, "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("importB2bBtn").disabled = false;
  }
});

async function loadClosingSettings() {
  try {
    const data = await api("/api/closing/settings");
    $("closeBizName").value = data.business_name || "";
    $("closeBookingUrl").value = data.booking_url || "";
    $("closePaymentUrl").value = data.payment_url || "";
    $("paymentWebhookDisplay").textContent = `POST ${data.payment_webhook_url}  (Header X-API-Key: ${data.webhook_token})`;
  } catch { }
}

$("saveClosingBtn").addEventListener("click", async () => {
  await api("/api/closing/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      business_name: $("closeBizName").value.trim(),
      booking_url: $("closeBookingUrl").value.trim(),
      payment_url: $("closePaymentUrl").value.trim(),
    }),
  });
  toast("Liens de rendez-vous et paiement enregistrés !", "success");
});

$("genCopyBtn").addEventListener("click", async () => {
  const res = await api("/api/closing/generate-copy", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      offer_type: $("copyOfferSelect").value,
      channel: $("copyChannelSelect").value,
    }),
  });
  $("genCopySubj").value = res.subject || "";
  $("genCopyBody").value = res.body || "";
  toast("Script de vente généré !", "success");
});

$("saveGenCopyBtn").addEventListener("click", async () => {
  const subj = $("genCopySubj").value.trim();
  const body = $("genCopyBody").value.trim();
  if (!body) return toast("Générez d'abord un script.", "error");
  const channel = $("copyChannelSelect").value;
  if (channel === "whatsapp") {
    await api("/api/whatsapp/templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: subj || "Script WhatsApp généré", body }),
    });
    toast("Enregistré dans vos modèles WhatsApp !", "success");
    loadWaTemplates();
  } else {
    await api("/api/templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: subj || "Script Email généré", subject: subj, body }),
    });
    toast("Enregistré dans vos modèles Email !", "success");
  }
});

// ---------------- TRAINING FORMS BUILDER & SUBMISSIONS ----------------

let trainingFormsCache = [];

function linesToArray(val) {
  return String(val || "")
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
}

async function loadTrainingForms() {
  try {
    const data = await api("/api/forms");
    trainingFormsCache = data.items || [];
    const tbody = $("tfListTbody");
    if (!trainingFormsCache.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucun formulaire créé.</td></tr>';
      return;
    }
    tbody.innerHTML = trainingFormsCache
      .map(
        (f) => `
        <tr>
          <td>
            <strong>${esc(f.title)}</strong>
            ${f.config?.org_name ? `<div class="contact-role">${esc(f.config.org_name)} ${f.config.badge ? "· " + esc(f.config.badge) : ""}</div>` : ""}
          </td>
          <td><span class="badge ${f.form_kind === "training" ? "badge-pro" : "badge-perso"}">${f.form_kind === "training" ? "🎓 Formation A4" : "📝 Capture"}</span></td>
          <td><a href="${esc(f.public_url)}" target="_blank" class="email-link">${esc(f.public_url)}</a></td>
          <td><span class="badge badge-tag">${esc(f.tag)}</span></td>
          <td><strong>${f.submissions_count}</strong></td>
          <td class="col-actions">
            <button class="icon-btn tf-subs-btn" data-id="${f.id}" title="Voir les inscrits">👥</button>
            <button class="icon-btn tf-copy-btn" data-url="${esc(f.public_url)}" title="Copier le lien">📋</button>
            ${f.form_kind === "training" ? `<button class="icon-btn tf-edit-btn" data-id="${f.id}" title="Modifier">✎</button>` : ""}
            <button class="icon-btn tf-dup-btn" data-id="${f.id}" title="Dupliquer pour une nouvelle session">📄</button>
            <button class="icon-btn danger tf-del-btn" data-id="${f.id}" title="Supprimer">🗑</button>
          </td>
        </tr>
      `
      )
      .join("");

    tbody.querySelectorAll(".tf-copy-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        navigator.clipboard.writeText(btn.dataset.url);
        toast("Lien du formulaire copié !", "success");
      });
    });
    tbody.querySelectorAll(".tf-subs-btn").forEach((btn) => {
      btn.addEventListener("click", () => loadFormSubmissions(Number(btn.dataset.id)));
    });
    tbody.querySelectorAll(".tf-edit-btn").forEach((btn) => {
      btn.addEventListener("click", () => openEditTrainingForm(Number(btn.dataset.id)));
    });
    tbody.querySelectorAll(".tf-dup-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/forms/${btn.dataset.id}/duplicate`, { method: "POST" });
        toast("Formulaire dupliqué ! Modifiez ses dates/tarifs pour votre nouvelle session.", "success");
        loadTrainingForms();
      });
    });
    tbody.querySelectorAll(".tf-del-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Supprimer ce formulaire et ses inscriptions archivées ?")) return;
        await api(`/api/forms/${btn.dataset.id}`, { method: "DELETE" });
        toast("Formulaire supprimé", "success");
        loadTrainingForms();
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

function openNewTrainingForm() {
  $("tfEditId").value = "";
  $("tfBuilderTitle").textContent = "Créer un nouveau formulaire de formation";
  $("tfSlug").disabled = false;
  $("tfTitle").value = "";
  $("tfSlug").value = "";
  $("tfBadge").value = "";
  $("tfSubtitle").value = "Formulaire officiel d'inscription à la formation.";
  $("tfBuilderCard").classList.remove("hidden");
}

function openEditTrainingForm(fid) {
  const f = trainingFormsCache.find((x) => x.id === fid);
  if (!f) return;
  const c = f.config || {};
  $("tfEditId").value = f.id;
  $("tfBuilderTitle").textContent = `Modifier : ${f.title}`;
  $("tfSlug").value = f.slug;
  $("tfSlug").disabled = true;
  $("tfOrgName").value = c.org_name || "MSF'S English Learning Academy";
  $("tfTitle").value = f.title || "";
  $("tfBadge").value = c.badge || "";
  $("tfLocation").value = c.location || "";
  $("tfWhatsapp").value = c.whatsapp_number || "";
  $("tfTuition").value = c.tuition_fee || "";
  $("tfRegFee").value = c.registration_fee || "";
  $("tfTotalFee").value = c.total_fee || "";
  $("tfPrefix").value = c.dossier_prefix || "MSF-2026";
  $("tfColor").value = c.primary_color || "#0077e6";
  $("tfTag").value = f.tag || "";
  $("tfSubtitle").value = f.subtitle || "";
  $("tfSessions").value = (c.sessions || []).join("\n");
  $("tfLevels").value = (c.levels || []).join("\n");
  $("tfPayMethods").value = (c.payment_methods || []).join("\n");
  $("tfCustomFields").value = (c.custom_fields || []).join("\n");
  $("tfBuilderCard").classList.remove("hidden");
  $("tfBuilderCard").scrollIntoView({ behavior: "smooth" });
}

$("newTrainingFormBtn").addEventListener("click", openNewTrainingForm);
$("closeTfBuilderBtn").addEventListener("click", () => $("tfBuilderCard").classList.add("hidden"));
$("cancelTfBtn").addEventListener("click", () => $("tfBuilderCard").classList.add("hidden"));
$("refreshTfBtn").addEventListener("click", loadTrainingForms);

$("saveTfBtn").addEventListener("click", async () => {
  const editId = $("tfEditId").value;
  const payload = {
    title: $("tfTitle").value.trim(),
    slug: $("tfSlug").value.trim(),
    subtitle: $("tfSubtitle").value.trim(),
    tag: $("tfTag").value.trim() || "Inscrit Formation",
    cta_text: "✅ Valider mon inscription",
    form_kind: "training",
    config: {
      org_name: $("tfOrgName").value.trim() || "MSF'S English Learning Academy",
      badge: $("tfBadge").value.trim(),
      location: $("tfLocation").value.trim(),
      whatsapp_number: $("tfWhatsapp").value.trim(),
      tuition_fee: $("tfTuition").value.trim(),
      registration_fee: $("tfRegFee").value.trim(),
      total_fee: $("tfTotalFee").value.trim(),
      dossier_prefix: $("tfPrefix").value.trim() || "MSF",
      primary_color: $("tfColor").value || "#0077e6",
      sessions: linesToArray($("tfSessions").value),
      levels: linesToArray($("tfLevels").value),
      objectives: [
        "Communication & fluidité à l'oral",
        "Carrière & Anglais professionnel",
        "Préparation Examens (IELTS / TOEFL / TOEIC)",
        "Voyage & Études à l'étranger",
      ],
      payment_methods: linesToArray($("tfPayMethods").value),
      custom_fields: linesToArray($("tfCustomFields").value),
    },
  };
  try {
    if (editId) {
      await api(`/api/forms/${editId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Formulaire mis à jour !", "success");
    } else {
      const res = await api("/api/forms", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast(`Formulaire créé : ${res.public_url}`, "success");
    }
    $("tfBuilderCard").classList.add("hidden");
    loadTrainingForms();
  } catch (e) {
    toast(e.message, "error");
  }
});

async function loadFormSubmissions(fid) {
  const f = trainingFormsCache.find((x) => x.id === fid);
  $("tfSubTitle").textContent = `Inscrits : ${f ? f.title : "#" + fid}`;
  $("tfExportSubsBtn").href = `/api/forms/${fid}/submissions/export`;
  $("tfSubmissionsCard").classList.remove("hidden");

  const data = await api(`/api/forms/${fid}/submissions`);
  const items = data.items || [];
  $("tfSubCount").textContent = `${items.length} inscrit(s)`;
  $("tfSubsTbody").innerHTML = items.length
    ? items
      .map(
        (s) => `
        <tr>
          <td><code>${esc(s.dossier_num || "—")}</code></td>
          <td><strong>${esc(s.full_name || "—")}</strong></td>
          <td><div>${esc(s.email)}</div><div class="contact-role">${esc(s.phone || "")}</div></td>
          <td><div>${esc(s.session_choice || "—")}</div><div class="contact-role">${esc(s.level_choice || "")}</div></td>
          <td><div>${esc(s.payment_plan || "—")}</div><div class="contact-role">${[s.payment_method, s.payment_ref].filter(Boolean).map(esc).join(" · ")}</div></td>
          <td>${esc((s.submitted_at || "").replace("T", " "))}</td>
        </tr>
      `
      )
      .join("")
    : '<tr><td colspan="6" class="empty-cell">Aucune inscription enregistrée pour ce formulaire.</td></tr>';
  $("tfSubmissionsCard").scrollIntoView({ behavior: "smooth" });
}

// ---------------- ADMIN, SECURITY, GDPR & AUDIT ----------------

const _LIC_PLAN_PRESETS = {
  trial: { days: 7, price: 0, maxContacts: 500 },
  starter: { days: 30, price: 15000, maxContacts: 5000 },
  pro: { days: 30, price: 30000, maxContacts: 25000 },
  business: { days: 30, price: 55000, maxContacts: 100000 },
  lifetime: { days: 3650, price: 350000, maxContacts: 250000 },
};
let _lastGeneratedSignupUrl = "";
let _lastGeneratedLicenseId = null;
let _lastGeneratedClientPhone = "";

async function deliverLicenseViaInternalWa(licId, defaultPhone, btnEl) {
  if (!licId) {
    toast("Générez d'abord une licence.", "error");
    return;
  }
  let phone = String(defaultPhone || "").trim();
  if (!phone) {
    phone = (prompt("Numéro WhatsApp du client (ex: +228 90 00 00 00) :") || "").trim();
    if (!phone) return;
  }
  if (btnEl) btnEl.disabled = true;
  try {
    const resp = await fetch(`/api/admin/license/${licId}/deliver-whatsapp`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": getCsrfToken() || "",
      },
      body: JSON.stringify({ phone }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
      const msg = data.error || "Échec de l'envoi via WhatsApp interne.";
      toast(msg, "error");
      if (data.wa_fallback_url && confirm(`${msg}\n\nVoulez-vous ouvrir WhatsApp Web / Application (wa.me) en secours ?`)) {
        window.open(data.wa_fallback_url, "_blank", "noopener,noreferrer");
      }
      return;
    }
    toast(`✅ Clé et lien d'abonnement envoyés via WhatsApp interne à ${data.phone || phone} !`, "success");
    loadIssuedLicenses();
  } catch (e) {
    toast(e.message || "Erreur réseau.", "error");
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function _buildLicenseWaUrl(phone, clientName, plan, expDate, licenseKey, signupUrl) {
  const digits = String(phone || "").replace(/\D+/g, "");
  const msg =
    `Bonjour ${clientName || ""} 👋\n\n` +
    `Voici votre *clé d'activation ContactsHub SaaS* (MSF GROUP) :\n` +
    `• Plan : *${String(plan || "pro").toUpperCase()}*\n` +
    `• Expiration : *${expDate || ""}*\n\n` +
    `🔑 Clé : \`${licenseKey}\`\n\n` +
    `🚀 *Activer votre espace privé en 1 clic :*\n${signupUrl}\n\n` +
    `Conservez bien ce message (1 clé = 1 espace entreprise isolé).`;
  return digits ? `https://wa.me/${digits}?text=${encodeURIComponent(msg)}` : `https://wa.me/?text=${encodeURIComponent(msg)}`;
}

$("licPlan")?.addEventListener("change", () => {
  const p = _LIC_PLAN_PRESETS[$("licPlan").value];
  if (!p) return;
  if ($("licDays")) $("licDays").value = String(p.days);
  if ($("licPriceFcfa")) $("licPriceFcfa").value = String(p.price);
  if ($("licMaxContacts")) $("licMaxContacts").value = String(p.maxContacts);
});

async function loadIssuedLicenses() {
  const tbody = $("issuedLicensesTbody");
  if (!tbody) return;
  if (state.isSuperAdmin === false) return;
  try {
    const data = await api("/api/admin/license/history");
    const items = data.items || [];
    const st = data.stats || {};
    if ($("licKpiActive")) $("licKpiActive").textContent = String(st.active_count || 0);
    if ($("licKpiExpiring")) $("licKpiExpiring").textContent = String(st.expiring_soon_count || 0);
    if ($("licKpiExpired")) $("licKpiExpired").textContent = String(st.expired_or_revoked_count || 0);
    if ($("licKpiRevenue")) $("licKpiRevenue").textContent = `${Number(st.revenue_fcfa || 0).toLocaleString("fr-FR")} F`;
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucune licence client générée pour l\'instant.</td></tr>';
      return;
    }
    const baseOrigin = window.location.origin;
    tbody.innerHTML = items
      .map((l, idx) => {
        let statusBadge = '<span class="badge badge-st-unsubscribed">❌ Expirée</span>';
        if (l.revoked) {
          statusBadge = '<span class="badge badge-st-unsubscribed">⛔ Révoquée</span>';
        } else if (l.valid) {
          const leftTxt = l.exp_date === "lifetime" ? "∞" : `${l.days_left}j`;
          const cls = l.expiring_soon ? "badge-st-followup" : "badge-st-client";
          statusBadge = `<span class="badge ${cls}">${l.expiring_soon ? "⏰" : "✅"} Active (${leftTxt})</span>`;
        }
        const wsCell = l.bound_workspace_id
          ? `<span class="badge badge-st-client">WS #${esc(String(l.bound_workspace_id))}</span>${l.workspace_slug ? `<div class="subtitle" style="font-size:10.5px;margin-top:2px;"><code>/app/${esc(l.workspace_slug)}/login</code></div>` : ""}`
          : `<span class="subtitle" style="font-size:11.5px;">Non activée</span>`;
        const priceTxt = Number(l.price_fcfa || 0).toLocaleString("fr-FR") + " F";
        const contactLine = [l.client_phone, l.client_email].filter(Boolean).map(esc).join(" · ");
        return `
        <tr>
          <td><strong>${esc(l.client_name)}</strong>${contactLine ? `<div class="subtitle" style="font-size:11px;">${contactLine}</div>` : ""}</td>
          <td><code>${esc(l.plan)}</code><div class="subtitle" style="font-size:11px;">${esc(priceTxt)} · ${Number(l.max_contacts || 0).toLocaleString("fr-FR")} max</div></td>
          <td>${wsCell}</td>
          <td>${esc(l.exp_date)}<div style="margin-top:2px;">${statusBadge}</div></td>
          <td class="col-actions" style="white-space:nowrap;">
            <button class="btn btn-secondary btn-sm lic-copy-row" data-idx="${idx}" title="Copier la clé">📋</button>
            <button class="btn btn-secondary btn-sm lic-signup-row" data-idx="${idx}" title="Copier le lien d'activation /signup">🔗</button>
            ${l.workspace_slug ? `<button class="btn btn-secondary btn-sm lic-login-row" data-idx="${idx}" title="Copier le lien privé /app/${esc(l.workspace_slug)}/login">🔐</button>` : ""}
            <button class="btn btn-secondary btn-sm lic-wa-row" data-idx="${idx}" title="Livrer via WhatsApp interne">💬</button>
            <button class="btn btn-primary btn-sm lic-renew-row" data-idx="${idx}" title="Renouveler +30j">🔄 +30j</button>
            ${l.revoked
              ? `<button class="btn btn-secondary btn-sm lic-reactivate-row" data-idx="${idx}" title="Réactiver">✅</button>`
              : `<button class="btn btn-ghost btn-sm lic-revoke-row" data-idx="${idx}" title="Révoquer / Bloquer">⛔</button>`}
          </td>
        </tr>`;
      })
      .join("");
    tbody.querySelectorAll(".lic-copy-row").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const l = items[Number(btn.dataset.idx)];
        try { await navigator.clipboard.writeText(l.license_key); toast("Clé copiée !", "success"); } catch { }
      });
    });
    tbody.querySelectorAll(".lic-signup-row").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const l = items[Number(btn.dataset.idx)];
        const url = `${baseOrigin}/signup?key=${encodeURIComponent(l.license_key)}`;
        try { await navigator.clipboard.writeText(url); toast("Lien d'activation /signup copié !", "success"); } catch { }
      });
    });
    tbody.querySelectorAll(".lic-login-row").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const l = items[Number(btn.dataset.idx)];
        if (!l || !l.workspace_slug) return;
        const url = `${baseOrigin}/app/${l.workspace_slug}/login`;
        try { await navigator.clipboard.writeText(url); toast("Lien de connexion privé copié !", "success"); } catch { }
      });
    });
    tbody.querySelectorAll(".lic-wa-row").forEach((btn) => {
      btn.addEventListener("click", () => {
        const l = items[Number(btn.dataset.idx)];
        if (!l) return;
        deliverLicenseViaInternalWa(l.id, l.client_phone || "", btn);
      });
    });
    tbody.querySelectorAll(".lic-renew-row").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const l = items[Number(btn.dataset.idx)];
        btn.disabled = true;
        try {
          const res = await api(`/api/admin/license/${l.id}/renew`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ days: 30 }),
          });
          _lastGeneratedSignupUrl = res.signup_url || `${baseOrigin}/signup?key=${encodeURIComponent(res.license_key)}`;
          _lastGeneratedLicenseId = res.id || l.id;
          _lastGeneratedClientPhone = l.client_phone || "";
          if ($("generatedLicenseOut")) {
            $("generatedLicenseOut").value = res.license_key;
            $("generatedLicenseOut").classList.remove("hidden");
          }
          $("copyLicenseBtn")?.classList.remove("hidden");
          $("copyLicenseSignupBtn")?.classList.remove("hidden");
          $("sendLicenseWaBtn")?.classList.remove("hidden");
          toast(res.auto_applied_workspace_id
            ? `Clé renouvelée +30j & appliquée automatiquement à WS #${res.auto_applied_workspace_id} !`
            : `Clé renouvelée +30j pour ${l.client_name} !`, "success");
          loadIssuedLicenses();
        } catch (e) {
          toast(e.message, "error");
        } finally {
          btn.disabled = false;
        }
      });
    });
    tbody.querySelectorAll(".lic-revoke-row").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const l = items[Number(btn.dataset.idx)];
        if (!confirm(`Révoquer la licence de ${l.client_name} ? Son accès sera immédiatement bloqué.`)) return;
        try {
          await api(`/api/admin/license/${l.id}/revoke`, { method: "POST" });
          toast(`Licence de ${l.client_name} révoquée.`, "success");
          loadIssuedLicenses();
        } catch (e) { toast(e.message, "error"); }
      });
    });
    tbody.querySelectorAll(".lic-reactivate-row").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const l = items[Number(btn.dataset.idx)];
        try {
          await api(`/api/admin/license/${l.id}/reactivate`, { method: "POST" });
          toast(`Licence de ${l.client_name} réactivée !`, "success");
          loadIssuedLicenses();
        } catch (e) { toast(e.message, "error"); }
      });
    });
  } catch { }
}

async function checkClientLicenseBanner() {
  const banner = $("licenseExpiryBanner");
  const textEl = $("licenseExpiryBannerText");
  if (!banner || !textEl) return;
  try {
    const lic = await api("/api/admin/license");
    if (lic.required && lic.valid && lic.exp !== "lifetime" && Number(lic.days_left) <= 7) {
      textEl.textContent = `⚠️ Votre abonnement ${String(lic.plan || "").toUpperCase()} expire dans ${lic.days_left} jour(s) (${lic.exp}). Renouvelez pour éviter toute coupure.`;
      banner.classList.remove("hidden");
    } else {
      banner.classList.add("hidden");
    }
  } catch { }
}

async function loadAdminLicense() {
  loadIssuedLicenses();
  checkClientLicenseBanner();
  try {
    const lic = await api("/api/admin/license");
    const el = $("adminLicenseSummary");
    if (!el) return;
    if (lic.valid) {
      const expTxt = lic.exp === "lifetime" || lic.exp === "illimité" ? "Illimité" : `Expire le ${lic.exp} (${lic.days_left} j restants)`;
      el.innerHTML = `<span class="badge badge-st-client">✅ Active</span> <strong>${esc(lic.client || "Instance")}</strong> · Plan <code>${esc(lic.plan || "owner")}</code> · ${esc(expTxt)}`;
    } else {
      el.innerHTML = `<span class="badge badge-st-unsubscribed">⚠️ Expirée / Inactive</span> ${esc(lic.error || "")}`;
    }
  } catch { }
}

$("genLicenseBtn")?.addEventListener("click", async () => {
  try {
    const clientName = $("licClientName")?.value?.trim() || "Client ContactsHub";
    const clientPhone = $("licClientPhone")?.value?.trim() || "";
    const clientEmail = $("licClientEmail")?.value?.trim() || "";
    const res = await api("/api/admin/license/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        client_name: clientName,
        client_phone: clientPhone,
        client_email: clientEmail,
        plan: $("licPlan")?.value || "pro",
        price_fcfa: Number($("licPriceFcfa")?.value || 0),
        days: Number($("licDays")?.value || 30),
        max_contacts: Number($("licMaxContacts")?.value || 25000),
      }),
    });
    const out = $("generatedLicenseOut");
    const copyBtn = $("copyLicenseBtn");
    const signupBtn = $("copyLicenseSignupBtn");
    const waBtn = $("sendLicenseWaBtn");
    _lastGeneratedSignupUrl = res.signup_url || `${window.location.origin}/signup?key=${encodeURIComponent(res.license_key || "")}`;
    _lastGeneratedLicenseId = res.id || null;
    _lastGeneratedClientPhone = clientPhone;
    if (out) {
      out.value = res.license_key || "";
      out.classList.remove("hidden");
    }
    copyBtn?.classList.remove("hidden");
    signupBtn?.classList.remove("hidden");
    waBtn?.classList.remove("hidden");
    toast(`Clé générée pour ${res.payload?.client} (expire : ${res.payload?.exp}) !`, "success");
    loadIssuedLicenses();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("sendLicenseWaBtn")?.addEventListener("click", (e) => {
  deliverLicenseViaInternalWa(_lastGeneratedLicenseId, _lastGeneratedClientPhone || $("licClientPhone")?.value?.trim() || "", e.currentTarget);
});

$("copyLicenseSignupBtn")?.addEventListener("click", async () => {
  if (!_lastGeneratedSignupUrl) return;
  try {
    await navigator.clipboard.writeText(_lastGeneratedSignupUrl);
    toast("Lien d'activation /signup copié !", "success");
  } catch { }
});

$("copyLicenseBtn")?.addEventListener("click", async () => {
  const val = $("generatedLicenseOut")?.value || "";
  if (!val) return;
  try {
    await navigator.clipboard.writeText(val);
    toast("Clé de licence copiée !", "success");
  } catch {
    $("generatedLicenseOut")?.select();
    document.execCommand("copy");
    toast("Clé copiée !", "success");
  }
});

async function loadIntegrationsHealth() {
  const grid = $("integrationsHealthGrid");
  if (!grid) return;
  try {
    const res = await api("/api/admin/integrations-health");
    const items = res.items || [];
    grid.innerHTML = items
      .map(
        (it) => `
        <div class="callout-soft" style="padding:12px 14px;border-radius:10px;display:flex;justify-content:space-between;align-items:center;gap:10px;">
          <div style="min-width:0;">
            <div style="font-weight:700;font-size:13px;">${it.ok ? "🟢" : "🟠"} ${esc(it.name)}</div>
            <div class="subtitle" style="font-size:12px;margin-top:2px;">${esc(it.detail || "")}</div>
          </div>
          <button type="button" class="btn btn-ghost btn-sm health-goto-btn" data-tab="${esc(it.tab || "admin")}">Ouvrir →</button>
        </div>
      `
      )
      .join("");
    grid.querySelectorAll(".health-goto-btn").forEach((b) => {
      b.addEventListener("click", () => switchTab(b.dataset.tab));
    });
  } catch (_) { }
}
$("refreshHealthGridBtn")?.addEventListener("click", loadIntegrationsHealth);

async function applyClientWhiteLabelGuard() {
  if (state.isSuperAdmin !== false) return;
  let bizName = "Votre Entreprise";
  let wsSlug = "";
  let wsLoginUrl = "";
  try {
    const wsData = await api("/api/workspaces");
    if (wsData?.current?.name) bizName = wsData.current.name.trim();
    if (wsData?.current?.slug) wsSlug = wsData.current.slug.trim();
    if (wsData?.login_url) wsLoginUrl = wsData.login_url;
  } catch { }
  if (wsSlug) {
    state.workspaceSlug = wsSlug;
    const adminTab = $("tab-admin");
    if (adminTab && !$("wsPrivateLoginCard")) {
      const card = document.createElement("div");
      card.id = "wsPrivateLoginCard";
      card.className = "card";
      card.style.cssText = "padding:18px;margin-bottom:16px;border-top:4px solid #0f766e;";
      const privateUrl = wsLoginUrl || `${window.location.origin}/app/${wsSlug}/login`;
      const pubLinks = [
        ["🛍️ Boutique", `/c/${wsSlug}/catalogue`],
        ["📅 RDV", `/c/${wsSlug}/rdv`],
        ["💳 Paiement", `/c/${wsSlug}/payer`],
        ["⭐ Avis", `/c/${wsSlug}/avis`],
      ];
      card.innerHTML = `
        <h3 style="margin:0 0 4px;">🔐 Lien de Connexion Privé &amp; Liens Publics de votre Entreprise</h3>
        <p class="subtitle" style="margin:0 0 10px;">Partagez le lien de connexion uniquement à votre équipe. Les liens publics ci-dessous affichent automatiquement <strong>votre marque</strong>.</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px;">
          <input type="text" id="wsPrivateLoginInput" class="input" readonly value="${esc(privateUrl)}" style="flex:1;min-width:240px;font-family:ui-monospace,monospace;font-size:12.5px;" />
          <button type="button" class="btn btn-primary btn-sm" id="wsPrivateLoginCopyBtn">📋 Copier le lien</button>
          <a href="${esc(privateUrl)}" target="_blank" rel="noopener noreferrer" class="btn btn-secondary btn-sm">↗️ Tester</a>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          ${pubLinks.map(([lbl, p]) => `<button type="button" class="btn btn-secondary btn-xs ws-pub-copy-btn" data-url="${esc(window.location.origin + p)}">${lbl} · Copier</button>`).join("")}
        </div>
      `;
      const qrCard = $("wsPaymentQrCard");
      if (qrCard && qrCard.parentNode === adminTab) {
        adminTab.insertBefore(card, qrCard);
      } else {
        adminTab.prepend(card);
      }
      $("wsPrivateLoginCopyBtn")?.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(privateUrl);
          toast("Lien de connexion privé copié !", "success");
        } catch {
          $("wsPrivateLoginInput")?.select();
          toast("Sélectionnez et copiez le lien.", "info");
        }
      });
      card.querySelectorAll(".ws-pub-copy-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(btn.dataset.url);
            toast("Lien public de votre entreprise copié !", "success");
          } catch { }
        });
      });
    }
  }
  document.title = `${bizName} — CRM, WhatsApp & Pilotage`;
  if ($("brandName")) $("brandName").textContent = bizName;
  if ($("mobileBrandTitle")) $("mobileBrandTitle").textContent = bizName;

  // Hide owner-specific presets & shortcuts
  $("loadMsfPresentationBtn")?.classList.add("hidden");
  $("waQuickFlyerSelect")?.classList.add("hidden");
  document.querySelectorAll('option[value*="cba-ambassadors"], option[value*="bootcamp-ia-anglais"], option[value*="msf-kid-program"], option[value*="program-aspire"]').forEach((opt) => opt.remove());
  document.querySelectorAll("select option").forEach((opt) => {
    if (/MSF|cba-ambassadors/i.test(opt.textContent || "") || /MSF|cba-ambassadors/i.test(opt.value || "")) {
      opt.remove();
    }
  });
  document.querySelectorAll('[data-subtab="evt-scorpion"], a[href="/rejoindre-msf"], a[href="/scorpion/vouchers/print"]').forEach((el) => el.classList.add("hidden"));
  $("subtab-evt-scorpion")?.classList.add("hidden");

  // Scrub hardcoded owner values & placeholders inside client workspaces
  document.querySelectorAll("input, textarea").forEach((el) => {
    const v = el.value || "";
    if (/MSF'S English|Av[eé]dji|MSF-2026|micro\.optima\.workshops/i.test(v)) {
      el.value = el.id === "tfOrgName" ? bizName : "";
    }
    const ph = el.getAttribute("placeholder") || "";
    if (/micro\.optima|sylvestre|adelin|msf|av[eé]dji|ago[eè]|@msf_english/i.test(ph)) {
      el.setAttribute("placeholder", "");
    }
  });
  document.querySelectorAll('option[value="Avédji"], option[value="Agoè"]').forEach((opt) => {
    opt.textContent = opt.value === "Avédji" ? "Site 1" : "Site 2";
  });
  document.querySelectorAll('option[value="transfer_to_agoe"]').forEach((opt) => { opt.textContent = "🚚 Transfert Site 1 → Site 2"; });
  document.querySelectorAll('option[value="transfer_to_avedji"]').forEach((opt) => { opt.textContent = "🚚 Transfert Site 2 → Site 1"; });
  document.querySelectorAll("h1, h2, h3, th, .subtitle, .exec-kpi-sub, strong, button, code, p, span, label").forEach((el) => {
    if (el.children.length > 0) return;
    const t = el.textContent || "";
    if (!/MSF|YAO OSSENTINI|71636346|66b2ea38|Av[eé]dji|Ago[eè]/i.test(t)) return;
    el.textContent = t
      .replace(/MSF'S English Learning Academy/gi, bizName)
      .replace(/MSF GROUP/gi, bizName)
      .replace(/9 profils MSF/gi, "Votre équipe")
      .replace(/9 membres MSF/gi, "Votre équipe")
      .replace(/Stock Av[eé]dji/gi, "Stock Site 1")
      .replace(/Stock Ago[eè]/gi, "Stock Site 2")
      .replace(/Av[eé]dji\s*\/\s*Ago[eè]/gi, "Site 1 / Site 2")
      .replace(/Av[eé]dji\s*·\s*Ago[eè]/gi, "Site 1 · Site 2")
      .replace(/YAO OSSENTINI MAWOUGNA/gi, "votre compte")
      .replace(/\+22871636346/g, "votre numéro")
      .replace(/66b2ea38-5d83-4e84-b3d7-e7470b5407dc/gi, "votre alias Flooz")
      .replace(/MSF/g, bizName);
  });
}

async function ensureWorkspacePaymentQrCard() {
  const adminTab = $("tab-admin");
  if (!adminTab) return;
  let card = $("wsPaymentQrCard");
  if (!card) {
    card = document.createElement("div");
    card.id = "wsPaymentQrCard";
    card.className = "card";
    card.style.cssText = "padding:18px;margin-bottom:16px;border-top:4px solid #006e89;";
    card.innerHTML = `
      <h3 style="margin:0 0 4px;">💳 Mes Moyens de Paiement Mobile Money (Mixx by Yas &amp; Flooz)</h3>
      <p class="subtitle" style="margin:0 0 12px;">Chaque entreprise configure ses propres numéros et QR Codes : ils apparaissent uniquement sur <strong>vos</strong> formulaires, devis et catalogue.</p>
      <div class="form-grid">
        <label class="field"><span>Titulaire Mixx by Yas / TMoney</span><input type="text" id="pqMixxHolder" class="input" placeholder="Nom affiché" /></label>
        <label class="field"><span>Numéro / Alias Mixx by Yas</span><input type="text" id="pqMixxAlias" class="input" placeholder="+228 90 00 00 00" /></label>
        <label class="field"><span>Image QR Mixx by Yas</span><div style="display:flex;gap:6px;"><input type="text" id="pqMixxUrl" class="input" readonly placeholder="Aucun QR importé" /><button type="button" class="btn btn-secondary btn-sm" id="pqMixxUploadBtn">📤 QR</button><input type="file" id="pqMixxFile" accept=".png,.jpg,.jpeg,.webp" style="display:none;" /></div></label>
        <label class="field"><span>Libellé / Titulaire Flooz</span><input type="text" id="pqFloozHolder" class="input" placeholder="Nom affiché Flooz" /></label>
        <label class="field"><span>Numéro / Alias Flooz</span><input type="text" id="pqFloozAlias" class="input" placeholder="+228 96 00 00 00 ou UUID PI-SPI" /></label>
        <label class="field"><span>Image QR Flooz</span><div style="display:flex;gap:6px;"><input type="text" id="pqFloozUrl" class="input" readonly placeholder="Aucun QR importé" /><button type="button" class="btn btn-secondary btn-sm" id="pqFloozUploadBtn">📤 QR</button><input type="file" id="pqFloozFile" accept=".png,.jpg,.jpeg,.webp" style="display:none;" /></div></label>
      </div>
      <div style="margin-top:10px;"><button type="button" class="btn btn-primary btn-sm" id="pqSaveBtn">💾 Enregistrer mes moyens de paiement</button></div>
    `;
    const anchor = $("resellerConsoleBlock")?.closest(".card");
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(card, anchor.nextSibling);
    else adminTab.appendChild(card);

    const bindQrUpload = (btnId, fileId, provider, outId) => {
      $(btnId)?.addEventListener("click", () => $(fileId)?.click());
      $(fileId)?.addEventListener("change", async () => {
        const f = $(fileId)?.files?.[0];
        if (!f) return;
        const fd = new FormData();
        fd.append("provider", provider);
        fd.append("file", f);
        try {
          const r = await fetch("/api/workspace/payment-qr/upload", {
            method: "POST",
            headers: { "X-CSRF-Token": getCsrfToken() || "" },
            body: fd,
          });
          const d = await r.json();
          if (!r.ok || !d.ok) throw new Error(d.error || "Erreur upload QR");
          if ($(outId)) $(outId).value = d.url;
          toast(`QR ${provider.toUpperCase()} importé !`, "success");
        } catch (err) { toast(err.message, "error"); }
      });
    };
    bindQrUpload("pqMixxUploadBtn", "pqMixxFile", "mixx", "pqMixxUrl");
    bindQrUpload("pqFloozUploadBtn", "pqFloozFile", "flooz", "pqFloozUrl");
    $("pqSaveBtn")?.addEventListener("click", async () => {
      try {
        await api("/api/workspace/payment-qr", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mixx_holder: $("pqMixxHolder")?.value?.trim() || "",
            mixx_alias: $("pqMixxAlias")?.value?.trim() || "",
            mixx_qr_url: $("pqMixxUrl")?.value?.trim() || "",
            flooz_holder: $("pqFloozHolder")?.value?.trim() || "",
            flooz_alias: $("pqFloozAlias")?.value?.trim() || "",
            flooz_qr_url: $("pqFloozUrl")?.value?.trim() || "",
          }),
        });
        toast("✅ Vos moyens de paiement Mobile Money sont enregistrés !", "success");
      } catch (err) { toast(err.message, "error"); }
    });
  }
  try {
    const pq = await api("/api/workspace/payment-qr");
    if ($("pqMixxHolder")) $("pqMixxHolder").value = pq.mixx_holder || "";
    if ($("pqMixxAlias")) $("pqMixxAlias").value = pq.mixx_alias || "";
    if ($("pqMixxUrl")) $("pqMixxUrl").value = pq.mixx_qr_url || "";
    if ($("pqFloozHolder")) $("pqFloozHolder").value = pq.flooz_holder || "";
    if ($("pqFloozAlias")) $("pqFloozAlias").value = pq.flooz_alias || "";
    if ($("pqFloozUrl")) $("pqFloozUrl").value = pq.flooz_qr_url || "";
  } catch { }
}

async function loadAdmin() {
  loadIntegrationsHealth();
  try {
    const data = await api("/api/admin/status");
    state.isAdmin = !data.auth_enabled || (data.current_user?.role === "admin");
    state.isSuperAdmin = Boolean(data.is_super_admin);
    $("authEnabledToggle").checked = Boolean(data.auth_enabled);
    $("logoutBtn").classList.toggle("hidden", !data.auth_enabled);
    $("resellerConsoleBlock")?.classList.toggle("hidden", !state.isSuperAdmin);
    $("multiTenantAdminBlock")?.classList.toggle("hidden", !state.isSuperAdmin);
    $("authEnabledToggleWrap")?.classList.toggle("hidden", !state.isSuperAdmin);
    $("workspaceSwitcher")?.classList.toggle("hidden", !state.isSuperAdmin);
    // Hide SaaS reseller links & owner-specific MSF hardcoded media for paying client workspaces
    document.querySelectorAll('#tab-admin a[href="/landing"], #tab-admin a[href="/signup"], #showLandingQrBtn, #showRdvQrBtn').forEach((el) => {
      el.classList.toggle("hidden", !state.isSuperAdmin);
    });
    if (!state.isSuperAdmin) {
      document.querySelectorAll('#bcMediaUrl option[value*="/static/flyers/"]').forEach((opt) => opt.remove());
      document.querySelectorAll('img[src*="cba-ambassadors.jpg"], a[href*="cba-ambassadors.jpg"]').forEach((el) => {
        el.style.display = "none";
      });
    }
function ensureChangePasswordCard() {
  const adminTab = $("tab-admin");
  if (!adminTab || $("changeMyPwdCard")) return;
  const card = document.createElement("div");
  card.id = "changeMyPwdCard";
  card.className = "card";
  card.style.cssText = "padding:18px;margin-bottom:16px;border-top:4px solid #334155;";
  card.innerHTML = `
    <h3 style="margin:0 0 4px;">🔑 Changer mon mot de passe</h3>
    <p class="subtitle" style="margin:0 0 10px;">Modifiez votre mot de passe personnel (minimum 6 caractères).</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
      <input type="password" id="myCurPwd" class="input" placeholder="Mot de passe actuel" style="flex:1;min-width:160px;" />
      <input type="password" id="myNewPwd" class="input" placeholder="Nouveau (min. 6 car.)" style="flex:1;min-width:160px;" />
      <input type="password" id="myNewPwd2" class="input" placeholder="Confirmer nouveau" style="flex:1;min-width:160px;" />
      <button type="button" class="btn btn-primary btn-sm" id="saveMyPwdBtn">Enregistrer</button>
    </div>
  `;
  adminTab.prepend(card);
  $("saveMyPwdBtn")?.addEventListener("click", async () => {
    const cur = $("myCurPwd")?.value || "";
    const n1 = $("myNewPwd")?.value || "";
    const n2 = $("myNewPwd2")?.value || "";
    if (n1.length < 6) return toast("Le nouveau mot de passe doit contenir au moins 6 caractères.", "error");
    if (n1 !== n2) return toast("La confirmation ne correspond pas.", "error");
    try {
      await api("/api/admin/me/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password: cur, new_password: n1 }),
      });
      if ($("myCurPwd")) $("myCurPwd").value = "";
      if ($("myNewPwd")) $("myNewPwd").value = "";
      if ($("myNewPwd2")) $("myNewPwd2").value = "";
      toast("✅ Mot de passe mis à jour !", "success");
    } catch (e) {
      toast(e.message, "error");
    }
  });
}

    ensureWorkspacePaymentQrCard();
    ensureChangePasswordCard();
    applyClientWhiteLabelGuard();
    loadAdminLicense();

    const uTbody = $("usersTbody");
    if (!data.users.length) {
      uTbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Aucun compte créé (accès local libre).</td></tr>';
    } else {
      uTbody.innerHTML = data.users
        .map(
          (u) => `
          <tr>
            <td><strong>${esc(u.username)}</strong></td>
            <td>${esc(u.display_name)}</td>
            <td><span class="badge badge-tag">${esc(u.role)}</span></td>
            <td class="col-actions" style="white-space:nowrap;">
              <button class="icon-btn reset-pwd-user-btn" data-id="${u.id}" data-username="${esc(u.username)}" title="Réinitialiser le mot de passe">🔑</button>
              <button class="icon-btn danger del-user-btn" data-id="${u.id}" title="Supprimer">🗑</button>
            </td>
          </tr>
        `
        )
        .join("");
      uTbody.querySelectorAll(".reset-pwd-user-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const uname = btn.dataset.username || "";
          const np = prompt(`Nouveau mot de passe pour "${uname}" (min. 6 caractères) :`);
          if (!np) return;
          if (np.length < 6) return toast("Minimum 6 caractères requis.", "error");
          try {
            await api(`/api/admin/users/${btn.dataset.id}/reset-password`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ new_password: np }),
            });
            toast(`✅ Mot de passe réinitialisé pour ${uname} !`, "success");
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
      uTbody.querySelectorAll(".del-user-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Supprimer cet utilisateur ?")) return;
          await api(`/api/admin/users/${btn.dataset.id}`, { method: "DELETE" });
          toast("Utilisateur supprimé", "success");
          loadAdmin();
        });
      });
    }

    const aTbody = $("auditTbody");
    if (!data.audits.length) {
      aTbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Aucun événement dans le journal d\'audit.</td></tr>';
    } else {
      aTbody.innerHTML = data.audits
        .map(
          (a) => `
          <tr>
            <td>${esc(a.created_at.replace("T", " "))}</td>
            <td><strong>${esc(a.username)}</strong></td>
            <td><span class="badge badge-manual">${esc(a.action)}</span></td>
            <td>${esc(a.detail)}</td>
          </tr>
        `
        )
        .join("");
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

$("refreshAdminBtn").addEventListener("click", loadAdmin);

$("addUserBtn").addEventListener("click", async () => {
  try {
    await api("/api/admin/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: $("uUsername").value.trim(),
        display_name: $("uDisplay").value.trim(),
        password: $("uPassword").value,
        role: $("uRole").value,
      }),
    });
    $("uUsername").value = "";
    $("uDisplay").value = "";
    $("uPassword").value = "";
    toast("Utilisateur créé avec succès !", "success");
    loadAdmin();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("authEnabledToggle").addEventListener("change", async (e) => {
  const enabled = e.target.checked;
  try {
    await api("/api/admin/auth-toggle", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    toast(enabled ? "Protection par mot de passe activée !" : "Protection désactivée (mode local libre).", "success");
    loadAdmin();
  } catch (err) {
    e.target.checked = !enabled;
    toast(err.message, "error");
  }
});

$("gdprExportBtn").addEventListener("click", () => {
  const em = $("gdprEmailInput").value.trim();
  if (!em) return toast("Saisissez une adresse email.", "error");
  window.location.href = `/api/gdpr/export?email=${encodeURIComponent(em)}`;
});

$("gdprForgetBtn").addEventListener("click", async () => {
  const em = $("gdprEmailInput").value.trim();
  if (!em) return toast("Saisissez une adresse email.", "error");
  if (!confirm(`Effacer définitivement toutes les données liées à ${em} (Droit à l'oubli RGPD) ?`)) return;
  try {
    await api("/api/gdpr/forget", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: em }),
    });
    $("gdprEmailInput").value = "";
    toast(`Données effacées définitivement pour ${em}.`, "success");
    loadAdmin();
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- SAAS WORKSPACES, WHITE-LABEL, ONBOARDING, WYSIWYG & IMAP AUTO-STOP ----------------

let currentWorkspace = null;

function applyWorkspaceBranding(ws) {
  if (!ws) return;
  currentWorkspace = ws;
  const name = ws.name || "MSF GROUP";
  const tagline = ws.tagline || "Learn. Innovate. Transform.";
  const color = ws.primary_color || "#006e89";
  document.documentElement.style.setProperty("--primary", color);
  document.title = `${name} — Plateforme de Pilotage, CRM & Académie`;
  if ($("brandName")) $("brandName").textContent = name;
  if ($("mobileBrandTitle")) $("mobileBrandTitle").textContent = name;
  if ($("brandTagline")) $("brandTagline").textContent = tagline;
  if ($("brandIcon")) {
    const safeLogo = ws.logo_url && safeUrl(ws.logo_url) !== "#" ? safeUrl(ws.logo_url) : "";
    if (safeLogo) {
      $("brandIcon").classList.add("has-logo");
      $("brandHeader")?.classList.add("has-logo");
      $("brandIcon").style.background = "";
      $("brandIcon").innerHTML = `<img src="${esc(safeLogo)}" alt="${esc(name)}" />`;
    } else {
      $("brandIcon").classList.remove("has-logo");
      $("brandHeader")?.classList.remove("has-logo");
      $("brandIcon").textContent = (name.trim()[0] || "@").toUpperCase();
      $("brandIcon").style.background = color;
    }
  }
  // Fill Admin White-Label fields
  if ($("wsName")) $("wsName").value = ws.name || "";
  if ($("wsTagline")) $("wsTagline").value = ws.tagline || "";
  if ($("wsLogoUrl")) $("wsLogoUrl").value = ws.logo_url || "";
  updateWsLogoPreview(ws.logo_url || "");
  if ($("wsPrimaryColor")) $("wsPrimaryColor").value = color;
  if ($("wsPrimaryColorHex")) $("wsPrimaryColorHex").value = color;
  if ($("wsCurrency")) $("wsCurrency").value = ws.currency || "FCFA";
  if ($("wsPublicBaseUrl")) $("wsPublicBaseUrl").value = ws.public_base_url || "";
  if ($("wsEmailSignature")) $("wsEmailSignature").value = ws.email_signature || "";
  if ($("wsImapHost")) $("wsImapHost").value = ws.imap_host || "";
  if ($("wsImapPort")) $("wsImapPort").value = ws.imap_port || 993;
  if ($("wsImapUser")) $("wsImapUser").value = ws.imap_username || "";
  if ($("wsImapPass")) $("wsImapPass").value = "";
}

async function loadWorkspaces() {
  try {
    const data = await api("/api/workspaces");
    applyWorkspaceBranding(data.current);
    const sel = $("workspaceSwitcher");
    if (sel) {
      sel.innerHTML = (data.items || [])
        .map((w) => `<option value="${w.id}" ${w.id === data.current.id ? "selected" : ""}>${esc(w.name)} (${w.contacts_count})</option>`)
        .join("");
    }
    if ($("wsListSummary")) {
      $("wsListSummary").textContent = `${(data.items || []).length} espace(s) actif(s) — Espace courant : ${data.current.name} (Plan ${(data.current.plan || "pro").toUpperCase()})`;
    }
  } catch (e) {
    console.warn("Workspace load error:", e);
  }
}

$("workspaceSwitcher")?.addEventListener("change", async (e) => {
  try {
    const res = await api("/api/workspaces/switch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ workspace_id: Number(e.target.value) }),
    });
    applyWorkspaceBranding(res.workspace);
    toast(`Espace actif : ${res.workspace.name}`, "success");
    refreshAll();
    if (!$("tab-crm").classList.contains("hidden")) loadKanban();
  } catch (err) {
    toast(err.message, "error");
  }
});

async function createNewWorkspacePrompt(nameVal) {
  const name = (nameVal || prompt("Nom du nouvel espace client SaaS (ex: Académie Alpha) :") || "").trim();
  if (!name) return;
  try {
    const res = await api("/api/workspaces", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    toast(`Espace SaaS "${res.workspace.name}" créé et activé !`, "success");
    if ($("newWsNameInput")) $("newWsNameInput").value = "";
    await loadWorkspaces();
    refreshAll();
  } catch (err) {
    toast(err.message, "error");
  }
}

$("quickNewWsBtn")?.addEventListener("click", () => createNewWorkspacePrompt());
$("createWorkspaceBtn")?.addEventListener("click", () => createNewWorkspacePrompt($("newWsNameInput")?.value));

$("wsPrimaryColor")?.addEventListener("input", (e) => {
  if ($("wsPrimaryColorHex")) $("wsPrimaryColorHex").value = e.target.value;
});
$("wsPrimaryColorHex")?.addEventListener("input", (e) => {
  if (/^#[0-9a-fA-F]{6}$/.test(e.target.value) && $("wsPrimaryColor")) {
    $("wsPrimaryColor").value = e.target.value;
  }
});

$("saveBrandingBtn")?.addEventListener("click", async () => {
  try {
    const payload = {
      name: $("wsName").value.trim(),
      tagline: $("wsTagline").value.trim(),
      logo_url: $("wsLogoUrl").value.trim(),
      primary_color: $("wsPrimaryColorHex").value.trim() || $("wsPrimaryColor").value,
      currency: $("wsCurrency").value,
      public_base_url: $("wsPublicBaseUrl").value.trim(),
      email_signature: $("wsEmailSignature").value,
      imap_host: $("wsImapHost").value.trim(),
      imap_port: Number($("wsImapPort").value || 993),
      imap_username: $("wsImapUser").value.trim(),
    };
    const imapPass = $("wsImapPass").value;
    if (imapPass) payload.imap_password = imapPass;
    const res = await api("/api/workspaces/current", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    applyWorkspaceBranding(res.workspace);
    await loadWorkspaces();
    toast("Marque blanche & configuration SaaS enregistrées !", "success");
  } catch (err) {
    toast(err.message, "error");
  }
});

// IMAP Reply & Bounce Auto-Stop trigger
$("checkSeqRepliesBtn")?.addEventListener("click", async () => {
  const btn = $("checkSeqRepliesBtn");
  btn.disabled = true;
  btn.textContent = "⏳ Scan IMAP en cours…";
  try {
    const res = await api("/api/sequences/check-replies", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    toast(
      `IMAP scanné (${res.scanned} emails) : ${res.replies_stopped} réponse(s) stoppée(s), ${res.bounces_stopped} bounce(s) détecté(s).`,
      "success"
    );
    loadSequences();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "📥 Vérifier réponses & bounces (IMAP)";
  }
});

// WYSIWYG Email Composer sync
let wysiwygHtmlMode = false;
const wyEditor = $("tplBodyVisual");
const wyRaw = $("tplBody");

function syncWysiwygToTextarea() {
  if (!wyEditor || !wyRaw || wysiwygHtmlMode) return;
  wyRaw.value = wyEditor.innerHTML;
}
wyEditor?.addEventListener("input", syncWysiwygToTextarea);

$("toggleWysiwygModeBtn")?.addEventListener("click", () => {
  if (!wyEditor || !wyRaw) return;
  wysiwygHtmlMode = !wysiwygHtmlMode;
  if (wysiwygHtmlMode) {
    wyRaw.value = wyEditor.innerHTML;
    wyEditor.classList.add("hidden");
    wyRaw.classList.remove("hidden");
    $("toggleWysiwygModeBtn").textContent = "👁 Mode Visuel";
  } else {
    wyEditor.innerHTML = sanitizeHtml(wyRaw.value);
    wyRaw.classList.add("hidden");
    wyEditor.classList.remove("hidden");
    $("toggleWysiwygModeBtn").textContent = "</> Mode HTML";
  }
});

$("wysiwygToolbar")?.querySelectorAll("button[data-cmd]").forEach((btn) => {
  btn.addEventListener("click", () => {
    wyEditor?.focus();
    document.execCommand(btn.dataset.cmd, false, null);
    syncWysiwygToTextarea();
  });
});

$("wysiwygToolbar")?.querySelectorAll("button[data-var]").forEach((btn) => {
  btn.addEventListener("click", () => {
    wyEditor?.focus();
    document.execCommand("insertText", false, btn.dataset.var);
    syncWysiwygToTextarea();
  });
});

$("wyInsertLinkBtn")?.addEventListener("click", () => {
  const url = prompt("URL du lien (ex: https://...):", "https://");
  if (!url) return;
  wyEditor?.focus();
  document.execCommand("createLink", false, url.trim());
  syncWysiwygToTextarea();
});

$("wyInsertCtaBtn")?.addEventListener("click", () => {
  const label = prompt("Texte du bouton CTA :", "Je m'inscris maintenant");
  if (!label) return;
  const url = prompt("Lien du bouton :", "https://");
  if (!url) return;
  const color = currentWorkspace?.primary_color || "#0077e6";
  const ctaHtml = `<p style="margin:14px 0;"><a href="${esc(url.trim())}" style="display:inline-block;background:${esc(color)};color:#ffffff;padding:10px 18px;border-radius:8px;text-decoration:none;font-weight:600;">${esc(label.trim())}</a></p>`;
  wyEditor?.focus();
  document.execCommand("insertHTML", false, ctaHtml);
  syncWysiwygToTextarea();
});

// Onboarding Wizard (3 steps)
function setOnboardingStep(step) {
  [1, 2, 3].forEach((n) => {
    $(`obPanel${n}`)?.classList.toggle("hidden", n !== step);
    document.querySelector(`.ob-step[data-ob="${n}"]`)?.classList.toggle("active", n === step);
  });
}

function openOnboardingWizard() {
  const ws = currentWorkspace || {};
  if ($("obName")) $("obName").value = ws.name || "MSF'S English Learning Academy";
  if ($("obTagline")) $("obTagline").value = ws.tagline || "CRM, Inscriptions & Croissance";
  if ($("obColor")) $("obColor").value = ws.primary_color || "#0077e6";
  if ($("obCurrency")) $("obCurrency").value = ws.currency || "FCFA";
  if ($("obBaseUrl")) $("obBaseUrl").value = ws.public_base_url || "";
  if ($("obImapHost")) $("obImapHost").value = ws.imap_host || "imap.gmail.com";
  if ($("obImapUser")) $("obImapUser").value = ws.imap_username || "";
  if ($("obImapPass")) $("obImapPass").value = "";
  if ($("obContactsSummary")) {
    $("obContactsSummary").textContent = `${$("statTotal")?.textContent || "0"} contacts dans l'espace "${ws.name || "MSF"}"`;
  }
  setOnboardingStep(1);
  $("onboardingModal")?.classList.remove("hidden");
}

$("openOnboardingBtn")?.addEventListener("click", openOnboardingWizard);
$("adminOpenOnboardingBtn")?.addEventListener("click", openOnboardingWizard);
$("closeOnboardingBtn")?.addEventListener("click", () => $("onboardingModal")?.classList.add("hidden"));

$("obNext1Btn")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/workspaces/current", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("obName").value.trim(),
        tagline: $("obTagline").value.trim(),
        primary_color: $("obColor").value,
        currency: $("obCurrency").value,
        public_base_url: $("obBaseUrl").value.trim(),
      }),
    });
    applyWorkspaceBranding(res.workspace);
    setOnboardingStep(2);
  } catch (err) {
    toast(err.message, "error");
  }
});

$("obPrev2Btn")?.addEventListener("click", () => setOnboardingStep(1));
$("obNext2Btn")?.addEventListener("click", () => setOnboardingStep(3));
$("obPrev3Btn")?.addEventListener("click", () => setOnboardingStep(2));

$("obGoLocalBtn")?.addEventListener("click", () => {
  $("onboardingModal")?.classList.add("hidden");
  document.querySelector('.nav-item[data-tab="local"]')?.click();
});
$("obGoFormsBtn")?.addEventListener("click", () => {
  $("onboardingModal")?.classList.add("hidden");
  document.querySelector('.nav-item[data-tab="training-forms"]')?.click();
});
$("obGoPipelineBtn")?.addEventListener("click", () => {
  $("onboardingModal")?.classList.add("hidden");
  document.querySelector('.nav-item[data-tab="crm"]')?.click();
});

$("obFinishBtn")?.addEventListener("click", async () => {
  try {
    const payload = {
      imap_host: $("obImapHost").value.trim(),
      imap_username: $("obImapUser").value.trim(),
      onboarding_done: true,
    };
    if ($("obImapPass").value) payload.imap_password = $("obImapPass").value;
    const res = await api("/api/workspaces/current", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    applyWorkspaceBranding(res.workspace);
    $("onboardingModal")?.classList.add("hidden");
    toast("Espace SaaS prêt ! Bienvenue dans " + res.workspace.name, "success");
    loadWorkspaces();
  } catch (err) {
    toast(err.message, "error");
  }
});

// ---------------- INIT ----------------

function refreshAll() {
  loadStats();
  loadAttioViews();
  loadContacts();
}

loadWorkspaces();
checkDriveStatus();
refreshAll();
loadSalesLeaderboard();
api("/api/admin/status").then((d) => {
  state.isAdmin = !d.auth_enabled || (d.current_user?.role === "admin");
}).catch(() => { });
switchTab("dashboard");


// ---------------- WHATSAPP BROADCASTS & AUTO-WELCOME ----------------

let _bcAudienceItems = [];
let _bcSelectedIds = new Set();
let _bcAudienceLoaded = false;
let _bcWaTagsCache = [];
let _bcSelectedTags = new Set();
let _bcTagKindFilter = "all";
let _bcTotalMatching = 0;

function renderBcTagChips() {
  const box = $("bcTagChips");
  const sumEl = $("bcSelectedTagsSummary");
  if (!box) return;
  const q = ($("bcTagSearchInput")?.value || "").trim().toLowerCase();
  const filtered = _bcWaTagsCache.filter((t) => {
    const matchKind =
      _bcTagKindFilter === "all" ||
      (_bcTagKindFilter === "groups" && t.is_group) ||
      (_bcTagKindFilter === "tags" && !t.is_group);
    const matchQ = !q || (t.tag || "").toLowerCase().includes(q);
    return matchKind && matchQ;
  });

  if (sumEl) {
    if (_bcSelectedTags.size > 0) {
      sumEl.style.display = "block";
      sumEl.innerHTML = `<strong>${_bcSelectedTags.size} tag(s) actif(s) :</strong> ${Array.from(_bcSelectedTags).map((t) => esc(t)).join(" · ")}`;
    } else {
      sumEl.style.display = "none";
      sumEl.textContent = "";
    }
  }

  if (!filtered.length) {
    box.innerHTML = '<span class="subtitle" style="font-size:12px;">Aucun tag ou groupe trouvé pour ce filtre.</span>';
    return;
  }

  box.innerHTML = filtered
    .map((t) => {
      const sel = _bcSelectedTags.has(t.tag);
      const bg = sel ? "var(--primary, #006e89)" : t.is_group ? "#e0f2fe" : "#ffffff";
      const fg = sel ? "#ffffff" : t.is_group ? "#0369a1" : "#1e293b";
      const bd = sel ? "var(--primary, #006e89)" : t.is_group ? "#7dd3fc" : "#cbd5e1";
      const icon = t.is_group ? "👥" : "🏷️";
      return `<button type="button" class="bc-tag-chip" data-tag="${esc(t.tag)}" style="display:inline-flex;align-items:center;gap:5px;padding:4px 10px;border-radius:999px;border:1px solid ${bd};background:${bg};color:${fg};font-size:12px;font-weight:600;cursor:pointer;">${icon} ${esc(t.tag)} <span style="opacity:0.85;font-size:11px;">(${t.wa_count})</span></button>`;
    })
    .join("");

  box.querySelectorAll(".bc-tag-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tg = btn.dataset.tag || "";
      if (!tg) return;
      if (_bcSelectedTags.has(tg)) _bcSelectedTags.delete(tg);
      else _bcSelectedTags.add(tg);
      renderBcTagChips();
      loadBcAudiencePreview();
    });
  });
}

async function loadBcWaTags() {
  try {
    const res = await api("/api/wa/broadcasts/tags");
    _bcWaTagsCache = res.items || [];
    if ($("bcTagsDatalist")) {
      $("bcTagsDatalist").innerHTML = _bcWaTagsCache
        .map((t) => `<option value="${esc(t.tag)}">${esc(t.tag)} (${t.wa_count} WA)</option>`)
        .join("");
    }
    renderBcTagChips();
  } catch { }
}

async function loadBroadcastHub() {
  try {
    const cfg = await api("/api/wa/auto-welcome");
    if ($("waAutoWelcomeEnabled")) $("waAutoWelcomeEnabled").checked = Boolean(cfg.enabled);
    if ($("waAutoWelcomeTpl")) $("waAutoWelcomeTpl").value = cfg.template || "";
  } catch { }
  if (!waTemplatesCache.length) {
    loadWaTemplates();
  }
  loadBcWaTags();
  loadBroadcastList();
}

function getManualBcPhones() {
  return ($("bcManualPhones")?.value || "")
    .split(/[\n,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function updateBcSelectedBadge() {
  const manualCnt = getManualBcPhones().length;
  const totalSelected = _bcSelectedIds.size + manualCnt;
  if ($("bcSelectedBadge")) {
    $("bcSelectedBadge").textContent =
      `✅ ${_bcSelectedIds.size} / ${_bcAudienceItems.length} contact(s) CRM coché(s)` +
      (manualCnt ? ` + ${manualCnt} numéro(s) manuel(s)` : "");
  }
  if ($("bcAudienceBadge") && (_bcAudienceLoaded || manualCnt > 0)) {
    $("bcAudienceBadge").textContent = `👥 ${totalSelected} destinataire(s) prêt(s) pour l'envoi`;
  }
}

function getFilteredBcAudienceRows() {
  const q = ($("bcAudSearch")?.value || "").trim().toLowerCase();
  const stFilter = $("bcAudStateFilter")?.value || "all";
  return _bcAudienceItems.filter((c) => {
    const cid = Number(c.id);
    const isChecked = _bcSelectedIds.has(cid);
    if (stFilter === "checked" && !isChecked) return false;
    if (stFilter === "unchecked" && isChecked) return false;
    if (!q) return true;
    const hay = `${c.full_name || ""} ${c.phone || ""} ${c.company || ""} ${c.tags || ""} ${c.email || ""}`.toLowerCase();
    return hay.includes(q);
  });
}

function renderBcAudienceTable() {
  const tbody = $("bcAudienceTbody");
  if (!tbody) return;
  const filtered = getFilteredBcAudienceRows();
  if ($("bcVisibleCount")) {
    $("bcVisibleCount").textContent = `Affichés : ${filtered.length} sur ${_bcTotalMatching || _bcAudienceItems.length} total`;
  }
  const masterChk = $("bcCheckAllHeader");
  if (masterChk) {
    masterChk.checked = filtered.length > 0 && filtered.every((c) => _bcSelectedIds.has(Number(c.id)));
  }

  tbody.innerHTML = filtered.length
    ? filtered
      .map((c) => {
        const cid = Number(c.id);
        const checked = _bcSelectedIds.has(cid) ? "checked" : "";
        const srcLabel = c.source_type === "whatsapp_group" ? "👥 Groupe WA" : esc(c.source_type || "CRM");
        return `
            <tr class="bc-aud-row" data-id="${cid}" style="cursor:pointer;">
              <td><input type="checkbox" class="bc-aud-chk" data-id="${cid}" ${checked} /></td>
              <td>
                <strong>${esc(c.full_name || c.email || c.phone)}</strong>
                <div class="subtitle" style="font-size:11px;">${esc(c.email || "")}</div>
              </td>
              <td><code>${esc(c.phone || "")}</code></td>
              <td>
                <div style="font-size:11.5px;font-weight:600;color:#0369a1;">${srcLabel}${c.company ? " · " + esc(c.company) : ""}</div>
                <div class="subtitle" style="font-size:11px;">${esc(c.tags || "")}</div>
              </td>
              <td>${scoreBadge(c.lead_score || 0)}</td>
            </tr>
          `;
      })
      .join("")
    : '<tr><td colspan="5" class="empty-cell">Aucun contact ne correspond aux filtres. Ajustez les tags, le plafond ou ajoutez un numéro manuel.</td></tr>';

  tbody.querySelectorAll(".bc-aud-chk").forEach((chk) => {
    chk.addEventListener("click", (ev) => ev.stopPropagation());
    chk.addEventListener("change", () => {
      const cid = Number(chk.dataset.id);
      if (chk.checked) _bcSelectedIds.add(cid);
      else _bcSelectedIds.delete(cid);
      updateBcSelectedBadge();
    });
  });
  tbody.querySelectorAll(".bc-aud-row").forEach((tr) => {
    tr.addEventListener("click", () => {
      const cid = Number(tr.dataset.id);
      if (_bcSelectedIds.has(cid)) _bcSelectedIds.delete(cid);
      else _bcSelectedIds.add(cid);
      renderBcAudienceTable();
    });
  });
  updateBcSelectedBadge();
}

async function loadBcAudiencePreview() {
  const res = await api("/api/wa/broadcasts/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(getBcFilters()),
  });
  _bcAudienceItems = res.items || res.sample || [];
  _bcTotalMatching = Number(res.total_matching ?? _bcAudienceItems.length);
  _bcSelectedIds = new Set(_bcAudienceItems.filter((x) => x.id != null).map((x) => Number(x.id)));
  _bcAudienceLoaded = true;
  $("bcAudiencePanel")?.classList.remove("hidden");

  const truncBox = $("bcTruncatedAlert");
  if (truncBox) {
    if (res.truncated && _bcTotalMatching > _bcAudienceItems.length) {
      truncBox.classList.remove("hidden");
      if ($("bcTruncatedText")) {
        $("bcTruncatedText").textContent = `⚠️ ${_bcAudienceItems.length} contacts affichés sur ${_bcTotalMatching} au total (plafond actuel : ${res.limit}).`;
      }
    } else {
      truncBox.classList.add("hidden");
    }
  }

  renderBcAudienceTable();
  return res;
}

async function openBcDetailsModal(bid, name) {
  if ($("bcDetailsTitle")) $("bcDetailsTitle").textContent = `👥 Destinataires — ${name || "#" + bid}`;
  const tbody = $("bcDetailsTbody");
  if (tbody) tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Chargement…</td></tr>';
  $("bcDetailsModal")?.classList.remove("hidden");
  try {
    const res = await api(`/api/wa/broadcasts/${bid}/recipients`);
    const rows = res.items || [];
    const stMap = {
      sent: '<span class="badge badge-st-client">✅ Envoyé</span>',
      failed: '<span class="badge badge-st-lost">❌ Échec</span>',
      pending: '<span class="badge badge-tag">⏳ En attente</span>',
    };
    if (tbody) {
      tbody.innerHTML = rows.length
        ? rows
          .map(
            (r) => `
            <tr>
              <td><strong>${esc(r.full_name || r.phone)}</strong></td>
              <td><code>${esc(r.phone || "")}</code></td>
              <td>${stMap[r.status] || esc(r.status)}</td>
              <td style="font-size:12px;">${esc(r.error || (r.sent_at || "").replace("T", " ").slice(0, 16) || "—")}</td>
            </tr>`
          )
          .join("")
        : '<tr><td colspan="4" class="empty-cell">Aucun destinataire enregistré.</td></tr>';
    }
  } catch (e) {
    if (tbody) tbody.innerHTML = `<tr><td colspan="4" class="empty-cell">${esc(e.message)}</td></tr>`;
  }
}

$("closeBcDetailsBtn")?.addEventListener("click", () => $("bcDetailsModal")?.classList.add("hidden"));
$("closeBcDetailsBtn2")?.addEventListener("click", () => $("bcDetailsModal")?.classList.add("hidden"));

async function loadBroadcastList() {
  try {
    const data = await api("/api/wa/broadcasts");
    const items = data.items || [];
    const tbody = $("bcListTbody");
    if (!tbody) return;
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">Aucune campagne WhatsApp lancée.</td></tr>';
      return;
    }
    const statusMap = {
      running: '<span class="badge badge-pro">🔄 En cours</span>',
      completed: '<span class="badge badge-st-client">✅ Terminée</span>',
      stopped: '<span class="badge badge-manual">⏹ Arrêtée</span>',
      interrupted: '<span class="badge badge-manual">⚠️ Interrompue</span>',
      pending: '<span class="badge badge-tag">⏳ En attente</span>',
    };
    tbody.innerHTML = items
      .map(
        (b) => `
        <tr>
          <td><strong>${esc(b.name)}</strong></td>
          <td>${statusMap[b.status] || esc(b.status)}</td>
          <td style="color:#15803d;font-weight:600;">${b.sent_count} / ${b.total_count}</td>
          <td style="color:#dc2626;">${b.failed_count}</td>
          <td>${b.delay_min_sec}–${b.delay_max_sec}s</td>
          <td>${esc((b.created_at || "").replace("T", " ").slice(0, 16))}</td>
          <td class="col-actions">
            <div style="display:flex;gap:4px;">
              <button class="btn btn-secondary btn-xs bc-details-btn" data-id="${b.id}" data-name="${esc(b.name || "")}" title="Voir les destinataires">👁️</button>
              ${b.status === "running" ? `<button class="btn btn-danger btn-xs bc-stop-btn" data-id="${b.id}">⏹ Stop</button>` : ""}
              ${(b.status === "stopped" || b.status === "interrupted") ? `<button class="btn btn-primary btn-xs bc-resume-btn" data-id="${b.id}">▶ Reprendre</button>` : ""}
            </div>
          </td>
        </tr>
      `
      )
      .join("");
    tbody.querySelectorAll(".bc-details-btn").forEach((btn) => {
      btn.addEventListener("click", () => openBcDetailsModal(Number(btn.dataset.id), btn.dataset.name));
    });
    tbody.querySelectorAll(".bc-stop-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/wa/broadcasts/${btn.dataset.id}/stop`, { method: "POST" });
        toast("Campagne WhatsApp arrêtée.", "info");
        loadBroadcastList();
      });
    });
    tbody.querySelectorAll(".bc-resume-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const r = await api(`/api/wa/broadcasts/${btn.dataset.id}/resume`, { method: "POST" });
          toast(`Campagne reprise (${r.remaining_count || 0} destinataire(s) restant(s)) !`, "success");
          loadBroadcastList();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  } catch { }
}

function getBcFilters() {
  return {
    workspace_id: state.workspaceId || 1,
    status: $("bcFilterStatus")?.value || "",
    tags: Array.from(_bcSelectedTags),
    tag: ($("bcFilterTag")?.value || "").trim(),
    search: ($("bcFilterSearch")?.value || "").trim(),
    source_type: $("bcFilterSource")?.value || "",
    min_score: Number($("bcFilterScore")?.value || 0),
    limit: Number($("bcFilterLimit")?.value || 500),
  };
}

function updateBcLivePreview() {
  const box = $("bcLivePreviewBox");
  const txtEl = $("bcLivePreviewText");
  const imgEl = $("bcLivePreviewImg");
  if (!box || !txtEl) return;
  const raw = ($("bcMessageTpl")?.value || "").trim();
  const mediaVal = ($("bcMediaUrl")?.value || "").trim();
  if (!raw && !mediaVal) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  if (imgEl) {
    if (mediaVal) {
      imgEl.src = mediaVal;
      imgEl.style.display = "block";
    } else {
      imgEl.removeAttribute("src");
      imgEl.style.display = "none";
    }
  }
  txtEl.textContent = raw
    ? renderWaMessage(raw, { first_name: "Koffi", last_name: "Mensah", full_name: "Koffi Mensah", company: "MSF GROUP" })
    : "(Image seule sans texte)";
}

function updateBcMediaPreview() {
  const sel = $("bcMediaUrl");
  const img = $("bcMediaPreview");
  if (!sel || !img) return;
  const val = (sel.value || "").trim();
  if (val) {
    img.src = val;
    img.style.display = "inline-block";
  } else {
    img.removeAttribute("src");
    img.style.display = "none";
  }
  updateBcLivePreview();
}

$("bcMediaUrl")?.addEventListener("change", updateBcMediaPreview);
$("bcMessageTpl")?.addEventListener("input", updateBcLivePreview);

$("bcQuickTplSelect")?.addEventListener("change", (e) => {
  const t = waTemplatesCache.find((x) => String(x.id) === String(e.target.value));
  if (t && $("bcMessageTpl")) {
    $("bcMessageTpl").value = t.body || "";
    $("bcMessageTpl").focus();
    const matchedFlyer = Object.values(WA_FLYER_CATALOG).find((cfg) => cfg.tplPattern && cfg.tplPattern.test(t.name || ""));
    if (matchedFlyer && $("bcMediaUrl")) {
      $("bcMediaUrl").value = matchedFlyer.url;
      updateBcMediaPreview();
    } else {
      updateBcLivePreview();
    }
  }
});
$("bcAudSearch")?.addEventListener("input", renderBcAudienceTable);
$("bcAudStateFilter")?.addEventListener("change", renderBcAudienceTable);
$("bcTagSearchInput")?.addEventListener("input", renderBcTagChips);
$("bcRefreshTagsBtn")?.addEventListener("click", loadBcWaTags);
$("bcClearTagsBtn")?.addEventListener("click", () => {
  _bcSelectedTags.clear();
  if ($("bcFilterTag")) $("bcFilterTag").value = "";
  if ($("bcTagSearchInput")) $("bcTagSearchInput").value = "";
  renderBcTagChips();
  if (_bcAudienceLoaded) loadBcAudiencePreview();
});
document.querySelectorAll(".bc-tag-kind-btn").forEach((b) => {
  b.addEventListener("click", () => {
    _bcTagKindFilter = b.dataset.kind || "all";
    document.querySelectorAll(".bc-tag-kind-btn").forEach((x) => {
      x.classList.toggle("btn-primary", x === b);
      x.classList.toggle("btn-secondary", x !== b);
    });
    renderBcTagChips();
  });
});
$("bcLoadAllBtn")?.addEventListener("click", async () => {
  const fullLim = Math.min(2000, Math.max(500, _bcTotalMatching || 2000));
  if ($("bcFilterLimit")) $("bcFilterLimit").value = String(fullLim);
  await loadBcAudiencePreview();
});
$("bcCheckAllHeader")?.addEventListener("change", (e) => {
  const rows = getFilteredBcAudienceRows();
  rows.forEach((c) => {
    if (e.target.checked) _bcSelectedIds.add(Number(c.id));
    else _bcSelectedIds.delete(Number(c.id));
  });
  renderBcAudienceTable();
});
$("bcManualPhones")?.addEventListener("input", updateBcSelectedBadge);
$("bcSelectAllBtn")?.addEventListener("click", () => {
  getFilteredBcAudienceRows().forEach((c) => _bcSelectedIds.add(Number(c.id)));
  renderBcAudienceTable();
});
$("bcDeselectAllBtn")?.addEventListener("click", () => {
  getFilteredBcAudienceRows().forEach((c) => _bcSelectedIds.delete(Number(c.id)));
  renderBcAudienceTable();
});

let _bcAddTimer = null;
$("bcAddContactSearch")?.addEventListener("input", () => {
  clearTimeout(_bcAddTimer);
  const box = $("bcAddContactResults");
  const q = ($("bcAddContactSearch")?.value || "").trim();
  if (!q || q.length < 2) {
    box?.classList.add("hidden");
    return;
  }
  _bcAddTimer = setTimeout(async () => {
    try {
      const data = await api(`/api/contacts?q=${encodeURIComponent(q)}&per_page=10`);
      const rows = (data.items || []).filter((c) => (c.phone || "").trim() && c.status !== "unsubscribed");
      if (!box) return;
      box.innerHTML = rows.length
        ? rows
          .map(
            (c) => `
          <div class="bc-pick-item" data-idx="${c.id}" style="padding:8px 10px;cursor:pointer;border-bottom:1px solid #f1f5f9;font-size:12.5px;">
            <strong>${esc(c.full_name || c.email)}</strong> · <code>${esc(c.phone)}</code>
            <div class="subtitle" style="font-size:11px;">${esc(c.company || "")} ${c.tags ? "· " + esc(c.tags) : ""}</div>
          </div>`
          )
          .join("")
        : '<div style="padding:8px 10px;font-size:12px;color:#64748b;">Aucun contact avec WhatsApp trouvé.</div>';
      box.classList.remove("hidden");
      box.querySelectorAll(".bc-pick-item").forEach((el) => {
        el.addEventListener("click", () => {
          const picked = rows.find((r) => Number(r.id) === Number(el.dataset.idx));
          if (!picked) return;
          if (!_bcAudienceItems.some((x) => Number(x.id) === Number(picked.id))) {
            _bcAudienceItems.unshift(picked);
          }
          _bcSelectedIds.add(Number(picked.id));
          _bcAudienceLoaded = true;
          $("bcAudiencePanel")?.classList.remove("hidden");
          if ($("bcAddContactSearch")) $("bcAddContactSearch").value = "";
          box.classList.add("hidden");
          renderBcAudienceTable();
          toast(`${picked.full_name || picked.phone} ajouté à la cible !`, "success");
        });
      });
    } catch { }
  }, 240);
});

$("saveWaAutoWelcomeBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/wa/auto-welcome", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        enabled: $("waAutoWelcomeEnabled").checked,
        template: $("waAutoWelcomeTpl").value,
      }),
    });
    toast("Auto-répondeur WhatsApp enregistré !", "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

$("bcPreviewBtn")?.addEventListener("click", async () => {
  try {
    const res = await loadBcAudiencePreview();
    if (!res.count) {
      toast("Aucun contact joignable ne correspond à ces filtres. Ajoutez manuellement ci-dessous.", "info");
    }
  } catch (e) {
    toast(e.message, "error");
  }
});

$("bcStartBtn")?.addEventListener("click", async () => {
  const msg = ($("bcMessageTpl")?.value || "").trim();
  if (!msg) return toast("Rédigez d'abord le message de la campagne.", "error");
  const manualPhones = getManualBcPhones();
  if (!_bcAudienceLoaded && manualPhones.length === 0) {
    try {
      await loadBcAudiencePreview();
      toast(
        "Vérifiez la liste des contacts ciblés ci-dessous, cochez/décochez puis recliquez sur 🚀 Lancer le Broadcast.",
        "info"
      );
    } catch (e) {
      toast(e.message, "error");
    }
    return;
  }
  const selectedIds = Array.from(_bcSelectedIds);
  const totalTargeted = selectedIds.length + manualPhones.length;
  if (totalTargeted === 0) {
    return toast("Cochez au moins 1 contact ou saisissez 1 numéro manuel avant de lancer.", "error");
  }
  const sampleNames = _bcAudienceItems
    .filter((c) => _bcSelectedIds.has(Number(c.id)))
    .slice(0, 3)
    .map((c) => c.full_name || c.phone)
    .concat(manualPhones.slice(0, 2));
  const previewStr = sampleNames.join(", ") + (totalTargeted > sampleNames.length ? ` (+${totalTargeted - sampleNames.length})` : "");
  const mediaUrl = ($("bcMediaUrl")?.value || "").trim();
  const mediaNote = mediaUrl ? "\n🖼️ Flyer / Affiche officielle jointe : OUI" : "";
  if (
    !confirm(
      `Lancer cette campagne WhatsApp vers exactement ${totalTargeted} destinataire(s) ?${mediaNote}\nCible : ${previewStr}\n\nLes messages seront envoyés progressivement avec délai de sécurité.`
    )
  ) {
    return;
  }
  try {
    const filters = {
      ...getBcFilters(),
      selected_contact_ids: selectedIds,
      manual_phones: manualPhones,
      ...(mediaUrl ? { media_url: mediaUrl } : {}),
    };
    const res = await api("/api/wa/broadcasts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: ($("bcName")?.value || "").trim(),
        message_tpl: msg,
        media_url: mediaUrl,
        filters,
        delay_min_sec: Number($("bcDelayMin")?.value || 18),
        delay_max_sec: Number($("bcDelayMax")?.value || 40),
      }),
    });
    toast(`Broadcast lancé vers ${res.total_count} contact(s) exact(s) !`, "success");
    loadBroadcastList();
  } catch (e) {
    toast(e.message, "error");
  }
});
$("refreshBcBtn")?.addEventListener("click", loadBroadcastList);

// ---------------- FACEBOOK (MESSENGER + LEAD ADS) & TIKTOK ----------------

let activeSocialSender = null;

async function loadSocialHub() {
  try {
    const cfg = await api("/api/social/config");
    const fb = cfg.facebook || {};
    const tt = cfg.tiktok || {};
    if ($("fbPageName")) $("fbPageName").value = fb.page_name || "";
    if ($("fbPageId")) $("fbPageId").value = fb.page_id || "";
    if ($("fbAccessToken")) $("fbAccessToken").value = fb.access_token || "";
    if ($("fbWebhookUrl")) $("fbWebhookUrl").value = fb.webhook_url || "";
    if ($("fbVerifyToken")) $("fbVerifyToken").value = fb.verify_token || "";
    if ($("fbLeadTag")) $("fbLeadTag").value = fb.lead_tag || "Facebook Ads";
    if ($("fbAutoWa")) $("fbAutoWa").checked = Boolean(fb.auto_welcome_wa);

    if ($("ttWebhookUrl")) $("ttWebhookUrl").value = tt.webhook_url || "";
    if ($("ttBioUrl")) $("ttBioUrl").value = tt.bio_url || "";
    if ($("ttPageName")) $("ttPageName").value = tt.page_name || "";
    if ($("ttLeadTag")) $("ttLeadTag").value = tt.lead_tag || "TikTok Leads";
    if ($("ttAutoWa")) $("ttAutoWa").checked = Boolean(tt.auto_welcome_wa);
  } catch { }
  loadSocialConversations();
  loadSocialPostTemplates();
}

const SOCIAL_TPL_META = {
  linkedin: { label: "💼 LinkedIn", bg: "#dbeafe", color: "#1d4ed8" },
  linkedin_dm: { label: "💬 DM LinkedIn", bg: "#e0e7ff", color: "#4338ca" },
  facebook: { label: "📘 Facebook", bg: "#dbeafe", color: "#1e40af" },
  wa_status: { label: "🟢 Statut WA", bg: "#dcfce7", color: "#15803d" },
  instagram: { label: "📸 Instagram", bg: "#fce7f3", color: "#be185d" },
  tiktok: { label: "🎵 TikTok", bg: "#f1f5f9", color: "#0f172a" },
  sms: { label: "📱 SMS", bg: "#fef3c7", color: "#b45309" },
  phone_script: { label: "📞 Script Appel", bg: "#e0f2fe", color: "#0369a1" },
  other: { label: "📌 Autre", bg: "#f3f4f6", color: "#374151" },
};
let socialPostTemplatesCache = [];

function _copyTextSafe(text) {
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(text);
  }
  return new Promise((resolve, reject) => {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      resolve();
    } catch (err) {
      reject(err);
    }
  });
}

async function loadSocialPostTemplates() {
  const grid = $("socialTplGrid");
  if (!grid) return;
  const ch = $("socialTplChannelFilter")?.value || "all";
  const q = ($("socialTplSearch")?.value || "").trim();
  const params = new URLSearchParams();
  if (ch && ch !== "all") params.set("channel", ch);
  if (q) params.set("q", q);
  try {
    const data = await api(`/api/social/templates?${params.toString()}`);
    socialPostTemplatesCache = data.items || [];
    renderSocialPostTemplates();
  } catch (e) {
    grid.innerHTML = `<div class="empty-cell">Erreur de chargement : ${esc(e.message)}</div>`;
  }
}

function renderSocialPostTemplates() {
  const grid = $("socialTplGrid");
  if (!grid) return;
  if (!socialPostTemplatesCache.length) {
    grid.innerHTML = `<div class="empty-cell" style="grid-column:1/-1;padding:24px;">Aucun modèle pour ce filtre. Cliquez sur « + Nouveau modèle » pour en créer un.</div>`;
    return;
  }
  grid.innerHTML = socialPostTemplatesCache.map((tpl) => {
    const meta = SOCIAL_TPL_META[tpl.channel] || SOCIAL_TPL_META.other;
    const shareUrl = (tpl.cta_url || "").trim();
    const shareBtns = [];
    if ((tpl.channel === "linkedin" || tpl.channel === "linkedin_dm") && shareUrl) {
      shareBtns.push(`<a class="btn btn-secondary btn-sm" target="_blank" rel="noopener noreferrer" href="https://www.linkedin.com/sharing/share-offsite/?url=${encodeURIComponent(shareUrl)}">💼 LinkedIn</a>`);
    } else if (tpl.channel === "facebook" && shareUrl) {
      shareBtns.push(`<a class="btn btn-secondary btn-sm" target="_blank" rel="noopener noreferrer" href="https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(shareUrl)}">📘 Facebook</a>`);
    } else if (tpl.channel === "wa_status" || tpl.channel === "sms") {
      const fullTxt = tpl.hashtags ? `${tpl.body}\n\n${tpl.hashtags}` : tpl.body;
      shareBtns.push(`<a class="btn btn-secondary btn-sm" target="_blank" rel="noopener noreferrer" href="https://wa.me/?text=${encodeURIComponent(fullTxt)}">💬 WhatsApp</a>`);
    }
    return `
      <div style="border:1px solid #cde9f6;border-radius:12px;padding:14px;background:#ffffff;display:flex;flex-direction:column;gap:8px;box-shadow:0 4px 12px rgba(2,40,61,0.05);">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
          <span style="display:inline-block;padding:3px 9px;border-radius:999px;font-size:11.5px;font-weight:700;background:${meta.bg};color:${meta.color};">${esc(meta.label)}</span>
          <span style="font-size:11px;color:#64748b;font-weight:600;">${esc(tpl.category || "")}</span>
        </div>
        <div style="font-weight:700;font-size:14px;color:#02283d;line-height:1.3;">${esc(tpl.title)}</div>
        <pre style="margin:0;white-space:pre-wrap;word-break:break-word;font-family:inherit;font-size:12.5px;line-height:1.5;color:#334155;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;max-height:185px;overflow:auto;">${esc(tpl.body)}${tpl.hashtags ? `\n\n${esc(tpl.hashtags)}` : ""}</pre>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:auto;padding-top:4px;">
          <button type="button" class="btn btn-primary btn-sm social-tpl-copy" data-id="${tpl.id}">📋 Copier</button>
          ${shareBtns.join("")}
          <button type="button" class="btn btn-ghost btn-sm social-tpl-edit" data-id="${tpl.id}" title="Modifier">✏️</button>
          <button type="button" class="btn btn-ghost btn-sm social-tpl-del" data-id="${tpl.id}" title="Supprimer">🗑️</button>
        </div>
      </div>
    `;
  }).join("");

  grid.querySelectorAll(".social-tpl-copy").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const tpl = socialPostTemplatesCache.find((x) => String(x.id) === btn.dataset.id);
      if (!tpl) return;
      const fullTxt = tpl.hashtags ? `${tpl.body}\n\n${tpl.hashtags}` : tpl.body;
      try {
        await _copyTextSafe(fullTxt);
        toast(`Copié : ${tpl.title}`, "success");
      } catch {
        toast("Impossible de copier automatiquement.", "error");
      }
    });
  });

  grid.querySelectorAll(".social-tpl-edit").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tpl = socialPostTemplatesCache.find((x) => String(x.id) === btn.dataset.id);
      if (!tpl) return;
      $("socialTplEditId").value = String(tpl.id);
      $("socialTplChannel").value = tpl.channel || "linkedin";
      $("socialTplCategory").value = tpl.category || "";
      $("socialTplTitle").value = tpl.title || "";
      $("socialTplCtaUrl").value = tpl.cta_url || "";
      $("socialTplBody").value = tpl.body || "";
      $("socialTplHashtags").value = tpl.hashtags || "";
      $("socialTplFormBox")?.classList.remove("hidden");
      $("socialTplTitle")?.focus();
    });
  });

  grid.querySelectorAll(".social-tpl-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      if (!id || !confirm("Supprimer ce modèle de communication ?")) return;
      try {
        await api(`/api/social/templates/${id}`, { method: "DELETE" });
        toast("Modèle supprimé.", "success");
        loadSocialPostTemplates();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
}

function resetSocialTplForm() {
  if ($("socialTplEditId")) $("socialTplEditId").value = "";
  if ($("socialTplChannel")) $("socialTplChannel").value = "linkedin";
  if ($("socialTplCategory")) $("socialTplCategory").value = "Rentrée 11 Janv. 2027";
  if ($("socialTplTitle")) $("socialTplTitle").value = "";
  if ($("socialTplCtaUrl")) $("socialTplCtaUrl").value = "https://web-production-c827d2f7.up.railway.app/f/rentree-11-janvier-2027";
  if ($("socialTplBody")) $("socialTplBody").value = "";
  if ($("socialTplHashtags")) $("socialTplHashtags").value = "";
}

$("socialTplChannelFilter")?.addEventListener("change", () => loadSocialPostTemplates());
let _socialTplSearchTimer = null;
$("socialTplSearch")?.addEventListener("input", () => {
  clearTimeout(_socialTplSearchTimer);
  _socialTplSearchTimer = setTimeout(loadSocialPostTemplates, 180);
});
$("newSocialTplToggleBtn")?.addEventListener("click", () => {
  const box = $("socialTplFormBox");
  if (!box) return;
  resetSocialTplForm();
  box.classList.toggle("hidden");
});
$("cancelSocialTplBtn")?.addEventListener("click", () => {
  $("socialTplFormBox")?.classList.add("hidden");
  resetSocialTplForm();
});
$("saveSocialTplBtn")?.addEventListener("click", async () => {
  const editId = ($("socialTplEditId")?.value || "").trim();
  const payload = {
    channel: $("socialTplChannel")?.value || "linkedin",
    category: ($("socialTplCategory")?.value || "").trim() || "Rentrée 11 Janv. 2027",
    title: ($("socialTplTitle")?.value || "").trim(),
    cta_url: ($("socialTplCtaUrl")?.value || "").trim(),
    body: ($("socialTplBody")?.value || "").trim(),
    hashtags: ($("socialTplHashtags")?.value || "").trim(),
  };
  if (!payload.title || !payload.body) {
    toast("Titre et contenu requis.", "error");
    return;
  }
  try {
    if (editId) {
      await api(`/api/social/templates/${editId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Modèle mis à jour !", "success");
    } else {
      await api("/api/social/templates", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Modèle ajouté au kit multi-canal !", "success");
    }
    $("socialTplFormBox")?.classList.add("hidden");
    resetSocialTplForm();
    loadSocialPostTemplates();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("saveFbCfgBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/social/config/facebook", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        page_name: $("fbPageName").value.trim(),
        page_id: $("fbPageId").value.trim(),
        access_token: $("fbAccessToken").value.trim(),
        verify_token: $("fbVerifyToken").value.trim(),
        lead_tag: $("fbLeadTag").value.trim(),
        auto_welcome_wa: $("fbAutoWa").checked,
      }),
    });
    toast("Configuration Facebook enregistrée !", "success");
    loadSocialHub();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("saveTtCfgBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/social/config/tiktok", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        page_name: $("ttPageName").value.trim(),
        bio_url: $("ttBioUrl").value.trim(),
        lead_tag: $("ttLeadTag").value.trim(),
        auto_welcome_wa: $("ttAutoWa").checked,
      }),
    });
    toast("Configuration TikTok enregistrée !", "success");
    loadSocialHub();
  } catch (e) {
    toast(e.message, "error");
  }
});

async function uploadSocialCsv(platform, inputEl, tagEl) {
  const file = inputEl.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("tag", tagEl?.value?.trim() || (platform === "facebook" ? "Facebook Ads" : "TikTok Leads"));
  fd.append("workspace_id", String(state.workspaceId || 1));
  try {
    const data = await api(`/api/social/import-csv/${platform}`, { method: "POST", body: fd });
    toast(`Import ${platform.toUpperCase()} : ${data.imported} lead(s) ajouté(s), ${data.skipped} ignoré(s) !`, "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    inputEl.value = "";
  }
}

$("fbCsvFile")?.addEventListener("change", (e) => uploadSocialCsv("facebook", e.target, $("fbLeadTag")));
$("ttCsvFile")?.addEventListener("change", (e) => uploadSocialCsv("tiktok", e.target, $("ttLeadTag")));

async function loadSocialConversations() {
  try {
    const data = await api("/api/social/conversations?platform=facebook");
    const items = data.items || [];
    const box = $("socialConvList");
    if (!box) return;
    if (!items.length) {
      box.innerHTML = '<div class="empty-cell" style="padding:24px 12px;">Aucun message Messenger reçu.<br/>Configurez votre Page Access Token & Webhook Meta ci-dessus.</div>';
      return;
    }
    box.innerHTML = items
      .map(
        (c) => `
        <div class="wa-conv-item ${activeSocialSender?.sender_id === c.sender_id ? "active" : ""}" data-sid="${esc(c.sender_id)}" data-name="${esc(c.sender_name || c.sender_id)}" data-cid="${c.contact_id || ""}">
          <div class="wa-conv-top">
            <span class="wa-conv-name">📘 ${esc(c.sender_name || c.sender_id)}</span>
            <span class="wa-conv-time">${esc((c.last_sent_at || "").slice(11, 16))}</span>
          </div>
          <div class="wa-conv-preview">${esc(c.last_body || "")}</div>
        </div>
      `
      )
      .join("");
    box.querySelectorAll(".wa-conv-item").forEach((el) => {
      el.addEventListener("click", () => {
        activeSocialSender = {
          platform: "facebook",
          sender_id: el.dataset.sid,
          sender_name: el.dataset.name,
          contact_id: el.dataset.cid ? Number(el.dataset.cid) : null,
        };
        openSocialChat(activeSocialSender);
      });
    });
  } catch { }
}

async function openSocialChat(conv) {
  $("socialChatTitle").textContent = conv.sender_name || conv.sender_id;
  $("socialChatSub").textContent = `Facebook Messenger · ID ${conv.sender_id}`;
  $("socialChatActions").innerHTML = conv.contact_id
    ? `<button class="btn btn-secondary btn-sm" id="socProfBtn">👁 Fiche 360°</button>`
    : `<button class="btn btn-secondary btn-sm" id="socConvertBtn">➕ Ajouter au CRM</button>`;
  $("socProfBtn")?.addEventListener("click", () => openProfileModal(conv.contact_id));
  $("socConvertBtn")?.addEventListener("click", async () => {
    const phone = prompt("Numéro de téléphone / WhatsApp (optionnel) :", "") || "";
    const res = await api("/api/social/convert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ platform: "facebook", sender_id: conv.sender_id, full_name: conv.sender_name, phone }),
    });
    if (res.ok) {
      toast("Contact Messenger ajouté au CRM !", "success");
      conv.contact_id = res.contact_id;
      openSocialChat(conv);
      refreshAll();
    }
  });
  const data = await api(`/api/social/messages?platform=facebook&sender_id=${encodeURIComponent(conv.sender_id)}`);
  const msgs = data.items || [];
  const box = $("socialChatMessages");
  box.innerHTML = msgs.length
    ? msgs
      .map(
        (m) => `
          <div class="wa-bubble ${m.from_me ? "out" : "in"}">
            <div>${esc(m.body)}</div>
            <div class="wa-bubble-meta">${esc((m.sent_at || "").replace("T", " ").slice(0, 16))}</div>
          </div>
        `
      )
      .join("")
    : '<div class="wa-empty-chat">Aucun message.</div>';
  box.scrollTop = box.scrollHeight;
}

$("socialSendBtn")?.addEventListener("click", async () => {
  if (!activeSocialSender) return toast("Sélectionnez une discussion Messenger.", "error");
  const text = ($("socialComposerInput")?.value || "").trim();
  if (!text) return;
  try {
    await api("/api/social/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sender_id: activeSocialSender.sender_id, text }),
    });
    $("socialComposerInput").value = "";
    openSocialChat(activeSocialSender);
    toast("Réponse Messenger envoyée !", "success");
  } catch (e) {
    toast(e.message, "error");
  }
});
$("refreshSocialInboxBtn")?.addEventListener("click", loadSocialConversations);

// ---------------- STUDENT PAYMENTS & RECEIPTS (TMONEY / FLOOZ) ----------------

function fmtFcfa(val) {
  return `${Math.round(Number(val || 0)).toLocaleString("fr-FR")} FCFA`;
}

let payRegistrationsCache = [];

async function loadPaymentRegistrations() {
  const sel = $("payRegistrationSelect");
  if (!sel) return;
  try {
    const data = await api("/api/payments/registrations");
    payRegistrationsCache = data.items || [];
    sel.innerHTML =
      '<option value="">— Choisir un(e) nouvel(le) inscrit(e) pour pré-remplir —</option>' +
      payRegistrationsCache
        .map((r, idx) => {
          const dateShort = (r.submitted_at || "").slice(0, 10);
          const lbl = `${r.full_name || r.email} · ${r.dossier_num || ""} · ${r.course_name || ""} (${dateShort})`;
          return `<option value="${idx}">${esc(lbl)}</option>`;
        })
        .join("");
  } catch { }
}

$("payRegistrationSelect")?.addEventListener("change", (e) => {
  const idx = e.target.value;
  if (idx === "") return;
  const r = payRegistrationsCache[Number(idx)];
  if (!r) return;
  if ($("payStudentName")) $("payStudentName").value = r.full_name || "";
  if ($("payStudentPhone")) $("payStudentPhone").value = r.phone || "";
  if ($("payStudentEmail")) $("payStudentEmail").value = r.email || "";
  if ($("payCourseName") && r.course_name) $("payCourseName").value = r.course_name;
  if ($("payTotalFee") && r.suggested_fee > 0) $("payTotalFee").value = String(r.suggested_fee);
  if ($("payRef")) $("payRef").value = r.payment_ref || "";
  if ($("payMethod") && r.payment_method) {
    const pmLow = r.payment_method.toLowerCase();
    if (pmLow.includes("tmoney") || pmLow.includes("yas")) $("payMethod").value = "TMoney";
    else if (pmLow.includes("flooz") || pmLow.includes("moov")) $("payMethod").value = "Flooz";
    else if (pmLow.includes("esp")) $("payMethod").value = "Espèces";
    else if (pmLow.includes("virement")) $("payMethod").value = "Virement";
  }
  const noteParts = [r.dossier_num ? `Dossier ${r.dossier_num}` : "", r.session_choice || "", r.level_choice ? `Niveau ${r.level_choice}` : ""].filter(Boolean);
  if ($("payNotes")) $("payNotes").value = noteParts.join(" · ");
  toast(`Champs pré-remplis pour ${r.full_name || r.email} ! Saisissez le montant versé.`, "info");
  $("payAmountPaid")?.focus();
});

async function loadUnpaidBalances() {
  const tbody = $("unpaidBalancesTbody");
  if (!tbody) return;
  try {
    const wsId = state.workspaceId || 1;
    const data = await api(`/api/payments/unpaid?workspace_id=${wsId}`);
    const items = data.items || [];
    if ($("unpaidCountBadge")) $("unpaidCountBadge").textContent = `${items.length} impayé(s)`;
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucun solde impayé 🎉</td></tr>';
      return;
    }
    tbody.innerHTML = items
      .map(
        (u, idx) => `
        <tr>
          <td><strong>${esc(u.student_name)}</strong><div class="contact-role">${esc(u.student_phone || u.student_email || "")}</div></td>
          <td>${esc(u.course_name)}</td>
          <td>${fmtFcfa(u.cumulative_paid)} / ${fmtFcfa(u.effective_fee)}</td>
          <td style="color:#b45309;font-weight:700;">${fmtFcfa(u.remaining_balance)}</td>
          <td class="col-actions">
            ${u.student_phone ? `<button class="btn btn-primary btn-sm unpaid-rem-btn" data-idx="${idx}">💬 Relancer WA</button>` : '<span class="subtitle">Pas de tél.</span>'}
          </td>
        </tr>`
      )
      .join("");
    tbody.querySelectorAll(".unpaid-rem-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const u = items[Number(btn.dataset.idx)];
        btn.disabled = true;
        try {
          await api("/api/payments/remind-whatsapp", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              student_name: u.student_name,
              phone: u.student_phone,
              course_name: u.course_name,
              remaining_balance: u.remaining_balance,
            }),
          });
          toast(`Relance WhatsApp envoyée à ${u.student_name} !`, "success");
        } catch (e) {
          toast(e.message, "error");
        } finally {
          btn.disabled = false;
        }
      });
    });
  } catch { }
}

$("exportCashbookBtn")?.addEventListener("click", () => {
  const wsId = state.workspaceId || 1;
  const month = ($("payExportMonth")?.value || "").trim();
  const qs = new URLSearchParams({ workspace_id: String(wsId) });
  if (month) qs.set("month", month);
  window.location.href = `/api/payments/export?${qs.toString()}`;
});

async function loadPayments() {
  if ($("payDate") && !$("payDate").value) {
    $("payDate").value = new Date().toISOString().slice(0, 10);
  }
  loadPaymentRegistrations();
  loadUnpaidBalances();
  await ensureTeamMembersLoaded();
  const payRepSel = $("payRepSelect");
  if (payRepSel) {
    const curPayRep = payRepSel.value;
    payRepSel.innerHTML = buildRepOptionsHtml(curPayRep, "— Auto (selon contact) —");
  }
  try {
    const q = ($("paySearchInput")?.value || "").trim();
    const wsId = state.workspaceId || 1;
    const data = await api(`/api/payments?workspace_id=${wsId}&q=${encodeURIComponent(q)}`);
    const sum = data.summary || {};
    if ($("payKpiCollected")) $("payKpiCollected").textContent = fmtFcfa(sum.total_collected);
    if ($("payKpiRemaining")) $("payKpiRemaining").textContent = fmtFcfa(sum.total_remaining);
    if ($("payKpiCount")) $("payKpiCount").textContent = String(sum.count || 0);
    if ($("payKpiMethods")) {
      const bm = sum.by_method || {};
      const parts = Object.entries(bm).map(([k, v]) => `${esc(k)}: <strong>${fmtFcfa(v)}</strong>`);
      $("payKpiMethods").innerHTML = parts.length ? parts.join(" · ") : "—";
    }
    const items = data.items || [];
    const tbody = $("paymentsTbody");
    if (!tbody) return;
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="empty-cell">Aucun paiement enregistré.</td></tr>';
      return;
    }
    tbody.innerHTML = items
      .map(
        (p) => {
          const effRep = p.effective_rep || p.rep_username || "";
          return `
        <tr>
          <td><code>${esc(p.receipt_num)}</code></td>
          <td><strong>${esc(p.student_name)}</strong><div class="contact-role">${esc(p.student_phone || p.student_email || "")}</div></td>
          <td>${esc(p.course_name)}</td>
          <td><span class="badge badge-manual">${esc(p.payment_method)}</span> ${p.payment_ref ? `<span class="contact-role">${esc(p.payment_ref)}</span>` : ""}</td>
          <td>
            <select class="select input-sm pay-rep-assign-sel" data-id="${p.id}" style="min-width:135px;font-size:12px;">
              ${buildRepOptionsHtml(effRep, "— Non assigné —")}
            </select>
          </td>
          <td style="color:#15803d;font-weight:700;">${fmtFcfa(p.amount_paid)}</td>
          <td style="color:${p.remaining_balance > 0 ? "#b45309" : "#15803d"};font-weight:600;">${p.effective_fee > 0 ? (p.remaining_balance > 0 ? fmtFcfa(p.remaining_balance) : "Soldé ✅") : "—"}</td>
          <td>${esc(p.paid_at)}</td>
          <td class="col-actions">
            <a class="icon-btn" href="/receipt/${p.id}" target="_blank" title="Voir / Imprimer Reçu PDF">🧾</a>
            ${p.student_phone ? `<button class="icon-btn pay-wa-btn" data-id="${p.id}" title="Envoyer reçu sur WhatsApp">💬</button>` : ""}
            <button class="icon-btn danger pay-del-btn" data-id="${p.id}" title="Supprimer">🗑</button>
          </td>
        </tr>
      `;
        }
      )
      .join("");
    tbody.querySelectorAll(".pay-rep-assign-sel").forEach((sel) => {
      sel.addEventListener("change", async () => {
        try {
          await api(`/api/payments/${sel.dataset.id}/assign-rep`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rep_username: sel.value }),
          });
          toast("Commercial attribué au paiement + CA/commission recalculés !", "success");
          refreshSalesViews();
        } catch (e) {
          toast(e.message, "error");
          loadPayments();
        }
      });
    });
    tbody.querySelectorAll(".pay-wa-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/payments/${btn.dataset.id}/send-whatsapp`, { method: "POST" });
          toast("Reçu envoyé directement sur WhatsApp !", "success");
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
    tbody.querySelectorAll(".pay-del-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Supprimer ce paiement ?")) return;
        await api(`/api/payments/${btn.dataset.id}`, { method: "DELETE" });
        toast("Paiement supprimé.", "info");
        loadPayments();
        refreshSalesViews();
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

$("savePaymentBtn")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/payments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        student_name: $("payStudentName").value.trim(),
        student_phone: $("payStudentPhone").value.trim(),
        student_email: $("payStudentEmail").value.trim(),
        course_name: $("payCourseName").value.trim(),
        total_fee: Number($("payTotalFee").value || 0),
        amount_paid: Number($("payAmountPaid").value || 0),
        payment_method: $("payMethod").value,
        payment_ref: $("payRef").value.trim(),
        paid_at: $("payDate").value,
        rep_username: $("payRepSelect")?.value || "",
        notes: $("payNotes").value.trim(),
        workspace_id: state.workspaceId || 1,
      }),
    });
    toast(`Paiement enregistré ! Reçu ${res.receipt_num} généré.`, "success");
    if (res.id) {
      const receiptUrl = `/receipt/${res.id}`;
      const dlBtn = $("lastReceiptDownloadBtn");
      if (dlBtn) {
        dlBtn.href = receiptUrl;
        dlBtn.textContent = `⬇️ Télécharger le reçu ${res.receipt_num} (PDF signé)`;
        dlBtn.classList.remove("hidden");
      }
      window.open(receiptUrl, "_blank", "noopener,noreferrer");
    }
    ["payStudentName", "payStudentPhone", "payStudentEmail", "payAmountPaid", "payRef", "payNotes"].forEach((id) => ($(id).value = ""));
    if ($("payRegistrationSelect")) $("payRegistrationSelect").value = "";
    if ($("payRepSelect")) $("payRepSelect").value = "";
    loadPayments();
    refreshSalesViews();
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
});
$("refreshPaymentsBtn")?.addEventListener("click", loadPayments);
$("paySearchInput")?.addEventListener("input", loadPayments);


// ---------------- AI SALES ASSISTANT IN WHATSAPP ----------------

$("waAiSuggestBtn")?.addEventListener("click", async () => {
  if (!waActiveChat) return toast("Sélectionnez d'abord une discussion WhatsApp.", "error");
  const btn = $("waAiSuggestBtn");
  const oldTxt = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ IA…";
  try {
    const res = await api("/api/ai/suggest-wa", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contact_id: waActiveChat.contact_id,
        phone: waActiveChat.phone,
        jid: waActiveChat.jid,
        contact_name: waActiveChat.display_name,
        goal: "repondre",
      }),
    });
    $("waComposerInput").value = res.reply || "";
    $("waComposerInput").focus();
    toast(`Suggestion IA générée (${res.engine}) !`, "success");
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = oldTxt;
  }
});

// ---------------- LOCAL RADAR (OSM FREE + GOOGLE MAPS) & AI CONFIG ----------------

let radarResultsCache = [];

async function loadRadarAndAiSettings() {
  try {
    const aiCfg = await api("/api/ai/config");
    if ($("aiProviderSelect")) $("aiProviderSelect").value = aiCfg.provider || "builtin";
    if ($("aiApiKeyInput")) $("aiApiKeyInput").value = aiCfg.api_key || "";
    if ($("aiBizContext")) $("aiBizContext").value = aiCfg.business_context || "";
  } catch { }
}

$("saveAiCfgBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/ai/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        provider: $("aiProviderSelect").value,
        api_key: $("aiApiKeyInput").value.trim(),
        business_context: $("aiBizContext").value.trim(),
      }),
    });
    toast("Paramètres de l'Assistant IA enregistrés !", "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

$("saveGmapsKeyBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/radar/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ google_maps_api_key: $("gmapsKeyInput").value.trim() }),
    });
    toast("Clé Google Maps enregistrée !", "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

$("radarSearchBtn")?.addEventListener("click", async () => {
  const btn = $("radarSearchBtn");
  const st = $("radarStatusText");
  btn.disabled = true;
  st.textContent = "⏳ Recherche en cours sur la carte…";
  try {
    const res = await api("/api/radar/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        keyword: $("radarKeyword").value.trim() || "hôtel",
        city: $("radarCity").value.trim() || "Lomé, Togo",
        engine: $("radarEngine").value,
        enrich_emails: $("radarEnrichEmails").checked,
      }),
    });
    radarResultsCache = res.items || [];
    const tbody = $("radarResultsTbody");
    if (!radarResultsCache.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucune entreprise trouvée pour ce mot-clé. Essayez un autre secteur (ex: hôtel, banque, école, restaurant).</td></tr>';
      $("radarImportBtn").classList.add("hidden");
      st.textContent = "0 résultat.";
      return;
    }
    tbody.innerHTML = radarResultsCache
      .map(
        (it, idx) => `
        <tr>
          <td class="col-check"><input type="checkbox" class="radar-row-check" data-idx="${idx}" checked /></td>
          <td><strong>${esc(it.name)}</strong><div class="contact-role">${esc(it.category || "")}</div></td>
          <td>${esc(it.phone || "—")}</td>
          <td>${esc(it.email || "—")}</td>
          <td>${it.website ? `<a href="${esc(safeUrl(it.website))}" target="_blank" rel="noopener noreferrer" class="badge badge-manual">🌐 Site</a>` : "—"}</td>
          <td class="contact-role">${esc(it.address || "")}</td>
        </tr>
      `
      )
      .join("");
    $("radarImportBtn").classList.remove("hidden");
    st.textContent = `✅ ${radarResultsCache.length} entreprise(s) trouvée(s) via ${res.engine === "google_maps" ? "Google Maps" : "OpenStreetMap (Gratuit)"} !`;
  } catch (e) {
    st.textContent = "";
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
  }
});

$("radarSelectAll")?.addEventListener("change", (e) => {
  document.querySelectorAll(".radar-row-check").forEach((cb) => (cb.checked = e.target.checked));
});

$("radarImportBtn")?.addEventListener("click", async () => {
  const selected = [];
  document.querySelectorAll(".radar-row-check:checked").forEach((cb) => {
    const it = radarResultsCache[Number(cb.dataset.idx)];
    if (it) selected.push(it);
  });
  if (!selected.length) return toast("Cochez au moins une entreprise à importer.", "error");
  try {
    const res = await api("/api/radar/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        items: selected,
        tag: $("radarTag").value.trim() || "Radar B2B",
        workspace_id: state.workspaceId || 1,
      }),
    });
    toast(`Radar importé : ${res.inserted} ajouté(s), ${res.updated} mis à jour dans le CRM !`, "success");
    refreshAll();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- GOAFRICAONLINE AFRICA PREMIUM B2B DIRECTORY ----------------
let _gaoState = { country: "", sector: "", page: 1, q: "", emailOnly: false, mobileOnly: false, premiumOnly: false, metaLoaded: false };

async function loadGoAfricaMeta() {
  const cSel = $("goafricaCountrySelect");
  const sSel = $("goafricaSectorSelect");
  try {
    const [cRes, sRes] = await Promise.all([
      api("/api/goafrica/countries"),
      api(`/api/goafrica/sectors${_gaoState.country ? `?country=${encodeURIComponent(_gaoState.country)}` : ""}`),
    ]);
    if (cSel) {
      const curC = cSel.value || "tg";
      cSel.innerHTML = (cRes.items || [])
        .map((c) => `<option value="${esc(c.code)}">${esc(c.flag)} ${esc(c.label)} (${Number(c.count || 0)} · ${Number(c.emails_count || 0)} ✉)</option>`)
        .join("");
      cSel.value = curC;
    }
    if (sSel) {
      const curS = sSel.value;
      sSel.innerHTML = (sRes.items || [])
        .map((s) => `<option value="${esc(s.slug)}">${esc(s.label)} (${Number(s.count || 0)})</option>`)
        .join("");
      if (curS) sSel.value = curS;
    }
    _gaoState.metaLoaded = true;
  } catch (_) { }
}

async function loadGoAfricaDirectory() {
  const tbody = $("goafricaTbody");
  if (!tbody) return;
  if (!_gaoState.metaLoaded) await loadGoAfricaMeta();
  const params = new URLSearchParams();
  if (_gaoState.country) params.set("country", _gaoState.country);
  if (_gaoState.sector) params.set("sector", _gaoState.sector);
  if (_gaoState.q) params.set("q", _gaoState.q);
  if (_gaoState.emailOnly) params.set("has_email", "1");
  if (_gaoState.mobileOnly) params.set("has_mobile", "1");
  if (_gaoState.premiumOnly) params.set("min_quality", "70");
  params.set("page", String(_gaoState.page));
  params.set("per_page", "50");

  try {
    const res = await api(`/api/goafrica/directory?${params.toString()}`);
    const s = res.summary || {};
    if ($("gaoKpiTotal")) $("gaoKpiTotal").textContent = Number(s.total_companies || 0).toLocaleString("fr-FR");
    if ($("gaoKpiCountriesSub")) $("gaoKpiCountriesSub").textContent = `${Number(s.countries_covered || 0)} pays africains`;
    if ($("gaoKpiEmails")) $("gaoKpiEmails").textContent = Number(s.with_email_count || 0).toLocaleString("fr-FR");
    if ($("gaoKpiWebSub")) $("gaoKpiWebSub").textContent = `${Number(s.with_website_count || 0)} sites web officiels`;
    if ($("gaoKpiPhones")) $("gaoKpiPhones").textContent = Number(s.with_phone_count || 0).toLocaleString("fr-FR");
    if ($("gaoKpiMobilesSub")) $("gaoKpiMobilesSub").textContent = `${Number(s.with_mobile_count || 0)} mobiles WhatsApp`;
    if ($("gaoKpiPremium")) $("gaoKpiPremium").textContent = Number(s.premium_count || 0).toLocaleString("fr-FR");
    if ($("gaoKpiInCrm")) $("gaoKpiInCrm").textContent = Number(s.in_crm_count || 0).toLocaleString("fr-FR");
    if ($("gaoKpiSectorsSub")) $("gaoKpiSectorsSub").textContent = `${Number(s.sectors_covered || 0)} secteurs`;

    const cpBox = $("goafricaCountryPills");
    if (cpBox) {
      const cBrk = res.countries_breakdown || [];
      cpBox.innerHTML =
        `<button type="button" class="attio-view-pill ${!_gaoState.country ? "active" : ""}" data-gao-cc="">🌍 Tous pays <span class="attio-view-count">${Number(s.total_companies || 0)}</span></button>` +
        cBrk.map((c) => `<button type="button" class="attio-view-pill ${_gaoState.country === c.country_code ? "active" : ""}" data-gao-cc="${esc(c.country_code)}">${esc(c.flag || "")} ${esc(c.country)} <span class="attio-view-count">${Number(c.count || 0)}</span></button>`).join("");
      cpBox.querySelectorAll("[data-gao-cc]").forEach((btn) => {
        btn.addEventListener("click", () => {
          _gaoState.country = btn.dataset.gaoCc || "";
          _gaoState.sector = "";
          _gaoState.page = 1;
          loadGoAfricaDirectory();
        });
      });
    }

    const pillsBox = $("goafricaSectorPills");
    if (pillsBox) {
      const brk = res.sectors_breakdown || [];
      pillsBox.innerHTML =
        `<button type="button" class="attio-view-pill ${!_gaoState.sector ? "active" : ""}" data-gao-sec="">Tous secteurs</button>` +
        brk.map((b) => `<button type="button" class="attio-view-pill ${_gaoState.sector === b.sector_slug ? "active" : ""}" data-gao-sec="${esc(b.sector_slug)}">${esc(b.sector_label)} <span class="attio-view-count">${Number(b.count || 0)}</span></button>`).join("");
      pillsBox.querySelectorAll("[data-gao-sec]").forEach((btn) => {
        btn.addEventListener("click", () => {
          _gaoState.sector = btn.dataset.gaoSec || "";
          _gaoState.page = 1;
          loadGoAfricaDirectory();
        });
      });
    }

    const items = res.items || [];
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucune entreprise trouvée avec ces filtres.</td></tr>';
    } else {
      tbody.innerHTML = items
        .map((it) => {
          const bestPhone = it.mobile_phone || it.phone || "";
          const web = it.website
            ? `<a href="${esc(safeUrl(it.website))}" target="_blank" rel="noopener noreferrer" class="badge badge-manual">🌐 Site</a>`
            : "";
          const qBadge = it.quality_tier === "premium"
            ? `<span class="badge" style="background:#ecfdf5;color:#059669;border:1px solid #a7f3d0;">💎 ${Number(it.quality_score || 0)}</span>`
            : it.quality_tier === "qualified"
              ? `<span class="badge badge-tag">⭐ ${Number(it.quality_score || 0)}</span>`
              : `<span class="badge badge-manual">${Number(it.quality_score || 0)}</span>`;
          const crmBadge = it.contact_id
            ? `<span class="badge badge-st-client">✓ CRM #${it.contact_id}</span>`
            : `<span class="badge badge-manual">À importer</span>`;
          return `
            <tr>
              <td>
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;"><strong>${esc(it.company_name)}</strong>${qBadge}</div>
                <div class="contact-role">${esc(it.country_flag || "")} ${esc(it.country || "Togo")} · ${esc(it.sector_label)}${it.sub_sector ? " · " + esc(it.sub_sector) : ""}</div>
              </td>
              <td>
                ${it.mobile_phone ? `<div style="font-weight:700;color:#059669;">💬 ${esc(it.mobile_phone)}</div>` : ""}
                ${it.phone && it.phone !== it.mobile_phone ? `<div class="contact-role">📞 ${esc(it.phone)}</div>` : (!bestPhone ? '<span class="subtitle">—</span>' : "")}
              </td>
              <td>
                ${it.email ? `<div><a class="email-link gao-copy-em" data-copy="${esc(it.email)}" title="Cliquer pour copier" style="font-weight:600;color:#006e89;cursor:pointer;">✉️ ${esc(it.email)}</a></div>` : ""}
                ${web ? `<div style="margin-top:2px;">${web}</div>` : (!it.email ? '<span class="subtitle">—</span>' : "")}
              </td>
              <td class="contact-role">${esc(it.address || it.city || "")}</td>
              <td>${crmBadge}</td>
              <td class="col-actions" style="white-space:nowrap;">
                <button type="button" class="icon-btn gao-pitch-btn" data-id="${it.id}" title="🎯 Pitch &amp; Devis Sectoriel B2B (Zéro Spam)">🎯</button>
                <button type="button" class="icon-btn gao-enrich-btn" data-id="${it.id}" title="Enrichir (Email pro + Site + Mobile WA)">✨</button>
                ${it.email ? `<button type="button" class="icon-btn gao-mail-btn" data-email="${esc(it.email)}" data-name="${esc(it.company_name)}" title="Envoyer un email B2B">✉️</button>` : ""}
                ${bestPhone ? `<button type="button" class="icon-btn gao-wa-btn" data-name="${esc(it.company_name)}" data-phone="${esc(bestPhone)}" data-sector="${esc(it.sector_label)}" title="Ouvrir WhatsApp avec pitch B2B">💬</button>` : ""}
                <button type="button" class="icon-btn gao-sync-one-btn" data-id="${it.id}" title="Importer dans Contacts CRM">📥</button>
              </td>
            </tr>`;
        })
        .join("");

      tbody.querySelectorAll(".gao-pitch-btn").forEach((b) => {
        b.addEventListener("click", () => openGoaPitchModal(Number(b.dataset.id)));
      });
      tbody.querySelectorAll(".gao-copy-em").forEach((el) => {
        el.addEventListener("click", () => {
          navigator.clipboard.writeText(el.dataset.copy || "");
          toast(`Email copié : ${el.dataset.copy}`, "success");
        });
      });
      tbody.querySelectorAll(".gao-mail-btn").forEach((el) => {
        el.addEventListener("click", () => {
          if (typeof openDirectEmailModal === "function") {
            openDirectEmailModal({ email: el.dataset.email, name: el.dataset.name });
          }
        });
      });
      tbody.querySelectorAll(".gao-enrich-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          b.disabled = true;
          try {
            const d = await api(`/api/goafrica/enrich/${b.dataset.id}`, { method: "POST" });
            toast(`Enrichi : ${d.item.company_name} (${d.item.email || d.item.mobile_phone || d.item.website || "OK"})`, "success");
            loadGoAfricaDirectory();
          } catch (err) { toast(err.message, "error"); }
          finally { b.disabled = false; }
        });
      });
      tbody.querySelectorAll(".gao-sync-one-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            const d = await api("/api/goafrica/sync-crm", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ entry_ids: [Number(b.dataset.id)] }),
            });
            toast(`Importée dans le CRM (${d.inserted} ajoutée, ${d.updated} maj) !`, "success");
            loadGoAfricaDirectory();
            refreshAll();
          } catch (err) { toast(err.message, "error"); }
        });
      });
      tbody.querySelectorAll(".gao-wa-btn").forEach((b) => {
        b.addEventListener("click", () => {
          if (typeof openWhatsAppForContact === "function") {
            openWhatsAppForContact({
              full_name: b.dataset.name,
              phone: b.dataset.phone,
              company: b.dataset.name,
            });
          }
          const inp = $("waMsgInput");
          if (inp && !inp.value.trim()) {
            inp.value = `Bonjour l'équipe ${b.dataset.name} 👋, ici MSF GROUP (Formations Anglais Pro, IA & Automatisation pour le secteur ${b.dataset.sector}). Puis-je vous transmettre notre plaquette B2B en 1 page ?`;
          }
        });
      });
    }

    const pager = $("goafricaPager");
    if (pager) {
      pager.innerHTML = `
        <span>${items.length} / ${Number(res.total || 0)} entreprise(s) — Page ${res.page} / ${res.pages}</span>
        <div class="pagination-btns">
          <button type="button" class="btn btn-secondary btn-sm" id="gaoPrevBtn" ${res.page <= 1 ? "disabled" : ""}>← Précédent</button>
          <button type="button" class="btn btn-secondary btn-sm" id="gaoNextBtn" ${res.page >= res.pages ? "disabled" : ""}>Suivant →</button>
        </div>`;
      $("gaoPrevBtn")?.addEventListener("click", () => { _gaoState.page--; loadGoAfricaDirectory(); });
      $("gaoNextBtn")?.addEventListener("click", () => { _gaoState.page++; loadGoAfricaDirectory(); });
    }
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">${esc(err.message)}</td></tr>`;
  }
}

let _gaoSearchTimer = null;
$("goafricaSearchInput")?.addEventListener("input", (e) => {
  clearTimeout(_gaoSearchTimer);
  _gaoSearchTimer = setTimeout(() => {
    _gaoState.q = e.target.value.trim();
    _gaoState.page = 1;
    loadGoAfricaDirectory();
  }, 240);
});
$("goafricaEmailOnlyChk")?.addEventListener("change", (e) => {
  _gaoState.emailOnly = Boolean(e.target.checked);
  _gaoState.page = 1;
  loadGoAfricaDirectory();
});
$("goafricaMobileOnlyChk")?.addEventListener("change", (e) => {
  _gaoState.mobileOnly = Boolean(e.target.checked);
  _gaoState.page = 1;
  loadGoAfricaDirectory();
});
$("goafricaPremiumOnlyChk")?.addEventListener("change", (e) => {
  _gaoState.premiumOnly = Boolean(e.target.checked);
  _gaoState.page = 1;
  loadGoAfricaDirectory();
});
$("goafricaExtractBtn")?.addEventListener("click", async () => {
  const btn = $("goafricaExtractBtn");
  const st = $("goafricaStatusText");
  const cc = $("goafricaCountrySelect")?.value || "tg";
  const slug = $("goafricaSectorSelect")?.value || "assurances";
  btn.disabled = true;
  if (st) st.textContent = "⏳ Extraction & enrichissement emails pro en cours…";
  try {
    const res = await api("/api/goafrica/extract", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        country_code: cc,
        sector_slug: slug,
        max_pages: Number($("goafricaPagesSelect")?.value || 1),
        enrich_profiles: Boolean($("goafricaEnrichChk")?.checked),
      }),
    });
    if (st) st.textContent = `✅ ${res.extracted_count} trouvées (${res.inserted} nouvelles, ${res.emails_found || 0} emails pro).`;
    toast(`${res.country_label} · ${res.sector_label} : ${res.inserted} nouvelles entreprises !`, "success");
    _gaoState.country = cc;
    _gaoState.sector = slug;
    _gaoState.page = 1;
    await loadGoAfricaMeta();
    await loadGoAfricaDirectory();
  } catch (err) {
    if (st) st.textContent = "";
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
});
$("goafricaEnrichBatchBtn")?.addEventListener("click", async () => {
  const btn = $("goafricaEnrichBatchBtn");
  const st = $("goafricaStatusText");
  btn.disabled = true;
  if (st) st.textContent = "⏳ Enrichissement de 20 fiches (emails pro & sites web)…";
  try {
    const res = await api("/api/goafrica/enrich-batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ country_code: _gaoState.country || "", sector_slug: _gaoState.sector || "", limit: 20 }),
    });
    if (st) st.textContent = `✨ ${res.processed} analysées : +${res.emails_found} emails pro, +${res.websites_found} sites, +${res.mobiles_found} mobiles !`;
    toast(`Enrichissement terminé : +${res.emails_found} emails pro !`, "success");
    await loadGoAfricaMeta();
    await loadGoAfricaDirectory();
  } catch (err) {
    if (st) st.textContent = "";
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
});
$("goafricaSyncCrmBtn")?.addEventListener("click", async () => {
  const btn = $("goafricaSyncCrmBtn");
  const scope = [_gaoState.country ? _gaoState.country.toUpperCase() : "Tous pays", _gaoState.sector || "Tous secteurs", _gaoState.emailOnly ? "Emails pro seuls" : "", _gaoState.premiumOnly ? "Premium ≥70" : ""].filter(Boolean).join(" · ");
  if (!confirm(`Importer la sélection « ${scope} » dans votre CRM Contacts (max 300) ?`)) return;
  btn.disabled = true;
  try {
    const res = await api("/api/goafrica/sync-crm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        country_code: _gaoState.country || "",
        sector_slug: _gaoState.sector || "",
        only_with_email: Boolean(_gaoState.emailOnly),
        only_premium: Boolean(_gaoState.premiumOnly),
        limit: 300,
      }),
    });
    toast(`Synchronisé : ${res.processed} traitées (${res.inserted} ajoutées, ${res.updated} maj) !`, "success");
    loadGoAfricaDirectory();
    refreshAll();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
});

async function loadBookingHub() {
  try {
    const cfg = await api("/api/booking/settings");
    if ($("bookingPublicUrl")) $("bookingPublicUrl").value = cfg.public_url || `${window.location.origin}/rdv`;
    if ($("bookingLocationInput")) $("bookingLocationInput").value = cfg.location || "";
    if ($("bookingSlotsInput")) $("bookingSlotsInput").value = (cfg.slots || []).join(", ");
    if ($("bookingTopicsInput")) $("bookingTopicsInput").value = (cfg.topics || []).join("\n");
  } catch { }
  loadAppointmentsList();
}

async function loadAppointmentsList() {
  try {
    const data = await api("/api/appointments");
    const items = data.items || [];
    const tbody = $("appointmentsTbody");
    if (!tbody) return;
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucun rendez-vous réservé pour le moment. Partagez votre lien public !</td></tr>';
      return;
    }
    const stBadge = {
      confirmed: '<span class="badge badge-pro">✅ Confirmé</span>',
      completed: '<span class="badge badge-st-client">🎓 Terminé</span>',
      cancelled: '<span class="badge badge-manual">❌ Annulé</span>',
    };
    tbody.innerHTML = items
      .map(
        (a) => `
        <tr>
          <td><code>${esc(a.booking_ref)}</code></td>
          <td><strong>${esc(a.full_name)}</strong><div class="contact-role">${esc(a.phone)}${a.email ? " · " + esc(a.email) : ""}</div></td>
          <td>${esc(a.topic)}<div class="contact-role">${esc(a.mode)}</div></td>
          <td><strong>${esc(a.appointment_date)}</strong> à ${esc(a.appointment_time)}</td>
          <td>${stBadge[a.status] || esc(a.status)}</td>
          <td class="col-actions">
            <button class="icon-btn appt-wa-btn" data-id="${a.id}" title="Envoyer rappel WhatsApp">💬</button>
            <button class="icon-btn appt-done-btn" data-id="${a.id}" title="Marquer terminé">✅</button>
            <button class="icon-btn danger appt-cancel-btn" data-id="${a.id}" title="Annuler">✕</button>
          </td>
        </tr>
      `
      )
      .join("");
    tbody.querySelectorAll(".appt-wa-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/appointments/${btn.dataset.id}/remind-wa`, { method: "POST" });
          toast("Rappel de rendez-vous envoyé sur WhatsApp !", "success");
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
    tbody.querySelectorAll(".appt-done-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/appointments/${btn.dataset.id}/status`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "completed" }),
        });
        toast("Rendez-vous marqué terminé.", "success");
        loadAppointmentsList();
      });
    });
    tbody.querySelectorAll(".appt-cancel-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Annuler ce rendez-vous ?")) return;
        await api(`/api/appointments/${btn.dataset.id}/status`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "cancelled" }),
        });
        toast("Rendez-vous annulé.", "info");
        loadAppointmentsList();
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

$("copyBookingUrlBtn")?.addEventListener("click", () => {
  const u = $("bookingPublicUrl")?.value || `${window.location.origin}/rdv`;
  navigator.clipboard.writeText(u);
  toast(`Lien RDV copié : ${u}`, "success");
});

$("saveBookingSettingsBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/booking/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        slots: $("bookingSlotsInput").value,
        location: $("bookingLocationInput").value,
        topics: $("bookingTopicsInput").value,
      }),
    });
    toast("Paramètres de la page RDV enregistrés !", "success");
    loadBookingHub();
  } catch (e) {
    toast(e.message, "error");
  }
});
$("refreshApptsBtn")?.addEventListener("click", loadAppointmentsList);

// =========================================================================
// PACK 2: #4 B2B QUOTES, #5 ONLINE PAYMENT GATEWAY, #6 SALES LEADERBOARD
// =========================================================================

async function loadQuotes() {
  const tbody = $("quotesTbody");
  if (!tbody) return;
  try {
    const data = await api("/api/quotes");
    const items = data.items || [];
    const badge = $("quotesSummaryBadge");
    if (badge) {
      badge.textContent = `${items.length} devis · ${Math.round(data.summary?.pending_total || 0).toLocaleString("fr-FR")} en attente`;
    }
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucun devis créé pour le moment.</td></tr>';
      return;
    }
    tbody.innerHTML = items
      .map((q) => {
        const isPaid = q.status === "paid";
        const stBadge = isPaid
          ? '<span class="badge badge-st-client">PAYÉ ✅</span>'
          : '<span class="badge badge-st-followup">EN COURS</span>';
        const amt = `${Math.round(q.total_amount || 0).toLocaleString("fr-FR")} ${esc(q.currency || "FCFA")}`;
        return `
          <tr>
            <td><strong>${esc(q.quote_num)}</strong><br><span class="subtitle" style="font-size:11px;">${q.doc_type === "proforma" ? "Proforma" : "Devis"}</span></td>
            <td><strong>${esc(q.client_name)}</strong>${q.client_company ? `<br><span class="subtitle" style="font-size:11.5px;">🏢 ${esc(q.client_company)}</span>` : ""}</td>
            <td>${esc(q.title)}</td>
            <td><strong>${amt}</strong></td>
            <td>${stBadge}</td>
            <td class="col-actions">
              <a class="icon-btn" href="/quote/${q.id}" target="_blank" rel="noopener noreferrer" title="Ouvrir / PDF">📄</a>
              ${!isPaid ? `<button class="icon-btn q-convert-btn" data-id="${q.id}" title="Convertir en Paiement & Reçu (1 clic)">💰</button>` : (q.payment_id ? `<a class="icon-btn" href="/receipt/${q.payment_id}" target="_blank" title="Voir le reçu">🧾</a>` : "")}
              <button class="icon-btn q-wa-btn" data-id="${q.id}" title="Envoyer sur WhatsApp">💬</button>
              <button class="icon-btn danger q-del-btn" data-id="${q.id}" title="Supprimer">✕</button>
            </td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll(".q-convert-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Confirmer l'encaissement de ce devis et générer le reçu officiel signé ?")) return;
        try {
          const res = await api(`/api/quotes/${btn.dataset.id}/convert`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ payment_method: "Virement" }),
          });
          toast(`Devis converti en paiement ! Reçu ${res.receipt_num} généré.`, "success");
          loadQuotes();
          loadPayments();
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });

    tbody.querySelectorAll(".q-wa-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/quotes/${btn.dataset.id}/send-wa`, { method: "POST" });
          toast("Devis envoyé au client sur WhatsApp !", "success");
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });

    tbody.querySelectorAll(".q-del-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Supprimer ce devis ?")) return;
        await api(`/api/quotes/${btn.dataset.id}`, { method: "DELETE" });
        loadQuotes();
      });
    });
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">${esc(e.message)}</td></tr>`;
  }
}

function recalcQuoteTotals() {
  const rows = document.querySelectorAll("#quoteLinesContainer .quote-line-row");
  let subtotal = 0;
  rows.forEach((row) => {
    const qty = Math.max(1, parseFloat(row.querySelector(".q-line-qty")?.value || "1") || 1);
    const price = Math.max(0, parseFloat(row.querySelector(".q-line-price")?.value || "0") || 0);
    const lineTot = qty * price;
    subtotal += lineTot;
    const totSpan = row.querySelector(".q-line-total");
    if (totSpan) totSpan.textContent = `${Math.round(lineTot).toLocaleString("fr-FR")}`;
  });
  const discount = Math.max(0, parseFloat($("qDiscount")?.value || "0") || 0);
  const taxRate = Math.max(0, parseFloat($("qTaxRate")?.value || "0") || 0);
  const taxable = Math.max(0, subtotal - discount);
  const tax = taxable * (taxRate / 100);
  const total = taxable + tax;
  if ($("qLiveSubtotal")) $("qLiveSubtotal").textContent = Math.round(subtotal).toLocaleString("fr-FR");
  if ($("qLiveDiscount")) $("qLiveDiscount").textContent = Math.round(discount).toLocaleString("fr-FR");
  if ($("qLiveTax")) $("qLiveTax").textContent = Math.round(tax).toLocaleString("fr-FR");
  if ($("qLiveTotal")) $("qLiveTotal").textContent = Math.round(total).toLocaleString("fr-FR");
}

function addQuoteLineRow(label = "", qty = 1, price = 0) {
  const box = $("quoteLinesContainer");
  if (!box) return;
  const row = document.createElement("div");
  row.className = "quote-line-row";
  row.style.cssText = "display:grid;grid-template-columns:2fr 80px 130px 100px 36px;gap:8px;align-items:center;";
  row.innerHTML = `
    <input type="text" class="input input-sm q-line-label" value="${esc(label)}" placeholder="Désignation (ex: Formation Anglais Business)" />
    <input type="number" class="input input-sm q-line-qty" value="${qty}" min="1" step="1" title="Quantité" />
    <input type="number" class="input input-sm q-line-price" value="${price || ""}" min="0" step="500" placeholder="Prix unitaire" />
    <span class="subtitle q-line-total" style="text-align:right;font-weight:700;">0</span>
    <button type="button" class="icon-btn danger q-line-del" title="Retirer">✕</button>
  `;
  row.querySelectorAll("input").forEach((inp) => inp.addEventListener("input", recalcQuoteTotals));
  row.querySelector(".q-line-del").addEventListener("click", () => {
    if (box.querySelectorAll(".quote-line-row").length > 1) {
      row.remove();
      recalcQuoteTotals();
    }
  });
  box.appendChild(row);
  recalcQuoteTotals();
}

$("addQuoteLineBtn")?.addEventListener("click", () => addQuoteLineRow("", 1, 0));
$("qDiscount")?.addEventListener("input", recalcQuoteTotals);
$("qTaxRate")?.addEventListener("input", recalcQuoteTotals);
if ($("quoteLinesContainer") && !$("quoteLinesContainer").children.length) {
  addQuoteLineRow("Formation / Prestation", 1, 35000);
}

$("createQuoteBtn")?.addEventListener("click", async () => {
  const items = [];
  document.querySelectorAll("#quoteLinesContainer .quote-line-row").forEach((row) => {
    const label = (row.querySelector(".q-line-label")?.value || "").trim();
    const qty = parseFloat(row.querySelector(".q-line-qty")?.value || "1") || 1;
    const unit_price = parseFloat(row.querySelector(".q-line-price")?.value || "0") || 0;
    if (label) items.push({ label, qty, unit_price });
  });
  try {
    const res = await api("/api/quotes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        doc_type: $("qDocType")?.value || "devis",
        client_name: $("qClientName")?.value || "",
        client_company: $("qClientCompany")?.value || "",
        client_phone: $("qClientPhone")?.value || "",
        client_email: $("qClientEmail")?.value || "",
        title: $("qTitle")?.value || "",
        items,
        discount: parseFloat($("qDiscount")?.value || "0") || 0,
        tax_rate: parseFloat($("qTaxRate")?.value || "0") || 0,
        valid_until: $("qValidUntil")?.value || "",
        notes: $("qNotes")?.value || "",
      }),
    });
    toast(`Devis ${res.quote_num} créé !`, "success");
    if ($("qClientName")) $("qClientName").value = "";
    if ($("qTitle")) $("qTitle").value = "";
    if ($("quoteLinesContainer")) {
      $("quoteLinesContainer").innerHTML = "";
      addQuoteLineRow("", 1, 0);
    }
    loadQuotes();
    window.open(`/quote/${res.id}`, "_blank", "noopener");
  } catch (e) {
    toast(e.message, "error");
  }
});

async function loadPaymentGateway() {
  if (!$("gwProviderSel")) return;
  try {
    const cfg = await api("/api/payments/gateway");
    if ($("gwEnabledChk")) $("gwEnabledChk").checked = !!cfg.enabled;
    if ($("gwProviderSel")) $("gwProviderSel").value = cfg.provider || "fedapay";
    if ($("gwCheckoutTpl")) $("gwCheckoutTpl").value = cfg.checkout_url_template || "";
    if ($("gwPublicKey")) $("gwPublicKey").value = cfg.public_key || "";
    if ($("gwWebhookUrl")) $("gwWebhookUrl").value = cfg.webhook_url || "";
    if ($("gwStatusHint")) {
      $("gwStatusHint").textContent = cfg.enabled
        ? `✅ Actif (${cfg.provider}) · Secret webhook : ${cfg.webhook_secret_configured ? "configuré" : "auto"}`
        : "⏸️ Désactivé";
    }
  } catch (_) { }
}

$("saveGwCfgBtn")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/payments/gateway", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        enabled: !!$("gwEnabledChk")?.checked,
        provider: $("gwProviderSel")?.value || "fedapay",
        checkout_url_template: $("gwCheckoutTpl")?.value || "",
        public_key: $("gwPublicKey")?.value || "",
        secret_key: $("gwSecretKey")?.value || "",
        webhook_secret: $("gwWebhookSecret")?.value || "",
      }),
    });
    if ($("gwSecretKey")) $("gwSecretKey").value = "";
    if ($("gwWebhookSecret")) $("gwWebhookSecret").value = "";
    if ($("gwWebhookUrl")) $("gwWebhookUrl").value = res.webhook_url || "";
    toast("Passerelle de paiement enregistrée !", "success");
    loadPaymentGateway();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("copyGwWebhookBtn")?.addEventListener("click", () => {
  const u = $("gwWebhookUrl")?.value || "";
  if (u) {
    navigator.clipboard.writeText(u);
    toast("URL Webhook copiée !", "success");
  }
});

async function copyRepLinkText(url, label) {
  if (!url) return;
  try {
    await navigator.clipboard.writeText(url);
    toast(`Lien ${label} copié : ${url}`, "success");
  } catch (_) {
    window.prompt(`Copiez le lien ${label} :`, url);
  }
}

async function loadSalesLeaderboard() {
  const tbody = $("leaderboardTbody");
  if (!tbody) return;
  try {
    const data = await api("/api/crm/leaderboard");
    const list = data.leaderboard || [];
    const cur = esc(data.currency || "FCFA");
    const commPct = Number(data.commission_pct ?? 10);
    if ($("teamCommPctInput")) $("teamCommPctInput").value = commPct;
    // Also populate team assignment dropdowns (Contact 360° + Bulk Bar + Payments)
    const members = data.team_members || [];
    state.teamMembers = members;
    const optsHtml = members.map((m) => `<option value="${esc(m.username)}">${esc(m.display_name)}</option>`).join("");
    const sel = $("profAssignSelect");
    if (sel) {
      const currentVal = sel.value;
      sel.innerHTML = '<option value="">— Non assigné —</option>' + optsHtml;
      if (currentVal) sel.value = currentVal;
    }
    const bulkSel = $("bulkAssignSelect");
    if (bulkSel) {
      const curBulk = bulkSel.value;
      bulkSel.innerHTML = '<option value="">Assigner commercial…</option>' + optsHtml;
      if (curBulk) bulkSel.value = curBulk;
    }
    const scRepSel = $("scVoucherRep");
    if (scRepSel) {
      const curSc = scRepSel.value;
      scRepSel.innerHTML = '<option value="">Sans commercial dédié</option>' + optsHtml;
      if (curSc) scRepSel.value = curSc;
    }
    const payRepSel = $("payRepSelect");
    if (payRepSel) {
      const curPayRep = payRepSel.value;
      payRepSel.innerHTML = '<option value="">— Auto (selon contact) —</option>' + optsHtml;
      if (curPayRep) payRepSel.value = curPayRep;
    }
    if (!list.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="empty-cell">Aucune donnée commerciale.</td></tr>';
      return;
    }
    const medals = ["🥇", "🥈", "🥉"];
    tbody.innerHTML = list
      .map((r, idx) => {
        const isPool = r.username === "Non assigné";
        const rank = isPool ? "—" : (medals[idx] || `#${idx + 1}`);
        const links = r.links || {};
        const btns = [];
        btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-audit-btn" data-user="${esc(r.username)}" data-name="${esc(r.display_name)}" title="Voir le détail des ventes, réattribuer ou initialiser">🔍 Ventes</button>`);
        if (!isPool) {
          btns.push(`<button type="button" class="btn btn-ghost btn-xs rep-reset-btn" data-user="${esc(r.username)}" data-name="${esc(r.display_name)}" title="Initialiser ce collaborateur à 0 FCFA">🔄 Init. 0</button>`);
        }
        if (!isPool && links.portal) {
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-copy-btn" data-label="Portail Perso" data-url="${esc(links.portal)}" title="Lien privé mobile du commercial">📱 Portail</button>`);
        }
        if (!isPool && links.quiz) {
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-copy-btn" data-label="Quiz Niveau" data-url="${esc(links.quiz)}" title="${esc(links.quiz)}">🧠 Quiz</button>`);
        }
        if (!isPool && links.catalog) {
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-copy-btn" data-label="Boutique" data-url="${esc(links.catalog)}" title="${esc(links.catalog)}">🛍️ Boutique</button>`);
        }
        if (!isPool && links.voucher) {
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-copy-btn" data-label="Bon 15k" data-url="${esc(links.voucher)}" title="${esc(links.voucher)}">🎫 Bon 15k</button>`);
        }
        if (!isPool && links.event) {
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-copy-btn" data-label="Événement" data-url="${esc(links.event)}" title="${esc(links.event)}">🎟️ Événement</button>`);
        }
        if (!isPool && links.form) {
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-copy-btn" data-label="Formation" data-url="${esc(links.form)}" title="${esc(links.form)}">🎓 Formation</button>`);
        }
        if (!isPool && links.booking) {
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-copy-btn" data-label="RDV" data-url="${esc(links.booking)}" title="${esc(links.booking)}">📅 RDV</button>`);
        }
        if (!isPool) {
          btns.push(`<button type="button" class="btn btn-primary btn-xs rep-send-wa-btn" data-user="${esc(r.username)}" data-phone="${esc(r.phone || "")}" title="Envoyer son kit de liens via WhatsApp Interne (automatique)">📲 Envoyer WA</button>`);
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-send-email-btn" data-user="${esc(r.username)}" data-email="${esc(r.email || "")}" title="Envoyer son kit de liens par Email">✉️ Envoyer Mail</button>`);
          btns.push(`<button type="button" class="btn btn-secondary btn-xs rep-send-both-btn" data-user="${esc(r.username)}" data-phone="${esc(r.phone || "")}" data-email="${esc(r.email || "")}" title="Envoyer par WhatsApp interne ET Email">🚀 WA+Mail</button>`);
          btns.push(`<button type="button" class="btn btn-ghost btn-xs rep-edit-contact-btn" data-user="${esc(r.username)}" data-phone="${esc(r.phone || "")}" data-email="${esc(r.email || "")}" title="Modifier téléphone & email">✏️ Coords</button>`);
        }
        const vipPaid = Number(r.vip_tickets_paid || 0);
        const vipTot = Number(r.vip_tickets_total || 0);
        const ordPaid = Number(r.orders_paid || 0);
        const ordTot = Number(r.orders_total || 0);
        const vipHtml =
          `<div style="display:flex;gap:4px;flex-wrap:wrap;">` +
          (vipTot > 0 ? `<span class="badge ${vipPaid > 0 ? "badge-st-client" : "badge-st-followup"}">🎟️ ${vipPaid}/${vipTot}</span>` : `<span class="subtitle">🎟️ 0</span>`) +
          (ordTot > 0 ? `<span class="badge ${ordPaid > 0 ? "badge-st-client" : "badge-st-followup"}">🛍️ ${ordPaid}/${ordTot}</span>` : "") +
          `</div>`;
        const commHtml = isPool
          ? '<span class="subtitle">—</span>'
          : `<strong>${Math.round(r.commission_earned || 0).toLocaleString("fr-FR")} ${cur}</strong> <span class="subtitle" style="font-size:11px;">(${commPct}%)</span>`;
        const contactHint = [r.phone, r.email].filter(Boolean).join(" · ");
        return `
          <tr>
            <td><strong>${rank}</strong></td>
            <td>
              <strong>${esc(r.display_name)}</strong>
              <span class="subtitle" style="font-size:11.5px;">(${esc(r.role)})</span>
              ${isPool ? "" : `<div><code style="font-size:11px;">?rep=${esc(r.username)}</code>${contactHint ? ` <span class="subtitle" style="font-size:11px;">· ${esc(contactHint)}</span>` : ""}</div>`}
            </td>
            <td>${r.leads_assigned}</td>
            <td>${vipHtml}</td>
            <td><span class="badge badge-st-client">${r.clients_closed}</span></td>
            <td>${r.conversion_rate}%</td>
            <td><strong style="color:#15803d;">${Math.round(r.revenue_collected || 0).toLocaleString("fr-FR")} ${cur}</strong></td>
            <td>${commHtml}</td>
            <td><div style="display:flex;gap:5px;flex-wrap:wrap;">${btns.join("") || '<span class="subtitle">—</span>'}</div></td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll(".rep-copy-btn").forEach((btn) => {
      btn.addEventListener("click", () => copyRepLinkText(btn.dataset.url, btn.dataset.label));
    });
    tbody.querySelectorAll(".rep-audit-btn").forEach((btn) => {
      btn.addEventListener("click", () => openRepSalesAudit(btn.dataset.user, btn.dataset.name, false));
    });
    tbody.querySelectorAll(".rep-reset-btn").forEach((btn) => {
      btn.addEventListener("click", () => openRepSalesAudit(btn.dataset.user, btn.dataset.name, true));
    });
    tbody.querySelectorAll(".rep-send-wa-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        let phone = (btn.dataset.phone || "").trim();
        if (!phone) {
          phone = (window.prompt(`Numéro WhatsApp de ${btn.dataset.user} (ex: +22890123456) :`) || "").trim();
          if (!phone) return;
        }
        try {
          await api(`/api/crm/team/${encodeURIComponent(btn.dataset.user)}/send-kit`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel: "whatsapp", phone }),
          });
          toast(`Kit envoyé sur le WhatsApp de ${btn.dataset.user} via WhatsApp Interne !`, "success");
          loadSalesLeaderboard();
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
    tbody.querySelectorAll(".rep-send-email-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        let email = (btn.dataset.email || "").trim();
        if (!email) {
          email = (window.prompt(`Adresse Email de ${btn.dataset.user} :`) || "").trim();
          if (!email) return;
        }
        try {
          await api(`/api/crm/team/${encodeURIComponent(btn.dataset.user)}/send-kit`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel: "email", email }),
          });
          toast(`Kit envoyé par Email à ${email} !`, "success");
          loadSalesLeaderboard();
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
    tbody.querySelectorAll(".rep-send-both-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        let phone = (btn.dataset.phone || "").trim();
        let email = (btn.dataset.email || "").trim();
        if (!phone) phone = (window.prompt(`Numéro WhatsApp de ${btn.dataset.user} :`) || "").trim();
        if (!email) email = (window.prompt(`Adresse Email de ${btn.dataset.user} :`) || "").trim();
        if (!phone || !email) return;
        try {
          await api(`/api/crm/team/${encodeURIComponent(btn.dataset.user)}/send-kit`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel: "both", phone, email }),
          });
          toast(`Kit envoyé sur WhatsApp interne ET Email à ${btn.dataset.user} !`, "success");
          loadSalesLeaderboard();
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
    tbody.querySelectorAll(".rep-edit-contact-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const phone = window.prompt(`Numéro WhatsApp de ${btn.dataset.user} :`, btn.dataset.phone || "");
        if (phone === null) return;
        const email = window.prompt(`Email de ${btn.dataset.user} :`, btn.dataset.email || "");
        if (email === null) return;
        try {
          await api(`/api/crm/team/${encodeURIComponent(btn.dataset.user)}/contact`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ phone: phone.trim(), email: email.trim() }),
          });
          toast(`Coordonnées de ${btn.dataset.user} enregistrées !`, "success");
          loadSalesLeaderboard();
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">${esc(e.message)}</td></tr>`;
  }
}

$("refreshLeaderboardBtn")?.addEventListener("click", loadSalesLeaderboard);

$("reconcileSalesBtn")?.addEventListener("click", async () => {
  const btn = $("reconcileSalesBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/crm/leaderboard/reconcile", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    toast(
      `Réconciliation terminée : ${res.created_payments || 0} paiement(s) créé(s), ${res.linked_payments || 0} lié(s), ${res.normalized_reps || 0} normalisé(s).`,
      "success"
    );
    refreshSalesViews();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
});

let _auditTargetUser = "";
let _auditTargetName = "";

async function openRepSalesAudit(username, displayName, scrollToReset = false) {
  _auditTargetUser = username || "";
  _auditTargetName = displayName || username || "";
  const modal = $("repAuditModal");
  if (!modal) return;
  modal.classList.remove("hidden");
  await ensureTeamMembersLoaded();
  if ($("repAuditTitle")) $("repAuditTitle").textContent = `🔍 Ventes & Commissions — ${_auditTargetName}`;
  if ($("repAuditSub")) $("repAuditSub").textContent = "Chargement du détail…";
  try {
    const data = await api(`/api/crm/team/${encodeURIComponent(_auditTargetUser)}/sales-audit`);
    const orders = data.orders || [];
    const payments = data.payments || [];
    const tickets = data.tickets || [];
    const totalPay = payments.reduce((acc, p) => acc + Number(p.amount_paid || 0), 0);
    if ($("repAuditSub")) {
      $("repAuditSub").textContent =
        `Identifiant : ${data.rep} · ${orders.length} commande(s) · ${payments.length} paiement(s) (${Math.round(totalPay).toLocaleString("fr-FR")} FCFA) · ${tickets.length} billet(s) VIP`;
    }
    const resetBox = $("repAuditResetBox");
    if (resetBox) resetBox.classList.toggle("hidden", !!data.is_pool);

    if ($("repAuditOrdersCount")) $("repAuditOrdersCount").textContent = String(orders.length);
    const oTbody = $("repAuditOrdersTbody");
    if (oTbody) {
      oTbody.innerHTML = orders.length
        ? orders.map((o) => `
          <tr>
            <td><code>${esc(o.order_ref)}</code></td>
            <td><strong>${esc(o.customer_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(o.item_title)} ×${o.quantity}</div></td>
            <td><strong>${Math.round(o.total_amount || 0).toLocaleString("fr-FR")} F</strong></td>
            <td><span class="badge ${["paid", "delivered"].includes((o.payment_status || "").toLowerCase()) ? "badge-st-client" : "badge-st-followup"}">${esc(o.payment_status)}</span></td>
            <td>
              <select class="select input-sm audit-order-rep-sel" data-id="${o.id}" style="min-width:130px;font-size:11.5px;">
                ${buildRepOptionsHtml(o.effective_rep === "Non assigné" ? "" : o.effective_rep, "— Non assigné —")}
              </select>
            </td>
            <td style="display:flex;gap:4px;flex-wrap:wrap;">
              ${(o.payment_status || "").toLowerCase() === "pending" ? `<button type="button" class="btn btn-primary btn-xs audit-order-pay-btn" data-id="${o.id}">✅ Valider</button>` : ""}
              <button type="button" class="icon-btn danger audit-order-del-btn" data-id="${o.id}" title="Supprimer commande + paiement lié">🗑</button>
            </td>
          </tr>
        `).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucune commande attribuée.</td></tr>';

      oTbody.querySelectorAll(".audit-order-rep-sel").forEach((sel) => {
        sel.addEventListener("change", async () => {
          try {
            await api(`/api/catalog/orders/${sel.dataset.id}/assign-rep`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ rep_username: sel.value }),
            });
            toast("Commande réattribuée + CA/commission mis à jour !", "success");
            refreshSalesViews();
            openRepSalesAudit(_auditTargetUser, _auditTargetName, false);
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
      oTbody.querySelectorAll(".audit-order-pay-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/catalog/orders/${btn.dataset.id}/confirm-payment`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
            toast("Commande validée et CA crédité !", "success");
            refreshSalesViews();
            openRepSalesAudit(_auditTargetUser, _auditTargetName, false);
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
      oTbody.querySelectorAll(".audit-order-del-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Supprimer cette commande et son éventuel paiement lié ?")) return;
          try {
            await api(`/api/catalog/orders/${btn.dataset.id}`, { method: "DELETE" });
            toast("Commande et paiement lié supprimés.", "info");
            refreshSalesViews();
            openRepSalesAudit(_auditTargetUser, _auditTargetName, false);
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
    }

    if ($("repAuditPaymentsCount")) $("repAuditPaymentsCount").textContent = String(payments.length);
    const pTbody = $("repAuditPaymentsTbody");
    if (pTbody) {
      pTbody.innerHTML = payments.length
        ? payments.map((p) => `
          <tr>
            <td><code>${esc(p.receipt_num)}</code></td>
            <td><strong>${esc(p.student_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(p.course_name)}</div></td>
            <td><strong style="color:#15803d;">${Math.round(p.amount_paid || 0).toLocaleString("fr-FR")} F</strong></td>
            <td><span class="badge badge-tag">${esc(p.attribution_source || "—")}</span></td>
            <td>
              <select class="select input-sm audit-pay-rep-sel" data-id="${p.id}" style="min-width:130px;font-size:11.5px;">
                ${buildRepOptionsHtml(p.effective_rep === "Non assigné" ? "" : p.effective_rep, "— Non assigné —")}
              </select>
            </td>
            <td>
              <button type="button" class="icon-btn danger audit-pay-del-btn" data-id="${p.id}" title="Supprimer ce paiement">🗑</button>
            </td>
          </tr>
        `).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucun paiement attribué.</td></tr>';

      pTbody.querySelectorAll(".audit-pay-rep-sel").forEach((sel) => {
        sel.addEventListener("change", async () => {
          try {
            await api(`/api/payments/${sel.dataset.id}/assign-rep`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ rep_username: sel.value }),
            });
            toast("Paiement réattribué + commission mise à jour !", "success");
            refreshSalesViews();
            openRepSalesAudit(_auditTargetUser, _auditTargetName, false);
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
      pTbody.querySelectorAll(".audit-pay-del-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Supprimer ce paiement de la caisse ?")) return;
          try {
            await api(`/api/payments/${btn.dataset.id}`, { method: "DELETE" });
            toast("Paiement supprimé.", "info");
            refreshSalesViews();
            openRepSalesAudit(_auditTargetUser, _auditTargetName, false);
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
    }

    if (scrollToReset && resetBox && !resetBox.classList.contains("hidden")) {
      resetBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  } catch (e) {
    if ($("repAuditSub")) $("repAuditSub").textContent = e.message;
  }
}

$("closeRepAuditBtn")?.addEventListener("click", () => $("repAuditModal")?.classList.add("hidden"));
$("repAuditModal")?.addEventListener("click", (e) => {
  if (e.target === $("repAuditModal")) $("repAuditModal").classList.add("hidden");
});

async function runRepSalesReset(mode) {
  if (!_auditTargetUser || _auditTargetUser === "Non assigné") return;
  const msg = mode === "purge_test"
    ? `CONFIRMER LA SUPPRESSION DÉFINITIVE des commandes, paiements et billets liés à « ${_auditTargetName} » ? (Utilisez ceci uniquement pour effacer des ventes de test.)`
    : `Remettre les statistiques de « ${_auditTargetName} » à 0 en détachant ses commandes/paiements/contacts sans rien supprimer de la caisse ?`;
  if (!confirm(msg)) return;
  try {
    const res = await api(`/api/crm/team/${encodeURIComponent(_auditTargetUser)}/reset-sales`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode, unassign_contacts: true }),
    });
    toast(
      `Stats de ${_auditTargetName} initialisées à 0 (${res.orders_affected || 0} commande(s), ${res.payments_affected || 0} paiement(s), ${res.contacts_unassigned || 0} contact(s)).`,
      "success"
    );
    refreshSalesViews();
    openRepSalesAudit(_auditTargetUser, _auditTargetName, false);
  } catch (e) {
    toast(e.message, "error");
  }
}

$("repResetDetachBtn")?.addEventListener("click", () => runRepSalesReset("detach"));
$("repResetPurgeBtn")?.addEventListener("click", () => runRepSalesReset("purge_test"));

$("saveTeamCommBtn")?.addEventListener("click", async () => {
  const val = parseFloat($("teamCommPctInput")?.value || "10");
  try {
    const res = await api("/api/crm/leaderboard/commission", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ commission_pct: isNaN(val) ? 10 : val }),
    });
    toast(`Taux de commission mis à jour : ${res.commission_pct}%`, "success");
    refreshSalesViews();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("quickAddRepBtn")?.addEventListener("click", async () => {
  const displayName = ($("quickRepName")?.value || "").trim();
  const username = ($("quickRepUser")?.value || "").trim();
  const phone = ($("quickRepPhone")?.value || "").trim();
  const email = ($("quickRepEmail")?.value || "").trim();
  const role = ($("quickRepRole")?.value || "commercial").trim();
  if (!displayName && !username) {
    toast("Saisissez le nom du collaborateur.", "error");
    return;
  }
  try {
    const res = await api("/api/crm/team/quick-add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: displayName, username, phone, email, role }),
    });
    if ($("quickRepName")) $("quickRepName").value = "";
    if ($("quickRepUser")) $("quickRepUser").value = "";
    if ($("quickRepPhone")) $("quickRepPhone").value = "";
    if ($("quickRepEmail")) $("quickRepEmail").value = "";
    toast(`Collaborateur ${res.user?.display_name || res.user?.username} ajouté avec ses liens ?rep= !`, "success");
    loadSalesLeaderboard();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("profAssignBtn")?.addEventListener("click", async () => {
  const cid = $("profContactId")?.value;
  if (!cid) return;
  try {
    await api(`/api/contacts/${cid}/assign`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ assigned_to: $("profAssignSelect")?.value || "" }),
    });
    toast("Attribution commerciale enregistrée !", "success");
    loadSalesLeaderboard();
  } catch (e) {
    toast(e.message, "error");
  }
});

// =========================================================================
// PACK 3: #7 VOICE-TO-CRM, #8 GEO MAP, #9 VIP PORTAL, #10 BOARDROOM & ALERTS
// =========================================================================

// #7 Voice-to-CRM (Web Speech API -> Structured Note + Auto Follow-up Task)
(function initVoiceToCrm() {
  const btn = $("profVoiceBtn");
  if (!btn) return;
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  let listening = false;

  btn.addEventListener("click", () => {
    const cid = $("profContactId")?.value;
    if (!cid) return;
    if (!SpeechRec) {
      const manual = prompt("Votre navigateur ne supporte pas la dictée micro directe. Collez ou saisissez votre note vocale :");
      if (manual && manual.trim()) submitVoiceTranscript(cid, manual.trim());
      return;
    }
    if (listening && rec) {
      rec.stop();
      return;
    }
    rec = new SpeechRec();
    rec.lang = "fr-FR";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    listening = true;
    btn.textContent = "🔴";
    btn.title = "Écoute en cours… cliquez pour arrêter";
    toast("🎙️ Parlez maintenant (ex: « Client intéressé, relancer demain pour le devis »)…", "info");

    rec.onresult = async (ev) => {
      const transcript = ev.results?.[0]?.[0]?.transcript || "";
      if ($("profActText")) $("profActText").value = transcript;
      if (transcript.trim()) {
        await submitVoiceTranscript(cid, transcript.trim());
      }
    };
    rec.onerror = (ev) => {
      toast(`Dictée vocale interrompue (${ev.error || "micro"}).`, "error");
    };
    rec.onend = () => {
      listening = false;
      btn.textContent = "🎙️";
      btn.title = "Dictée Vocale IA (Voice-to-CRM)";
    };
    rec.start();
  });

  async function submitVoiceTranscript(cid, transcript) {
    try {
      const res = await api("/api/ai/voice-to-crm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ contact_id: Number(cid), transcript }),
      });
      const extra = res.task_created
        ? ` + Rappel créé automatiquement (${res.task_created.due_date}) !`
        : "";
      toast(`🎙️ Note vocale enregistrée${extra}`, "success");
      if ($("profActText")) $("profActText").value = "";
      if (typeof openProfile === "function") openProfile(cid);
    } catch (e) {
      toast(e.message, "error");
    }
  }
})();

// #8 Interactive Geo-Intelligence Map (Leaflet + OpenStreetMap)
let _geoMap = null;
let _geoLayer = null;

async function loadGeoMap() {
  const container = $("geoMapContainer");
  if (!container) return;
  try {
    const data = await api("/api/geo/points");
    const badge = $("geoSummaryBadge");
    if (badge) {
      badge.textContent = `${data.cities_count || 0} ville(s) · ${data.total_mapped || 0} contact(s) géolocalisé(s)`;
    }
    if (typeof window.L === "undefined") {
      container.innerHTML = '<div class="empty-cell" style="padding:40px;">Carte Leaflet indisponible hors ligne.</div>';
      return;
    }
    if (!_geoMap) {
      _geoMap = window.L.map("geoMapContainer").setView([6.1375, 1.2123], 5);
      window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 18,
        attribution: "&copy; OpenStreetMap",
      }).addTo(_geoMap);
      _geoLayer = window.L.layerGroup().addTo(_geoMap);
    }
    _geoLayer.clearLayers();
    const pts = data.points || [];
    const bounds = [];
    const cur = esc(data.currency || "FCFA");
    pts.forEach((pt) => {
      const radius = Math.min(26, Math.max(8, 7 + Math.sqrt(pt.total_contacts) * 3.2));
      const color = pt.clients_count > 0 ? "#16a34a" : "#2563eb";
      const marker = window.L.circleMarker([pt.lat, pt.lng], {
        radius,
        color,
        fillColor: color,
        fillOpacity: 0.45,
        weight: 2,
      });
      marker.bindPopup(
        `<strong>📍 ${esc(pt.city)} (${esc(pt.country)})</strong><br>` +
        `Contacts : <b>${pt.total_contacts}</b> · Clients : <b>${pt.clients_count}</b><br>` +
        `Pipeline : <b>${Math.round(pt.pipeline_value || 0).toLocaleString("fr-FR")} ${cur}</b>` +
        (pt.sample_names?.length ? `<br><small>${pt.sample_names.map(esc).join(", ")}</small>` : "")
      );
      marker.addTo(_geoLayer);
      bounds.push([pt.lat, pt.lng]);
    });
    setTimeout(() => {
      if (_geoMap) {
        _geoMap.invalidateSize();
        if (bounds.length === 1) _geoMap.setView(bounds[0], 7);
        else if (bounds.length > 1) _geoMap.fitBounds(bounds, { padding: [30, 30], maxZoom: 9 });
      }
    }, 150);
  } catch (_) { }
}

$("refreshGeoMapBtn")?.addEventListener("click", loadGeoMap);

// #9 VIP Client Portal Link Copier
$("profPortalBtn")?.addEventListener("click", async () => {
  const cid = $("profContactId")?.value;
  if (!cid) return;
  try {
    const res = await api(`/api/contacts/${cid}/portal-link`);
    if (res.url) {
      await navigator.clipboard.writeText(res.url);
      toast(`🛡️ Lien Portail VIP copié : ${res.url}`, "success");
    }
  } catch (e) {
    toast(e.message, "error");
  }
});

// #10 Real-Time Notification Center + Boardroom / Dark Luxury Mode
async function loadNotifications() {
  const badge = $("notifBadge");
  const topBadge = $("topbarNotifBadge");
  const listEl = $("notifList");
  if (!badge || !listEl) return;
  try {
    const data = await api("/api/notifications");
    const items = data.items || [];
    const cnt = String(data.count || 0);
    badge.textContent = cnt;
    if (topBadge) topBadge.textContent = cnt;
    if (!items.length) {
      listEl.innerHTML = '<div class="empty-cell" style="padding:20px;">Aucune alerte active ✅</div>';
      return;
    }
    listEl.innerHTML = items
      .map(
        (n) => `
        <div class="notif-item" data-tab="${esc(n.tab || "dashboard")}">
          <div class="notif-icon">${n.icon || "🔔"}</div>
          <div style="min-width:0;flex:1;">
            <div class="notif-title">${esc(n.title)}</div>
            <div class="notif-sub">${esc(n.subtitle)}</div>
            <div class="notif-sub" style="opacity:0.75;">${esc(n.time || "")}</div>
          </div>
        </div>
      `
      )
      .join("");
    listEl.querySelectorAll(".notif-item").forEach((el) => {
      el.addEventListener("click", () => {
        $("notifDrawer")?.classList.add("hidden");
        switchTab(el.dataset.tab || "dashboard");
      });
    });
  } catch (_) { }
}

$("notifBellBtn")?.addEventListener("click", () => {
  const d = $("notifDrawer");
  if (!d) return;
  const opening = d.classList.contains("hidden");
  d.classList.toggle("hidden");
  if (opening) loadNotifications();
});
$("closeNotifDrawerBtn")?.addEventListener("click", () => $("notifDrawer")?.classList.add("hidden"));
$("topbarNotifBtn")?.addEventListener("click", () => $("notifBellBtn")?.click());
$("topbarCmdBtn")?.addEventListener("click", () => $("openCmdPaletteBtn")?.click());
$("topbarBoardroomBtn")?.addEventListener("click", () => $("boardroomToggleBtn")?.click());
$("topbarAddContactBtn")?.addEventListener("click", () => $("openAddModalBtn")?.click());

(function initBoardroomMode() {
  const btn = $("boardroomToggleBtn");
  const apply = (on) => {
    document.body.classList.toggle("boardroom-mode", on);
    if (btn) btn.title = on ? "Quitter le Mode Boardroom" : "Activer Mode Boardroom (Obsidian & Gold)";
  };
  const saved = localStorage.getItem("contactshub_boardroom") === "1";
  apply(saved);
  btn?.addEventListener("click", () => {
    const next = !document.body.classList.contains("boardroom-mode");
    localStorage.setItem("contactshub_boardroom", next ? "1" : "0");
    apply(next);
    toast(next ? "👑 Mode Boardroom (Obsidian & Gold) activé !" : "Mode Clair activé.", "info");
  });
  loadNotifications();
  setInterval(loadNotifications, 45000);
})();

// =========================================================================
// PACK 4: WHAT-IF FORECASTER, AT-RISK WIN-BACK & UNIVERSAL CTRL+K PALETTE
// =========================================================================

let _forecastBase = null;

function recalcWhatIfForecast() {
  if (!$("fc30Val")) return;
  const leads = Number($("fcLeadsSlider")?.value || 20);
  const conv = Number($("fcConvSlider")?.value || 20);
  const ticket = Number($("fcTicketSlider")?.value || 35000);
  const cur = _forecastBase?.currency || "FCFA";
  const extraPipe = ((_forecastBase?.unpaid_recoverable || 0) * 0.45) + ((_forecastBase?.open_quotes_value || 0) * 0.35);

  if ($("fcLeadsLbl")) $("fcLeadsLbl").textContent = String(leads);
  if ($("fcConvLbl")) $("fcConvLbl").textContent = `${conv}%`;
  if ($("fcTicketLbl")) $("fcTicketLbl").textContent = `${Math.round(ticket).toLocaleString("fr-FR")} ${cur}`;

  const monthlyNew = leads * (conv / 100) * ticket;
  const m30 = Math.round(monthlyNew + extraPipe);
  const m60 = Math.round(monthlyNew * 2 + extraPipe * 1.15);
  const m90 = Math.round(monthlyNew * 3 + extraPipe * 1.25);

  $("fc30Val").textContent = `${m30.toLocaleString("fr-FR")} ${cur}`;
  $("fc60Val").textContent = `${m60.toLocaleString("fr-FR")} ${cur}`;
  $("fc90Val").textContent = `${m90.toLocaleString("fr-FR")} ${cur}`;
}

async function loadForecastAndAtRisk() {
  try {
    const fc = await api("/api/executive/forecast");
    _forecastBase = fc;
    if ($("fcLeadsSlider")) $("fcLeadsSlider").value = Math.min(500, Math.max(5, fc.monthly_leads || 20));
    if ($("fcConvSlider")) $("fcConvSlider").value = Math.min(80, Math.max(5, Math.round(fc.conversion_rate || 20)));
    if ($("fcTicketSlider")) $("fcTicketSlider").value = Math.min(500000, Math.max(5000, Math.round((fc.avg_ticket || 35000) / 5000) * 5000));
    recalcWhatIfForecast();
  } catch (_) { }

  const listEl = $("atRiskList");
  if (!listEl) return;
  try {
    const ar = await api("/api/executive/at-risk");
    const cur = esc(ar.currency || "FCFA");
    if ($("atRiskTotalBadge")) {
      $("atRiskTotalBadge").textContent = `${Math.round(ar.total_at_risk || 0).toLocaleString("fr-FR")} ${cur} à récupérer`;
    }
    const items = ar.items || [];
    if (!items.length) {
      listEl.innerHTML = '<div class="empty-cell">Aucune opportunité en danger 🎉</div>';
      return;
    }
    listEl.innerHTML = items
      .map(
        (r) => `
        <div class="dash-action-row">
          <div style="min-width:0;flex:1;">
            <div style="font-weight:600;font-size:12.5px;">${r.icon || "⚠️"} ${esc(r.label)}</div>
            <div class="subtitle" style="font-size:11.5px;">${esc(r.detail)} · <strong>${Math.round(r.amount || 0).toLocaleString("fr-FR")} ${cur}</strong></div>
          </div>
          <button type="button" class="btn btn-primary btn-sm winback-btn" data-kind="${esc(r.kind)}" data-id="${r.item_id}" ${r.phone ? "" : "disabled"} title="${r.phone ? "Envoyer relance WhatsApp" : "Aucun téléphone"}">⚡ Relancer</button>
        </div>
      `
      )
      .join("");
    listEl.querySelectorAll(".winback-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api("/api/executive/winback", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kind: btn.dataset.kind, item_id: Number(btn.dataset.id) }),
          });
          toast("⚡ Relance WhatsApp de récupération envoyée !", "success");
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
  } catch (_) { }
}

["fcLeadsSlider", "fcConvSlider", "fcTicketSlider"].forEach((id) => {
  $(id)?.addEventListener("input", recalcWhatIfForecast);
});
$("resetForecastBtn")?.addEventListener("click", loadForecastAndAtRisk);

// Universal Command Palette (Ctrl+K / Cmd+K)
(function initCommandPalette() {
  const modal = $("cmdPaletteModal");
  const input = $("cmdPaletteInput");
  const results = $("cmdPaletteResults");
  if (!modal || !input || !results) return;

  const ACTIONS = [
    { icon: "📺", label: "Ouvrir la War Room TV (Écran Géant Direction)", run: () => window.open("/war-room", "_blank", "noopener") },
    { icon: "👑", label: "Télécharger le Rapport Direction PDF (A4)", run: () => window.open("/executive-report", "_blank", "noopener") },
    { icon: "🖤", label: "Basculer Mode Boardroom (Obsidian & Gold)", run: () => $("boardroomToggleBtn")?.click() },
    { icon: "➕", label: "Créer un nouveau contact CRM", run: () => { switchTab("contacts"); $("openAddModalBtn")?.click(); } },
    { icon: "📄", label: "Créer un Devis / Facture Proforma B2B", run: () => { switchTab("payments"); document.querySelector('[data-subtab="pay-quotes"]')?.click(); } },
    { icon: "🎟️", label: "Ouvrir Événement VIP (Billetterie & QR Code)", run: () => { switchTab("training-forms"); document.querySelector('[data-subtab="evt-vip"]')?.click(); } },
    { icon: "⚡", label: "Ouvrir les Automatisations No-Code (Si → Alors)", run: () => { switchTab("crm"); document.querySelector('[data-subtab="crm-workflows"]')?.click(); } },
    { icon: "💬", label: "Ouvrir WhatsApp Interne & Pilote IA", run: () => switchTab("conversion") },
    { icon: "📊", label: "Ouvrir le Tableau de bord Exécutif", run: () => switchTab("dashboard") },
    { icon: "📅", label: "Ouvrir la page publique de Prise de RDV", run: () => window.open("/rdv", "_blank", "noopener") },
  ];

  const close = () => modal.classList.add("hidden");
  const open = () => {
    modal.classList.remove("hidden");
    input.value = "";
    render("");
    setTimeout(() => input.focus(), 30);
  };

  let searchTimer = null;
  let flatRunners = [];
  let selIdx = 0;

  function highlightCmd() {
    results.querySelectorAll(".cmd-nav-item").forEach((el, idx) => {
      el.classList.toggle("cmd-selected", idx === selIdx);
      if (idx === selIdx) el.scrollIntoView({ block: "nearest" });
    });
  }

  async function render(q) {
    const ql = q.trim().toLowerCase();
    const matchedActions = ACTIONS.filter((a) => !ql || a.label.toLowerCase().includes(ql));
    let multi = { contacts: [], companies: [], events: [], cohorts: [], views: [] };
    if (ql.length >= 2) {
      try {
        multi = await api(`/api/attio/search?q=${encodeURIComponent(ql)}`);
      } catch (_) { }
    }
    flatRunners = [];
    const blocks = [];

    if (matchedActions.length) {
      blocks.push('<div class="cmd-section-title">⚡ Actions Rapides</div>');
      matchedActions.slice(0, 6).forEach((a) => {
        const idx = flatRunners.length;
        flatRunners.push(a.run);
        blocks.push(`<div class="notif-item cmd-nav-item" data-ridx="${idx}"><div class="notif-icon">${a.icon}</div><div class="notif-title">${esc(a.label)}</div></div>`);
      });
    }
    if ((multi.contacts || []).length) {
      blocks.push('<div class="cmd-section-title">👥 Contacts</div>');
      multi.contacts.forEach((c) => {
        const idx = flatRunners.length;
        flatRunners.push(() => { if (typeof openProfileModal === "function") openProfileModal(Number(c.id)); });
        const cs = c.connection_strength || {};
        blocks.push(`<div class="notif-item cmd-nav-item" data-ridx="${idx}"><div class="notif-icon">👤</div><div style="flex:1;"><div class="notif-title">${esc(c.full_name || c.email)} ${cs.icon || ""}</div><div class="notif-sub">${esc(c.email)} ${c.phone ? "· " + esc(c.phone) : ""} ${c.company ? "· " + esc(c.company) : ""}</div></div></div>`);
      });
    }
    if ((multi.companies || []).length) {
      blocks.push('<div class="cmd-section-title">🏢 Entreprises B2B</div>');
      multi.companies.forEach((co) => {
        const idx = flatRunners.length;
        flatRunners.push(() => {
          if ($("searchInput")) $("searchInput").value = co.company || "";
          state.page = 1;
          switchTab("contacts");
          loadContacts();
        });
        blocks.push(`<div class="notif-item cmd-nav-item" data-ridx="${idx}"><div class="notif-icon">🏢</div><div><div class="notif-title">${esc(co.company)}</div><div class="notif-sub">${Number(co.cnt || 0)} contact(s) ${co.industry ? "· " + esc(co.industry) : ""}</div></div></div>`);
      });
    }
    if ((multi.events || []).length) {
      blocks.push('<div class="cmd-section-title">🎟️ Formations &amp; Événements</div>');
      multi.events.forEach((ev) => {
        const idx = flatRunners.length;
        flatRunners.push(() => window.open(`/event/${encodeURIComponent(ev.slug)}`, "_blank", "noopener"));
        blocks.push(`<div class="notif-item cmd-nav-item" data-ridx="${idx}"><div class="notif-icon">🎟️</div><div><div class="notif-title">${esc(ev.title)}</div><div class="notif-sub">/event/${esc(ev.slug)} · ${Number(ev.price || 0).toLocaleString("fr-FR")} F</div></div></div>`);
      });
    }
    if ((multi.cohorts || []).length) {
      blocks.push('<div class="cmd-section-title">🎓 Cohortes Académie</div>');
      multi.cohorts.forEach((coh) => {
        const idx = flatRunners.length;
        flatRunners.push(() => window.open(`/espace-formateur/${encodeURIComponent(coh.code)}`, "_blank", "noopener"));
        blocks.push(`<div class="notif-item cmd-nav-item" data-ridx="${idx}"><div class="notif-icon">🎓</div><div><div class="notif-title">${esc(coh.code)} — ${esc(coh.title)}</div><div class="notif-sub">${esc(coh.center || "MSF")} · Portail Formateur</div></div></div>`);
      });
    }
    if ((multi.views || []).length) {
      blocks.push('<div class="cmd-section-title">⚡ Vues Attio</div>');
      multi.views.forEach((v) => {
        const idx = flatRunners.length;
        flatRunners.push(() => applyAttioView(v));
        blocks.push(`<div class="notif-item cmd-nav-item" data-ridx="${idx}"><div class="notif-icon">${esc(v.icon || "📑")}</div><div class="notif-title">${esc(v.name)}</div></div>`);
      });
    }

    selIdx = 0;
    results.innerHTML = blocks.join("") || '<div class="empty-cell">Aucun résultat.</div>';
    results.querySelectorAll(".cmd-nav-item").forEach((el) => {
      el.addEventListener("click", () => {
        close();
        flatRunners[Number(el.dataset.ridx)]?.();
      });
    });
    highlightCmd();
  }

  input.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => render(input.value), 140);
  });
  input.addEventListener("keydown", (e) => {
    if (!flatRunners.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      selIdx = (selIdx + 1) % flatRunners.length;
      highlightCmd();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      selIdx = (selIdx - 1 + flatRunners.length) % flatRunners.length;
      highlightCmd();
    } else if (e.key === "Enter") {
      e.preventDefault();
      close();
      flatRunners[selIdx]?.();
    } else if (e.key === "Escape") {
      close();
    }
  });
  $("openCmdPaletteBtn")?.addEventListener("click", open);
  $("closeCmdPaletteBtn")?.addEventListener("click", close);
  modal.addEventListener("click", (e) => { if (e.target === modal) close(); });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (modal.classList.contains("hidden")) open();
      else close();
    }
  });
})();

// ---------------- VIP LAUNCH EVENT ADMIN ----------------
let _currentVipEventId = null;
let _selectedVipEventId = null;

async function loadVipEventAdmin() {
  const tbody = $("evtRegsTbody");
  if (!tbody) return;
  try {
    const qs = _selectedVipEventId ? `?event_id=${encodeURIComponent(_selectedVipEventId)}` : "";
    const data = await api(`/api/events/current${qs}`);
    const ev = data.event;
    _currentVipEventId = ev.id;
    _selectedVipEventId = ev.id;
    const selEv = $("evtSelectDropdown");
    if (selEv && Array.isArray(data.events)) {
      selEv.innerHTML = data.events
        .map((x) => `<option value="${x.id}"${Number(x.id) === Number(ev.id) ? " selected" : ""}>${esc(x.title)} (${x.registered_count || 0}/${x.capacity || 100})</option>`)
        .join("");
    }
    const t1Icon = ev.tier1_icon || "🎓";
    const t1Name = ev.tier1_short || "Étudiant";
    const t2Icon = ev.tier2_icon || "💼";
    const t2Name = ev.tier2_short || "Pro";
    const p1Val = Number(ev.price || 10000);
    const p2Val = Number(ev.pro_price || 25000);
    if ($("evtAdminHeading")) $("evtAdminHeading").textContent = `🚀 ${ev.title || "Bootcamp MSF GROUP"}`;
    if ($("evtAdminSub")) $("evtAdminSub").textContent = `${ev.event_time || ""} · ${t1Icon} ${t1Name} : ${Math.round(p1Val).toLocaleString("fr-FR")} F · ${t2Icon} ${t2Name} : ${Math.round(p2Val).toLocaleString("fr-FR")} F`;
    if ($("evtPriceLabel")) $("evtPriceLabel").textContent = `Tarif ${t1Name} (FCFA)`;
    if ($("evtProPriceLabel")) $("evtProPriceLabel").textContent = `Tarif ${t2Name} (FCFA)`;

    if ($("evtTitleInput")) $("evtTitleInput").value = ev.title || "";
    if ($("evtDateInput")) $("evtDateInput").value = ev.event_date || "";
    if ($("evtTimeInput")) $("evtTimeInput").value = ev.event_time || "09:00";
    if ($("evtLocationInput")) $("evtLocationInput").value = ev.location || "";
    if ($("evtPriceInput")) $("evtPriceInput").value = p1Val;
    if ($("evtProPriceInput")) $("evtProPriceInput").value = p2Val;
    if ($("evtCapInput")) $("evtCapInput").value = ev.capacity || 100;
    if ($("evtPublicLinkBtn")) $("evtPublicLinkBtn").href = `/event/${ev.slug}`;
    if ($("evtCheckinLinkBtn")) $("evtCheckinLinkBtn").href = `/event/${ev.slug}/checkin`;
    if ($("exportVipEventXlsxBtn")) $("exportVipEventXlsxBtn").href = `/api/events/${ev.id}/export`;

    const tc = ev.tier_counts || {};
    const tierStats = `${t1Icon} ${t1Name} : ${tc.etudiant || 0} · ${t2Icon} ${t2Name} : ${tc.pro || 0}`;
    if ($("evtStatsBar")) {
      $("evtStatsBar").textContent = `Inscrits : ${ev.registered_count}/${ev.capacity} · Payés : ${ev.paid_count} (${Math.round(ev.revenue || 0).toLocaleString("fr-FR")} FCFA) · Présents : ${ev.checked_in_count} · ${tierStats}`;
    }

    const regs = data.registrations || [];
    if (!regs.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucune inscription pour cette session pour le moment. Partagez votre page !</td></tr>';
      return;
    }
    tbody.innerHTML = regs
      .map((r) => {
        const isPro = ["pro", "duo", "offre_duo", "professionnel", "entreprise"].includes((r.ticket_tier || "").toLowerCase());
        const rPrice = Number(r.ticket_price || (isPro ? p2Val : p1Val));
        const tierBadge = `${isPro ? t2Icon + " " + t2Name : t1Icon + " " + t1Name} (${Math.round(rPrice).toLocaleString("fr-FR")} F)`;
        return `
        <tr>
          <td><a href="/event/ticket/${esc(r.ticket_code)}" target="_blank"><strong>${esc(r.ticket_code)}</strong></a></td>
          <td><strong>${esc(r.full_name)}</strong><br><span class="subtitle" style="font-size:11.5px;">${esc(r.phone)} ${r.company ? "· " + esc(r.company) : ""}</span></td>
          <td><span class="badge badge-st-contacted">${esc(tierBadge)}</span></td>
          <td>${r.payment_status === "paid" ? '<span class="badge badge-st-client">PAYÉ ✅</span>' : '<span class="badge badge-st-followup">EN ATTENTE</span>'}</td>
          <td>${r.checked_in ? "✅ Présent" : "—"}</td>
          <td>
            ${r.payment_status !== "paid" ? `<button class="btn btn-primary btn-sm evt-confirm-pay-btn" data-id="${r.id}">💰 Valider</button>` : '<span class="subtitle" style="font-size:11.5px;">✅ Confirmé</span>'}
          </td>
        </tr>
      `;
      })
      .join("");
    tbody.querySelectorAll(".evt-confirm-pay-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/events/registrations/${btn.dataset.id}/confirm-payment`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
          });
          toast("Paiement validé + Clé 7 jours gratuits générée et envoyée sur WhatsApp !", "success");
          loadVipEventAdmin();
          refreshSalesViews();
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
  } catch (_) { }
}

$("evtSelectDropdown")?.addEventListener("change", (e) => {
  _selectedVipEventId = Number(e.target.value) || null;
  loadVipEventAdmin();
});
$("refreshVipEventBtn")?.addEventListener("click", loadVipEventAdmin);
$("saveVipEventBtn")?.addEventListener("click", async () => {
  if (!_currentVipEventId) return;
  try {
    await api(`/api/events/${_currentVipEventId}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: $("evtTitleInput")?.value,
        event_date: $("evtDateInput")?.value,
        event_time: $("evtTimeInput")?.value,
        location: $("evtLocationInput")?.value,
        price: Number($("evtPriceInput")?.value || 10000),
        pro_price: Number($("evtProPriceInput")?.value || 15000),
        capacity: Number($("evtCapInput")?.value || 100),
      }),
    });
    toast("Paramètres de l'événement enregistrés !", "success");
    loadVipEventAdmin();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("remindPendingVipBtn")?.addEventListener("click", async () => {
  if (!_currentVipEventId) return;
  if (!confirm("Envoyer un rappel WhatsApp à toutes les réservations VIP en attente de paiement ?")) return;
  try {
    const res = await api(`/api/events/${_currentVipEventId}/remind-pending`, { method: "POST" });
    toast(`Relance terminée : ${res.sent || 0} envoyé(s), ${res.failed || 0} échec(s).`, "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

$("remindJ1VipBtn")?.addEventListener("click", async () => {
  if (!_currentVipEventId) return;
  if (!confirm("Envoyer le Rappel J-1 avec QR Code, lieu et tarif à tous les participants payés ?")) return;
  try {
    const res = await api(`/api/events/${_currentVipEventId}/remind-j1`, { method: "POST" });
    toast(`Rappel J-1 terminé : ${res.sent || 0} envoyé(s), ${res.failed || 0} échec(s).`, "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- DIRECT 1-TO-1 EMAIL MODAL ----------------

const DIRECT_EMAIL_TEMPLATES = {
  bootcamp2027: {
    subject: "🚀 Bootcamp Express : Démarrer 2027 avec une Longueur d'Avance (19 & 20 Déc.) — MSF GROUP",
    body: "Bonjour {prenom},\n\nNe subissez pas 2027 : préparez-la maintenant ! MSF GROUP vous invite au Bootcamp Express (Samedi 19 & Dimanche 20 Décembre 2026 • 09h00 – 15h00, 100 % pratique) à Avédji Limousine, Carrefour Adroukpapé (Face Monsieur Thé), Lomé.\n\n📋 Programme : Bilan 2026, Plan d'Action 2027 IA (ChatGPT/Gemini), CV international (FR/EN) & LinkedIn Remote Work, Anglais Pro & Installation de l'Application Exclusive MSF Group OFFERTE.\n💰 Participation : 10 000 FCFA · Offre Duo Spéciale Fêtes : 15 000 FCFA pour 2 personnes (-50%). Limité à 15 places.\n🎟️ Réservez ici : https://web-production-c827d2f7.up.railway.app/event/bootcamp-express-2027",
  },
  masterclass: {
    subject: "🚀 Bootcamp IA & Anglais (Samedis 12 & 19 Déc.) — MSF GROUP",
    body: "Bonjour {prenom},\n\nNous avons le plaisir de vous inviter au Bootcamp IA & Anglais (2 samedis intensifs : 12 & 19 Décembre, 6h pratiques) à Avédji Limousine • Carrefour Adroukpapé (En face de Monsieur Thé), Lomé.\n\n📋 Programme : ChatGPT/Gemini, présentations pro & Excel avec l'IA, prompts en anglais et Coach Oral IA.\n🎁 Livrables : Assistant IA configuré, CV professionnel en anglais optimisé par l'IA & Attestation MSF GROUP.\n\n💰 Tarif Lancement : Étudiants 10 000 FCFA · Pros 25 000 FCFA\n🎟️ Réservez votre place : https://web-production-c827d2f7.up.railway.app/event/bootcamp-ia-anglais",
  },
  ebook: {
    subject: "Nos Livres Électroniques (E-Books PDF) & Manuels Officiels — MSF GROUP",
    body: "Bonjour {prenom},\n\nDécouvrez notre librairie officielle (E-Books PDF livrés instantanément et Livres Imprimés) ainsi que nos 3 pôles de formation (Langues, Informatique & IA, Automatisation PME).\n\nCommandez directement en ligne et recevez votre accès immédiatement après validation.\n\nL'équipe MSF GROUP",
  },
  b2b_audit: {
    subject: "Mini-Audit Gratuit (30 min) : Automatisation & Anglais des Affaires pour votre équipe",
    body: "Bonjour {prenom},\n\nNous accompagnons les PME et institutions de Lomé pour éliminer les tâches répétitives (Excel, reporting, WhatsApp/CRM) et former leurs cadres en Anglais professionnel.\n\nSouhaitez-vous réserver un Mini-Audit gratuit de 30 minutes dans vos locaux ou à Avédji Limousine cette semaine ?",
  },
  followup_j7: {
    subject: "Dernier rappel (48h) : Votre Bon Privilège de 15 000 FCFA — MSF GROUP",
    body: "Bonjour {prenom},\n\nPetit rappel : votre Bon Privilège de 15 000 FCFA arrive à expiration dans 48 heures.\n\nSouhaitez-vous passer 15 minutes au centre d'Avédji Limousine cette semaine pour votre bilan gratuit et activer votre bon, ou devons-nous libérer votre place ?",
  },
};

function renderDirectEmailTplOptions() {
  const sel = $("deTemplateSelect");
  if (!sel) return;
  const savedOpts = (state.templates || [])
    .map((t) => `<option value="tpl:${t.id}">${esc(t.name)}</option>`)
    .join("");
  sel.innerHTML =
    '<option value="">— Rédaction libre —</option>' +
    '<optgroup label="⚡ Modèles rapides MSF GROUP">' +
    '<option value="masterclass">🚀 Invitation Bootcamp IA &amp; Anglais (12 &amp; 19 Déc.)</option>' +
    '<option value="ebook">📱 Offre Librairie (E-Books &amp; Livres Physiques)</option>' +
    '<option value="b2b_audit">⚙️ Proposition Mini-Audit Gratuit PME (Pôle 3)</option>' +
    '<option value="followup_j7">⏳ Rappel Expiration Bon 15 000 FCFA (48h)</option>' +
    "</optgroup>" +
    (savedOpts ? `<optgroup label="📂 Modèles enregistrés (${state.templates.length})">${savedOpts}</optgroup>` : "");
}

function applyDirectEmailContact(c, { resetIfNoMatch = true } = {}) {
  if (!c) return;
  if ($("deToEmail")) $("deToEmail").value = c.email || "";
  if ($("deToName")) $("deToName").value = c.full_name || c.display_name || "";
  if ($("deContactId")) $("deContactId").value = c.id || "";
  const matchedEmailTpl = findPersonalizedTemplate(state.templates, c);
  if (matchedEmailTpl) {
    if ($("deSubject")) $("deSubject").value = matchedEmailTpl.subject || "";
    if ($("deBody")) $("deBody").value = matchedEmailTpl.body || "";
    toast(`Modèle email personnalisé chargé : ${matchedEmailTpl.name}`, "info");
  } else if (resetIfNoMatch) {
    const first = (c.first_name || (c.full_name || "").split(" ")[0] || "").trim();
    if ($("deSubject")) $("deSubject").value = first ? `Bonjour ${first} — MSF GROUP` : "";
  }
}

async function openDirectEmailModal(opts = {}) {
  const modal = $("directEmailModal");
  if (!modal) return;
  const raw = opts && typeof opts === "object" ? opts : {};
  const targetContact =
    raw.contact ||
    (raw.id || raw.full_name ? raw : raw.name ? { full_name: raw.name, email: raw.email || "" } : null);
  const email = raw.email || targetContact?.email || "";
  const name = raw.name || raw.full_name || targetContact?.full_name || "";
  const contactId = raw.contactId || raw.id || targetContact?.id || "";
  if ($("deToEmail")) $("deToEmail").value = email;
  if ($("deToName")) $("deToName").value = name;
  if ($("deContactId")) $("deContactId").value = contactId;
  if ($("deContactSearch")) $("deContactSearch").value = name && email ? `${name} (${email})` : "";
  if ($("deContactResults")) $("deContactResults").classList.add("hidden");
  if ($("deSubject")) $("deSubject").value = "";
  if ($("deBody")) $("deBody").value = "";
  if (!state.templates.length) {
    try {
      await loadTemplates();
    } catch (_) { }
  }
  renderDirectEmailTplOptions();
  if ($("deTemplateSelect")) $("deTemplateSelect").value = "";

  if (targetContact) {
    applyDirectEmailContact(targetContact, { resetIfNoMatch: true });
  }
  modal.classList.remove("hidden");

  const smtpSel = $("deSmtpAccountSelect");
  if (smtpSel) {
    try {
      const smtpRes = await api("/api/smtp-accounts");
      const accs = (smtpRes.items || []).filter((a) => Number(a.enabled) === 1);
      smtpSel.innerHTML =
        '<option value="">🔄 Automatique (compte actif par défaut)</option>' +
        accs
          .map((a) => {
            const left = Math.max(0, Number(a.daily_limit || 0) - Number(a.sent_today || 0));
            return `<option value="${a.id}">✉️ ${esc(a.label || a.username)} — ${esc(a.username)} (${left} restant(s)/j)</option>`;
          })
          .join("");
    } catch (_) { }
  }

  const hint = $("deSmtpHint");
  if (hint) {
    try {
      const h = await api("/api/admin/integrations-health");
      const smtp = (h.items || []).find((x) => x.key === "smtp");
      hint.innerHTML = smtp?.ok
        ? `<span style="color:#16a34a;">✅ ${esc(smtp.detail)}</span>`
        : `<span style="color:#dc2626;">⚠️ Aucun SMTP actif — configurez votre expéditeur dans Emailing → Délivrabilité &amp; Multi-SMTP.</span>`;
    } catch (_) { }
  }
}

let _deSearchTimer = null;
$("deContactSearch")?.addEventListener("input", () => {
  clearTimeout(_deSearchTimer);
  const box = $("deContactResults");
  const q = ($("deContactSearch")?.value || "").trim();
  if (!q || q.length < 2) {
    box?.classList.add("hidden");
    return;
  }
  _deSearchTimer = setTimeout(async () => {
    try {
      const data = await api(`/api/contacts?channel=email&q=${encodeURIComponent(q)}&per_page=12`);
      const rows = (data.items || []).filter((c) => isRealEmailClient(c.email));
      if (!box) return;
      box.innerHTML = rows.length
        ? rows
          .map(
            (c) => `
          <div class="de-pick-item" data-id="${c.id}" style="padding:8px 11px;cursor:pointer;border-bottom:1px solid #f1f5f9;font-size:12.5px;">
            <strong>${esc(c.full_name || c.email)}</strong> · <span style="color:#006e89;">${esc(c.email)}</span>
            <div class="subtitle" style="font-size:11px;">${esc(c.company || "")} ${c.tags ? "· " + esc(c.tags) : ""}</div>
          </div>`
          )
          .join("")
        : '<div style="padding:8px 11px;font-size:12px;color:#64748b;">Aucun contact avec email valide trouvé.</div>';
      box.classList.remove("hidden");
      box.querySelectorAll(".de-pick-item").forEach((el) => {
        el.addEventListener("click", () => {
          const picked = rows.find((r) => Number(r.id) === Number(el.dataset.id));
          if (!picked) return;
          if ($("deContactSearch")) $("deContactSearch").value = `${picked.full_name || picked.email} (${picked.email})`;
          box.classList.add("hidden");
          applyDirectEmailContact(picked, { resetIfNoMatch: !($("deBody")?.value || "").trim() });
        });
      });
    } catch { }
  }, 220);
});

$("deTemplateSelect")?.addEventListener("change", () => {
  const val = $("deTemplateSelect").value;
  if (!val) return;
  if (val.startsWith("tpl:")) {
    const tid = val.slice(4);
    const saved = (state.templates || []).find((x) => String(x.id) === String(tid));
    if (!saved) return;
    if ($("deSubject")) $("deSubject").value = saved.subject || "";
    if ($("deBody")) $("deBody").value = saved.body || "";
    return;
  }
  const tpl = DIRECT_EMAIL_TEMPLATES[val];
  if (!tpl) return;
  if ($("deSubject")) $("deSubject").value = tpl.subject;
  if ($("deBody")) $("deBody").value = tpl.body;
});

$("openQuickDirectEmailBtn")?.addEventListener("click", () => openDirectEmailModal());
$("closeDirectEmailBtn")?.addEventListener("click", () => $("directEmailModal")?.classList.add("hidden"));
$("deCancelBtn")?.addEventListener("click", () => $("directEmailModal")?.classList.add("hidden"));
$("deSendBtn")?.addEventListener("click", async () => {
  const to_email = ($("deToEmail")?.value || "").trim();
  const to_name = ($("deToName")?.value || "").trim();
  const subject = ($("deSubject")?.value || "").trim();
  const body = ($("deBody")?.value || "").trim();
  const contact_id = $("deContactId")?.value ? Number($("deContactId").value) : null;
  const smtp_account_id = $("deSmtpAccountSelect")?.value ? Number($("deSmtpAccountSelect").value) : null;
  if (!to_email || !subject || !body) {
    toast("Renseignez l'email, l'objet et le message.", "error");
    return;
  }
  try {
    const res = await api("/api/email/send-direct", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ to_email, to_name, subject, body, contact_id, smtp_account_id }),
    });
    toast(`Email envoyé à ${to_email}${res.from_email ? ` (via ${res.from_email})` : ""} !`, "success");
    $("directEmailModal")?.classList.add("hidden");
    if ($("deSubject")) $("deSubject").value = "";
    if ($("deBody")) $("deBody").value = "";
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- CATALOGUE (3 PÔLES + LIVRES E-BOOK & PHYSIQUES) ----------------

let _pendingPdfItemId = null;

$("catPdfFileInput")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (!file || !_pendingPdfItemId) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const data = await api(`/api/catalog/items/${_pendingPdfItemId}/upload-pdf`, {
      method: "POST",
      body: fd,
    });
    if (!data.ok) throw new Error(data.error || "Erreur téléversement PDF.");
    toast(`Fichier E-Book attaché (${data.filename}) !`, "success");
    loadCatalogAdmin();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    _pendingPdfItemId = null;
  }
});

let _catalogItemsCache = [];

function updateEditCatImgPreview(url) {
  const box = $("editCatImgPreview");
  const img = $("editCatImgPreviewEl");
  if (!box || !img) return;
  const safe = url && safeUrl(url) !== "#" ? safeUrl(url) : "";
  if (safe) {
    img.src = safe;
    box.style.display = "block";
  } else {
    img.removeAttribute("src");
    box.style.display = "none";
  }
}

function openEditCatalogModal(itemId) {
  const it = _catalogItemsCache.find((x) => Number(x.id) === Number(itemId));
  if (!it) return toast("Article introuvable dans la liste.", "error");
  if ($("editCatId")) $("editCatId").value = it.id;
  if ($("editCatTitle")) $("editCatTitle").value = it.title || "";
  if ($("editCatSubtitle")) $("editCatSubtitle").value = it.subtitle || "";
  if ($("editCatCategory")) $("editCatCategory").value = it.category || "pole_1";
  if ($("editCatPrice")) $("editCatPrice").value = it.price ?? 0;
  if ($("editCatStock")) $("editCatStock").value = it.stock ?? -1;
  if ($("editCatDeliveryUrl")) $("editCatDeliveryUrl").value = it.delivery_url || "";
  if ($("editCatDescription")) $("editCatDescription").value = it.description || "";
  if ($("editCatImageUrl")) $("editCatImageUrl").value = it.image_url || "";
  updateEditCatImgPreview(it.image_url || "");
  if ($("editCatActive")) $("editCatActive").checked = Number(it.is_active ?? 1) === 1;
  if ($("editCatFeatured")) $("editCatFeatured").checked = Number(it.featured ?? 0) === 1;
  $("editCatalogItemModal")?.classList.remove("hidden");
}

function closeEditCatalogModal() {
  $("editCatalogItemModal")?.classList.add("hidden");
}

$("closeEditCatModalBtn")?.addEventListener("click", closeEditCatalogModal);
$("cancelEditCatBtn")?.addEventListener("click", closeEditCatalogModal);
$("editCatImageUrl")?.addEventListener("input", (e) => updateEditCatImgPreview(e.target.value.trim()));
$("editCatUploadImgBtn")?.addEventListener("click", () => $("editCatImageFileInput")?.click());
$("editCatImageFileInput")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  const itemId = Number($("editCatId")?.value || 0);
  if (!file || !itemId) return;
  const fd = new FormData();
  fd.append("file", file);
  const btn = $("editCatUploadImgBtn");
  if (btn) btn.disabled = true;
  try {
    const data = await api(`/api/catalog/items/${itemId}/upload-image`, {
      method: "POST",
      body: fd,
    });
    if (!data.ok) throw new Error(data.error || "Erreur d'upload image");
    if ($("editCatImageUrl")) $("editCatImageUrl").value = data.image_url || "";
    updateEditCatImgPreview(data.image_url || "");
    toast("Image importée et liée à l'article !", "success");
    loadCatalogAdmin();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    if (btn) btn.disabled = false;
    e.target.value = "";
  }
});

$("saveEditCatBtn")?.addEventListener("click", async () => {
  const itemId = Number($("editCatId")?.value || 0);
  if (!itemId) return;
  const title = ($("editCatTitle")?.value || "").trim();
  if (!title) return toast("Le titre du produit / service est requis.", "error");
  const btn = $("saveEditCatBtn");
  if (btn) btn.disabled = true;
  try {
    await api(`/api/catalog/items/${itemId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title,
        subtitle: ($("editCatSubtitle")?.value || "").trim(),
        description: ($("editCatDescription")?.value || "").trim(),
        category: ($("editCatCategory")?.value || "pole_1").trim(),
        price: Number($("editCatPrice")?.value || 0),
        stock: Number($("editCatStock")?.value ?? -1),
        delivery_url: ($("editCatDeliveryUrl")?.value || "").trim(),
        image_url: ($("editCatImageUrl")?.value || "").trim(),
        is_active: $("editCatActive")?.checked ? 1 : 0,
        featured: $("editCatFeatured")?.checked ? 1 : 0,
      }),
    });
    closeEditCatalogModal();
    toast("Article mis à jour dans la boutique !", "success");
    loadCatalogAdmin();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
});

async function loadCatalogAdmin() {
  const itemsTbody = $("catItemsTbody");
  const ordersTbody = $("catOrdersTbody");
  if (!itemsTbody && !ordersTbody) return;
  try {
    const [ci, co] = await Promise.all([api("/api/catalog/items"), api("/api/catalog/orders")]);
    if (itemsTbody) {
      const items = ci.items || [];
      _catalogItemsCache = items;
      itemsTbody.innerHTML = items.length
        ? items.map((it) => {
          const fmtBadge = it.item_format === "ebook"
            ? '<span class="badge badge-st-contacted">📱 E-Book PDF</span>'
            : (it.item_format === "physical_book" ? '<span class="badge badge-st-followup">📖 Livre Physique</span>' : `<span class="badge badge-st-client">${esc(it.pole_label)}</span>`);
          const pdfStatus = it.delivery_url
            ? `<span class="badge badge-st-client" style="font-size:10.5px;">📎 Fichier/Lien prêt</span>`
            : (it.item_format === "ebook" ? `<span class="badge badge-st-followup" style="font-size:10.5px;">⚠️ PDF manquant</span>` : "");
          const imgBadge = it.image_url ? `<span class="badge badge-manual" style="font-size:10.5px;">🖼️ Image</span>` : "";
          const featBadge = it.featured ? `<span class="badge badge-tag" style="font-size:10.5px;">⭐ En avant</span>` : "";
          const visBadge = Number(it.is_active ?? 1) === 0 ? `<span class="badge badge-st-lost" style="font-size:10.5px;">🙈 Masqué</span>` : "";
          const isAct = Number(it.is_active ?? 1) === 1;
          return `
              <tr style="${isAct ? "" : "opacity:0.6;"}">
                <td>
                  <strong>${esc(it.title)}</strong> ${pdfStatus} ${imgBadge} ${featBadge} ${visBadge}
                  <div class="subtitle" style="font-size:11.5px;">${esc(it.subtitle || "")}</div>
                </td>
                <td>${fmtBadge}</td>
                <td><strong>${Math.round(it.price || 0).toLocaleString("fr-FR")} ${esc(it.currency)}</strong></td>
                <td>${it.stock < 0 ? "Illimité" : it.stock}</td>
                <td>
                  <div style="display:flex;gap:5px;flex-wrap:wrap;">
                    <button type="button" class="btn btn-secondary btn-xs cat-edit-btn" data-id="${it.id}" title="Modifier titre, prix, description, image, visibilité">✏️</button>
                    <button type="button" class="btn btn-ghost btn-xs cat-toggle-active-btn" data-id="${it.id}" data-active="${isAct ? 1 : 0}" title="${isAct ? "Masquer de la boutique" : "Rendre visible dans la boutique"}">${isAct ? "🙈" : "👁️"}</button>
                    ${it.item_format === "ebook" ? `<button type="button" class="btn btn-primary btn-xs cat-upload-pdf-btn" data-id="${it.id}" title="Téléverser le PDF E-Book">📤 PDF</button>` : ""}
                    <button type="button" class="btn btn-danger btn-xs cat-del-btn" data-id="${it.id}" title="Supprimer">🗑</button>
                  </div>
                </td>
              </tr>
            `;
        }).join("")
        : '<tr><td colspan="5" class="empty-cell">Aucun article.</td></tr>';
      itemsTbody.querySelectorAll(".cat-upload-pdf-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          _pendingPdfItemId = Number(btn.dataset.id);
          $("catPdfFileInput")?.click();
        });
      });
      itemsTbody.querySelectorAll(".cat-edit-btn").forEach((btn) => {
        btn.addEventListener("click", () => openEditCatalogModal(Number(btn.dataset.id)));
      });
      itemsTbody.querySelectorAll(".cat-toggle-active-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const nextActive = Number(btn.dataset.active) === 1 ? 0 : 1;
          try {
            await api(`/api/catalog/items/${btn.dataset.id}`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ is_active: nextActive }),
            });
            toast(nextActive ? "Article affiché dans la boutique publique !" : "Article masqué de la boutique publique.", "info");
            loadCatalogAdmin();
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
      itemsTbody.querySelectorAll(".cat-del-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Supprimer cet article du catalogue ?")) return;
          await api(`/api/catalog/items/${btn.dataset.id}`, { method: "DELETE" });
          loadCatalogAdmin();
        });
      });
    }
    await ensureTeamMembersLoaded();
    if (ordersTbody) {
      const orders = co.orders || [];
      ordersTbody.innerHTML = orders.length
        ? orders.map((o) => {
          const stLow = (o.payment_status || "pending").toLowerCase();
          const stBadge = stLow === "delivered"
            ? '<span class="badge badge-st-client">📦 Livré</span>'
            : (stLow === "paid" ? '<span class="badge badge-st-client">✅ Payé</span>' : '<span class="badge badge-st-followup">⏳ En attente</span>');
          let actHtml = "";
          if (stLow === "pending") {
            actHtml = `<button type="button" class="btn btn-primary btn-xs cat-pay-btn" data-id="${o.id}">✅ Confirmer &amp; Livrer</button>`;
          } else if (stLow === "paid") {
            actHtml = (o.download_token ? `<a class="btn btn-secondary btn-xs" href="/catalogue/download/${esc(o.download_token)}" target="_blank">📥 PDF</a> ` : "")
              + `<button type="button" class="btn btn-primary btn-xs cat-deliver-btn" data-id="${o.id}">📦 Marquer Livré</button>`;
          } else {
            actHtml = (o.download_token ? `<a class="btn btn-secondary btn-xs" href="/catalogue/download/${esc(o.download_token)}" target="_blank">📥 PDF</a> ` : '<span class="subtitle">✅ Terminé</span> ');
          }
          actHtml += ` <button type="button" class="icon-btn danger cat-del-order-btn" data-id="${o.id}" title="Supprimer cette commande (et son paiement lié)">🗑</button>`;
          return `
              <tr>
                <td><code>${esc(o.order_ref)}</code></td>
                <td><strong>${esc(o.customer_name)}</strong><div class="subtitle" style="font-size:11.5px;">${esc(o.customer_phone)}${o.delivery_address ? ` · ${esc(o.delivery_address)}` : ""}</div></td>
                <td>${esc(o.item_title)} ×${o.quantity}</td>
                <td><strong>${Math.round(o.total_amount || 0).toLocaleString("fr-FR")} FCFA</strong></td>
                <td>
                  <select class="select input-sm cat-order-rep-select" data-id="${o.id}" style="min-width:130px;font-size:12px;">
                    ${buildRepOptionsHtml(o.rep_username || "", "— Non assigné —")}
                  </select>
                </td>
                <td>${stBadge}</td>
                <td><div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">${actHtml}</div></td>
              </tr>
            `;
        }).join("")
        : '<tr><td colspan="7" class="empty-cell">Aucune commande catalogue pour le moment.</td></tr>';
      ordersTbody.querySelectorAll(".cat-order-rep-select").forEach((sel) => {
        sel.addEventListener("change", async () => {
          try {
            await api(`/api/catalog/orders/${sel.dataset.id}/assign-rep`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ rep_username: sel.value }),
            });
            toast("Commercial attribué à la commande + CA/commission recalculés !", "success");
            refreshSalesViews();
          } catch (e) {
            toast(e.message, "error");
            loadCatalogAdmin();
          }
        });
      });
      ordersTbody.querySelectorAll(".cat-pay-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/catalog/orders/${btn.dataset.id}/confirm-payment`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({}),
            });
            toast("Commande validée, reçu créé et livraison débloquée !", "success");
            loadCatalogAdmin();
            refreshSalesViews();
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
      ordersTbody.querySelectorAll(".cat-deliver-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/catalog/orders/${btn.dataset.id}/mark-delivered`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
            toast("Commande marquée livrée + client notifié !", "success");
            loadCatalogAdmin();
            refreshSalesViews();
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
      ordersTbody.querySelectorAll(".cat-del-order-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Supprimer cette commande catalogue et son éventuel paiement lié ?")) return;
          try {
            await api(`/api/catalog/orders/${btn.dataset.id}`, { method: "DELETE" });
            toast("Commande supprimée.", "info");
            loadCatalogAdmin();
            refreshSalesViews();
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
    }
  } catch (_) { }
}

$("refreshCatalogAdminBtn")?.addEventListener("click", loadCatalogAdmin);
$("refreshCatOrdersBtn")?.addEventListener("click", loadCatalogAdmin);
$("copyCatalogUrlBtn")?.addEventListener("click", () => {
  copyRepLinkText(clientPublicUrl("/catalogue"), "Boutique & Catalogue");
});
$("addCatItemBtn")?.addEventListener("click", async () => {
  const title = ($("catItemTitle")?.value || "").trim();
  const category = ($("catItemCategory")?.value || "pole_1").trim();
  const price = Number($("catItemPrice")?.value || 0);
  const delivery_url = ($("catItemUrl")?.value || "").trim();
  const stock = Number($("catItemStock")?.value || -1);
  const description = ($("catItemDesc")?.value || "").trim();
  if (!title) {
    toast("Saisissez le titre du produit ou de la formation.", "error");
    return;
  }
  try {
    await api("/api/catalog/items", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, category, price, delivery_url, stock, description }),
    });
    if ($("catItemTitle")) $("catItemTitle").value = "";
    if ($("catItemDesc")) $("catItemDesc").value = "";
    if ($("catItemUrl")) $("catItemUrl").value = "";
    toast("Article ajouté au Catalogue Officiel MSF GROUP !", "success");
    loadCatalogAdmin();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- PLAN COMMERCIAL SCORPION 90J (15 000 F & 1-3-7) ----------------

async function loadScorpionDashboard() {
  const chTbody = $("scChannelsTbody");
  const vTbody = $("scVouchersTbody");
  const fTbody = $("scFollowupTbody");
  if (!chTbody && !vTbody && !fTbody) return;
  try {
    const data = await api("/api/scorpion/dashboard");
    const k = data.kpis || {};
    if ($("scKpiLeads")) $("scKpiLeads").textContent = k.leads_week ?? 0;
    if ($("scKpiRelances")) $("scKpiRelances").textContent = k.relances_week ?? 0;
    if ($("scKpiCheckins")) $("scKpiCheckins").textContent = k.vouchers_checked ?? 0;
    if ($("scKpiClients")) $("scKpiClients").textContent = k.clients_week ?? 0;
    if ($("scKpiRdv")) $("scKpiRdv").textContent = k.rdv_week ?? 0;

    if (chTbody) {
      const chs = data.channels || [];
      chTbody.innerHTML = chs.length
        ? chs.map((c) => {
          const tot = Number(c.total || 0);
          const chk = Number(c.checked_in || 0);
          const pct = tot > 0 ? Math.round((chk / tot) * 100) : 0;
          const zedPrime = String(c.channel_tag || "").startsWith("ZED") ? `${(chk * 2500).toLocaleString("fr-FR")} F` : "—";
          return `
              <tr>
                <td><span class="badge badge-tag">${esc(c.channel_tag)}</span></td>
                <td>${tot}</td>
                <td>${c.claimed || 0}</td>
                <td><strong style="color:#15803d;">${chk}</strong></td>
                <td>${pct}%</td>
                <td>${zedPrime}</td>
              </tr>
            `;
        }).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucune statistique de canal pour le moment.</td></tr>';
    }

    if (vTbody) {
      const vs = data.vouchers || [];
      vTbody.innerHTML = vs.length
        ? vs.map((v) => `
            <tr>
              <td><code>${esc(v.code)}</code></td>
              <td><span class="badge badge-tag">${esc(v.channel_tag)}</span></td>
              <td>${v.rep_username ? `<code>?rep=${esc(v.rep_username)}</code>` : "—"}</td>
              <td>${v.holder_name ? `<strong>${esc(v.holder_name)}</strong> <span class="subtitle">(${esc(v.holder_phone)})</span>` : '<span class="subtitle">Disponible</span>'}</td>
              <td>${v.status === "checked_in" ? '<span class="badge badge-st-client">✅ +500F Data</span>' : (v.status === "claimed" ? '<span class="badge badge-st-followup">📲 Scanné</span>' : '<span class="subtitle">Émis</span>')}</td>
              <td>
                <div style="display:flex;gap:5px;flex-wrap:wrap;">
                  <button type="button" class="btn btn-secondary btn-xs sc-copy-voucher-btn" data-url="${esc(v.public_url)}">📋 Lien</button>
                  ${v.status !== "checked_in" ? `<button type="button" class="btn btn-primary btn-xs sc-checkin-btn" data-id="${v.id}">✅ Check-In</button>` : ""}
                </div>
              </td>
            </tr>
          `).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucun ticket privilège généré pour le moment.</td></tr>';
      vTbody.querySelectorAll(".sc-copy-voucher-btn").forEach((b) => {
        b.addEventListener("click", () => copyRepLinkText(b.dataset.url, "Bon 15 000 FCFA"));
      });
      vTbody.querySelectorAll(".sc-checkin-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            await api(`/api/scorpion/vouchers/${b.dataset.id}/checkin`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
            toast("Présence physique confirmée + Pass Data 500 F débloqué !", "success");
            loadScorpionDashboard();
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
    }

    if (fTbody) {
      const q = data.followup_queue || [];
      fTbody.innerHTML = q.length
        ? q.map((item) => `
            <tr>
              <td><strong>${esc(item.full_name)}</strong><div class="subtitle" style="font-size:11.5px;">${esc(item.phone || item.email)} · J+${item.age_days}</div></td>
              <td><span class="badge badge-st-followup">${esc(item.stage_label)}</span></td>
              <td style="max-width:420px;font-size:12px;">${esc(item.suggested_message)}</td>
              <td>
                <div style="display:flex;gap:5px;flex-wrap:wrap;">
                  ${item.phone ? `<button type="button" class="btn btn-primary btn-xs sc-send-btn" data-cid="${item.contact_id}" data-stage="${esc(item.stage)}" data-ch="whatsapp">📲 WA Interne</button>` : ""}
                  ${item.email && !item.email.endsWith(".local") ? `<button type="button" class="btn btn-secondary btn-xs sc-send-btn" data-cid="${item.contact_id}" data-stage="${esc(item.stage)}" data-ch="email">✉️ Email</button>` : ""}
                </div>
              </td>
            </tr>
          `).join("")
        : '<tr><td colspan="4" class="empty-cell">Tous les prospects actifs sont à jour dans le protocole 1-3-7 🎉</td></tr>';
      fTbody.querySelectorAll(".sc-send-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            await api("/api/scorpion/followup/send", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ contact_id: Number(b.dataset.cid), stage: b.dataset.stage, channel: b.dataset.ch }),
            });
            toast(`Relance Scorpion ${b.dataset.stage.toUpperCase()} (${b.dataset.ch}) envoyée !`, "success");
            loadScorpionDashboard();
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
    }
  } catch (_) { }
}

$("refreshScorpionBtn")?.addEventListener("click", loadScorpionDashboard);
$("genVoucherBtn")?.addEventListener("click", async () => {
  const channel_tag = ($("scVoucherChannel")?.value || "ZED-01").trim();
  const count = Number($("scVoucherCount")?.value || 5);
  const rep_username = ($("scVoucherRep")?.value || "").trim();
  try {
    const res = await api("/api/scorpion/vouchers/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channel_tag, count, rep_username }),
    });
    if ($("printVouchersBtn")) {
      $("printVouchersBtn").href = `/scorpion/vouchers/print?channel=${encodeURIComponent(channel_tag)}`;
    }
    toast(`${res.count} bon(s) privilège 15 000 FCFA (${channel_tag}) généré(s) !`, "success");
    loadScorpionDashboard();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("scQuickCheckinBtn")?.addEventListener("click", async () => {
  const code = ($("scQuickCodeInput")?.value || "").trim();
  if (!code) {
    toast("Saisissez le code du Bon 15 000 FCFA (ex: ZED-01-A1B2).", "error");
    return;
  }
  try {
    const res = await api("/api/scorpion/vouchers/checkin-by-code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, send_bonus_data: true }),
    });
    if ($("scQuickCodeInput")) $("scQuickCodeInput").value = "";
    toast(`Check-in ${res.voucher?.code} validé + Pass Wi-Fi/Data débloqué !`, "success");
    loadScorpionDashboard();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("scBatchFollowupBtn")?.addEventListener("click", async () => {
  if (!confirm("Lancer l'envoi groupé (max 10 prospects) de la file Scorpion 1-3-7 via WhatsApp interne ?")) return;
  try {
    const res = await api("/api/scorpion/followup/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channel: "whatsapp", max_count: 10 }),
    });
    toast(`Relance lot terminée : ${res.sent || 0} envoyé(s), ${res.failed || 0} échec(s), ${res.skipped || 0} ignoré(s).`, res.failed ? "error" : "success");
    loadScorpionDashboard();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- PACK A: COMMISSION LEDGER ----------------

async function loadCommissionLedger() {
  const tbody = $("commBalancesTbody");
  const sel = $("commPayeeSelect");
  if (!tbody) return;
  try {
    const data = await api("/api/growth/commissions");
    const cur = esc(data.currency || "FCFA");
    const list = data.balances || [];
    if (sel) {
      sel.innerHTML = list.length
        ? list.map((b) => `<option value="${esc(b.payee_type)}|${esc(b.payee_key)}|${esc(b.payee_name)}">${esc(b.payee_name)} (Dû : ${Math.round(b.due || 0).toLocaleString("fr-FR")} ${cur})</option>`).join("")
        : '<option value="">Aucun bénéficiaire</option>';
    }
    tbody.innerHTML = list.length
      ? list.map((b) => `
          <tr>
            <td><strong>${esc(b.payee_name)}</strong> <span class="badge badge-tag">${b.payee_type === "zed" ? "Zémidjan" : "Commercial"}</span></td>
            <td class="subtitle" style="font-size:12px;">${esc(b.detail || "")}</td>
            <td>${Math.round(b.earned || 0).toLocaleString("fr-FR")} ${cur}</td>
            <td>${Math.round(b.paid || 0).toLocaleString("fr-FR")} ${cur}</td>
            <td><strong style="color:${b.due > 0 ? "#d97706" : "#15803d"};">${Math.round(b.due || 0).toLocaleString("fr-FR")} ${cur}</strong></td>
          </tr>
        `).join("")
      : '<tr><td colspan="5" class="empty-cell">Aucune commission enregistrée.</td></tr>';
  } catch (_) { }
}

$("refreshCommBtn")?.addEventListener("click", loadCommissionLedger);
$("recordCommPayoutBtn")?.addEventListener("click", async () => {
  const raw = ($("commPayeeSelect")?.value || "").split("|");
  const amount = Number($("commAmountInput")?.value || 0);
  if (raw.length < 2 || amount <= 0) {
    toast("Sélectionnez un bénéficiaire et saisissez un montant > 0.", "error");
    return;
  }
  try {
    await api("/api/growth/commissions/payout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        payee_type: raw[0],
        payee_key: raw[1],
        payee_name: raw[2] || raw[1],
        amount,
        payment_method: $("commMethodSelect")?.value || "TMoney",
        payment_ref: ($("commRefInput")?.value || "").trim(),
      }),
    });
    if ($("commAmountInput")) $("commAmountInput").value = "";
    if ($("commRefInput")) $("commRefInput").value = "";
    toast("Versement de commission enregistré !", "success");
    loadCommissionLedger();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- PACK B: QUIZ NIVEAU & CERTIFICATS QR ----------------

async function loadQuizAndCerts() {
  const qTbody = $("quizResultsTbody");
  const cTbody = $("certsTbody");
  if (!qTbody && !cTbody) return;
  try {
    const [qr, cr] = await Promise.all([api("/api/growth/placement-tests"), api("/api/growth/certificates")]);
    if (qTbody) {
      const items = qr.items || [];
      qTbody.innerHTML = items.length
        ? items.map((t) => `
            <tr>
              <td><strong>${esc(t.full_name)}</strong></td>
              <td>${esc(t.phone)}</td>
              <td><span class="badge badge-st-client">${esc(t.english_level)} (${t.english_score}/6)</span></td>
              <td>${esc(t.ai_profile)}</td>
              <td>${esc(t.recommended_program)}</td>
              <td>${t.rep_username ? `<code>?rep=${esc(t.rep_username)}</code>` : "—"}</td>
            </tr>
          `).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucun test complété pour le moment.</td></tr>';
    }
    if (cTbody) {
      const certs = cr.items || [];
      cTbody.innerHTML = certs.length
        ? certs.map((c) => `
            <tr>
              <td><code>${esc(c.cert_code)}</code></td>
              <td><strong>${esc(c.student_name)}</strong></td>
              <td>${esc(c.program_title)}</td>
              <td><span class="badge badge-st-client">${esc(c.grade)}</span></td>
              <td>${esc(c.issued_date)}</td>
              <td>
                <div style="display:flex;gap:5px;flex-wrap:wrap;">
                  <a class="btn btn-primary btn-xs" href="${esc(c.cert_url)}" target="_blank" rel="noopener">🖨️ PDF</a>
                  <a class="btn btn-secondary btn-xs" href="${esc(c.verify_url)}" target="_blank" rel="noopener">🔐 Vérifier</a>
                </div>
              </td>
            </tr>
          `).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucun certificat émis pour le moment.</td></tr>';
    }
  } catch (_) { }
}

$("refreshCertsBtn")?.addEventListener("click", loadQuizAndCerts);
$("copyQuizUrlBtn")?.addEventListener("click", () => copyRepLinkText(`${window.location.origin}/test-niveau`, "Quiz Niveau Express"));
$("issueCertBtn")?.addEventListener("click", async () => {
  const student_name = ($("certName")?.value || "").trim();
  const program_title = ($("certProgram")?.value || "").trim();
  if (!student_name || !program_title) {
    toast("Nom de l'apprenant et programme requis.", "error");
    return;
  }
  try {
    const res = await api("/api/growth/certificates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        student_name,
        student_phone: ($("certPhone")?.value || "").trim(),
        student_email: ($("certEmail")?.value || "").trim(),
        program_title,
        grade: ($("certGrade")?.value || "Validé avec Mention").trim(),
      }),
    });
    if ($("certName")) $("certName").value = "";
    if ($("certPhone")) $("certPhone").value = "";
    if ($("certEmail")) $("certEmail").value = "";
    if ($("certProgram")) $("certProgram").value = "";
    toast(`Certificat ${res.certificate?.cert_code} délivré !`, "success");
    loadQuizAndCerts();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- PACK C: B2B (10 ECOLES / 20 PME) & AUTOPILOT ----------------

async function loadB2bAndAutopilot() {
  const tbody = $("b2bPartnersTbody");
  try {
    const [b2b, ap] = await Promise.all([api("/api/growth/partners"), api("/api/growth/autopilot")]);
    const s = b2b.summary || {};
    if ($("b2bKpiEcoles")) $("b2bKpiEcoles").textContent = `${s.ecoles || 0} / ${s.ecoles_target || 10}`;
    if ($("b2bKpiPme")) $("b2bKpiPme").textContent = `${s.pme || 0} / ${s.pme_target || 20}`;
    if ($("b2bKpiAssos")) $("b2bKpiAssos").textContent = `${s.assos || 0} / ${s.assos_target || 15}`;
    if ($("b2bKpiSigned")) $("b2bKpiSigned").textContent = s.signed || 0;

    if (tbody) {
      const items = b2b.items || [];
      tbody.innerHTML = items.length
        ? items.map((p) => `
            <tr>
              <td><strong>${esc(p.org_name)}</strong></td>
              <td><span class="badge badge-tag">${esc(p.partner_type)}</span></td>
              <td>${esc(p.contact_name || "—")} <span class="subtitle">${esc(p.phone || "")}</span></td>
              <td>
                <select class="select select-sm b2b-stage-sel" data-id="${p.id}" style="width:140px;">
                  ${["prospect", "rdv_fixe", "atelier_audit", "signe", "actif"].map((st) => `<option value="${st}" ${p.stage === st ? "selected" : ""}>${st}</option>`).join("")}
                </select>
              </td>
              <td>${p.leads_collected || 0}</td>
              <td><button type="button" class="btn btn-danger btn-xs b2b-del-btn" data-id="${p.id}">🗑</button></td>
            </tr>
          `).join("")
        : '<tr><td colspan="6" class="empty-cell">Ajoutez vos premières Écoles, PME ou Associations…</td></tr>';
      tbody.querySelectorAll(".b2b-stage-sel").forEach((sel) => {
        sel.addEventListener("change", async () => {
          await api(`/api/growth/partners/${sel.dataset.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ stage: sel.value }),
          });
          toast("Statut partenaire mis à jour !", "success");
          loadB2bAndAutopilot();
        });
      });
      tbody.querySelectorAll(".b2b-del-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Supprimer ce partenaire ?")) return;
          await api(`/api/growth/partners/${btn.dataset.id}`, { method: "DELETE" });
          loadB2bAndAutopilot();
        });
      });
    }

    if ($("apAuto137")) $("apAuto137").checked = !!ap.auto_137;
    if ($("apSatRemind")) $("apSatRemind").checked = !!ap.auto_sat_remind;
    if ($("apWeeklyBrief")) $("apWeeklyBrief").checked = !!ap.auto_weekly_brief;
    if ($("apDirectorEmail")) $("apDirectorEmail").value = ap.director_email || "";
  } catch (_) { }
}

$("refreshB2bBtn")?.addEventListener("click", loadB2bAndAutopilot);
$("addB2bPartnerBtn")?.addEventListener("click", async () => {
  const org_name = ($("b2bOrg")?.value || "").trim();
  if (!org_name) {
    toast("Saisissez le nom de l'établissement ou entreprise.", "error");
    return;
  }
  try {
    await api("/api/growth/partners", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        partner_type: $("b2bType")?.value || "ecole",
        org_name,
        contact_name: ($("b2bContact")?.value || "").trim(),
        phone: ($("b2bPhone")?.value || "").trim(),
        stage: $("b2bStage")?.value || "prospect",
        leads_collected: Number($("b2bLeads")?.value || 0),
      }),
    });
    if ($("b2bOrg")) $("b2bOrg").value = "";
    if ($("b2bContact")) $("b2bContact").value = "";
    if ($("b2bPhone")) $("b2bPhone").value = "";
    if ($("b2bLeads")) $("b2bLeads").value = "0";
    toast("Partenaire B2B ajouté au suivi Scorpion !", "success");
    loadB2bAndAutopilot();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("saveAutopilotGrowthBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/growth/autopilot", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        auto_137: !!$("apAuto137")?.checked,
        auto_sat_remind: !!$("apSatRemind")?.checked,
        auto_weekly_brief: !!$("apWeeklyBrief")?.checked,
        director_email: ($("apDirectorEmail")?.value || "").trim(),
      }),
    });
    toast("Paramètres Autopilot Scorpion enregistrés !", "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

$("sendWeeklyBriefNowBtn")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/growth/weekly-brief/send", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    toast(`Briefing hebdo envoyé (WA: ${res.whatsapp_sent ? "Oui" : "Non"} · Email: ${res.email_sent ? "Oui" : "Non"}) !`, "success");
  } catch (e) {
    toast(e.message, "error");
  }
});

// =========================================================================
// CRM & CROISSANCE : 5 FONCTIONS CLOSING & GROWTH HUB
// =========================================================================

let grDialerQueue = [];
let grDialerIdx = 0;
let grPlaybooksCache = [];
let grReactCache = null;

async function loadGrowthHub() {
  await Promise.allSettled([
    loadDialerQueue(),
    loadFunnelRoi(),
    loadReactivationRadar(),
    loadReferralHub(),
    loadPlaybooks(),
  ]);
}

$("refreshGrowthHubBtn")?.addEventListener("click", loadGrowthHub);

// 1. POWER DIALER / RELANCE RAPIDE
async function loadDialerQueue() {
  const params = new URLSearchParams();
  const tag = ($("grDialerTag")?.value || "").trim();
  const status = ($("grDialerStatus")?.value || "").trim();
  const minScore = ($("grDialerMinScore")?.value || "0").trim();
  const staleDays = ($("grDialerStaleDays")?.value || "0").trim();
  const search = ($("grDialerSearch")?.value || "").trim();
  const onlyPhone = !!$("grDialerOnlyPhone")?.checked;
  if (tag) params.set("tag", tag);
  if (status) params.set("status", status);
  if (Number(minScore) > 0) params.set("min_score", minScore);
  if (Number(staleDays) > 0) params.set("stale_days", staleDays);
  if (search) params.set("search", search);
  if (onlyPhone) params.set("only_with_phone", "1");
  params.set("limit", "60");

  try {
    const data = await api(`/api/growth/dialer/queue?${params.toString()}`);
    grDialerQueue = data.items || [];
    grDialerIdx = 0;
    renderDialerCurrent(data.total_matching);
  } catch (e) {
    toast(e.message, "error");
  }
}

function renderDialerCurrent(totalMatching = null) {
  const body = $("grDialerBody");
  const counter = $("grDialerCounter");
  if (!body) return;
  const n = grDialerQueue.length;
  if (counter) {
    const pos = n > 0 ? `${grDialerIdx + 1} / ${n}` : "0 / 0";
    counter.textContent = totalMatching && totalMatching > n ? `${pos} (${totalMatching} total)` : pos;
  }
  if (!n) {
    body.innerHTML = '<p class="empty-cell">Aucun contact ne correspond à ces filtres. Essayez d’élargir le tag ou le statut.</p>';
    return;
  }
  if (grDialerIdx >= n) grDialerIdx = 0;
  if (grDialerIdx < 0) grDialerIdx = n - 1;
  const c = grDialerQueue[grDialerIdx];
  const tagsHtml = (c.tags || "")
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean)
    .map((t) => `<span class="badge badge-tag">${esc(t)}</span>`)
    .join(" ");
  const acts = (c.recent_activities || [])
    .map((a) => `<div style="font-size:12px;padding:4px 0;border-bottom:1px dashed var(--border);"><strong>${esc((a.created_at || "").slice(0, 10))}</strong> — ${esc(a.content)}</div>`)
    .join("");

  body.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:12px;margin-bottom:14px;">
      <div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <h2 style="margin:0;">${esc(c.full_name || c.email)}</h2>
          ${scoreBadge(c.lead_score)}
          ${statusBadge(c.status)}
          ${c.pending_tasks > 0 ? `<span class="badge badge-st-followup">⏰ ${c.pending_tasks} tâche(s)</span>` : ""}
        </div>
        <div class="subtitle" style="margin-top:4px;">
          ${c.company ? `🏢 ${esc(c.company)} · ` : ""}${c.phone ? `📞 ${esc(c.phone)} · ` : ""}${c.email && !c.email.endsWith(".local") ? `✉️ ${esc(c.email)}` : ""}
        </div>
        <div style="margin-top:6px;display:flex;gap:4px;flex-wrap:wrap;">${tagsHtml}</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        ${c.phone ? `<button type="button" class="btn btn-primary btn-sm" id="grDialCallBtn">📞 Appeler</button>` : ""}
        ${c.phone ? `<button type="button" class="btn btn-secondary btn-sm" id="grDialWaBtn">💬 WhatsApp</button>` : ""}
        ${c.email && !c.email.endsWith(".local") ? `<button type="button" class="btn btn-secondary btn-sm" id="grDialEmailBtn">✉️ Email 1-à-1</button>` : ""}
        <button type="button" class="btn btn-ghost btn-sm" id="grDialProfileBtn">👤 Fiche complète</button>
      </div>
    </div>

    ${c.notes ? `<div style="padding:10px 12px;border-radius:8px;background:#f8fafc;border:1px solid var(--border);margin-bottom:12px;font-size:13px;"><strong>Notes CRM :</strong> ${esc(c.notes)}</div>` : ""}

    <div style="margin-bottom:14px;">
      <strong style="font-size:12.5px;">Dernières interactions :</strong>
      <div style="margin-top:4px;">${acts || '<span class="subtitle">Aucune interaction enregistrée pour le moment.</span>'}</div>
    </div>

    <div style="padding-top:12px;border-top:1px solid var(--border);">
      <div class="form-grid" style="margin-bottom:10px;">
        <label class="field" style="grid-column:span 2;">
          <span>Note d'appel / Résumé de l'échange</span>
          <input type="text" id="grDialNote" class="input" placeholder="Ex: Intéressé par le Bootcamp du 12 Déc., rappeler demain midi…" />
        </label>
        <label class="field">
          <span>Planifier relance dans</span>
          <select id="grDialNextDays" class="input">
            <option value="0">Aucune tâche auto</option>
            <option value="1">Dans 1 jour (Demain)</option>
            <option value="2" selected>Dans 2 jours</option>
            <option value="3">Dans 3 jours</option>
            <option value="7">Dans 7 jours</option>
          </select>
        </label>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button type="button" class="btn btn-secondary btn-sm gr-outcome-btn" data-outcome="no_answer">📵 Injoignable</button>
        <button type="button" class="btn btn-primary btn-sm gr-outcome-btn" data-outcome="interested">🔥 Intéressé</button>
        <button type="button" class="btn btn-primary btn-sm gr-outcome-btn" data-outcome="meeting_booked" style="background:#0e89ab;">📅 RDV pris</button>
        <button type="button" class="btn btn-primary btn-sm gr-outcome-btn" data-outcome="won" style="background:#16a34a;">🏆 Vendu / Inscrit</button>
        <button type="button" class="btn btn-ghost btn-sm gr-outcome-btn" data-outcome="unsubscribed" style="color:#dc2626;">🚫 Ne plus contacter</button>
      </div>
    </div>
  `;

  $("grDialCallBtn")?.addEventListener("click", () => callContact(c));
  $("grDialWaBtn")?.addEventListener("click", () => openWhatsAppForContact(c));
  $("grDialEmailBtn")?.addEventListener("click", () => openDirectEmailModal({ email: c.email, name: c.full_name, contactId: c.id, contact: c }));
  $("grDialProfileBtn")?.addEventListener("click", () => openProfileModal(c.id));
  body.querySelectorAll(".gr-outcome-btn").forEach((btn) => {
    btn.addEventListener("click", () => submitDialerOutcome(c.id, btn.dataset.outcome));
  });
}

async function submitDialerOutcome(contactId, outcome) {
  const note = ($("grDialNote")?.value || "").trim();
  const nextDays = Number($("grDialNextDays")?.value || 0);
  try {
    const res = await api("/api/growth/dialer/outcome", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ contact_id: contactId, outcome, note, next_followup_days: nextDays }),
    });
    const extra = res.task_created ? ` · Tâche créée (${res.task_created.due_date})` : "";
    toast(`Résultat enregistré (${outcome})${extra}`, "success");
    if (grDialerQueue.length > 1) {
      grDialerQueue.splice(grDialerIdx, 1);
      if (grDialerIdx >= grDialerQueue.length) grDialerIdx = 0;
    } else {
      grDialerQueue = [];
      grDialerIdx = 0;
    }
    renderDialerCurrent();
  } catch (e) {
    toast(e.message, "error");
  }
}

$("grDialerLoadBtn")?.addEventListener("click", loadDialerQueue);
$("grDialerPrevBtn")?.addEventListener("click", () => {
  if (!grDialerQueue.length) return;
  grDialerIdx = (grDialerIdx - 1 + grDialerQueue.length) % grDialerQueue.length;
  renderDialerCurrent();
});
$("grDialerNextBtn")?.addEventListener("click", () => {
  if (!grDialerQueue.length) return;
  grDialerIdx = (grDialerIdx + 1) % grDialerQueue.length;
  renderDialerCurrent();
});

// 2. ENTONNOIR DE CONVERSION & ROI
async function loadFunnelRoi() {
  try {
    const data = await api("/api/growth/funnel-roi");
    const f = data.funnel || {};
    if ($("grFnLeads")) $("grFnLeads").textContent = String(f.leads || 0);
    if ($("grFnContacted")) $("grFnContacted").textContent = `${f.contacted || 0} (${f.contact_rate || 0}%)`;
    if ($("grFnReplied")) $("grFnReplied").textContent = `${f.replied || 0} (${f.reply_rate || 0}%)`;
    if ($("grFnClients")) $("grFnClients").textContent = `${f.clients || 0} (${f.win_rate || 0}%)`;
    if ($("grFnRevenue")) $("grFnRevenue").textContent = fmtFcfa(f.revenue || 0);

    const barsEl = $("grFunnelBars");
    if (barsEl) {
      const total = Math.max(1, Number(f.leads || 0));
      const stages = [
        { label: "Leads totaux", val: f.leads || 0, color: "#02283d" },
        { label: "Contactés", val: f.contacted || 0, color: "#006e89" },
        { label: "Répondu / Chauds", val: f.replied || 0, color: "#0e89ab" },
        { label: "RDV / Suivi actif", val: f.appointments || 0, color: "#f59e0b" },
        { label: "Clients payants", val: f.clients || 0, color: "#16a34a" },
      ];
      barsEl.innerHTML = stages
        .map((s) => {
          const pct = Math.round((Number(s.val) / total) * 100);
          return `
            <div>
              <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px;">
                <span><strong>${esc(s.label)}</strong></span>
                <span><strong>${s.val}</strong> (${pct}%)</span>
              </div>
              <div style="height:10px;border-radius:999px;background:#e2e8f0;overflow:hidden;">
                <div style="width:${Math.max(pct, s.val > 0 ? 3 : 0)}%;height:100%;background:${s.color};border-radius:999px;"></div>
              </div>
            </div>
          `;
        })
        .join("");
    }

    const renderRoiRows = (tbodyId, rows, emptyMsg) => {
      const tb = $(tbodyId);
      if (!tb) return;
      if (!rows || !rows.length) {
        tb.innerHTML = `<tr><td colspan="6" class="empty-cell">${emptyMsg}</td></tr>`;
        return;
      }
      tb.innerHTML = rows
        .map(
          (r) => `
          <tr>
            <td><strong>${esc(r.label)}</strong></td>
            <td>${r.leads}</td>
            <td>${r.contacted}</td>
            <td>${r.clients}</td>
            <td><span class="badge ${r.win_rate >= 10 ? "badge-st-client" : "badge-st-new"}">${r.win_rate}%</span></td>
            <td style="font-weight:700;color:#15803d;">${fmtFcfa(r.revenue)}</td>
          </tr>
        `
        )
        .join("");
    };
    renderRoiRows("grRoiSourceTbody", data.by_source, "Aucune source enregistrée.");
    renderRoiRows("grRoiTagTbody", data.by_tag, "Aucun tag trouvé.");
  } catch (e) {
    toast(e.message, "error");
  }
}
$("grFnRefreshBtn")?.addEventListener("click", loadFunnelRoi);

// 3. RADAR DE RÉACTIVATION ("ARGENT QUI DORT")
function _reactItemHtml(item, bucket, idx, subtitleText) {
  const hasPhone = !!(item.phone || "").trim();
  const hasEmail = !!(item.email || "").trim() && !String(item.email).endsWith(".local");
  return `
    <div style="padding:10px 12px;border:1px solid var(--border);border-radius:10px;background:#fff;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
      <div style="min-width:180px;flex:1;">
        <div style="font-weight:700;font-size:13.5px;">${esc(item.name)} ${item.amount ? `<span style="color:#b45309;">· ${fmtFcfa(item.amount)}</span>` : ""}</div>
        <div class="subtitle" style="font-size:12px;">${esc(subtitleText)}</div>
      </div>
      <div style="display:flex;gap:6px;">
        ${hasPhone ? `<button type="button" class="btn btn-primary btn-sm gr-react-wa" data-bucket="${bucket}" data-idx="${idx}">💬 WA</button>` : ""}
        ${hasEmail ? `<button type="button" class="btn btn-secondary btn-sm gr-react-em" data-bucket="${bucket}" data-idx="${idx}">✉️ Email</button>` : ""}
      </div>
    </div>
  `;
}

async function loadReactivationRadar() {
  const stale = Number($("grReactStaleDays")?.value || 7);
  try {
    const data = await api(`/api/growth/reactivation?stale_days=${stale}`);
    grReactCache = data;
    const sum = data.summary || {};
    if ($("grReactTotal")) $("grReactTotal").textContent = String(sum.total_items || 0);
    if ($("grReactPotential")) $("grReactPotential").textContent = fmtFcfa(sum.potential_fcfa || 0);
    if ($("grReactUnpaidCnt")) $("grReactUnpaidCnt").textContent = String(sum.unpaid_count || 0);
    if ($("grReactOtherCnt")) $("grReactOtherCnt").textContent = String((sum.stale_count || 0) + (sum.upsell_count || 0) + (sum.vouchers_count || 0));

    const bindBucket = (elId, items, bucket, labelFn, emptyMsg) => {
      const el = $(elId);
      if (!el) return;
      if (!items || !items.length) {
        el.innerHTML = `<p class="empty-cell">${emptyMsg}</p>`;
        return;
      }
      el.innerHTML = items.map((it, i) => _reactItemHtml(it, bucket, i, labelFn(it))).join("");
      el.querySelectorAll(".gr-react-wa").forEach((btn) => {
        btn.addEventListener("click", () => {
          const item = (grReactCache[btn.dataset.bucket] || [])[Number(btn.dataset.idx)];
          if (!item) return;
          openWhatsAppForContact(
            { id: item.contact_id || null, full_name: item.name, phone: item.phone, email: item.email },
            item.suggested_wa_message
          );
        });
      });
      el.querySelectorAll(".gr-react-em").forEach((btn) => {
        btn.addEventListener("click", () => {
          const item = (grReactCache[btn.dataset.bucket] || [])[Number(btn.dataset.idx)];
          if (!item) return;
          openDirectEmailModal({
            email: item.email,
            name: item.name,
            contactId: item.contact_id || "",
          });
          if ($("deBody") && item.suggested_wa_message) {
            setTimeout(() => { if ($("deBody") && !$("deBody").value) $("deBody").value = item.suggested_wa_message; }, 80);
          }
        });
      });
    };

    bindBucket("grReactUnpaidList", data.unpaid_items, "unpaid_items", (it) => `${it.label}${it.date ? " · " + it.date : ""}`, "Aucun paiement/devis en attente.");
    bindBucket("grReactStaleList", data.stale_hot_leads, "stale_hot_leads", (it) => `Score ${it.lead_score} · Dernier contact : ${it.last_touch || "—"}`, "Aucun lead chaud dormant.");
    bindBucket("grReactUpsellList", data.upsell_candidates, "upsell_candidates", (it) => `Client éligible Bootcamp IA & Anglais (${it.tags || "Client MSF"})`, "Tous vos clients sont déjà inscrits !");
    bindBucket("grReactVouchersList", data.expiring_vouchers, "expiring_vouchers", (it) => `Code ${it.code} · ${it.pole}${it.expires_at ? " · Exp. " + it.expires_at : ""}`, "Aucun bon actif en attente.");
  } catch (e) {
    toast(e.message, "error");
  }
}
$("grReactRefreshBtn")?.addEventListener("click", loadReactivationRadar);

// 4. HUB PARRAINAGE & AMBASSADEURS
let _grRefSearchTimer = null;
async function loadReferralContactOptions(q = "") {
  const sel = $("grRefContactSelect");
  if (!sel) return;
  try {
    const params = new URLSearchParams({ per_page: "40", page: "1" });
    if (q) params.set("q", q);
    const data = await api(`/api/contacts?${params.toString()}`);
    const items = data.items || [];
    sel.innerHTML =
      '<option value="">-- Sélectionnez un contact --</option>' +
      items
        .map((c) => `<option value="${c.id}">${esc(c.full_name || c.email)} (${esc(c.phone || c.email)})</option>`)
        .join("");
  } catch { }
}

$("grRefContactSearch")?.addEventListener("input", (e) => {
  clearTimeout(_grRefSearchTimer);
  _grRefSearchTimer = setTimeout(() => loadReferralContactOptions(e.target.value.trim()), 250);
});

async function loadReferralHub() {
  loadReferralContactOptions(($("grRefContactSearch")?.value || "").trim());
  try {
    const data = await api("/api/growth/referrals");
    const sum = data.summary || {};
    if ($("grRefAmbCount")) $("grRefAmbCount").textContent = String(sum.total_ambassadors || 0);
    if ($("grRefTotalCount")) $("grRefTotalCount").textContent = String(sum.total_referrals || 0);
    if ($("grRefConvCount")) $("grRefConvCount").textContent = String(sum.converted_referrals || 0);
    if ($("grRefRevenue")) $("grRefRevenue").textContent = fmtFcfa(sum.referral_revenue || 0);

    const ambTbody = $("grRefAmbTbody");
    const ambs = data.ambassadors || [];
    if (ambTbody) {
      if (!ambs.length) {
        ambTbody.innerHTML = '<tr><td colspan="7" class="empty-cell">Aucun ambassadeur activé pour le moment.</td></tr>';
      } else {
        ambTbody.innerHTML = ambs
          .map(
            (a, idx) => `
            <tr>
              <td><strong>${esc(a.full_name)}</strong><br/><span class="subtitle">${esc(a.phone || a.email)}</span></td>
              <td><span class="badge badge-tag">${esc(a.referral_code)}</span></td>
              <td>${a.referrals_count}</td>
              <td><strong style="color:#15803d;">${a.converted_count}</strong></td>
              <td style="font-weight:700;">${fmtFcfa(a.revenue)}</td>
              <td>${a.rewards_count} (${fmtFcfa(a.rewards_amount)})</td>
              <td class="col-actions" style="white-space:nowrap;">
                <button type="button" class="icon-btn gr-ref-copy" data-url="${esc(a.bootcamp_url)}" title="Copier lien Bootcamp IA (?ref)">📋 Bootcamp</button>
                <button type="button" class="icon-btn gr-ref-copy" data-url="${esc(a.anglais_url)}" title="Copier lien Formation Anglais (?ref)">📋 Anglais</button>
                ${a.phone ? `<button type="button" class="icon-btn gr-ref-wa" data-idx="${idx}" title="Envoyer kit Ambassadeur par WhatsApp">💬</button>` : ""}
                <button type="button" class="icon-btn gr-ref-reward" data-cid="${a.contact_id}" data-name="${esc(a.full_name)}" title="Accorder une récompense">🎁</button>
              </td>
            </tr>
          `
          )
          .join("");
        ambTbody.querySelectorAll(".gr-ref-copy").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await navigator.clipboard.writeText(btn.dataset.url || "");
            toast("Lien de parrainage copié !", "success");
          });
        });
        ambTbody.querySelectorAll(".gr-ref-wa").forEach((btn) => {
          btn.addEventListener("click", () => {
            const a = ambs[Number(btn.dataset.idx)];
            if (a) openWhatsAppForContact({ id: a.contact_id, full_name: a.full_name, phone: a.phone, email: a.email }, a.wa_kit_message);
          });
        });
        ambTbody.querySelectorAll(".gr-ref-reward").forEach((btn) => {
          btn.addEventListener("click", () => promptGrantReferralReward(Number(btn.dataset.cid), btn.dataset.name));
        });
      }
    }

    const rwTbody = $("grRefRewardsTbody");
    const rws = data.recent_rewards || [];
    if (rwTbody) {
      if (!rws.length) {
        rwTbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Aucune récompense accordée pour le moment.</td></tr>';
      } else {
        rwTbody.innerHTML = rws
          .map(
            (r) => `
            <tr>
              <td>${esc((r.created_at || "").slice(0, 10))}</td>
              <td><strong>${esc(r.ambassador_name || `#${r.ambassador_contact_id}`)}</strong></td>
              <td><span class="badge badge-tag">${esc(r.referral_code)}</span></td>
              <td>${esc(r.reward_label)}</td>
              <td style="font-weight:700;color:#15803d;">${fmtFcfa(r.amount)}</td>
            </tr>
          `
          )
          .join("");
      }
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

async function activateGrowthAmbassador() {
  const cid = Number($("grRefContactSelect")?.value || 0);
  if (!cid) return toast("Sélectionnez d'abord un contact.", "error");
  try {
    const res = await api("/api/growth/referrals/ambassador", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ contact_id: cid }),
    });
    const box = $("grRefActivatedPreview");
    if (box) {
      box.classList.remove("hidden");
      box.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
          <div><strong>🎉 ${esc(res.full_name)}</strong> est maintenant Ambassadeur · Code : <span class="badge badge-tag">${esc(res.referral_code)}</span></div>
          <div style="display:flex;gap:6px;">
            <button type="button" class="btn btn-secondary btn-sm" id="grRefActCopyBootBtn">📋 Copier Bootcamp</button>
            <button type="button" class="btn btn-secondary btn-sm" id="grRefActCopyAngBtn">📋 Copier Anglais</button>
            ${res.phone ? `<button type="button" class="btn btn-primary btn-sm" id="grRefActSendWaBtn">💬 Envoyer kit WA</button>` : ""}
          </div>
        </div>
      `;
      $("grRefActCopyBootBtn")?.addEventListener("click", async () => { await navigator.clipboard.writeText(res.bootcamp_url); toast("Lien Bootcamp copié !", "success"); });
      $("grRefActCopyAngBtn")?.addEventListener("click", async () => { await navigator.clipboard.writeText(res.anglais_url); toast("Lien Anglais copié !", "success"); });
      $("grRefActSendWaBtn")?.addEventListener("click", () => openWhatsAppForContact({ id: res.contact_id, full_name: res.full_name, phone: res.phone, email: res.email }, res.wa_kit_message));
    }
    toast(`Code ambassadeur généré : ${res.referral_code}`, "success");
    loadReferralHub();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function promptGrantReferralReward(contactId, fullName) {
  const label = window.prompt(`Récompense pour ${fullName} :`, "Bonus parrainage Bootcamp / Anglais");
  if (!label) return;
  const amtRaw = window.prompt("Montant en FCFA (ex: 5000, ou 0 si avantage en nature) :", "5000");
  if (amtRaw === null) return;
  try {
    await api("/api/growth/referrals/reward", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ contact_id: contactId, reward_label: label, amount: Number(amtRaw) || 0 }),
    });
    toast("Récompense enregistrée !", "success");
    loadReferralHub();
  } catch (e) {
    toast(e.message, "error");
  }
}

$("grRefActivateBtn")?.addEventListener("click", activateGrowthAmbassador);
$("grRefRefreshBtn")?.addEventListener("click", loadReferralHub);

// 5. PLAYBOOK CLOSING & OBJECTIONS + COMPARATEUR A/B
async function loadPlaybooks() {
  const cat = ($("grPbFilterCat")?.value || "").trim();
  const qs = cat ? `?category=${encodeURIComponent(cat)}` : "";
  try {
    const data = await api(`/api/growth/playbooks${qs}`);
    grPlaybooksCache = data.items || [];
    renderPlaybooksGrid();
  } catch (e) {
    toast(e.message, "error");
  }
}

function _playbookVariantHtml(pb, variant) {
  const isA = variant === "A";
  const text = isA ? pb.script_a : pb.script_b;
  if (!text) return '<div style="padding:10px;border:1px dashed var(--border);border-radius:8px;color:#64748b;font-size:12.5px;">Aucune variante B configurée (cliquez sur ✏️ pour en ajouter une et lancer un test A/B).</div>';
  const sent = isA ? pb.a_sent : pb.b_sent;
  const rep = isA ? pb.a_replies : pb.b_replies;
  const win = isA ? pb.a_wins : pb.b_wins;
  const repRate = isA ? pb.a_reply_rate : pb.b_reply_rate;
  const winRate = isA ? pb.a_win_rate : pb.b_win_rate;
  const isWinner = pb.winner === variant;

  return `
    <div style="padding:12px;border:1px solid ${isWinner ? "#16a34a" : "var(--border)"};border-radius:10px;background:${isWinner ? "#f0fdf4" : "#f8fafc"};display:flex;flex-direction:column;justify-content:space-between;gap:8px;">
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:6px;flex-wrap:wrap;">
          <strong>Script ${variant} ${isWinner ? '<span class="badge badge-st-client">🏆 Gagnant</span>' : ""}</strong>
          <span style="font-size:11.5px;color:#475569;">${sent} env. · ${rep} rép. (${repRate}%) · <strong>${win} closings (${winRate}%)</strong></span>
        </div>
        <div style="font-size:13px;white-space:pre-wrap;line-height:1.45;">${esc(text)}</div>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;padding-top:6px;border-top:1px dashed var(--border);">
        <button type="button" class="btn btn-secondary btn-sm gr-pb-copy" data-id="${pb.id}" data-v="${variant}">📋 Copier</button>
        <button type="button" class="btn btn-primary btn-sm gr-pb-wa" data-id="${pb.id}" data-v="${variant}">💬 Envoyer WA</button>
        <button type="button" class="btn btn-ghost btn-sm gr-pb-track" data-id="${pb.id}" data-v="${variant}" data-m="sent">+1 Envoi</button>
        <button type="button" class="btn btn-ghost btn-sm gr-pb-track" data-id="${pb.id}" data-v="${variant}" data-m="reply">+1 Rép.</button>
        <button type="button" class="btn btn-ghost btn-sm gr-pb-track" data-id="${pb.id}" data-v="${variant}" data-m="win" style="color:#15803d;font-weight:700;">+1 Vente</button>
      </div>
    </div>
  `;
}

function renderPlaybooksGrid() {
  const grid = $("grPlaybooksGrid");
  if (!grid) return;
  if (!grPlaybooksCache.length) {
    grid.innerHTML = '<div class="card"><p class="empty-cell">Aucun playbook dans cette catégorie.</p></div>';
    return;
  }
  grid.innerHTML = grPlaybooksCache
    .map(
      (pb) => `
      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;margin-bottom:10px;flex-wrap:wrap;">
          <div>
            <span class="badge badge-tag">${esc(pb.category)}</span>
            <strong style="font-size:15px;margin-left:6px;">${esc(pb.title)}</strong>
            ${pb.objection_trigger ? `<div class="subtitle" style="margin-top:2px;">Déclencheurs : ${esc(pb.objection_trigger)}</div>` : ""}
          </div>
          <div style="display:flex;gap:6px;">
            <button type="button" class="icon-btn gr-pb-edit" data-id="${pb.id}" title="Modifier">✏️</button>
            <button type="button" class="icon-btn danger gr-pb-del" data-id="${pb.id}" title="Supprimer">🗑</button>
          </div>
        </div>
        <div class="grid-2" style="gap:10px;">
          ${_playbookVariantHtml(pb, "A")}
          ${_playbookVariantHtml(pb, "B")}
        </div>
      </div>
    `
    )
    .join("");

  grid.querySelectorAll(".gr-pb-copy").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pb = grPlaybooksCache.find((x) => Number(x.id) === Number(btn.dataset.id));
      if (!pb) return;
      const txt = btn.dataset.v === "B" ? pb.script_b : pb.script_a;
      await navigator.clipboard.writeText(txt || "");
      toast(`Script ${btn.dataset.v} copié !`, "success");
    });
  });

  grid.querySelectorAll(".gr-pb-wa").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pb = grPlaybooksCache.find((x) => Number(x.id) === Number(btn.dataset.id));
      if (!pb) return;
      const tpl = btn.dataset.v === "B" ? pb.script_b : pb.script_a;
      const activeContact = grDialerQueue[grDialerIdx];
      if (activeContact && activeContact.phone) {
        await api(`/api/growth/playbooks/${pb.id}/track`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ variant: btn.dataset.v, metric: "sent" }),
        }).catch(() => { });
        openWhatsAppForContact(activeContact, tpl);
      } else {
        switchTab("conversion");
        if ($("waTplBody")) $("waTplBody").value = tpl;
        toast(`Script ${btn.dataset.v} copié dans l'éditeur WhatsApp — choisissez un contact.`, "info");
      }
    });
  });

  grid.querySelectorAll(".gr-pb-track").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api(`/api/growth/playbooks/${btn.dataset.id}/track`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ variant: btn.dataset.v, metric: btn.dataset.m }),
        });
        const idx = grPlaybooksCache.findIndex((x) => Number(x.id) === Number(btn.dataset.id));
        if (idx >= 0 && res.item) grPlaybooksCache[idx] = res.item;
        renderPlaybooksGrid();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });

  grid.querySelectorAll(".gr-pb-edit").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pb = grPlaybooksCache.find((x) => Number(x.id) === Number(btn.dataset.id));
      if (!pb) return;
      if ($("grPbEditId")) $("grPbEditId").value = pb.id;
      if ($("grPbTitle")) $("grPbTitle").value = pb.title;
      if ($("grPbCat")) $("grPbCat").value = pb.category || "objection";
      if ($("grPbTrigger")) $("grPbTrigger").value = pb.objection_trigger || "";
      if ($("grPbScriptA")) $("grPbScriptA").value = pb.script_a || "";
      if ($("grPbScriptB")) $("grPbScriptB").value = pb.script_b || "";
      $("grPbForm")?.classList.remove("hidden");
      $("grPbTitle")?.focus();
    });
  });

  grid.querySelectorAll(".gr-pb-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!window.confirm("Supprimer ce playbook ?")) return;
      try {
        await api(`/api/growth/playbooks/${btn.dataset.id}`, { method: "DELETE" });
        toast("Playbook supprimé.", "success");
        loadPlaybooks();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
}

$("grPbFilterCat")?.addEventListener("change", loadPlaybooks);
$("grPbNewToggleBtn")?.addEventListener("click", () => {
  if ($("grPbEditId")) $("grPbEditId").value = "";
  $("grPbForm")?.reset();
  $("grPbForm")?.classList.toggle("hidden");
});
$("grPbCancelBtn")?.addEventListener("click", () => {
  $("grPbForm")?.classList.add("hidden");
});
$("grPbForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const editId = ($("grPbEditId")?.value || "").trim();
  const payload = {
    title: ($("grPbTitle")?.value || "").trim(),
    category: ($("grPbCat")?.value || "objection").trim(),
    objection_trigger: ($("grPbTrigger")?.value || "").trim(),
    script_a: ($("grPbScriptA")?.value || "").trim(),
    script_b: ($("grPbScriptB")?.value || "").trim(),
  };
  try {
    if (editId) {
      await api(`/api/growth/playbooks/${editId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } else {
      await api("/api/growth/playbooks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }
    toast("Playbook enregistré !", "success");
    $("grPbForm")?.classList.add("hidden");
    loadPlaybooks();
  } catch (err) {
    toast(err.message, "error");
  }
});

// =========================================================================
// PILOTAGE : SALLE CODIR 3D & PLAN D'ACTION STRATÉGIQUE
// =========================================================================

let codirState = null;
let codirSlideMode = "objective";
let codirSelectedSeatId = null;

async function loadCodirHub() {
  try {
    const data = await api("/api/codir/state");
    codirState = data;
    renderCodirAll();
    const canvas = $("codir3dCanvas");
    if (canvas && window.Codir3D) {
      const ok = window.Codir3D.init(canvas, onCodirSelectMember);
      if (ok) {
        $("codir3dFallback")?.classList.add("hidden");
        window.Codir3D.updateState(codirState, codirSlideMode);
        setTimeout(() => window.Codir3D.resize(), 80);
      } else {
        $("codir3dFallback")?.classList.remove("hidden");
      }
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

$("refreshCodirBtn")?.addEventListener("click", loadCodirHub);

function onCodirSelectMember(member) {
  if (!member) return;
  codirSelectedSeatId = member.id;
  renderCodirRoster();
  const card = $("codirParticipantCard");
  if (!card) return;
  card.classList.remove("hidden");

  const statsHtml = member.crm_stats
    ? `<div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;margin:8px 0;font-size:11.5px;">
         <div style="background:rgba(255,255,255,0.08);padding:6px;border-radius:6px;">Leads: <strong>${member.crm_stats.leads_assigned || 0}</strong></div>
         <div style="background:rgba(255,255,255,0.08);padding:6px;border-radius:6px;">Clients: <strong>${member.crm_stats.clients_closed || 0}</strong></div>
         <div style="grid-column:span 2;background:rgba(255,255,255,0.08);padding:6px;border-radius:6px;">CA CRM: <strong style="color:#facc15;">${fmtFcfa(member.crm_stats.revenue_collected || 0)}</strong></div>
       </div>`
    : "";

  const actsHtml = (member.assigned_actions || [])
    .slice(0, 4)
    .map(
      (a) => `<div style="font-size:11.5px;padding:4px 0;border-bottom:1px dashed rgba(255,255,255,0.16);">
        <span style="color:#facc15;font-weight:700;">[${esc(a.pillar_code)}]</span> ${esc(a.title)} (${a.progress || 0}%)
      </div>`
    )
    .join("");

  card.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
      <div>
        <div style="font-size:11px;color:#facc15;font-weight:700;text-transform:uppercase;">${member.is_chair ? "👑 Président CODIR" : esc(member.department || "Direction")}</div>
        <h4 style="margin:2px 0;color:#fff;">${esc(member.display_name)}</h4>
        <div style="font-size:12px;color:#bae6fd;">${esc(member.job_title)}</div>
      </div>
      <button type="button" class="icon-btn" id="codirCloseCardBtn" style="color:#fff;background:rgba(255,255,255,0.12);">✕</button>
    </div>
    ${statsHtml}
    <div style="margin-top:8px;">
      <strong style="font-size:11.5px;color:#e0f2fe;">Actions sous sa responsabilité (${member.actions_count || 0}) :</strong>
      <div style="margin-top:4px;">${actsHtml || '<div style="font-size:11.5px;color:#94a3b8;">Aucune action assignée directement.</div>'}</div>
    </div>
    <div style="margin-top:10px;display:flex;gap:6px;">
      <button type="button" class="btn btn-sm" id="codirResetViewBtn" style="background:#facc15;color:#02283d;font-weight:700;flex:1;">🏛️ Vue Globale</button>
    </div>
  `;

  $("codirCloseCardBtn")?.addEventListener("click", () => {
    card.classList.add("hidden");
    codirSelectedSeatId = null;
    renderCodirRoster();
  });
  $("codirResetViewBtn")?.addEventListener("click", () => {
    card.classList.add("hidden");
    codirSelectedSeatId = null;
    renderCodirRoster();
    window.Codir3D?.setCameraPreset("overview");
  });
}

function renderCodirRoster() {
  const strip = $("codirRosterStrip");
  if (!strip || !codirState) return;
  const seats = codirState.seats || [];
  strip.innerHTML = seats
    .map((s) => {
      const active = Number(codirSelectedSeatId) === Number(s.id);
      return `
        <button type="button" class="btn btn-sm codir-roster-chip" data-seat-id="${s.id}"
          style="white-space:nowrap;border-radius:999px;background:${active ? "#facc15" : "rgba(255,255,255,0.08)"};color:${active ? "#02283d" : "#e0f2fe"};border:1px solid ${active ? "#facc15" : "rgba(56,189,248,0.3)"};font-weight:${active ? "700" : "500"};">
          ${s.is_chair ? "👑" : "🪑"} ${esc(s.display_name)} <span style="opacity:0.75;font-size:11px;">(${esc(s.job_title)})</span>
        </button>
      `;
    })
    .join("");
  strip.querySelectorAll(".codir-roster-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sid = Number(btn.dataset.seatId);
      const member = (codirState.seats || []).find((x) => Number(x.id) === sid);
      if (member) {
        window.Codir3D?.focusSeat(sid);
        onCodirSelectMember(member);
      }
    });
  });
}

function renderCodirAll() {
  if (!codirState) return;
  const st = codirState.strategy || {};
  const sum = codirState.summary || {};

  if ($("codirPeriodBadge")) $("codirPeriodBadge").textContent = st.period_label || "En cours";
  if ($("codirSumRev")) $("codirSumRev").textContent = `${fmtFcfa(sum.revenue_collected)} (${sum.revenue_pct || 0}%)`;
  if ($("codirSumClients")) $("codirSumClients").textContent = `${sum.clients_count || 0} / ${sum.clients_target || 120} (${sum.clients_pct || 0}%)`;
  if ($("codirSumActions")) $("codirSumActions").textContent = `${sum.actions_done || 0} / ${sum.actions_total || 0} (${sum.actions_pct || 0}%)`;
  if ($("codirSumSeats")) $("codirSumSeats").textContent = String((codirState.seats || []).length);

  if ($("cdStratTitle")) $("cdStratTitle").value = st.title || "";
  if ($("cdStratPeriod")) $("cdStratPeriod").value = st.period_label || "";
  if ($("cdStratRevTarget")) $("cdStratRevTarget").value = st.revenue_target || 3000000;
  if ($("cdStratCliTarget")) $("cdStratCliTarget").value = st.clients_target || 120;
  if ($("cdStratObjective")) $("cdStratObjective").value = st.global_objective || "";
  if ($("cdStratVision")) $("cdStratVision").value = st.vision || "";
  if ($("cdStratAgenda")) $("cdStratAgenda").value = st.meeting_agenda || "";
  if ($("cdStratDecisions")) $("cdStratDecisions").value = st.decisions_notes || "";

  renderCodirRoster();
  renderCodirPillars();
  renderCodirKpis();
  renderCodirActions();
  renderCodirSeatsTable();
}

function renderCodirPillars() {
  const grid = $("cdPillarsGrid");
  if (!grid || !codirState) return;
  const pillars = codirState.pillars || [];
  if (!pillars.length) {
    grid.innerHTML = '<p class="empty-cell">Aucune stratégie définie.</p>';
    return;
  }
  grid.innerHTML = pillars
    .map(
      (p) => `
      <div style="border:1px solid var(--border);border-radius:12px;padding:14px;background:#fff;">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
          <div>
            <span class="badge badge-tag">${esc(p.code)}</span>
            <strong style="margin-left:6px;font-size:14.5px;">${esc(p.title)}</strong>
          </div>
          <div style="display:flex;gap:4px;">
            <button type="button" class="icon-btn cd-pil-edit" data-id="${p.id}" title="Modifier">✏️</button>
            <button type="button" class="icon-btn danger cd-pil-del" data-id="${p.id}" title="Supprimer">🗑</button>
          </div>
        </div>
        <p class="subtitle" style="margin:6px 0 8px;font-size:12.5px;">${esc(p.description)}</p>
        <div style="font-size:12px;color:#475569;margin-bottom:6px;">
          <strong>Pilote :</strong> ${esc(p.owner_name || "Direction")} · <strong>Cible :</strong> ${esc(p.target_metric || "—")}
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <div style="flex:1;height:8px;border-radius:999px;background:#e2e8f0;overflow:hidden;">
            <div style="width:${p.progress || 0}%;height:100%;background:${p.status === "at_risk" ? "#f59e0b" : "#16a34a"};"></div>
          </div>
          <strong style="font-size:12px;">${p.progress || 0}%</strong>
        </div>
      </div>
    `
    )
    .join("");

  grid.querySelectorAll(".cd-pil-edit").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = pillars.find((x) => Number(x.id) === Number(btn.dataset.id));
      if (!p) return;
      $("cdPilEditId").value = p.id;
      $("cdPilCode").value = p.code;
      $("cdPilTitle").value = p.title;
      $("cdPilOwner").value = p.owner_name || "";
      $("cdPilTarget").value = p.target_metric || "";
      $("cdPilProg").value = p.progress || 0;
      $("cdPilStatus").value = p.status || "on_track";
      $("cdPilDesc").value = p.description || "";
      $("cdPillarForm")?.classList.remove("hidden");
    });
  });
  grid.querySelectorAll(".cd-pil-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!window.confirm("Supprimer ce pilier stratégique ?")) return;
      try {
        await api(`/api/codir/pillars/${btn.dataset.id}`, { method: "DELETE" });
        toast("Pilier supprimé.", "success");
        loadCodirHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
}

function renderCodirKpis() {
  const tb = $("cdKpisTbody");
  if (!tb || !codirState) return;
  const kpis = codirState.kpis || [];
  if (!kpis.length) {
    tb.innerHTML = '<tr><td colspan="7" class="empty-cell">Aucun KPI configuré.</td></tr>';
    return;
  }
  tb.innerHTML = kpis
    .map((k) => {
      const ragBadge = k.rag === "green" ? "badge-st-client" : k.rag === "amber" ? "badge-st-followup" : "badge-st-unsubscribed";
      const ragTxt = k.rag === "green" ? "En bonne voie" : k.rag === "amber" ? "À accélérer" : "Alerte";
      return `
        <tr>
          <td><span class="badge badge-tag">${esc(k.pillar_code)}</span></td>
          <td><strong>${esc(k.name)}</strong> ${k.auto_metric ? '<span class="badge badge-st-contacted" title="Calculé automatiquement depuis le CRM">Auto CRM</span>' : ""}</td>
          <td><strong>${Math.round(k.current_value || 0).toLocaleString("fr-FR")}</strong> / ${Math.round(k.target_value || 0).toLocaleString("fr-FR")} ${esc(k.unit)}</td>
          <td><strong>${k.pct || 0}%</strong></td>
          <td><span class="badge ${ragBadge}">${ragTxt}</span></td>
          <td>${esc(k.owner_name || "—")}</td>
          <td class="col-actions">
            <button type="button" class="icon-btn cd-kpi-edit" data-id="${k.id}">✏️</button>
            <button type="button" class="icon-btn danger cd-kpi-del" data-id="${k.id}">🗑</button>
          </td>
        </tr>
      `;
    })
    .join("");

  tb.querySelectorAll(".cd-kpi-edit").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = kpis.find((x) => Number(x.id) === Number(btn.dataset.id));
      if (!k) return;
      $("cdKpiEditId").value = k.id;
      $("cdKpiPillar").value = k.pillar_code || "GLOBAL";
      $("cdKpiName").value = k.name;
      $("cdKpiAuto").value = k.auto_metric || "";
      $("cdKpiCur").value = k.current_value || 0;
      $("cdKpiTgt").value = k.target_value || 100;
      $("cdKpiUnit").value = k.unit || "";
      $("cdKpiOwner").value = k.owner_name || "";
      $("cdKpiForm")?.classList.remove("hidden");
    });
  });
  tb.querySelectorAll(".cd-kpi-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!window.confirm("Supprimer ce KPI ?")) return;
      try {
        await api(`/api/codir/kpis/${btn.dataset.id}`, { method: "DELETE" });
        toast("KPI supprimé.", "success");
        loadCodirHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
}

function renderCodirActions() {
  const tb = $("cdActionsTbody");
  if (!tb || !codirState) return;
  const actions = codirState.actions || [];
  if (!actions.length) {
    tb.innerHTML = '<tr><td colspan="7" class="empty-cell">Aucune action planifiée.</td></tr>';
    return;
  }
  tb.innerHTML = actions
    .map(
      (a) => `
      <tr>
        <td><span class="badge badge-tag">${esc(a.pillar_code)}</span></td>
        <td><strong>${esc(a.title)}</strong>${a.notes ? `<div class="subtitle" style="font-size:11.5px;">${esc(a.notes)}</div>` : ""}</td>
        <td>${esc(a.owner_name || "—")}</td>
        <td>${esc(a.priority)}</td>
        <td>${esc(a.due_date || "—")}</td>
        <td><strong>${a.progress || 0}%</strong> (${esc(a.status)})</td>
        <td class="col-actions" style="white-space:nowrap;">
          ${a.status !== "done" ? `<button type="button" class="icon-btn cd-act-done" data-id="${a.id}" title="Marquer terminé">✅</button>` : ""}
          <button type="button" class="icon-btn cd-act-edit" data-id="${a.id}">✏️</button>
          <button type="button" class="icon-btn danger cd-act-del" data-id="${a.id}">🗑</button>
        </td>
      </tr>
    `
    )
    .join("");

  tb.querySelectorAll(".cd-act-done").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const a = actions.find((x) => Number(x.id) === Number(btn.dataset.id));
      if (!a) return;
      try {
        await api(`/api/codir/actions/${a.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...a, status: "done", progress: 100 }),
        });
        toast("Action soldée ✅", "success");
        loadCodirHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
  tb.querySelectorAll(".cd-act-edit").forEach((btn) => {
    btn.addEventListener("click", () => {
      const a = actions.find((x) => Number(x.id) === Number(btn.dataset.id));
      if (!a) return;
      $("cdActEditId").value = a.id;
      $("cdActPillar").value = a.pillar_code || "S1";
      $("cdActTitle").value = a.title;
      $("cdActOwner").value = a.owner_name || "";
      $("cdActPrio").value = a.priority || "high";
      $("cdActDue").value = a.due_date || "";
      $("cdActStatus").value = a.status || "todo";
      $("cdActProg").value = a.progress || 0;
      $("cdActNotes").value = a.notes || "";
      $("cdActionForm")?.classList.remove("hidden");
    });
  });
  tb.querySelectorAll(".cd-act-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!window.confirm("Supprimer cette action ?")) return;
      try {
        await api(`/api/codir/actions/${btn.dataset.id}`, { method: "DELETE" });
        toast("Action supprimée.", "success");
        loadCodirHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
}

function renderCodirSeatsTable() {
  const tb = $("cdSeatsTbody");
  if (!tb || !codirState) return;
  const seats = codirState.seats || [];
  tb.innerHTML = seats
    .map(
      (s) => `
      <tr>
        <td><strong>${s.is_chair ? "👑 " : ""}${esc(s.display_name)}</strong>${s.is_auto_user ? ' <span class="badge badge-st-contacted">Auto CRM</span>' : ""}</td>
        <td>${esc(s.job_title)} · <span class="subtitle">${esc(s.department)}</span></td>
        <td><span style="display:inline-block;width:16px;height:16px;border-radius:4px;background:${esc(s.suit_color)};vertical-align:middle;border:1px solid #cbd5e1;"></span> ${esc(s.suit_color)}</td>
        <td>${s.actions_count || 0} action(s)</td>
        <td class="col-actions">
          ${!s.is_auto_user ? `<button type="button" class="icon-btn cd-seat-edit" data-id="${s.id}">✏️</button> <button type="button" class="icon-btn danger cd-seat-del" data-id="${s.id}">🗑</button>` : '<span class="subtitle">Compte CRM</span>'}
        </td>
      </tr>
    `
    )
    .join("");

  tb.querySelectorAll(".cd-seat-edit").forEach((btn) => {
    btn.addEventListener("click", () => {
      const s = seats.find((x) => Number(x.id) === Number(btn.dataset.id));
      if (!s) return;
      $("cdSeatEditId").value = s.id;
      $("cdSeatName").value = s.display_name;
      $("cdSeatTitle").value = s.job_title;
      $("cdSeatDept").value = s.department || "Direction";
      $("cdSeatUser").value = s.linked_username || "";
      $("cdSeatSuit").value = s.suit_color || "#006e89";
      $("cdSeatSkin").value = s.skin_tone || "#8d5524";
      $("cdSeatChair").checked = !!s.is_chair;
      $("cdSeatForm")?.classList.remove("hidden");
    });
  });
  tb.querySelectorAll(".cd-seat-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!window.confirm("Retirer ce siège de la Salle CODIR 3D ?")) return;
      try {
        await api(`/api/codir/seats/${btn.dataset.id}`, { method: "DELETE" });
        toast("Siège retiré.", "success");
        loadCodirHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
}

// 3D Controls
document.querySelectorAll(".codir-slide-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    codirSlideMode = btn.dataset.slide || "objective";
    document.querySelectorAll(".codir-slide-btn").forEach((b) => {
      const act = b === btn;
      b.style.background = act ? "#facc15" : "rgba(2,40,61,0.88)";
      b.style.color = act ? "#02283d" : "#e0f2fe";
    });
    window.Codir3D?.setSlide(codirSlideMode);
  });
});

document.querySelectorAll(".codir-cam-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    if (btn.dataset.cam !== "director") {
      $("codirParticipantCard")?.classList.add("hidden");
      codirSelectedSeatId = null;
      renderCodirRoster();
    }
    window.Codir3D?.setCameraPreset(btn.dataset.cam);
  });
});

$("codirTourBtn")?.addEventListener("click", () => {
  const on = window.Codir3D?.setCameraPreset("tour");
  toast(on ? "Rotation 360° activée" : "Rotation 360° en pause", "info");
});

$("codirFullscreenBtn")?.addEventListener("click", () => {
  const el = $("codir3dWrapper");
  if (!el) return;
  if (!document.fullscreenElement) el.requestFullscreen?.().catch(() => { });
  else document.exitFullscreen?.();
});

document.addEventListener("fullscreenchange", () => {
  setTimeout(() => window.Codir3D?.resize(), 60);
});

// Forms
$("codirStrategyForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/codir/strategy", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: ($("cdStratTitle")?.value || "").trim(),
        period_label: ($("cdStratPeriod")?.value || "").trim(),
        revenue_target: Number($("cdStratRevTarget")?.value || 0),
        clients_target: Number($("cdStratCliTarget")?.value || 120),
        global_objective: ($("cdStratObjective")?.value || "").trim(),
        vision: ($("cdStratVision")?.value || "").trim(),
        meeting_agenda: ($("cdStratAgenda")?.value || "").trim(),
        decisions_notes: ($("cdStratDecisions")?.value || "").trim(),
      }),
    });
    toast("Objectif global mis à jour sur l'écran 3D !", "success");
    loadCodirHub();
  } catch (err) {
    toast(err.message, "error");
  }
});

$("cdNewPillarBtn")?.addEventListener("click", () => {
  if ($("cdPilEditId")) $("cdPilEditId").value = "";
  $("cdPillarForm")?.reset();
  $("cdPillarForm")?.classList.toggle("hidden");
});
$("cdPilCancelBtn")?.addEventListener("click", () => $("cdPillarForm")?.classList.add("hidden"));
$("cdPillarForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = ($("cdPilEditId")?.value || "").trim();
  const payload = {
    code: ($("cdPilCode")?.value || "S1").trim(),
    title: ($("cdPilTitle")?.value || "").trim(),
    owner_name: ($("cdPilOwner")?.value || "").trim(),
    target_metric: ($("cdPilTarget")?.value || "").trim(),
    progress: Number($("cdPilProg")?.value || 0),
    status: $("cdPilStatus")?.value || "on_track",
    description: ($("cdPilDesc")?.value || "").trim(),
  };
  try {
    await api(id ? `/api/codir/pillars/${id}` : "/api/codir/pillars", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast(id ? "Stratégie mise à jour !" : "Stratégie ajoutée !", "success");
    $("cdPillarForm")?.classList.add("hidden");
    loadCodirHub();
  } catch (err) {
    toast(err.message, "error");
  }
});

$("cdNewKpiBtn")?.addEventListener("click", () => {
  if ($("cdKpiEditId")) $("cdKpiEditId").value = "";
  $("cdKpiForm")?.reset();
  $("cdKpiForm")?.classList.toggle("hidden");
});
$("cdKpiCancelBtn")?.addEventListener("click", () => $("cdKpiForm")?.classList.add("hidden"));
$("cdKpiForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = ($("cdKpiEditId")?.value || "").trim();
  const payload = {
    pillar_code: ($("cdKpiPillar")?.value || "GLOBAL").trim(),
    name: ($("cdKpiName")?.value || "").trim(),
    auto_metric: $("cdKpiAuto")?.value || "",
    current_value: Number($("cdKpiCur")?.value || 0),
    target_value: Number($("cdKpiTgt")?.value || 100),
    unit: ($("cdKpiUnit")?.value || "").trim(),
    owner_name: ($("cdKpiOwner")?.value || "").trim(),
  };
  try {
    await api(id ? `/api/codir/kpis/${id}` : "/api/codir/kpis", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast(id ? "KPI mis à jour !" : "KPI ajouté !", "success");
    $("cdKpiForm")?.classList.add("hidden");
    loadCodirHub();
  } catch (err) {
    toast(err.message, "error");
  }
});

$("cdNewActionBtn")?.addEventListener("click", () => {
  if ($("cdActEditId")) $("cdActEditId").value = "";
  $("cdActionForm")?.reset();
  $("cdActionForm")?.classList.toggle("hidden");
});
$("cdActCancelBtn")?.addEventListener("click", () => $("cdActionForm")?.classList.add("hidden"));
$("cdActionForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = ($("cdActEditId")?.value || "").trim();
  const payload = {
    pillar_code: ($("cdActPillar")?.value || "S1").trim(),
    title: ($("cdActTitle")?.value || "").trim(),
    owner_name: ($("cdActOwner")?.value || "").trim(),
    priority: $("cdActPrio")?.value || "high",
    due_date: ($("cdActDue")?.value || "").trim(),
    status: $("cdActStatus")?.value || "todo",
    progress: Number($("cdActProg")?.value || 0),
    notes: ($("cdActNotes")?.value || "").trim(),
  };
  try {
    await api(id ? `/api/codir/actions/${id}` : "/api/codir/actions", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast(id ? "Action mise à jour !" : "Action ajoutée !", "success");
    $("cdActionForm")?.classList.add("hidden");
    loadCodirHub();
  } catch (err) {
    toast(err.message, "error");
  }
});

$("cdNewSeatBtn")?.addEventListener("click", () => {
  if ($("cdSeatEditId")) $("cdSeatEditId").value = "";
  $("cdSeatForm")?.reset();
  $("cdSeatForm")?.classList.toggle("hidden");
});
$("cdSeatCancelBtn")?.addEventListener("click", () => $("cdSeatForm")?.classList.add("hidden"));
$("cdSeatForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = ($("cdSeatEditId")?.value || "").trim();
  const payload = {
    display_name: ($("cdSeatName")?.value || "").trim(),
    job_title: ($("cdSeatTitle")?.value || "").trim(),
    department: ($("cdSeatDept")?.value || "Direction").trim(),
    linked_username: ($("cdSeatUser")?.value || "").trim(),
    suit_color: $("cdSeatSuit")?.value || "#006e89",
    skin_tone: $("cdSeatSkin")?.value || "#8d5524",
    is_chair: !!$("cdSeatChair")?.checked,
  };
  try {
    await api(id ? `/api/codir/seats/${id}` : "/api/codir/seats", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast(id ? "Membre mis à jour !" : "Membre ajouté autour de la table 3D !", "success");
    $("cdSeatForm")?.classList.add("hidden");
    loadCodirHub();
  } catch (err) {
    toast(err.message, "error");
  }
});

// =========================================================================
// PILOTAGE : DIRECTION & STRATÉGIE (5 MODULES EXÉCUTIFS)
// =========================================================================

async function loadPilotageExecHub() {
  if ($("peExpDate") && !$("peExpDate").value) $("peExpDate").value = new Date().toISOString().slice(0, 10);
  if ($("pePvDate") && !$("pePvDate").value) $("pePvDate").value = new Date().toISOString().slice(0, 10);
  await Promise.allSettled([
    loadPilotagePnl(),
    loadPilotageOkrs(),
    loadPilotageMinutes(),
    loadPilotageHealth(),
    runWhatIfSimulation(),
  ]);
}

$("refreshPilotageExecBtn")?.addEventListener("click", loadPilotageExecHub);

// 1. TRÉSORERIE & P&L
async function loadPilotagePnl() {
  try {
    const data = await api("/api/pilotage/pnl");
    const s = data.summary || {};
    if ($("pePnlRev")) $("pePnlRev").textContent = fmtFcfa(s.total_revenue || 0);
    if ($("pePnlExp")) $("pePnlExp").textContent = fmtFcfa(s.total_expenses || 0);
    if ($("pePnlNet")) {
      $("pePnlNet").textContent = fmtFcfa(s.net_profit || 0);
      $("pePnlNet").style.color = (s.net_profit || 0) >= 0 ? "#15803d" : "#dc2626";
    }
    if ($("pePnlMargin")) $("pePnlMargin").textContent = `${s.margin_pct || 0} %`;

    const pTb = $("peProgPnlTbody");
    if (pTb) {
      const progs = data.by_program || [];
      pTb.innerHTML = progs.length
        ? progs
          .map(
            (p) => `
            <tr>
              <td><strong>${esc(p.program)}</strong></td>
              <td>${fmtFcfa(p.revenue)}</td>
              <td>${fmtFcfa(p.expenses)}</td>
              <td style="font-weight:700;color:${p.net >= 0 ? "#15803d" : "#dc2626"};">${fmtFcfa(p.net)}</td>
              <td>${p.margin_pct}%</td>
            </tr>
          `
          )
          .join("")
        : '<tr><td colspan="5" class="empty-cell">Aucune donnée programme.</td></tr>';
    }

    const fTb = $("peForecastTbody");
    if (fTb) {
      fTb.innerHTML = (data.cashflow_forecast || [])
        .map(
          (f) => `
          <tr>
            <td><strong>J+${f.horizon_days}</strong></td>
            <td style="color:#15803d;">+${fmtFcfa(f.projected_inflow)}</td>
            <td style="color:#dc2626;">-${fmtFcfa(f.projected_outflow)}</td>
            <td style="font-weight:700;">${fmtFcfa(f.projected_net)}</td>
          </tr>
        `
        )
        .join("");
    }

    const eTb = $("peExpensesTbody");
    if (eTb) {
      const exps = data.expenses || [];
      eTb.innerHTML = exps.length
        ? exps
          .map(
            (e) => `
            <tr>
              <td>${esc(e.expense_date)}</td>
              <td><span class="badge badge-tag">${esc(e.category)}</span></td>
              <td>${esc(e.program_tag)}</td>
              <td><strong>${esc(e.label)}</strong>${e.is_recurring ? ' <span class="badge badge-st-followup">Récurrent</span>' : ""}</td>
              <td style="color:#dc2626;font-weight:700;">-${fmtFcfa(e.amount)}</td>
              <td>${esc(e.payment_method)}</td>
              <td><button type="button" class="icon-btn danger pe-exp-del" data-id="${e.id}">🗑</button></td>
            </tr>
          `
          )
          .join("")
        : '<tr><td colspan="7" class="empty-cell">Aucune dépense enregistrée.</td></tr>';
      eTb.querySelectorAll(".pe-exp-del").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/pilotage/expenses/${btn.dataset.id}`, { method: "DELETE" });
            toast("Dépense supprimée.", "success");
            loadPilotagePnl();
          } catch (e) {
            toast(e.message, "error");
          }
        });
      });
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

$("peExpenseForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/pilotage/expenses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        expense_date: ($("peExpDate")?.value || "").trim(),
        category: ($("peExpCat")?.value || "Autres").trim(),
        program_tag: ($("peExpProg")?.value || "Général").trim(),
        label: ($("peExpLabel")?.value || "").trim(),
        amount: Number($("peExpAmt")?.value || 0),
        payment_method: ($("peExpMethod")?.value || "Espèces").trim(),
        is_recurring: !!$("peExpRec")?.checked,
      }),
    });
    toast("Dépense ajoutée au P&L !", "success");
    if ($("peExpLabel")) $("peExpLabel").value = "";
    if ($("peExpAmt")) $("peExpAmt").value = "";
    loadPilotagePnl();
  } catch (err) {
    toast(err.message, "error");
  }
});

// 2. OKRs & PRIMES ÉQUIPE
async function loadPilotageOkrs() {
  try {
    const data = await api("/api/pilotage/okrs");
    const s = data.summary || {};
    if ($("peOkrCount")) $("peOkrCount").textContent = String(s.count || 0);
    if ($("peOkrAvg")) $("peOkrAvg").textContent = `${s.avg_pct || 0} %`;
    if ($("peOkrBonus")) $("peOkrBonus").textContent = fmtFcfa(s.total_earned_bonus || 0);

    const tb = $("peOkrsTbody");
    const items = data.items || [];
    if (!tb) return;
    if (!items.length) {
      tb.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucun objectif configuré.</td></tr>';
      return;
    }
    tb.innerHTML = items
      .map(
        (o) => `
        <tr>
          <td><strong>${esc(o.member_name)}</strong><br/><span class="subtitle">${esc(o.period_month)}</span></td>
          <td>${esc(o.objective_title)}</td>
          <td><strong>${Math.round(o.current_value || 0).toLocaleString("fr-FR")}</strong> / ${Math.round(o.target_value || 0).toLocaleString("fr-FR")} ${esc(o.unit)}</td>
          <td>
            <strong>${o.pct}%</strong>
            <div style="height:6px;background:#e2e8f0;border-radius:999px;overflow:hidden;margin-top:4px;width:90px;">
              <div style="width:${Math.min(100, o.pct)}%;height:100%;background:${o.rag === "green" ? "#16a34a" : o.rag === "amber" ? "#f59e0b" : "#dc2626"};"></div>
            </div>
          </td>
          <td><span class="subtitle">${esc(o.tier_label)}</span><br/><strong style="color:#15803d;">${fmtFcfa(o.earned_bonus || 0)}</strong></td>
          <td class="col-actions">
            <button type="button" class="icon-btn pe-okr-edit" data-id="${o.id}">✏️</button>
            <button type="button" class="icon-btn danger pe-okr-del" data-id="${o.id}">🗑</button>
          </td>
        </tr>
      `
      )
      .join("");

    tb.querySelectorAll(".pe-okr-edit").forEach((btn) => {
      btn.addEventListener("click", () => {
        const o = items.find((x) => Number(x.id) === Number(btn.dataset.id));
        if (!o) return;
        $("peOkrEditId").value = o.id;
        $("peOkrMember").value = o.member_name;
        $("peOkrUser").value = o.linked_username || "";
        $("peOkrTitle").value = o.objective_title;
        $("peOkrMetric").value = o.metric_type || "manual";
        $("peOkrCur").value = o.current_value || 0;
        $("peOkrTgt").value = o.target_value || 100;
        $("peOkrUnit").value = o.unit || "inscrits";
        $("peOkrBonusAmt").value = o.bonus_amount || 0;
        $("peOkrForm")?.classList.remove("hidden");
      });
    });
    tb.querySelectorAll(".pe-okr-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/pilotage/okrs/${btn.dataset.id}`, { method: "DELETE" });
          toast("Objectif supprimé.", "success");
          loadPilotageOkrs();
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

$("peNewOkrBtn")?.addEventListener("click", () => { $("peOkrEditId").value = ""; $("peOkrForm")?.reset(); $("peOkrForm")?.classList.toggle("hidden"); });
$("peOkrCancelBtn")?.addEventListener("click", () => $("peOkrForm")?.classList.add("hidden"));
$("peOkrForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = ($("peOkrEditId")?.value || "").trim();
  const payload = {
    member_name: ($("peOkrMember")?.value || "").trim(),
    linked_username: ($("peOkrUser")?.value || "").trim(),
    objective_title: ($("peOkrTitle")?.value || "").trim(),
    metric_type: ($("peOkrMetric")?.value || "manual").trim(),
    current_value: Number($("peOkrCur")?.value || 0),
    target_value: Number($("peOkrTgt")?.value || 100),
    unit: ($("peOkrUnit")?.value || "inscrits").trim(),
    bonus_amount: Number($("peOkrBonusAmt")?.value || 0),
  };
  try {
    await api(id ? `/api/pilotage/okrs/${id}` : "/api/pilotage/okrs", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast("Objectif enregistré !", "success");
    $("peOkrForm")?.classList.add("hidden");
    loadPilotageOkrs();
  } catch (err) {
    toast(err.message, "error");
  }
});

// 3. PV CODIR & DIFFUSION
let peLastBriefs = [];

async function loadPilotageMinutes() {
  try {
    const data = await api("/api/pilotage/minutes");
    const items = data.items || [];
    const list = $("pePvList");
    if (!list) return;
    if (!items.length) {
      list.innerHTML = '<p class="empty-cell">Aucun PV rédigé pour le moment.</p>';
      return;
    }
    list.innerHTML = items
      .map(
        (m) => `
        <div style="border:1px solid var(--border);border-radius:10px;padding:12px 14px;background:#fff;display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;">
          <div style="flex:1;min-width:240px;">
            <div style="font-size:12px;color:#006e89;font-weight:700;">📅 ${esc(m.meeting_date)} ${m.next_meeting_date ? `· Prochain CODIR : ${esc(m.next_meeting_date)}` : ""}</div>
            <strong style="font-size:14.5px;">${esc(m.title)}</strong>
            <div class="subtitle" style="font-size:12.5px;margin-top:4px;white-space:pre-wrap;">${esc(m.decisions || m.summary)}</div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <a class="btn btn-secondary btn-sm" href="/codir/pv/${m.id}" target="_blank" rel="noopener">👁️ PDF A4</a>
            <button type="button" class="btn btn-primary btn-sm pe-pv-dispatch" data-id="${m.id}">📤 Diffuser à l'équipe</button>
            <button type="button" class="icon-btn pe-pv-edit" data-id="${m.id}">✏️</button>
            <button type="button" class="icon-btn danger pe-pv-del" data-id="${m.id}">🗑</button>
          </div>
        </div>
      `
      )
      .join("");

    list.querySelectorAll(".pe-pv-dispatch").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/pilotage/minutes/${btn.dataset.id}/dispatch`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel: "both" }),
          });
          toast(`Briefs générés (WA envoyés: ${res.sent_wa} · Emails: ${res.sent_email})`, "success");
          const prev = $("pePvDispatchPreview");
          if (prev) {
            peLastBriefs = res.briefs || [];
            prev.classList.remove("hidden");
            prev.innerHTML =
              `<strong>📤 Aperçu des briefs personnalisés envoyés/prêts par membre :</strong>` +
              peLastBriefs
                .map(
                  (b, idx) => `
                  <div style="margin-top:8px;padding:8px 10px;background:#fff;border:1px solid var(--border);border-radius:8px;">
                    <div style="display:flex;justify-content:space-between;align-items:center;">
                      <strong>${esc(b.member)} (${esc(b.job_title)}) — ${b.actions_count} action(s)</strong>
                      <button type="button" class="btn btn-secondary btn-sm pe-pv-copy-brief" data-idx="${idx}">📋 Copier</button>
                    </div>
                    <pre style="font-size:12px;white-space:pre-wrap;margin-top:4px;font-family:inherit;">${esc(b.message)}</pre>
                  </div>
                `
                )
                .join("");
            prev.querySelectorAll(".pe-pv-copy-brief").forEach((cb) => {
              cb.addEventListener("click", async () => {
                const brief = peLastBriefs[Number(cb.dataset.idx)];
                await navigator.clipboard.writeText((brief && brief.message) || "");
                toast("Message copié !", "success");
              });
            });
          }
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    list.querySelectorAll(".pe-pv-edit").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = items.find((x) => Number(x.id) === Number(btn.dataset.id));
        if (!m) return;
        $("pePvEditId").value = m.id;
        $("pePvDate").value = m.meeting_date;
        $("pePvTitle").value = m.title;
        $("pePvNextDate").value = m.next_meeting_date || "";
        $("pePvAtt").value = m.attendees || "";
        $("pePvAbs").value = m.absentees || "";
        $("pePvSum").value = m.summary || "";
        $("pePvDec").value = m.decisions || "";
        $("pePvBlock").value = m.blockers || "";
        $("pePvForm")?.classList.remove("hidden");
      });
    });

    list.querySelectorAll(".pe-pv-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!window.confirm("Supprimer ce PV CODIR ?")) return;
        try {
          await api(`/api/pilotage/minutes/${btn.dataset.id}`, { method: "DELETE" });
          toast("PV supprimé.", "success");
          loadPilotageMinutes();
        } catch (e) {
          toast(e.message, "error");
        }
      });
    });
  } catch (e) {
    toast(e.message, "error");
  }
}

$("peNewPvBtn")?.addEventListener("click", () => {
  $("pePvEditId").value = "";
  $("pePvForm")?.reset();
  if ($("pePvDate")) $("pePvDate").value = new Date().toISOString().slice(0, 10);
  $("pePvForm")?.classList.toggle("hidden");
});
$("pePvCancelBtn")?.addEventListener("click", () => $("pePvForm")?.classList.add("hidden"));
$("pePvForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = ($("pePvEditId")?.value || "").trim();
  const payload = {
    meeting_date: ($("pePvDate")?.value || "").trim(),
    title: ($("pePvTitle")?.value || "").trim(),
    next_meeting_date: ($("pePvNextDate")?.value || "").trim(),
    attendees: ($("pePvAtt")?.value || "").trim(),
    absentees: ($("pePvAbs")?.value || "").trim(),
    summary: ($("pePvSum")?.value || "").trim(),
    decisions: ($("pePvDec")?.value || "").trim(),
    blockers: ($("pePvBlock")?.value || "").trim(),
  };
  try {
    await api(id ? `/api/pilotage/minutes/${id}` : "/api/pilotage/minutes", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast("PV CODIR enregistré !", "success");
    $("pePvForm")?.classList.add("hidden");
    loadPilotageMinutes();
  } catch (err) {
    toast(err.message, "error");
  }
});

// 4. MÉTÉO ENTREPRISE & RADAR DES RISQUES
async function loadPilotageHealth() {
  try {
    const data = await api("/api/pilotage/health");
    if ($("peHealthIcon")) $("peHealthIcon").textContent = data.weather?.icon || "☀️";
    if ($("peHealthScore")) $("peHealthScore").textContent = `${data.score || 0} / 100`;
    if ($("peHealthLabel")) {
      $("peHealthLabel").textContent = data.weather?.label || "";
      $("peHealthLabel").style.color = data.weather?.color || "#02283d";
    }
    const axEl = $("peHealthAxes");
    if (axEl) {
      axEl.innerHTML = (data.axes || [])
        .map((a) => {
          const pct = Math.round((a.score / a.max) * 100);
          return `
            <div>
              <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px;">
                <strong>${esc(a.name)}</strong>
                <span><strong>${a.score}/${a.max}</strong> · <span class="subtitle">${esc(a.detail)}</span></span>
              </div>
              <div style="height:8px;background:#e2e8f0;border-radius:999px;overflow:hidden;">
                <div style="width:${pct}%;height:100%;background:${pct >= 70 ? "#16a34a" : pct >= 45 ? "#f59e0b" : "#dc2626"};"></div>
              </div>
            </div>
          `;
        })
        .join("");
    }
    const alEl = $("peHealthAlerts");
    if (alEl) {
      alEl.innerHTML = (data.alerts || [])
        .map(
          (al) => `
          <div style="padding:10px 12px;border-radius:10px;border:1px solid ${al.severity === "critical" ? "#fecaca" : al.severity === "warning" ? "#fde68a" : "#bfdbfe"};background:${al.severity === "critical" ? "#fef2f2" : al.severity === "warning" ? "#fffbeb" : "#eff6ff"};display:flex;justify-content:space-between;align-items:center;gap:10px;">
            <div>
              <strong style="font-size:13.5px;">${esc(al.title)}</strong>
              <div style="font-size:12px;color:#475569;">${esc(al.detail)}</div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm pe-alert-go" data-tab="${esc(al.target_tab)}">Agir →</button>
          </div>
        `
        )
        .join("");
      alEl.querySelectorAll(".pe-alert-go").forEach((btn) => {
        btn.addEventListener("click", () => switchTab(btn.dataset.tab));
      });
    }
  } catch (e) {
    toast(e.message, "error");
  }
}
$("peHealthRefreshBtn")?.addEventListener("click", loadPilotageHealth);

// 5. COPILOTE DIRECTION & SIMULATEUR WHAT-IF
async function runWhatIfSimulation() {
  try {
    const res = await api("/api/pilotage/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        anglais_students: Number($("simAngQty")?.value || 0),
        bootcamp_students: Number($("simBootStu")?.value || 0),
        bootcamp_pros: Number($("simBootPro")?.value || 0),
        b2b_contracts: Number($("simB2bCnt")?.value || 0),
        ad_budget: Number($("simAdBudget")?.value || 0),
        fixed_costs: Number($("simFixed")?.value || 0),
      }),
    });
    const box = $("peSimResults");
    if (!box) return;
    const gapColor = res.target_gap >= 0 ? "#15803d" : "#b45309";
    box.innerHTML = `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div><span class="subtitle">CA Projeté</span><br/><strong style="font-size:17px;">${fmtFcfa(res.projected_revenue)}</strong></div>
        <div><span class="subtitle">Bénéfice Net Projeté</span><br/><strong style="font-size:17px;color:${res.projected_net_profit >= 0 ? "#15803d" : "#dc2626"};">${fmtFcfa(res.projected_net_profit)}</strong></div>
        <div><span class="subtitle">Marge Nette / ROI</span><br/><strong>${res.projected_margin_pct}% (${res.roi_x}x)</strong></div>
        <div><span class="subtitle">Écart Objectif CODIR</span><br/><strong style="color:${gapColor};">${res.target_gap >= 0 ? "+" : ""}${fmtFcfa(res.target_gap)}</strong></div>
      </div>
      <div class="subtitle" style="margin-top:8px;font-size:12px;">Seuil de rentabilité : environ <strong>${res.break_even_anglais} élèves Anglais Pratique</strong> couvrent l'ensemble des charges saisies.</div>
    `;
  } catch (e) {
    toast(e.message, "error");
  }
}

$("peRunSimBtn")?.addEventListener("click", runWhatIfSimulation);
document.querySelectorAll(".sim-in").forEach((inp) => inp.addEventListener("change", runWhatIfSimulation));

async function askPilotageCopilot(q) {
  const ans = $("peCopilotAnswer");
  if (ans) ans.textContent = "Analyse de vos données en cours…";
  try {
    const res = await api("/api/pilotage/copilot", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: q }),
    });
    if (ans) ans.textContent = res.answer || "Aucune analyse disponible.";
  } catch (e) {
    if (ans) ans.textContent = e.message;
  }
}

$("peCopilotAskBtn")?.addEventListener("click", () => askPilotageCopilot(($("peCopilotInput")?.value || "").trim()));
document.querySelectorAll(".pe-cop-preset").forEach((btn) => {
  btn.addEventListener("click", () => {
    if ($("peCopilotInput")) $("peCopilotInput").value = btn.dataset.q || "";
    askPilotageCopilot(btn.dataset.q || "");
  });
});

// =========================================================================
// RÉSEAU COMMERCIAL 500 AMBASSADEURS (CBA)
// =========================================================================

let cbaOverviewCache = null;

async function loadCbaNetworkHub() {
  try {
    const data = await api("/api/cba/admin/overview");
    cbaOverviewCache = data;
    const k = data.kpis || {};
    if ($("cbaJoinUrlInput")) $("cbaJoinUrlInput").value = data.join_url || `${location.origin}/cba/rejoindre`;
    if ($("cbaKpiRecruited")) $("cbaKpiRecruited").textContent = `${k.recruited || 0} / ${k.target || 500}`;
    if ($("cbaKpiValidated")) $("cbaKpiValidated").textContent = String(k.trained_validated || 0);
    if ($("cbaKpiProspects")) $("cbaKpiProspects").textContent = String(k.prospects_total || 0);
    if ($("cbaKpiPaid")) $("cbaKpiPaid").textContent = String(k.paid_sales || 0);
    if ($("cbaKpiRev")) $("cbaKpiRev").textContent = fmtFcfa(k.revenue_attributed || 0);
    if ($("cbaKpiComm")) $("cbaKpiComm").textContent = `${fmtFcfa(k.commissions_due || 0)} / ${fmtFcfa(k.commissions_paid || 0)}`;

    const msEl = $("cbaMilestonesRow");
    if (msEl) {
      msEl.innerHTML = (data.milestones || [])
        .map(
          (m) => `
          <div style="border:1px solid ${m.reached ? "#16a34a" : "var(--border)"};background:${m.reached ? "#f0fdf4" : "#f8fafc"};border-radius:10px;padding:8px 10px;">
            <div style="font-size:11px;color:#64748b;font-weight:700;">${esc(m.period)}</div>
            <div style="font-weight:700;font-size:13px;">${m.target} amb. ${m.reached ? "✅" : ""}</div>
            <div style="height:5px;background:#e2e8f0;border-radius:999px;overflow:hidden;margin-top:4px;">
              <div style="width:${m.pct}%;height:100%;background:#0e89ab;"></div>
            </div>
          </div>
        `
        )
        .join("");
    }

    const cfg = data.settings || {};
    if ($("cbaSetCourte")) $("cbaSetCourte").value = cfg.commission_courte ?? 1000;
    if ($("cbaSetStandard")) $("cbaSetStandard").value = cfg.commission_standard ?? 2000;
    if ($("cbaSetIa")) $("cbaSetIa").value = cfg.commission_ia ?? 3000;
    if ($("cbaSetEnt")) $("cbaSetEnt").value = cfg.commission_entreprise ?? 5000;
    if ($("cbaSetThresh")) $("cbaSetThresh").value = cfg.eval_pass_threshold ?? 70;
    if ($("cbaSetTarget")) $("cbaSetTarget").value = cfg.target_ambassadors ?? 500;
    if ($("cbaSetWa")) $("cbaSetWa").value = cfg.official_whatsapp || "";
    if ($("cbaSetAddr")) $("cbaSetAddr").value = cfg.official_address || "";

    renderCbaAmbassadors();
    renderCbaProspects();
    renderCbaZones();
  } catch (e) {
    toast(e.message, "error");
  }
}

$("refreshCbaBtn")?.addEventListener("click", loadCbaNetworkHub);

$("cbaCopyJoinUrlBtn")?.addEventListener("click", async () => {
  const url = ($("cbaJoinUrlInput")?.value || "").trim();
  if (!url) return;
  await navigator.clipboard.writeText(url);
  toast("Lien d'inscription CBA copié !", "success");
});

$("cbaCopyPitchBtn")?.addEventListener("click", async () => {
  const txt = (cbaOverviewCache && cbaOverviewCache.recruitment_pitch) || "";
  if (!txt) return toast("Actualisez d'abord le réseau CBA.", "error");
  await navigator.clipboard.writeText(txt);
  toast("Annonce de recrutement CBA + lien copiée !", "success");
});

$("cbaShareWaBtn")?.addEventListener("click", () => {
  const txt = (cbaOverviewCache && cbaOverviewCache.recruitment_pitch) || "";
  if (!txt) return toast("Actualisez d'abord le réseau CBA.", "error");
  window.open(`https://wa.me/?text=${encodeURIComponent(txt)}`, "_blank", "noopener,noreferrer");
});

$("cbaLaunchBroadcastBtn")?.addEventListener("click", () => {
  const pitch = (cbaOverviewCache && cbaOverviewCache.recruitment_pitch) || "";
  if (!pitch) return toast("Actualisez d'abord le réseau CBA.", "error");
  switchTab("conversion");
  document.querySelector('#tab-conversion .subtab[data-subtab="conv-broadcast"]')?.click();
  if ($("bcName")) $("bcName").value = "Recrutement CBA 500 — Job Étudiant";
  if ($("bcMessageTpl")) {
    $("bcMessageTpl").value = pitch.includes("{prenom}") ? pitch : `Bonjour {prenom} 👋\n\n${pitch}`;
  }
  if ($("bcMediaUrl")) {
    $("bcMediaUrl").value = (cbaOverviewCache && cbaOverviewCache.flyer_path) || "/static/flyers/cba-ambassadors.jpg";
    updateBcMediaPreview();
  }
  toast("Campagne Broadcast CBA (Message + Lien + Affiche) pré-remplie ! Choisissez vos contacts puis cliquez sur Lancer.", "success");
});

$("cbaAmbSearch")?.addEventListener("input", renderCbaAmbassadors);

function renderCbaAmbassadors() {
  const tb = $("cbaAmbTbody");
  if (!tb || !cbaOverviewCache) return;
  const q = ($("cbaAmbSearch")?.value || "").trim().toLowerCase();
  const list = (cbaOverviewCache.ambassadors || []).filter(
    (a) =>
      !q ||
      (a.full_name || "").toLowerCase().includes(q) ||
      (a.cba_code || "").toLowerCase().includes(q) ||
      (a.zone || "").toLowerCase().includes(q) ||
      (a.phone || "").toLowerCase().includes(q)
  );
  if (!list.length) {
    tb.innerHTML = '<tr><td colspan="8" class="empty-cell">Aucun ambassadeur CBA inscrit pour le moment. Partagez le lien ci-dessus !</td></tr>';
    return;
  }
  tb.innerHTML = list
    .map(
      (a) => `
      <tr>
        <td><span class="badge badge-tag">${esc(a.cba_code)}</span></td>
        <td><strong>${esc(a.full_name)}</strong><br/><span class="subtitle">${esc(a.phone)}${a.school_or_job ? " · " + esc(a.school_or_job) : ""}</span></td>
        <td>${esc(a.zone)}<br/><span class="subtitle">Équipe : ${esc(a.team_leader_code || "DIRECTION")}</span></td>
        <td>
          <select class="select input-sm cba-role-sel" data-id="${a.id}" style="font-size:12px;">
            <option value="ambassadeur" ${a.role === "ambassadeur" ? "selected" : ""}>Ambassadeur</option>
            <option value="chef_equipe" ${a.role === "chef_equipe" ? "selected" : ""}>Chef d'équipe</option>
            <option value="coordinateur" ${a.role === "coordinateur" ? "selected" : ""}>Coordinateur</option>
          </select>
        </td>
        <td>
          <span class="badge ${a.training_status === "valide" ? "badge-st-client" : "badge-st-followup"}">${esc(a.training_status)} (${a.eval_total}/100)</span>
          <button type="button" class="icon-btn cba-eval-btn" data-id="${a.id}" title="Noter l'évaluation 4x25 pts">📝</button>
        </td>
        <td>${a.paid_sales} / ${a.prospects_count}<br/><span class="subtitle">${fmtFcfa(a.revenue_attributed)}</span></td>
        <td style="font-weight:700;color:#b45309;">${fmtFcfa(a.commissions_due)}</td>
        <td class="col-actions" style="white-space:nowrap;">
          <a class="icon-btn" href="${esc(a.links?.portal || "#")}" target="_blank" rel="noopener" title="Ouvrir Espace Ambassadeur">🏛️</a>
          <a class="icon-btn" href="${esc(a.links?.charter || "#")}" target="_blank" rel="noopener" title="Charte PDF">📜</a>
          <button type="button" class="icon-btn danger cba-amb-del" data-id="${a.id}" title="Supprimer">🗑</button>
        </td>
      </tr>
    `
    )
    .join("");

  tb.querySelectorAll(".cba-role-sel").forEach((sel) => {
    sel.addEventListener("change", async () => {
      try {
        await api(`/api/cba/admin/ambassadors/${sel.dataset.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ role: sel.value }),
        });
        toast("Rôle CBA mis à jour !", "success");
        loadCbaNetworkHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });

  tb.querySelectorAll(".cba-eval-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const k = Number(window.prompt("Note Connaissance des formations (0 à 25) :", "20"));
      if (Number.isNaN(k)) return;
      const c = Number(window.prompt("Note Communication (0 à 25) :", "20"));
      if (Number.isNaN(c)) return;
      const s = Number(window.prompt("Note Simulation commerciale (0 à 25) :", "18"));
      if (Number.isNaN(s)) return;
      const eth = Number(window.prompt("Note Éthique & Procédures (0 à 25) :", "22"));
      if (Number.isNaN(eth)) return;
      try {
        const res = await api(`/api/cba/admin/ambassadors/${btn.dataset.id}/evaluate`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ eval_knowledge: k, eval_communication: c, eval_simulation: s, eval_ethics: eth }),
        });
        toast(`Évaluation : ${res.item.eval_total}/100 → ${res.item.training_status}`, "success");
        loadCbaNetworkHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });

  tb.querySelectorAll(".cba-amb-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!window.confirm("Retirer cet ambassadeur du registre CBA ?")) return;
      try {
        await api(`/api/cba/admin/ambassadors/${btn.dataset.id}`, { method: "DELETE" });
        toast("Ambassadeur retiré.", "success");
        loadCbaNetworkHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
}

function renderCbaProspects() {
  const tb = $("cbaProspTbody");
  if (!tb || !cbaOverviewCache) return;
  const list = cbaOverviewCache.prospects || [];
  if (!list.length) {
    tb.innerHTML = '<tr><td colspan="8" class="empty-cell">Aucun prospect CBA transmis pour le moment.</td></tr>';
    return;
  }
  tb.innerHTML = list
    .map(
      (p) => `
      <tr>
        <td><strong>${esc(p.prospect_code)}</strong>${p.conflict_flag ? ' <span class="badge badge-st-unsubscribed" title="Doublon signalé">⚠️ Conflit</span>' : ""}</td>
        <td><span class="badge badge-tag">${esc(p.ambassador_code)}</span></td>
        <td><strong>${esc(p.full_name)}</strong><br/><span class="subtitle">${esc(p.phone)}</span></td>
        <td>${esc(p.desired_program)} <span class="subtitle">(${esc(p.program_tier)})</span></td>
        <td>${esc(p.status)}</td>
        <td>${p.payment_status === "confirme" ? `<strong style="color:#15803d;">✅ ${fmtFcfa(p.sale_amount)}</strong>` : '<span class="subtitle">En attente</span>'}</td>
        <td>${fmtFcfa(p.commission_amount)} <span class="subtitle">(${esc(p.commission_status)})</span></td>
        <td class="col-actions" style="white-space:nowrap;">
          ${p.payment_status !== "confirme" ? `<button type="button" class="btn btn-primary btn-sm cba-val-pay" data-id="${p.id}">💰 Valider paiement</button>` : ""}
          ${p.commission_status === "due" ? `<button type="button" class="btn btn-secondary btn-sm cba-pay-comm" data-id="${p.id}">🎁 Payer comm.</button>` : ""}
        </td>
      </tr>
    `
    )
    .join("");

  tb.querySelectorAll(".cba-val-pay").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const amt = window.prompt("Montant réellement encaissé (FCFA) :", "30000");
      if (amt === null) return;
      try {
        const res = await api(`/api/cba/admin/prospects/${btn.dataset.id}/validate-payment`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ sale_amount: Number(amt) || 0 }),
        });
        toast(`Paiement confirmé ! Commission débloquée : ${fmtFcfa(res.item.commission_amount)}`, "success");
        loadCbaNetworkHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });

  tb.querySelectorAll(".cba-pay-comm").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/cba/admin/prospects/${btn.dataset.id}/pay-commission`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
        toast("Commission marquée payée ✅", "success");
        loadCbaNetworkHub();
      } catch (e) {
        toast(e.message, "error");
      }
    });
  });
}

function renderCbaZones() {
  const tb = $("cbaZonesTbody");
  if (!tb || !cbaOverviewCache) return;
  const zones = cbaOverviewCache.zones || [];
  if (!zones.length) {
    tb.innerHTML = '<tr><td colspan="7" class="empty-cell">Aucune zone active.</td></tr>';
    return;
  }
  tb.innerHTML = zones
    .map(
      (z) => `
      <tr>
        <td><strong>${esc(z.zone)}</strong></td>
        <td>${z.ambassadors}</td>
        <td>${z.validated}</td>
        <td>${z.prospects}</td>
        <td><strong>${z.paid_sales}</strong></td>
        <td style="font-weight:700;color:#15803d;">${fmtFcfa(z.revenue)}</td>
        <td style="font-weight:700;color:#b45309;">${fmtFcfa(z.commissions)}</td>
      </tr>
    `
    )
    .join("");
}

$("cbaSettingsForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/cba/admin/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        commission_courte: Number($("cbaSetCourte")?.value || 1000),
        commission_standard: Number($("cbaSetStandard")?.value || 2000),
        commission_ia: Number($("cbaSetIa")?.value || 3000),
        commission_entreprise: Number($("cbaSetEnt")?.value || 5000),
        eval_pass_threshold: Number($("cbaSetThresh")?.value || 70),
        target_ambassadors: Number($("cbaSetTarget")?.value || 500),
        official_whatsapp: ($("cbaSetWa")?.value || "").trim(),
        official_address: ($("cbaSetAddr")?.value || "").trim(),
      }),
    });
    toast("Barème CBA enregistré !", "success");
    loadCbaNetworkHub();
  } catch (err) {
    toast(err.message, "error");
  }
});

// ==============================================================================
// CENTRE FUTURISTE IA & JARVIS MSF GLOBAL COPILOT
// ==============================================================================

let _futureActiveSub = "radar";
let _radarChart = null;
let _wiChart = null;
let _wiTimer = null;
let _jarvisVoiceOn = false;
let _jarvisRec = null;

function switchFutureSubtab(sub) {
  _futureActiveSub = sub || "radar";
  document.querySelectorAll("#futureSubtabs .subtab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.futureSub === _futureActiveSub);
  });
  ["radar", "agent", "abm", "whatif"].forEach((s) => {
    $(`future-sub-${s}`)?.classList.toggle("active", s === _futureActiveSub);
  });
  if (_futureActiveSub === "radar") loadFutureRadar();
  if (_futureActiveSub === "agent") loadFutureWaAgent();
  if (_futureActiveSub === "abm") loadFutureAbm();
  if (_futureActiveSub === "whatif") loadFutureWhatIf();
}

document.querySelectorAll("#futureSubtabs .subtab-btn").forEach((b) => {
  b.addEventListener("click", () => switchFutureSubtab(b.dataset.futureSub));
});

$("futureRefreshBtn")?.addEventListener("click", () => switchFutureSubtab(_futureActiveSub));
$("futureOpenJarvisBtn")?.addEventListener("click", () => toggleJarvisDrawer(true));

async function loadFutureLabHub() {
  switchFutureSubtab(_futureActiveSub || "radar");
}

async function loadFutureRadar() {
  try {
    const data = await api("/api/future/intent-radar?limit=40");
    const s = data.summary || {};
    if ($("radarHotCount")) $("radarHotCount").textContent = String(s.hot_count || 0);
    if ($("radarWarmCount")) $("radarWarmCount").textContent = String(s.warm_count || 0);
    if ($("radarSignals7d")) $("radarSignals7d").textContent = String(s.total_signals_7d || 0);
    if ($("radarPeakHour")) $("radarPeakHour").textContent = s.peak_hour || "10h00";
    if ($("radarAvgProbSub")) $("radarAvgProbSub").textContent = `Probabilité moy. : ${s.avg_closing_prob || 0}%`;

    const tbody = $("radarProspectsTbody");
    const rows = data.prospects || [];
    if (tbody) {
      tbody.innerHTML = rows.length
        ? rows
          .map((p) => {
            const barColor = p.closing_prob >= 70 ? "#dc2626" : p.closing_prob >= 45 ? "#d97706" : "#2563eb";
            const nba = p.next_best_action || {};
            return `
                <tr>
                  <td>
                    <div style="font-weight:700;">${esc(p.full_name)} ${p.company ? `<span class="badge badge-manual">${esc(p.company)}</span>` : ""}</div>
                    <div class="subtitle" style="font-size:11.5px;">${esc(p.trigger_signal || "")}</div>
                  </td>
                  <td>
                    <strong style="color:${barColor};">${p.closing_prob}%</strong>
                    <div class="prob-bar-wrap"><div class="prob-bar-fill" style="width:${p.closing_prob}%;background:${barColor};"></div></div>
                  </td>
                  <td>
                    <span class="badge ${p.best_channel === "whatsapp" ? "badge-st-client" : "badge-pro"}">${p.best_channel === "whatsapp" ? "💬 WhatsApp" : "✉️ Email"}</span>
                    <div class="subtitle" style="font-size:11px;margin-top:2px;">⏰ ${esc(p.best_window || "09h–12h")}</div>
                  </td>
                  <td style="white-space:nowrap;">
                    ${p.phone ? `<button type="button" class="btn btn-primary btn-sm radar-wa-btn" data-id="${p.id}" title="${esc(nba.label || "")}">💬 WhatsApp</button>` : ""}
                    ${p.email ? `<button type="button" class="btn btn-secondary btn-sm radar-em-btn" data-id="${p.id}" title="Email Direct">✉️</button>` : ""}
                    <button type="button" class="icon-btn radar-prof-btn" data-id="${p.id}" title="Fiche 360°">👁</button>
                  </td>
                </tr>
              `;
          })
          .join("")
        : '<tr><td colspan="4" class="empty-cell">Aucun signal comportemental disponible pour le moment.</td></tr>';

      tbody.querySelectorAll(".radar-wa-btn").forEach((b) => {
        b.addEventListener("click", () => {
          const p = rows.find((x) => x.id === Number(b.dataset.id));
          if (p) openWhatsAppForContact({ id: p.id, full_name: p.full_name, phone: p.phone, email: p.email });
        });
      });
      tbody.querySelectorAll(".radar-em-btn").forEach((b) => {
        b.addEventListener("click", () => {
          const p = rows.find((x) => x.id === Number(b.dataset.id));
          if (p && typeof openDirectEmailModal === "function") openDirectEmailModal({ id: p.id, full_name: p.full_name, email: p.email, company: p.company });
        });
      });
      tbody.querySelectorAll(".radar-prof-btn").forEach((b) => {
        b.addEventListener("click", () => openProfileModal(Number(b.dataset.id)));
      });
    }

    const feed = $("radarPulseFeed");
    const pulse = data.live_pulse || [];
    if (feed) {
      feed.innerHTML = pulse.length
        ? pulse
          .map(
            (ev) => `
            <div class="pulse-item">
              <span style="font-size:16px;">${ev.icon || "⚡"}</span>
              <div style="flex:1;min-width:0;">
                <div style="font-weight:600;">${esc(ev.who)}</div>
                <div class="subtitle" style="font-size:11.5px;">${esc(ev.detail)}</div>
              </div>
              <span class="subtitle" style="font-size:10.5px;white-space:nowrap;">${esc(String(ev.at || "").slice(5, 16).replace("T", " "))}</span>
            </div>
          `
          )
          .join("")
        : '<div class="empty-cell">Aucune activité comportementale récente.</div>';
    }

    const canvas = $("radarHeatmapChart");
    if (canvas && typeof Chart !== "undefined") {
      const hm = data.hourly_heatmap || [];
      if (_radarChart) _radarChart.destroy();
      _radarChart = new Chart(canvas.getContext("2d"), {
        type: "bar",
        data: {
          labels: hm.map((x) => x.hour),
          datasets: [{
            label: "Signaux détectés",
            data: hm.map((x) => x.count),
            backgroundColor: "rgba(37, 99, 235, 0.78)",
            borderRadius: 6,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
        },
      });
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

// ---------------- AGENT WHATSAPP 24/7 ----------------

async function loadFutureWaAgent() {
  try {
    const data = await api("/api/future/wa-agent");
    const cfg = data.config || {};
    if ($("fwaEnabled")) $("fwaEnabled").checked = Boolean(cfg.enabled);
    if ($("fwaMode")) $("fwaMode").value = cfg.mode || "copilot";
    if ($("fwaHours")) $("fwaHours").value = cfg.hours || "24_7";
    if ($("fwaRep")) $("fwaRep").value = cfg.rep_username || "";
    if ($("fwaEscalation")) $("fwaEscalation").value = cfg.escalation_keywords || "";

    const cnt = data.counts || {};
    if ($("fwaCountsSub")) {
      $("fwaCountsSub").textContent = `${cnt.draft || 0} brouillon(s) en attente · ${cnt.handoff || 0} escalade(s) humaine(s) · ${cnt.sent || 0} envoyé(s)`;
    }

    const container = $("fwaLogsContainer");
    const logs = data.logs || [];
    if (container) {
      container.innerHTML = logs.length
        ? logs
          .map((l) => {
            const isHandoff = l.status === "handoff";
            const isPending = l.status === "draft" || l.status === "handoff";
            const badgeCls = isHandoff ? "badge-mx-invalid" : l.status === "sent" ? "badge-st-client" : l.status === "draft" ? "badge-tag" : "badge-manual";
            return `
                <div class="fwa-log-card ${isHandoff ? "is-handoff" : ""}">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
                    <div>
                      <strong>${esc(l.crm_name || l.push_name || l.phone)}</strong>
                      <span class="subtitle" style="margin-left:6px;">${esc(l.phone)} · Intention : <strong>${esc(l.detected_intent)}</strong> (${l.confidence || 0}%)</span>
                    </div>
                    <span class="badge ${badgeCls}">${esc(String(l.status || "").toUpperCase())}</span>
                  </div>
                  <div style="padding:8px 10px;border-radius:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:12.5px;margin-bottom:8px;">
                    <strong>Message reçu :</strong> ${esc(l.incoming_text)}
                  </div>
                  ${isPending
                ? `<textarea class="input fwa-reply-edit" data-id="${l.id}" rows="3" style="font-size:12.5px;margin-bottom:8px;">${esc(l.reply_text)}</textarea>
                       <div style="display:flex;gap:8px;justify-content:flex-end;">
                         <button type="button" class="btn btn-ghost btn-sm fwa-dismiss-btn" data-id="${l.id}">✕ Ignorer</button>
                         <button type="button" class="btn btn-primary btn-sm fwa-approve-btn" data-id="${l.id}">✅ Approuver &amp; Envoyer sur WhatsApp</button>
                       </div>`
                : `<div class="subtitle" style="font-size:12px;"><strong>Réponse traitée :</strong> ${esc(l.reply_text)}</div>`}
                </div>
              `;
          })
          .join("")
        : '<div class="empty-cell">Aucune conversation enregistrée par l\'Agent 24/7 pour le moment. Utilisez le Simulateur Live ci-dessus ou activez l\'Agent !</div>';

      container.querySelectorAll(".fwa-approve-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const id = Number(btn.dataset.id);
          const ta = container.querySelector(`.fwa-reply-edit[data-id="${id}"]`);
          btn.disabled = true;
          try {
            await api(`/api/future/wa-agent/drafts/${id}/approve`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ reply_text: ta ? ta.value : undefined }),
            });
            toast("Réponse envoyée sur WhatsApp !", "success");
            loadFutureWaAgent();
          } catch (e) {
            toast(e.message, "error");
            btn.disabled = false;
          }
        });
      });
      container.querySelectorAll(".fwa-dismiss-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await api(`/api/future/wa-agent/drafts/${btn.dataset.id}/dismiss`, { method: "POST" });
          loadFutureWaAgent();
        });
      });
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

$("fwaSaveBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/future/wa-agent/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        enabled: Boolean($("fwaEnabled")?.checked),
        mode: $("fwaMode")?.value || "copilot",
        hours: $("fwaHours")?.value || "24_7",
        rep_username: ($("fwaRep")?.value || "").trim(),
        escalation_keywords: ($("fwaEscalation")?.value || "").trim(),
      }),
    });
    toast("Configuration Agent WhatsApp 24/7 enregistrée !", "success");
    loadFutureWaAgent();
  } catch (e) {
    toast(e.message, "error");
  }
});

$("fwaRefreshBtn")?.addEventListener("click", loadFutureWaAgent);

document.querySelectorAll(".fwa-sample").forEach((btn) => {
  btn.addEventListener("click", () => {
    if ($("fwaSimInput")) $("fwaSimInput").value = btn.dataset.msg || "";
    $("fwaSimBtn")?.click();
  });
});

$("fwaSimBtn")?.addEventListener("click", async () => {
  const msg = ($("fwaSimInput")?.value || "").trim();
  if (!msg) return toast("Écrivez un message prospect à simuler.", "error");
  try {
    const res = await api("/api/future/wa-agent/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: msg, push_name: "Koffi" }),
    });
    const out = $("fwaSimOutput");
    if (out) {
      out.classList.remove("hidden");
      out.innerHTML =
        `<strong>Intention :</strong> ${esc(res.intent)} (${res.confidence}%) · ${res.needs_handoff ? '<span style="color:#dc2626;font-weight:700;">🚨 ESCALADE HUMAINE</span>' : '<span style="color:#15803d;font-weight:700;">🤖 Réponse auto prête</span>'}\n\n` +
        esc(res.reply || "");
    }
  } catch (e) {
    toast(e.message, "error");
  }
});

// ---------------- GRANDS COMPTES B2B (ABM) ----------------

async function loadFutureAbm() {
  const minC = Number($("abmMinSelect")?.value || 2);
  const q = ($("abmSearchInput")?.value || "").trim();
  try {
    const data = await api(`/api/future/abm?min_contacts=${minC}&q=${encodeURIComponent(q)}&limit=50`);
    if ($("abmSummarySub")) {
      $("abmSummarySub").textContent = `${data.total_accounts || 0} entreprise(s) B2B regroupant ${(data.total_pro_contacts_in_accounts || 0).toLocaleString("fr-FR")} contacts Pro · Potentiel estimé Top 50 : ${Math.round(Number(data.total_estimated_b2b_pipeline || 0)).toLocaleString("fr-FR")} FCFA`;
    }
    const tbody = $("abmAccountsTbody");
    const accs = data.accounts || [];
    if (tbody) {
      tbody.innerHTML = accs.length
        ? accs
          .map(
            (a) => `
            <tr>
              <td>
                <div style="font-weight:700;">🏢 ${esc(a.company_name)} ${a.abm_tagged ? '<span class="badge badge-st-client">ABM Actif</span>' : ""}</div>
                <div class="subtitle" style="font-size:11.5px;">@${esc(a.domain)} <a href="${esc(safeUrl(a.website))}" target="_blank" rel="noopener noreferrer">🌐</a></div>
              </td>
              <td><strong>${a.contacts_count}</strong></td>
              <td><span class="subtitle">${a.decision_makers_count} décideur(s) · ${a.with_phone_count} tél</span></td>
              <td>
                <div>${countryFlag(a.country, "")} ${esc(a.country || "International")}</div>
                <div class="subtitle" style="font-size:11px;">${esc(a.industry || "")}</div>
              </td>
              <td>
                <strong>${a.access_power}/100</strong>
                <div class="prob-bar-wrap"><div class="prob-bar-fill" style="width:${a.access_power}%;background:#6366f1;"></div></div>
              </td>
              <td style="font-weight:700;color:#059669;">${Math.round(a.estimated_b2b_value).toLocaleString("fr-FR")} F</td>
              <td style="white-space:nowrap;">
                <button type="button" class="btn btn-secondary btn-sm abm-detail-btn" data-dom="${esc(a.domain)}">👁 Organigramme</button>
                <button type="button" class="btn btn-secondary btn-sm abm-tag-btn" data-dom="${esc(a.domain)}">🎯 Taguer</button>
                <button type="button" class="btn btn-primary btn-sm abm-pitch-btn" data-dom="${esc(a.domain)}">📄 Pitch B2B</button>
              </td>
            </tr>
          `
          )
          .join("")
        : '<tr><td colspan="7" class="empty-cell">Aucune entreprise B2B détectée avec ce seuil.</td></tr>';

      tbody.querySelectorAll(".abm-detail-btn").forEach((btn) => {
        btn.addEventListener("click", () => openAbmDetailModal(btn.dataset.dom));
      });
      tbody.querySelectorAll(".abm-tag-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            const res = await api(`/api/future/abm/${encodeURIComponent(btn.dataset.dom)}/tag`, { method: "POST" });
            toast(`Tag "${res.tag}" + Segment appliqué à ${res.contacts_tagged} contact(s) !`, "success");
            loadFutureAbm();
          } catch (e) { toast(e.message, "error"); }
        });
      });
      tbody.querySelectorAll(".abm-pitch-btn").forEach((btn) => {
        btn.addEventListener("click", () => openAbmPitchModal(btn.dataset.dom));
      });
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

async function openAbmDetailModal(domain) {
  try {
    const res = await api(`/api/future/abm/${encodeURIComponent(domain)}`);
    $("abmModalTitle").textContent = `🏢 ${res.company_name} (@${res.domain}) — ${res.contacts_count} contact(s)`;
    $("abmModalBody").innerHTML = `
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Contact</th><th>Email</th><th>Téléphone</th><th>Statut &amp; Score</th><th>Actions</th></tr></thead>
          <tbody>
            ${(res.contacts || [])
        .map(
          (c) => `
              <tr>
                <td><strong>${esc(c.full_name || "Contact Pro")}</strong><div class="subtitle" style="font-size:11px;">${esc(c.role || "")}</div></td>
                <td>${esc(c.email)}</td>
                <td>${esc(formatPhonePretty(c.phone) || "—")}</td>
                <td>${scoreBadge(c.lead_score)} ${statusBadge(c.status)}</td>
                <td>
                  <button type="button" class="icon-btn abm-c-mail" data-em="${esc(c.email)}" data-nm="${esc(c.full_name)}">✉️</button>
                  <button type="button" class="icon-btn abm-c-prof" data-id="${c.id}">👁</button>
                </td>
              </tr>`
        )
        .join("")}
          </tbody>
        </table>
      </div>`;
    $("abmModal").classList.remove("hidden");
    $("abmModalBody").querySelectorAll(".abm-c-mail").forEach((b) => {
      b.addEventListener("click", () => {
        $("abmModal").classList.add("hidden");
        if (typeof openDirectEmailModal === "function") openDirectEmailModal({ email: b.dataset.em, full_name: b.dataset.nm });
      });
    });
    $("abmModalBody").querySelectorAll(".abm-c-prof").forEach((b) => {
      b.addEventListener("click", () => {
        $("abmModal").classList.add("hidden");
        openProfileModal(Number(b.dataset.id));
      });
    });
  } catch (e) { toast(e.message, "error"); }
}

async function openAbmPitchModal(domain) {
  try {
    const res = await api(`/api/future/abm/${encodeURIComponent(domain)}/pitch`, { method: "POST" });
    $("abmModalTitle").textContent = `📄 Pitch B2B Prêt à Envoyer — ${res.company_name}`;
    $("abmModalBody").innerHTML = `
      <div style="margin-bottom:10px;">
        <strong>Objet Email :</strong>
        <input type="text" id="abmPitchSubj" class="input" value="${esc(res.subject)}" style="margin-top:4px;" />
      </div>
      <div style="margin-bottom:10px;">
        <strong>Email Exécutif :</strong>
        <textarea id="abmPitchEmail" class="input" rows="8" style="margin-top:4px;">${esc(res.email_body)}</textarea>
      </div>
      <div style="margin-bottom:12px;">
        <strong>Message d'approche WhatsApp :</strong>
        <textarea id="abmPitchWa" class="input" rows="4" style="margin-top:4px;">${esc(res.whatsapp_body)}</textarea>
      </div>
      <div style="display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap;">
        <button type="button" class="btn btn-secondary" id="abmCopyWaPitchBtn">📋 Copier WhatsApp</button>
        <button type="button" class="btn btn-secondary" id="abmCopyEmailPitchBtn">📋 Copier Email</button>
        ${res.primary_contact ? `<button type="button" class="btn btn-primary" id="abmSendDirectPitchBtn">✉️ Ouvrir Email Direct (${esc(res.primary_contact.email)})</button>` : ""}
      </div>
    `;
    $("abmModal").classList.remove("hidden");
    $("abmCopyWaPitchBtn")?.addEventListener("click", () => {
      navigator.clipboard.writeText($("abmPitchWa").value);
      toast("Message WhatsApp B2B copié !", "success");
    });
    $("abmCopyEmailPitchBtn")?.addEventListener("click", () => {
      navigator.clipboard.writeText($("abmPitchSubj").value + "\n\n" + $("abmPitchEmail").value);
      toast("Email exécutif B2B copié !", "success");
    });
    $("abmSendDirectPitchBtn")?.addEventListener("click", () => {
      const subj = $("abmPitchSubj").value;
      const body = $("abmPitchEmail").value;
      $("abmModal").classList.add("hidden");
      if (typeof openDirectEmailModal === "function") {
        openDirectEmailModal(res.primary_contact);
        setTimeout(() => {
          if ($("deSubject")) $("deSubject").value = subj;
          if ($("deBody")) $("deBody").value = body;
        }, 120);
      }
    });
  } catch (e) { toast(e.message, "error"); }
}

$("closeAbmModalBtn")?.addEventListener("click", () => $("abmModal")?.classList.add("hidden"));
$("abmRefreshBtn")?.addEventListener("click", loadFutureAbm);
$("abmMinSelect")?.addEventListener("change", loadFutureAbm);
$("abmSearchInput")?.addEventListener("keydown", (e) => { if (e.key === "Enter") loadFutureAbm(); });

// ---------------- SIMULATEUR WHAT-IF 90 JOURS ----------------

const _WI_OFFER_DEFAULTS = {
  bootcamp: { price: 10000, comm: 10 },
  bootcamp_duo: { price: 15000, comm: 10 },
  formation: { price: 35000, comm: 15 },
  ebook: { price: 5000, comm: 15 },
  b2b: { price: 350000, comm: 10 },
};

function _whatIfPayload() {
  return {
    offer_key: $("wiOfferKey")?.value || "bootcamp",
    unit_price: Number($("wiPrice")?.value || 10000),
    commission_rate: Number($("wiCommRate")?.value || 10),
    wa_per_week: Number($("wiWaRange")?.value || 250),
    wa_conv_pct: Number($("wiWaConv")?.value || 3.5),
    email_per_week: Number($("wiEmailRange")?.value || 600),
    email_conv_pct: Number($("wiEmailConv")?.value || 1.2),
  };
}

async function loadFutureWhatIf() {
  if ($("wiWaLbl")) $("wiWaLbl").textContent = $("wiWaRange")?.value || "250";
  if ($("wiWaConvLbl")) $("wiWaConvLbl").textContent = `${$("wiWaConv")?.value || "3.5"}%`;
  if ($("wiEmailLbl")) $("wiEmailLbl").textContent = $("wiEmailRange")?.value || "600";
  if ($("wiEmailConvLbl")) $("wiEmailConvLbl").textContent = `${$("wiEmailConv")?.value || "1.2"}%`;
  try {
    const res = await api("/api/future/whatif/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(_whatIfPayload()),
    });
    const c = res.ceilings || {};
    const p = res.projection_90d || {};
    if ($("whatifCeilingsSub")) {
      $("whatifCeilingsSub").textContent = `Capacité réelle actuelle : ${(c.email_contacts_total || 0).toLocaleString("fr-FR")} Emails (${(c.email_pro_count || 0).toLocaleString("fr-FR")} Pro) · ${(c.whatsapp_contacts_total || 0).toLocaleString("fr-FR")} WhatsApp`;
    }
    if ($("wiWaRange") && c.whatsapp_contacts_total) $("wiWaRange").max = String(Math.max(500, Math.min(4000, c.whatsapp_contacts_total)));
    if ($("wiEmailRange") && c.email_contacts_total) $("wiEmailRange").max = String(Math.max(1000, Math.min(8000, c.email_contacts_total)));

    if ($("wiTotalRev")) $("wiTotalRev").textContent = `${Number(p.total_revenue || 0).toLocaleString("fr-FR")} F`;
    if ($("wiTotalSalesSub")) $("wiTotalSalesSub").textContent = `${p.total_sales || 0} vente(s) · ${p.wa_sales || 0} WA + ${p.email_sales || 0} Email`;
    if ($("wiNetMargin")) $("wiNetMargin").textContent = `${Number(p.net_margin || 0).toLocaleString("fr-FR")} F`;
    if ($("wiCommSub")) $("wiCommSub").textContent = `Commissions équipe : ${Number(p.team_commissions || 0).toLocaleString("fr-FR")} F`;

    const canvas = $("wiChart");
    if (canvas && typeof Chart !== "undefined") {
      const curve = p.monthly_curve || [];
      if (_wiChart) _wiChart.destroy();
      _wiChart = new Chart(canvas.getContext("2d"), {
        type: "bar",
        data: {
          labels: curve.map((m) => m.label),
          datasets: [
            {
              label: "CA Mensuel (FCFA)",
              data: curve.map((m) => m.revenue),
              backgroundColor: "rgba(16, 185, 129, 0.78)",
              borderRadius: 6,
            },
            {
              label: "CA Cumulé (FCFA)",
              data: curve.map((m) => m.cumulative),
              type: "line",
              borderColor: "#1d4ed8",
              backgroundColor: "rgba(29, 78, 216, 0.1)",
              tension: 0.3,
              fill: true,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          scales: { y: { beginAtZero: true } },
        },
      });
    }
  } catch (e) { toast(e.message, "error"); }
}

$("wiOfferKey")?.addEventListener("change", () => {
  const d = _WI_OFFER_DEFAULTS[$("wiOfferKey").value];
  if (d) {
    if ($("wiPrice")) $("wiPrice").value = d.price;
    if ($("wiCommRate")) $("wiCommRate").value = d.comm;
  }
  loadFutureWhatIf();
});
["wiPrice", "wiCommRate", "wiWaRange", "wiWaConv", "wiEmailRange", "wiEmailConv"].forEach((id) => {
  $(id)?.addEventListener("input", () => {
    clearTimeout(_wiTimer);
    _wiTimer = setTimeout(loadFutureWhatIf, 120);
  });
});

$("wiCommitBtn")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/future/whatif/commit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(_whatIfPayload()),
    });
    toast(`🚀 Plan 90j transformé en ${res.tasks_created} tâche(s) dans Pipeline → Tâches !`, "success");
  } catch (e) { toast(e.message, "error"); }
});

// ---------------- JARVIS MSF GLOBAL VOICE & TEXT COPILOT ----------------

function toggleJarvisDrawer(forceOpen = null) {
  const dr = $("jarvisDrawer");
  if (!dr) return;
  const shouldOpen = forceOpen !== null ? forceOpen : dr.classList.contains("hidden");
  dr.classList.toggle("hidden", !shouldOpen);
  if (shouldOpen) {
    const stream = $("jarvisStream");
    if (stream && !stream.children.length) {
      runJarvisPrompt("");
    }
    setTimeout(() => $("jarvisInput")?.focus(), 80);
  }
}

$("jarvisFabBtn")?.addEventListener("click", () => toggleJarvisDrawer());
$("jarvisCloseBtn")?.addEventListener("click", () => toggleJarvisDrawer(false));
document.addEventListener("keydown", (e) => {
  if (e.altKey && (e.key === "j" || e.key === "J")) {
    e.preventDefault();
    toggleJarvisDrawer();
  }
});

$("jarvisVoiceToggle")?.addEventListener("click", () => {
  _jarvisVoiceOn = !_jarvisVoiceOn;
  if ($("jarvisVoiceToggle")) $("jarvisVoiceToggle").textContent = _jarvisVoiceOn ? "🔊" : "🔇";
  if (!_jarvisVoiceOn && window.speechSynthesis) window.speechSynthesis.cancel();
  toast(_jarvisVoiceOn ? "Voix JARVIS activée" : "Voix JARVIS coupée", "info");
});

function speakJarvisText(txt) {
  if (!_jarvisVoiceOn || !window.speechSynthesis || !txt) return;
  try {
    window.speechSynthesis.cancel();
    const utt = new SpeechSynthesisUtterance(txt);
    utt.lang = "fr-FR";
    utt.rate = 1.04;
    window.speechSynthesis.speak(utt);
  } catch (_) { }
}

async function runJarvisPrompt(promptText) {
  const stream = $("jarvisStream");
  if (!stream) return;
  const cleanPrompt = String(promptText || "").trim();
  if (cleanPrompt) {
    const uDiv = document.createElement("div");
    uDiv.className = "jarvis-msg-user";
    uDiv.textContent = cleanPrompt;
    stream.appendChild(uDiv);
  }
  try {
    const res = await api("/api/future/jarvis", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt: cleanPrompt }),
    });
    const bot = document.createElement("div");
    bot.className = "jarvis-msg-bot";
    let html = `<div style="font-weight:700;color:#38bdf8;margin-bottom:4px;">${esc(res.title || "JARVIS MSF")}</div>`;
    html += `<div>${esc(res.spoken_text || "")}</div>`;
    if ((res.kpis || []).length) {
      html += '<div class="jarvis-kpi-strip">' + res.kpis.map((k) => `<div class="jarvis-kpi-box"><div class="lbl">${esc(k.label)}</div><div class="val">${esc(k.value)}</div></div>`).join("") + "</div>";
    }
    if ((res.contacts || []).length) {
      html += res.contacts.map((c) => `
        <div class="jarvis-contact-row">
          <div style="min-width:0;flex:1;">
            <div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(c.full_name || c.email || c.phone)}</div>
            <div style="font-size:11px;color:#94a3b8;">${esc(c.company || c.country || "")} ${c.closing_prob ? `· ${c.closing_prob}%` : ""}</div>
          </div>
          <div style="display:flex;gap:4px;">
            ${c.phone ? `<button type="button" class="icon-btn j-wa" data-id="${c.id}" data-nm="${esc(c.full_name || "")}" data-ph="${esc(c.phone || "")}" data-em="${esc(c.email || "")}">💬</button>` : ""}
            <button type="button" class="icon-btn j-prof" data-id="${c.id}">👁</button>
          </div>
        </div>`).join("");
    }
    if ((res.abm_accounts || []).length) {
      html += res.abm_accounts.map((a) => `
        <div class="jarvis-contact-row">
          <div><strong>${esc(a.company_name)}</strong> <span style="color:#94a3b8;font-size:11px;">(@${esc(a.domain)})</span></div>
          <span class="badge badge-pro">${a.contacts_count} contacts</span>
        </div>`).join("");
    }
    bot.innerHTML = html;
    stream.appendChild(bot);
    stream.scrollTop = stream.scrollHeight;

    bot.querySelectorAll(".j-wa").forEach((b) => {
      b.addEventListener("click", () => openWhatsAppForContact({ id: Number(b.dataset.id), full_name: b.dataset.nm, phone: b.dataset.ph, email: b.dataset.em }));
    });
    bot.querySelectorAll(".j-prof").forEach((b) => {
      b.addEventListener("click", () => openProfileModal(Number(b.dataset.id)));
    });

    if (res.ui_action) {
      if (res.ui_action.type === "switch_tab" && res.ui_action.tab) switchTab(res.ui_action.tab);
      if (res.ui_action.type === "open_future_subtab" && res.ui_action.subtab) {
        _futureActiveSub = res.ui_action.subtab;
        switchTab("future-lab");
      }
    }
    speakJarvisText(res.spoken_text || "");
  } catch (e) {
    toast(e.message, "error");
  }
}

$("jarvisForm")?.addEventListener("submit", (e) => {
  e.preventDefault();
  const inp = $("jarvisInput");
  const txt = (inp?.value || "").trim();
  if (!txt) return;
  inp.value = "";
  runJarvisPrompt(txt);
});

document.querySelectorAll(".jarvis-qchip").forEach((b) => {
  b.addEventListener("click", () => runJarvisPrompt(b.dataset.jprompt));
});

$("jarvisMicBtn")?.addEventListener("click", () => {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    return toast("Reconnaissance vocale non supportée sur ce navigateur — tapez votre commande.", "info");
  }
  const micBtn = $("jarvisMicBtn");
  if (_jarvisRec) {
    try { _jarvisRec.stop(); } catch (_) { }
    _jarvisRec = null;
    micBtn?.classList.remove("listening");
    return;
  }
  _jarvisVoiceOn = true;
  if ($("jarvisVoiceToggle")) $("jarvisVoiceToggle").textContent = "🔊";
  const rec = new SR();
  rec.lang = "fr-FR";
  rec.interimResults = false;
  rec.maxAlternatives = 1;
  _jarvisRec = rec;
  micBtn?.classList.add("listening");
  if ($("jarvisStatusText")) $("jarvisStatusText").textContent = "🎙️ J'écoute votre commande…";
  rec.onresult = (ev) => {
    const transcript = ev.results?.[0]?.[0]?.transcript || "";
    if (transcript) runJarvisPrompt(transcript);
  };
  rec.onerror = () => {
    toast("Micro indisponible ou permission refusée.", "error");
  };
  rec.onend = () => {
    _jarvisRec = null;
    micBtn?.classList.remove("listening");
    if ($("jarvisStatusText")) $("jarvisStatusText").textContent = "IA Connectée en direct à vos 20 499 contacts";
  };
  rec.start();
});

// ==============================================================================
// ROUTINES MATIN & RAPPORTS SOIR EQUIPE (9 PROFILS MSF GROUP)
// ==============================================================================

let _topsMembers = [];
let _topsPreviewMid = null;
let _topsPreviewKind = "morning";

function switchTopsSubtab(sub) {
  document.querySelectorAll("#topsSubtabs .subtab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.topsSub === sub);
  });
  ["members", "reports", "logs"].forEach((s) => {
    $(`tops-sub-${s}`)?.classList.toggle("active", s === sub);
  });
}

document.querySelectorAll("#topsSubtabs .subtab-btn").forEach((b) => {
  b.addEventListener("click", () => switchTopsSubtab(b.dataset.topsSub));
});

async function loadTeamOpsHub() {
  try {
    const rdate = ($("topsReportDate")?.value || "").trim();
    const q = rdate ? `?date=${encodeURIComponent(rdate)}` : "";
    const data = await api(`/api/team-ops/dashboard${q}`);
    const cfg = data.settings || {};
    if ($("topsAutoEnabled")) $("topsAutoEnabled").checked = Boolean(cfg.enabled);
    if ($("topsMorningTime")) $("topsMorningTime").value = cfg.morning_time || "07:45";
    if ($("topsEveningTime")) $("topsEveningTime").value = cfg.evening_time || "17:45";
    if ($("topsRecapTime")) $("topsRecapTime").value = cfg.recap_time || "18:30";
    if ($("topsTzOffset")) $("topsTzOffset").value = String(cfg.tz_offset ?? 0);
    const activeDays = new Set(String(cfg.active_days || "mon,tue,wed,thu,fri,sat").split(",").map((x) => x.trim()));
    document.querySelectorAll(".tops-day-cb").forEach((cb) => {
      cb.checked = activeDays.has(cb.value);
    });

    const sum = data.summary || {};
    if ($("topsReportDate") && !$("topsReportDate").value && sum.date) {
      $("topsReportDate").value = sum.date;
    }
    const tot = sum.totals || {};
    if ($("topsKpiMembers")) $("topsKpiMembers").textContent = String((data.members || []).length);
    if ($("topsKpiSubmitted")) $("topsKpiSubmitted").textContent = `${sum.submitted_count || 0} / ${sum.members_count || 0}`;
    if ($("topsKpiLateSub")) {
      $("topsKpiLateSub").textContent = (sum.late_names || []).length
        ? `Manquants : ${(sum.late_names || []).slice(0, 3).join(", ")}`
        : "✅ Équipe à jour";
    }
    if ($("topsKpiContactsRdv")) $("topsKpiContactsRdv").textContent = `${tot.contacts_made || 0} · ${tot.rdv_booked || 0}`;
    if ($("topsKpiSalesSub")) $("topsKpiSalesSub").textContent = `${tot.sales_closed || 0} vente(s) déclarée(s)`;
    if ($("topsKpiRevenue")) $("topsKpiRevenue").textContent = `${Math.round((tot.cash_amount || 0) + (tot.mobile_money_amount || 0) || tot.revenue_declared || 0).toLocaleString("fr-FR")} F`;
    if ($("topsKpiCaisseSub")) $("topsKpiCaisseSub").textContent = `${tot.cash_receipts_12b || 0} reçu(s) 12B · CRM ${Math.round(tot.crm_payments_amount || 0).toLocaleString("fr-FR")} F`;

    _topsMembers = data.members || [];
    renderTopsMembers();
    renderTopsReports(sum.items || []);
    renderTopsLogs(data.logs || []);
  } catch (e) {
    toast(e.message, "error");
  }
}

function renderTopsMembers() {
  const tbody = $("topsMembersTbody");
  if (!tbody) return;
  tbody.innerHTML = _topsMembers.length
    ? _topsMembers
      .map(
        (m) => `
        <tr>
          <td>
            <div style="font-weight:700;">${esc(m.full_name)} ${m.is_director ? '<span class="badge badge-tag">Direction</span>' : ""}</div>
            <div class="subtitle" style="font-size:11.5px;">${esc(m.role_title)}</div>
          </td>
          <td>
            <div style="font-size:12.5px;font-weight:600;">${esc(m.territory || "—")}</div>
            <div class="subtitle" style="font-size:11px;">${esc(m.priority_offers || "")}</div>
          </td>
          <td>
            <div style="font-size:12px;">${m.email ? `✉️ ${esc(m.email)}` : '<span style="color:#d97706;">✉️ Email manquant</span>'}</div>
            <div style="font-size:12px;margin-top:2px;">${m.phone ? `💬 ${esc(formatPhonePretty(m.phone))}` : '<span style="color:#d97706;">💬 WhatsApp manquant</span>'}</div>
          </td>
          <td><span class="badge badge-pro">${(m.daily_tasks || []).length} tâche(s)</span></td>
          <td class="col-actions" style="white-space:nowrap;">
            <button type="button" class="btn btn-secondary btn-sm tops-prev-btn" data-id="${m.id}" title="Aperçu Email Corporate &amp; WhatsApp">👁️ Aperçu</button>
            <button type="button" class="btn btn-primary btn-sm tops-send1-btn" data-id="${m.id}" title="Envoyer le briefing matin maintenant">▶ Envoyer</button>
            <button type="button" class="icon-btn tops-copy-link" data-tok="${esc(m.report_token)}" title="Copier lien rapport 18h">🔗</button>
            <button type="button" class="icon-btn tops-edit-btn" data-id="${m.id}" title="Modifier">✎</button>
          </td>
        </tr>
      `
      )
      .join("")
    : '<tr><td colspan="5" class="empty-cell">Aucun profil configuré.</td></tr>';

  tbody.querySelectorAll(".tops-prev-btn").forEach((b) => {
    b.addEventListener("click", () => openTopsPreview(Number(b.dataset.id), "morning"));
  });
  tbody.querySelectorAll(".tops-send1-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        const res = await api("/api/team-ops/dispatch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind: "morning", member_id: Number(b.dataset.id), force: true }),
        });
        toast(`Briefing envoyé (${res.wa_sent} WA · ${res.email_sent} Email) !`, "success");
        loadTeamOpsHub();
      } catch (e) { toast(e.message, "error"); } finally { b.disabled = false; }
    });
  });
  tbody.querySelectorAll(".tops-copy-link").forEach((b) => {
    b.addEventListener("click", () => {
      const url = `${window.location.origin}/rapport-equipe/${b.dataset.tok}`;
      navigator.clipboard.writeText(url);
      toast("Lien individuel Rapport 18h copié !", "success");
    });
  });
  tbody.querySelectorAll(".tops-edit-btn").forEach((b) => {
    b.addEventListener("click", () => openTopsMemberModal(Number(b.dataset.id)));
  });
}

function renderTopsReports(items) {
  const box = $("topsReportsContainer");
  if (!box) return;
  box.innerHTML = items.length
    ? items
      .map((it) => {
        const m = it.member;
        const r = it.report;
        return `
            <div class="tops-report-card ${it.submitted ? "" : "is-missing"}">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
                <div>
                  <strong>${esc(m.full_name)}</strong>
                  <span class="subtitle" style="margin-left:6px;">${esc(m.role_title)}</span>
                </div>
                ${it.submitted
            ? `<span class="badge badge-st-client">✅ Soumis à ${esc((r.submitted_at || "").slice(11, 16))}</span>`
            : '<span class="badge badge-mx-invalid">⏳ Rapport manquant</span>'}
              </div>
              ${r
            ? `<div style="display:flex;gap:14px;flex-wrap:wrap;font-size:12.5px;margin-bottom:6px;">
                     <span>☑️ <strong>${r.completed_tasks_count}/${r.total_tasks_count}</strong> tâches</span>
                     <span>📞 <strong>${r.contacts_made}</strong> contacts</span>
                     <span>📅 <strong>${r.rdv_booked}</strong> RDV</span>
                     <span>💼 <strong>${r.sales_closed}</strong> vente(s)</span>
                     <span>💰 <strong>${Math.round(r.revenue_declared || 0).toLocaleString("fr-FR")} F</strong></span>
                     ${m.role_key === "assistante_1" ? `<span>🏦 12B: <strong>${r.cash_receipts_12b}</strong> (${Math.round((r.cash_amount || 0) + (r.mobile_money_amount || 0)).toLocaleString("fr-FR")} F)</span>` : ""}
                   </div>
                   ${r.highlights ? `<div class="subtitle" style="font-size:12px;">✨ <strong>Réussites :</strong> ${esc(r.highlights)}</div>` : ""}
                   ${r.blockers ? `<div style="font-size:12px;color:#dc2626;margin-top:2px;">🚨 <strong>Blocages :</strong> ${esc(r.blockers)}</div>` : ""}`
            : `<div class="subtitle" style="font-size:12px;">Lien personnel : <a href="/rapport-equipe/${esc(m.report_token)}" target="_blank">/rapport-equipe/${esc(m.report_token)}</a></div>`}
            </div>
          `;
      })
      .join("")
    : '<div class="empty-cell">Aucun rapport pour cette date.</div>';
}

function renderTopsLogs(logs) {
  const tbody = $("topsLogsTbody");
  if (!tbody) return;
  tbody.innerHTML = logs.length
    ? logs
      .map(
        (l) => `
        <tr>
          <td>${esc(String(l.sent_at || "").replace("T", " ").slice(0, 16))}</td>
          <td><strong>${esc(l.full_name || `#${l.member_id}`)}</strong></td>
          <td><span class="badge badge-tag">${esc(l.kind)}</span></td>
          <td><span class="badge ${l.wa_status === "sent" ? "badge-st-client" : l.wa_status === "failed" ? "badge-mx-invalid" : "badge-manual"}">${esc(l.wa_status)}</span></td>
          <td><span class="badge ${l.email_status === "sent" ? "badge-st-client" : l.email_status === "failed" ? "badge-mx-invalid" : "badge-manual"}">${esc(l.email_status)}</span></td>
          <td class="subtitle" style="font-size:11.5px;">${esc(l.error_detail || "OK")}</td>
        </tr>
      `
      )
      .join("")
    : '<tr><td colspan="6" class="empty-cell">Aucun envoi enregistré pour le moment.</td></tr>';
}

async function openTopsPreview(mid, kind = "morning") {
  _topsPreviewMid = mid;
  _topsPreviewKind = kind;
  try {
    const res = await api(`/api/team-ops/members/${mid}/preview?kind=${encodeURIComponent(kind)}`);
    $("topsPreviewTitle").textContent = `👁️ Aperçu ${kind === "evening" ? "Clôture 18h" : "Briefing Matin"} — ${res.member?.full_name || ""}`;
    $("topsPrevSubject").textContent = res.subject || "";
    $("topsWaBubble").textContent = res.whatsapp || "";
    $("topsEmailFrame").srcdoc = res.html || "";
    if ($("topsPrevReportLink")) $("topsPrevReportLink").href = `/rapport-equipe/${res.member?.report_token || ""}`;
    $("teamOpsPreviewModal")?.classList.remove("hidden");
  } catch (e) { toast(e.message, "error"); }
}

$("closeTopsPreviewBtn")?.addEventListener("click", () => $("teamOpsPreviewModal")?.classList.add("hidden"));
$("topsPrevKindMorning")?.addEventListener("click", () => { if (_topsPreviewMid) openTopsPreview(_topsPreviewMid, "morning"); });
$("topsPrevKindEvening")?.addEventListener("click", () => { if (_topsPreviewMid) openTopsPreview(_topsPreviewMid, "evening"); });

function openTopsMemberModal(mid = null) {
  const m = mid ? _topsMembers.find((x) => x.id === mid) : null;
  $("topsMemberModalTitle").textContent = m ? `✎ Modifier : ${m.full_name}` : "+ Ajouter un collaborateur";
  $("topsEditId").value = m ? m.id : "";
  $("topsEditRoleKey").value = m ? (m.role_key || "custom") : "custom";
  $("topsFullName").value = m ? (m.full_name || "") : "";
  $("topsRoleTitle").value = m ? (m.role_title || "") : "";
  $("topsEmail").value = m ? (m.email || "") : "";
  $("topsPhone").value = m ? (m.phone || "") : "";
  $("topsChannels").value = m ? (m.channels || "both") : "both";
  $("topsUsername").value = m ? (m.user_username || "") : "";
  $("topsMission").value = m ? (m.mission || "") : "";
  $("topsTerritory").value = m ? (m.territory || "") : "";
  $("topsOffers").value = m ? (m.priority_offers || "") : "";
  $("topsKpi").value = m ? (m.kpi_targets || "") : "";
  $("topsCommission").value = m ? (m.commission_rule || "") : "";
  $("topsTasksText").value = m
    ? (m.daily_tasks || []).map((t) => `${t.time || "09:00"} ${t.label || ""}`).join("\n")
    : "08:30 Briefing équipe\n09:30 Prospection terrain / relances";
  $("topsIsDirector").checked = Boolean(m?.is_director);
  $("topsIsActive").checked = m ? Boolean(m.is_active) : true;
  $("teamOpsMemberModal")?.classList.remove("hidden");
}

$("topsAddMemberBtn")?.addEventListener("click", () => openTopsMemberModal(null));
$("closeTopsMemberModalBtn")?.addEventListener("click", () => $("teamOpsMemberModal")?.classList.add("hidden"));
$("cancelTopsMemberBtn")?.addEventListener("click", () => $("teamOpsMemberModal")?.classList.add("hidden"));

$("topsMemberForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = $("topsEditId").value;
  const payload = {
    role_key: $("topsEditRoleKey").value || "custom",
    full_name: $("topsFullName").value.trim(),
    role_title: $("topsRoleTitle").value.trim(),
    email: $("topsEmail").value.trim(),
    phone: $("topsPhone").value.trim(),
    channels: $("topsChannels").value,
    user_username: $("topsUsername").value.trim(),
    mission: $("topsMission").value.trim(),
    territory: $("topsTerritory").value.trim(),
    priority_offers: $("topsOffers").value.trim(),
    kpi_targets: $("topsKpi").value.trim(),
    commission_rule: $("topsCommission").value.trim(),
    daily_tasks: $("topsTasksText").value,
    is_director: $("topsIsDirector").checked,
    is_active: $("topsIsActive").checked,
  };
  try {
    await api(id ? `/api/team-ops/members/${id}` : "/api/team-ops/members", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("teamOpsMemberModal")?.classList.add("hidden");
    toast("Profil collaborateur enregistré !", "success");
    loadTeamOpsHub();
  } catch (err) { toast(err.message, "error"); }
});

$("topsSaveScheduleBtn")?.addEventListener("click", async () => {
  const days = Array.from(document.querySelectorAll(".tops-day-cb:checked")).map((cb) => cb.value).join(",");
  try {
    await api("/api/team-ops/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        enabled: Boolean($("topsAutoEnabled")?.checked),
        morning_time: $("topsMorningTime")?.value || "07:45",
        evening_time: $("topsEveningTime")?.value || "17:45",
        recap_time: $("topsRecapTime")?.value || "18:30",
        tz_offset: Number($("topsTzOffset")?.value || 0),
        active_days: days,
      }),
    });
    toast("Planning d'envoi automatique enregistré !", "success");
    loadTeamOpsHub();
  } catch (e) { toast(e.message, "error"); }
});

$("topsSeedDefaultBtn")?.addEventListener("click", async () => {
  if (!confirm("Charger / mettre à jour les 9 profils du Plan d'Action MSF GROUP (en conservant vos emails/téléphones déjà saisis) ?")) return;
  try {
    await api("/api/team-ops/seed-default", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reset: true }),
    });
    toast("Plan opérationnel 9 membres MSF chargé !", "success");
    loadTeamOpsHub();
  } catch (e) { toast(e.message, "error"); }
});

async function runTopsWave(kind, confirmMsg) {
  if (!confirm(confirmMsg)) return;
  try {
    const res = await api("/api/team-ops/dispatch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, force: true }),
    });
    toast(`Envoi terminé : ${res.wa_sent || 0} WhatsApp · ${res.email_sent || 0} Email(s) (${res.skipped || 0} ignoré(s))`, "success");
    loadTeamOpsHub();
  } catch (e) { toast(e.message, "error"); }
}

$("topsDispatchMorningBtn")?.addEventListener("click", () => runTopsWave("morning", "Envoyer maintenant la feuille de route du matin (WhatsApp + Email) à tous les collaborateurs renseignés ?"));
$("topsDispatchEveningBtn")?.addEventListener("click", () => runTopsWave("evening", "Envoyer maintenant la demande de Rapport 18h (WhatsApp + Email) à l'équipe ?"));
$("topsDispatchRecapBtn")?.addEventListener("click", () => runTopsWave("director_recap", "Envoyer maintenant la Synthèse Exécutive Clôture 18h aux comptes Direction (Fondateur / Pro RH) ?"));
$("topsChaseLateBtn")?.addEventListener("click", () => runTopsWave("evening", "Relancer maintenant tous les membres qui n'ont pas encore soumis leur rapport du jour ?"));
$("topsRefreshReportsBtn")?.addEventListener("click", loadTeamOpsHub);

// ==============================================================================
// PACK AUTONOMIE #1 — BACKUPS, WATCHDOG WA, IMPAYÉS AUTO, FINANCE, PAIE & STOCK
// ==============================================================================
let _autoData = null;

function _autoFmtF(v) {
  return `${Math.round(Number(v || 0)).toLocaleString("fr-FR")} F`;
}

function switchAutoSubtab(sub) {
  document.querySelectorAll("#autoSubtabs .subtab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.autoSub === sub);
  });
  ["ops", "finance", "payroll", "stock", "gateway"].forEach((k) => {
    const p = $(`auto-sub-${k}`);
    if (p) p.classList.toggle("active", k === sub);
  });
  if (sub === "gateway") loadAutoGatewayTab();
}

document.querySelectorAll("#autoSubtabs .subtab-btn").forEach((b) => {
  b.addEventListener("click", () => switchAutoSubtab(b.dataset.autoSub));
});

async function loadAutonomyHub() {
  try {
    const mInput = $("autoMonthInput");
    if (mInput && !mInput.value) {
      mInput.value = new Date().toISOString().slice(0, 7);
    }
    const ym = (mInput?.value || "").trim();
    const q = ym ? `?month=${encodeURIComponent(ym)}` : "";
    const d = await api(`/api/autonomy/dashboard${q}`);
    _autoData = d;

    const cfg = d.config || {};
    const pnl = d.pnl || {};
    const inv = d.inventory || {};
    const waSt = d.wa_status || {};

    if ($("autoKpiMonthLbl")) $("autoKpiMonthLbl").textContent = d.month_ym || "Mois";
    if ($("autoPayrollMonthLbl")) $("autoPayrollMonthLbl").textContent = d.month_ym || "Mois";
    if ($("autoExportPayrollBtn")) {
      $("autoExportPayrollBtn").href = `/api/autonomy/payroll/export?month=${encodeURIComponent(d.month_ym || "")}`;
    }

    if ($("autoKpiNetProfit")) {
      $("autoKpiNetProfit").textContent = _autoFmtF(pnl.net_profit);
      $("autoKpiNetProfit").style.color = (pnl.net_profit || 0) >= 0 ? "#059669" : "#dc2626";
    }
    if ($("autoKpiMarginSub")) {
      $("autoKpiMarginSub").textContent = `Marge : ${pnl.margin_pct || 0} % · CA : ${_autoFmtF(pnl.revenue)}`;
    }
    if ($("autoKpiUnpaidTotal")) $("autoKpiUnpaidTotal").textContent = _autoFmtF(d.unpaid_total);
    if ($("autoKpiUnpaidCount")) $("autoKpiUnpaidCount").textContent = `${d.unpaid_count || 0} dossier(s) en attente`;

    const invTot = inv.totals || {};
    if ($("autoKpiStockUnits")) $("autoKpiStockUnits").textContent = String(invTot.total_units || 0);
    if ($("autoKpiStockSub")) {
      $("autoKpiStockSub").textContent = `Valeur : ${_autoFmtF(invTot.total_stock_value)} · En main rep : ${_autoFmtF(invTot.total_rep_cash_due)}`;
    }

    const waOk = (waSt.state || "").toLowerCase() === "connected";
    if ($("autoKpiHealthState")) {
      $("autoKpiHealthState").textContent = waOk ? "🟢 WhatsApp OK" : `🟠 WA: ${waSt.state || "offline"}`;
    }
    if ($("autoKpiHealthSub")) {
      $("autoKpiHealthSub").textContent = cfg.last_backup_date ? `Backup : ${cfg.last_backup_date}` : "Aucun backup récent";
    }

    // Settings inputs
    if ($("autoBackupEnabled")) $("autoBackupEnabled").checked = Boolean(cfg.backup_enabled);
    if ($("autoBackupHour")) $("autoBackupHour").value = cfg.backup_hour || "02:30";
    if ($("autoBackupKeep")) $("autoBackupKeep").value = String(cfg.backup_keep_local ?? 7);
    if ($("autoWaWatchdogEnabled")) $("autoWaWatchdogEnabled").checked = Boolean(cfg.wa_watchdog_enabled);
    if ($("autoWaAlertEmails")) $("autoWaAlertEmails").value = cfg.wa_alert_emails || "";
    if ($("autoWaCooldown")) $("autoWaCooldown").value = String(cfg.wa_cooldown_min ?? 120);
    if ($("autoUnpaidEnabled")) $("autoUnpaidEnabled").checked = Boolean(cfg.unpaid_enabled);
    if ($("autoUnpaidGrace")) $("autoUnpaidGrace").value = String(cfg.unpaid_grace_days ?? 5);
    if ($("autoUnpaidInterval")) $("autoUnpaidInterval").value = String(cfg.unpaid_interval_days ?? 7);
    if ($("autoUnpaidChannels")) $("autoUnpaidChannels").value = cfg.unpaid_channels || "both";

    renderAutoOpsTables(d);
    renderAutoFinance(d);
    renderAutoPayroll(d.payroll || []);
    renderAutoInventory(inv);
  } catch (e) {
    toast(e.message, "error");
  }
}

function renderAutoOpsTables(d) {
  const bBody = $("autoBackupsTbody");
  if (bBody) {
    const bks = d.backups || [];
    bBody.innerHTML = bks.length
      ? bks.map((b) => `
          <tr>
            <td><code>${esc(b.filename)}</code></td>
            <td>${esc(String(b.size_kb))} Ko</td>
            <td>${esc((b.modified_at || "").replace("T", " "))}</td>
            <td><a class="btn btn-secondary btn-sm" href="/api/autonomy/backup/download/${encodeURIComponent(b.filename)}">⬇ Télécharger</a></td>
          </tr>`).join("")
      : '<tr><td colspan="4" class="empty-cell">Aucune sauvegarde locale.</td></tr>';
  }

  const eBody = $("autoEventsTbody");
  if (eBody) {
    const evs = d.events || [];
    eBody.innerHTML = evs.length
      ? evs.slice(0, 15).map((ev) => `
          <tr>
            <td style="white-space:nowrap;font-size:11.5px;">${esc((ev.created_at || "").replace("T", " ").slice(0, 16))}</td>
            <td><span class="badge">${esc(ev.category)}</span></td>
            <td><div style="font-weight:600;font-size:12.5px;">${esc(ev.title)}</div>${ev.detail ? `<div class="subtitle" style="font-size:11px;">${esc(ev.detail)}</div>` : ""}</td>
          </tr>`).join("")
      : '<tr><td colspan="3" class="empty-cell">Aucun événement enregistré.</td></tr>';
  }

  const uBody = $("autoUnpaidLogsTbody");
  if (uBody) {
    const logs = d.unpaid_logs || [];
    uBody.innerHTML = logs.length
      ? logs.map((l) => `
          <tr>
            <td style="white-space:nowrap;font-size:11.5px;">${esc((l.sent_at || "").replace("T", " ").slice(0, 16))}</td>
            <td><strong>${esc(l.student_name)}</strong></td>
            <td>${esc(l.course_name)}</td>
            <td style="color:#b91c1c;font-weight:700;">${_autoFmtF(l.remaining_balance)}</td>
            <td><span class="badge">${esc(l.wa_status)}</span></td>
            <td><span class="badge">${esc(l.email_status)}</span></td>
          </tr>`).join("")
      : '<tr><td colspan="6" class="empty-cell">Aucune relance automatique pour l\'instant.</td></tr>';
  }
}

function renderAutoFinance(d) {
  const pnl = d.pnl || {};
  const cats = d.expense_categories || [];
  const catSel = $("expCategory");
  if (catSel && !catSel.options.length) {
    catSel.innerHTML = cats.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
  }
  if ($("expDate") && !$("expDate").value) {
    $("expDate").value = new Date().toISOString().slice(0, 10);
  }

  const brk = $("autoPnlBreakdown");
  if (brk) {
    const isProfit = (pnl.net_profit || 0) >= 0;
    brk.innerHTML = `
      <div class="auto-pnl-tile"><div class="subtitle">CA Encaissé (${pnl.payments_count || 0} reçus)</div><strong style="font-size:18px;color:#0284c7;">${_autoFmtF(pnl.revenue)}</strong></div>
      <div class="auto-pnl-tile"><div class="subtitle">Dépenses enregistrées</div><strong style="font-size:18px;color:#dc2626;">-${_autoFmtF(pnl.expenses_total)}</strong></div>
      <div class="auto-pnl-tile"><div class="subtitle">Paie / Commissions non comptées en dépenses</div><strong style="font-size:18px;color:#d97706;">-${_autoFmtF(pnl.unlogged_payroll)}</strong></div>
      <div class="auto-pnl-tile ${isProfit ? "is-profit" : "is-loss"}"><div class="subtitle">Résultat Net Réel (${pnl.margin_pct || 0} %)</div><strong style="font-size:19px;">${_autoFmtF(pnl.net_profit)}</strong></div>
    `;
  }
  const alDiv = $("autoPnlAlerts");
  if (alDiv) {
    alDiv.innerHTML = (pnl.alerts || []).map((a) => `<div class="badge" style="background:#fef3c7;color:#92400e;margin-right:6px;">⚠️ ${esc(a)}</div>`).join("");
  }

  const exBody = $("autoExpensesTbody");
  if (exBody) {
    const exps = d.expenses || [];
    exBody.innerHTML = exps.length
      ? exps.map((ex) => `
          <tr>
            <td>${esc(ex.expense_date)}</td>
            <td><span class="badge">${esc(ex.category)}</span></td>
            <td>${esc(ex.center || "Global")}</td>
            <td><strong>${esc(ex.label)}</strong></td>
            <td class="subtitle">${esc(ex.receipt_ref || ex.payment_method || "")}</td>
            <td style="font-weight:700;color:#dc2626;">${_autoFmtF(ex.amount)}</td>
            <td><button type="button" class="icon-btn auto-del-exp" data-id="${ex.id}" title="Supprimer">🗑️</button></td>
          </tr>`).join("")
      : '<tr><td colspan="7" class="empty-cell">Aucune dépense sur la période.</td></tr>';

    exBody.querySelectorAll(".auto-del-exp").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Supprimer cette dépense ?")) return;
        try {
          await api(`/api/autonomy/expenses/${btn.dataset.id}`, { method: "DELETE" });
          toast("Dépense supprimée.", "success");
          loadAutonomyHub();
        } catch (err) { toast(err.message, "error"); }
      });
    });
  }
}

function renderAutoPayroll(rows) {
  const tb = $("autoPayrollTbody");
  if (!tb) return;
  tb.innerHTML = rows.length
    ? rows.map((r) => `
        <tr data-pid="${r.id}">
          <td><strong>${esc(r.full_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(r.role_title || "")}</div></td>
          <td>${_autoFmtF(r.sales_revenue)}</td>
          <td><input type="number" class="input input-sm auto-pr-base" style="width:90px;" value="${Math.round(r.base_salary || 0)}" /></td>
          <td>${_autoFmtF(r.commission_amount)}</td>
          <td><input type="number" class="input input-sm auto-pr-bonus" style="width:85px;" value="${Math.round(r.bonus_amount || 0)}" /></td>
          <td><input type="number" class="input input-sm auto-pr-ded" style="width:85px;" value="${Math.round(r.deductions || 0)}" /></td>
          <td style="font-weight:800;color:#059669;">${_autoFmtF(r.net_payable)}</td>
          <td><span class="badge">${esc(r.status)}</span></td>
          <td style="white-space:nowrap;">
            <button type="button" class="btn btn-secondary btn-sm auto-pr-save" data-id="${r.id}">💾</button>
            ${r.status !== "paid" ? `<button type="button" class="btn btn-primary btn-sm auto-pr-pay" data-id="${r.id}" title="Valider &amp; passer en dépense">✓ Payer</button>` : ""}
          </td>
        </tr>`).join("")
    : '<tr><td colspan="9" class="empty-cell">Cliquez sur « Calculer / Actualiser la Paie » pour générer le mois.</td></tr>';

  tb.querySelectorAll(".auto-pr-save").forEach((btn) => {
    btn.addEventListener("click", () => _savePayrollLine(btn.dataset.id, null));
  });
  tb.querySelectorAll(".auto-pr-pay").forEach((btn) => {
    btn.addEventListener("click", () => _savePayrollLine(btn.dataset.id, "paid"));
  });
}

async function _savePayrollLine(pid, forceStatus) {
  const tr = document.querySelector(`tr[data-pid="${pid}"]`);
  if (!tr) return;
  const payload = {
    base_salary: Number(tr.querySelector(".auto-pr-base")?.value || 0),
    bonus_amount: Number(tr.querySelector(".auto-pr-bonus")?.value || 0),
    deductions: Number(tr.querySelector(".auto-pr-ded")?.value || 0),
  };
  if (forceStatus) {
    payload.status = forceStatus;
    payload.auto_log_expense = true;
  }
  try {
    await api(`/api/autonomy/payroll/${pid}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast(forceStatus === "paid" ? "Paie marquée payée et enregistrée en dépense !" : "Ligne de paie mise à jour.", "success");
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
}

function renderAutoInventory(inv) {
  const items = inv.items || [];
  const low = inv.low_stock_alerts || [];
  const ban = $("autoLowStockBanner");
  if (ban) {
    ban.innerHTML = low.length
      ? `<div class="card" style="padding:10px 14px;background:#fff7ed;border-color:#fdba74;color:#9a3412;">⚠️ <strong>Alertes stock bas :</strong> ${low.map((x) => `${esc(x.name)} (${x.stock_centers} en centres)`).join(" · ")}</div>`
      : "";
  }
  const sel = $("stkMoveItem");
  if (sel) {
    const prev = sel.value;
    sel.innerHTML = items.map((it) => `<option value="${it.id}">${esc(it.sku)} — ${esc(it.name)}</option>`).join("");
    if (prev) sel.value = prev;
  }

  const itBody = $("autoStockItemsTbody");
  if (itBody) {
    itBody.innerHTML = items.length
      ? items.map((it) => `
          <tr>
            <td><code>${esc(it.sku)}</code></td>
            <td><strong>${esc(it.name)}</strong></td>
            <td>${_autoFmtF(it.unit_price)}</td>
            <td><strong>${it.stock_avedji}</strong></td>
            <td><strong>${it.stock_agoe}</strong></td>
            <td>${it.in_rep_hands || 0}</td>
            <td style="font-weight:800;">${it.stock_total}</td>
            <td>${it.is_low_stock ? '<span class="badge" style="background:#fee2e2;color:#991b1b;">⚠️ Stock bas</span>' : '<span class="badge" style="background:#dcfce7;color:#166534;">OK</span>'}</td>
          </tr>`).join("")
      : '<tr><td colspan="8" class="empty-cell">Aucun article.</td></tr>';
  }

  const rhBody = $("autoRepHoldingsTbody");
  if (rhBody) {
    const reps = inv.rep_holdings || [];
    rhBody.innerHTML = reps.length
      ? reps.map((r) => `
          <tr>
            <td><strong>${esc(r.rep_username)}</strong></td>
            <td>${esc(r.item_name)}</td>
            <td><strong>${r.on_hand}</strong></td>
            <td style="font-weight:700;color:#b45309;">${_autoFmtF(r.cash_due_fcfa)}</td>
          </tr>`).join("")
      : '<tr><td colspan="4" class="empty-cell">Aucune dotation en cours chez les commerciaux.</td></tr>';
  }

  const mvBody = $("autoStockMovesTbody");
  if (mvBody) {
    const mvs = inv.recent_movements || [];
    mvBody.innerHTML = mvs.length
      ? mvs.slice(0, 20).map((m) => `
          <tr>
            <td style="font-size:11.5px;white-space:nowrap;">${esc((m.created_at || "").replace("T", " ").slice(0, 16))}</td>
            <td>${esc(m.item_name || m.sku || "")}</td>
            <td><span class="badge">${esc(m.movement_type)}</span></td>
            <td><strong>${m.quantity}</strong></td>
            <td>${esc(m.rep_username || m.center || "")}</td>
            <td class="subtitle">${esc(m.reference || "")}</td>
          </tr>`).join("")
      : '<tr><td colspan="6" class="empty-cell">Aucun mouvement enregistré.</td></tr>';
  }
}

$("autoRefreshBtn")?.addEventListener("click", loadAutonomyHub);
$("autoMonthInput")?.addEventListener("change", loadAutonomyHub);

async function _runAutoBackupNow() {
  try {
    toast("Sauvegarde SQLite + Google Drive en cours…", "info");
    const res = await api("/api/autonomy/backup/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ upload_to_drive: true }),
    });
    toast(`Backup créé : ${res.filename} (${res.size_kb} Ko) — ${res.drive_message || ""}`, res.drive_uploaded ? "success" : "info");
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
}

$("autoBackupNowBtn")?.addEventListener("click", _runAutoBackupNow);
$("autoRunBackupLocalDriveBtn")?.addEventListener("click", _runAutoBackupNow);

$("autoSaveConfigBtn")?.addEventListener("click", async () => {
  try {
    await api("/api/autonomy/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        backup_enabled: Boolean($("autoBackupEnabled")?.checked),
        backup_hour: $("autoBackupHour")?.value || "02:30",
        backup_keep_local: Number($("autoBackupKeep")?.value || 7),
        wa_watchdog_enabled: Boolean($("autoWaWatchdogEnabled")?.checked),
        wa_alert_emails: $("autoWaAlertEmails")?.value || "",
        wa_cooldown_min: Number($("autoWaCooldown")?.value || 120),
        unpaid_enabled: Boolean($("autoUnpaidEnabled")?.checked),
        unpaid_grace_days: Number($("autoUnpaidGrace")?.value || 5),
        unpaid_interval_days: Number($("autoUnpaidInterval")?.value || 7),
        unpaid_channels: $("autoUnpaidChannels")?.value || "both",
      }),
    });
    toast("Configuration Autonomie enregistrée !", "success");
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
});

async function _checkWaWatchdog(forceAlert) {
  try {
    const r = await api("/api/autonomy/wa-watchdog/check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force_alert: Boolean(forceAlert) }),
    });
    toast(`État WhatsApp : ${r.state}${r.alert_sent ? " · Alerte email envoyée !" : ""}`, r.connected ? "success" : "warning");
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
}

$("autoCheckWatchdogBtn")?.addEventListener("click", () => _checkWaWatchdog(false));
$("autoForceWatchdogBtn")?.addEventListener("click", () => _checkWaWatchdog(true));

$("autoRunUnpaidBtn")?.addEventListener("click", async () => {
  if (!confirm("Lancer maintenant la vague de relance courtoise (WhatsApp + Email) pour les impayés éligibles ?")) return;
  try {
    const r = await api("/api/autonomy/unpaid/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force: false }),
    });
    toast(`Relances : ${r.wa_sent || 0} WhatsApp · ${r.email_sent || 0} Email(s) (${r.skipped || 0} ignorés)`, "success");
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
});

$("autoExpenseForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/autonomy/expenses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        expense_date: $("expDate")?.value || "",
        category: $("expCategory")?.value || "Autre",
        center: $("expCenter")?.value || "Global",
        label: $("expLabel")?.value || "",
        amount: Number($("expAmount")?.value || 0),
        receipt_ref: $("expRef")?.value || "",
      }),
    });
    if ($("expLabel")) $("expLabel").value = "";
    if ($("expAmount")) $("expAmount").value = "";
    if ($("expRef")) $("expRef").value = "";
    toast("Dépense enregistrée et déduite du résultat net.", "success");
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
});

$("autoGenPayrollBtn")?.addEventListener("click", async () => {
  try {
    const ym = ($("autoMonthInput")?.value || "").trim();
    const r = await api("/api/autonomy/payroll/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ month_ym: ym }),
    });
    toast(`Paie générée pour ${r.month_ym} (${r.count} collaborateurs).`, "success");
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
});

$("autoStockMoveForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/autonomy/inventory/movements", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        item_id: Number($("stkMoveItem")?.value || 0),
        movement_type: $("stkMoveType")?.value || "in_supplier",
        center: $("stkMoveCenter")?.value || "Avédji",
        quantity: Number($("stkMoveQty")?.value || 1),
        rep_username: $("stkMoveRep")?.value || "",
        reference: $("stkMoveRef")?.value || "",
      }),
    });
    if ($("stkMoveRef")) $("stkMoveRef").value = "";
    toast("Mouvement de stock validé !", "success");
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
});

// ---------------- PASSERELLE MOBILE MONEY 24/7 ----------------
async function loadAutoGatewayTab() {
  try {
    const [cfg, sessRes] = await Promise.all([
      api("/api/payments/gateway"),
      api("/api/payments/gateway/sessions"),
    ]);
    if ($("autoGwEnabled")) $("autoGwEnabled").checked = Boolean(cfg.enabled);
    if ($("autoGwProvider")) $("autoGwProvider").value = cfg.provider || "fedapay";
    if ($("autoGwMode")) $("autoGwMode").value = cfg.mode || "sandbox";
    if ($("autoGwPublicKey")) $("autoGwPublicKey").value = cfg.public_key || "";
    if ($("autoGwSiteId")) $("autoGwSiteId").value = cfg.site_id || "";
    if ($("autoGwUrlTpl")) $("autoGwUrlTpl").value = cfg.checkout_url_template || "";
    if ($("autoGwAutoReceipt")) $("autoGwAutoReceipt").checked = Boolean(cfg.auto_send_receipt !== false);
    if ($("autoGwWebhookUrl")) $("autoGwWebhookUrl").value = cfg.webhook_url || "";

    const tb = $("autoGwSessionsTbody");
    if (tb) {
      const list = sessRes.sessions || [];
      tb.innerHTML = list.length
        ? list.map((s) => `
            <tr>
              <td style="font-size:11.5px;white-space:nowrap;">${esc((s.created_at || "").replace("T", " ").slice(0, 16))}</td>
              <td><code>${esc(s.order_ref || s.tx_reference || "")}</code></td>
              <td>${esc(s.customer_name || "—")}</td>
              <td style="font-weight:700;">${_autoFmtF(s.amount)}</td>
              <td><span class="badge">${esc(s.provider)}</span></td>
              <td>${s.status === "paid" ? '<span class="badge" style="background:#dcfce7;color:#166534;">✅ Payé</span>' : '<span class="badge">⏳ En attente</span>'}</td>
            </tr>`).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucune session en ligne générée.</td></tr>';
    }
  } catch (e) { toast(e.message, "error"); }
}

$("autoGatewayForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const body = {
      enabled: Boolean($("autoGwEnabled")?.checked),
      provider: $("autoGwProvider")?.value || "fedapay",
      mode: $("autoGwMode")?.value || "sandbox",
      public_key: $("autoGwPublicKey")?.value || "",
      site_id: $("autoGwSiteId")?.value || "",
      checkout_url_template: $("autoGwUrlTpl")?.value || "",
      auto_send_receipt: Boolean($("autoGwAutoReceipt")?.checked),
    };
    const sk = ($("autoGwSecretKey")?.value || "").trim();
    const ws = ($("autoGwWebhookSecret")?.value || "").trim();
    if (sk) body.secret_key = sk;
    if (ws) body.webhook_secret = ws;
    const res = await api("/api/payments/gateway", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if ($("autoGwWebhookUrl")) $("autoGwWebhookUrl").value = res.webhook_url || "";
    if ($("autoGwSecretKey")) $("autoGwSecretKey").value = "";
    toast("Passerelle Mobile Money enregistrée !", "success");
    loadAutoGatewayTab();
  } catch (e) { toast(e.message, "error"); }
});

$("autoGwCopyWebhookBtn")?.addEventListener("click", () => {
  const val = $("autoGwWebhookUrl")?.value || "";
  if (!val) return;
  navigator.clipboard?.writeText(val);
  toast("URL Webhook copiée !", "success");
});

$("autoGwSimulateBtn")?.addEventListener("click", async () => {
  try {
    const r = await api("/api/payments/gateway/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ amount: 10000, customer_name: "Client Test Mobile Money", course_name: "Livre Zéro Blocage (Test)" }),
    });
    toast(`Paiement automatique simulé · Reçu ${r.receipt_num || "OK"} !`, "success");
    loadAutoGatewayTab();
    loadAutonomyHub();
  } catch (e) { toast(e.message, "error"); }
});

// ==============================================================================
// PACK AUTONOMIE #2 — ACADEMIE, COHORTES, PRESENCES & CERTIFICATS OFFICIELS
// ==============================================================================
function switchAcadSubtab(sub) {
  document.querySelectorAll("#acadSubtabs .subtab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.acadSub === sub);
  });
  ["cohorts", "sessions", "certs"].forEach((k) => {
    const p = $(`acad-sub-${k}`);
    if (p) p.classList.toggle("active", k === sub);
  });
}

document.querySelectorAll("#acadSubtabs .subtab-btn").forEach((b) => {
  b.addEventListener("click", () => switchAcadSubtab(b.dataset.acadSub));
});

async function loadAcademyHub() {
  try {
    const d = await api("/api/academy/dashboard");
    const k = d.kpis || {};
    if ($("acadKpiCohorts")) $("acadKpiCohorts").textContent = String(k.active_cohorts ?? 0);
    if ($("acadKpiStudents")) $("acadKpiStudents").textContent = String(k.total_students ?? 0);
    if ($("acadKpiAttendance")) $("acadKpiAttendance").textContent = `${k.avg_attendance_pct ?? 100} %`;
    if ($("acadKpiCerts")) $("acadKpiCerts").textContent = String(k.certificates_issued ?? 0);
    if ($("sessDate") && !$("sessDate").value) $("sessDate").value = new Date().toISOString().slice(0, 10);

    const cohorts = d.cohorts || [];
    const optHtml = cohorts.map((c) => `<option value="${c.id}">${esc(c.code)} — ${esc(c.title)} (${esc(c.center)})</option>`).join("");
    if ($("enrCohortSelect")) $("enrCohortSelect").innerHTML = optHtml;
    if ($("sessCohortSelect")) $("sessCohortSelect").innerHTML = optHtml;

    const cBody = $("acadCohortsTbody");
    if (cBody) {
      cBody.innerHTML = cohorts.length
        ? cohorts.map((c) => `
            <tr>
              <td><code>${esc(c.code)}</code></td>
              <td><strong>${esc(c.title)}</strong><div class="subtitle" style="font-size:11px;">${esc(c.schedule_label || "")}</div></td>
              <td><span class="badge">${esc(c.center)}</span></td>
              <td>${esc(c.instructor_name || "—")}</td>
              <td><strong>${c.enrolled_count || 0}</strong> / ${c.capacity || 30}</td>
              <td>${c.sessions_count || 0}</td>
              <td>${c.certified_count || 0}</td>
            </tr>`).join("")
        : '<tr><td colspan="7" class="empty-cell">Aucune cohorte.</td></tr>';
    }

    const enrolls = d.enrollments || [];
    const eBody = $("acadEnrollmentsTbody");
    if (eBody) {
      eBody.innerHTML = enrolls.length
        ? enrolls.map((e) => `
            <tr data-eid="${e.id}">
              <td><strong>${esc(e.student_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(e.student_phone || e.student_email || "")}</div></td>
              <td><code>${esc(e.cohort_code || "")}</code> ${esc(e.cohort_title || "")}</td>
              <td><span class="badge">${e.attendance_pct ?? 100} % (${e.sessions_attended || 0}/${e.sessions_total || 0})</span></td>
              <td style="white-space:nowrap;">${esc(e.level_start)} → <input type="text" class="input input-sm acad-lvl-end" style="width:65px;display:inline-block;" value="${esc(e.level_end || e.level_start)}" /></td>
              <td><input type="number" class="input input-sm acad-score-end" style="width:75px;" min="0" max="100" value="${Math.round(e.score_end || 0)}" /></td>
              <td>${e.certificate_code ? `<a href="/certificat/${encodeURIComponent(e.certificate_code)}" target="_blank" class="badge" style="background:#dcfce7;color:#166534;">🎓 ${esc(e.certificate_code)}</a>` : `<span class="badge">${esc(e.status)}</span>`}</td>
              <td style="white-space:nowrap;">
                <button type="button" class="btn btn-secondary btn-sm acad-save-eval" data-id="${e.id}" title="Enregistrer niveau/score">💾</button>
                <button type="button" class="btn btn-primary btn-sm acad-cert-btn" data-id="${e.id}" title="Délivrer certificat PDF &amp; envoyer">🎓 Certifier</button>
              </td>
            </tr>`).join("")
        : '<tr><td colspan="7" class="empty-cell">Aucun apprenant inscrit.</td></tr>';

      eBody.querySelectorAll(".acad-save-eval").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const eid = btn.dataset.id;
          const tr = eBody.querySelector(`tr[data-eid="${eid}"]`);
          try {
            await api(`/api/academy/enrollments/${eid}`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                level_end: tr?.querySelector(".acad-lvl-end")?.value || "B1",
                score_end: Number(tr?.querySelector(".acad-score-end")?.value || 0),
              }),
            });
            toast("Évaluation mise à jour.", "success");
            loadAcademyHub();
          } catch (err) { toast(err.message, "error"); }
        });
      });

      eBody.querySelectorAll(".acad-cert-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const eid = btn.dataset.id;
          try {
            const res = await api(`/api/academy/enrollments/${eid}/certificate`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ send_notifications: true }),
            });
            toast(`Certificat délivré : ${res.certificate_code}`, "success");
            loadAcademyHub();
            if (res.cert_url) window.open(res.cert_url, "_blank", "noopener");
          } catch (err) { toast(err.message, "error"); }
        });
      });
    }

    const sessList = d.sessions || [];
    const sBody = $("acadSessionsTbody");
    if (sBody) {
      sBody.innerHTML = sessList.length
        ? sessList.map((s) => `
            <tr>
              <td>${esc(s.session_date)}</td>
              <td>${esc(s.cohort_title || "")}</td>
              <td><strong>${esc(s.topic)}</strong></td>
              <td><span class="badge">${s.present_count || 0} présent(s)</span></td>
              <td style="white-space:nowrap;">
                <a href="/presence/${encodeURIComponent(s.checkin_token)}" target="_blank" class="btn btn-secondary btn-sm">📱 Ouvrir Pointage QR</a>
                <button type="button" class="icon-btn acad-copy-qr" data-tok="${esc(s.checkin_token)}" title="Copier lien pointage">🔗</button>
              </td>
            </tr>`).join("")
        : '<tr><td colspan="5" class="empty-cell">Aucune séance créée.</td></tr>';

      sBody.querySelectorAll(".acad-copy-qr").forEach((btn) => {
        btn.addEventListener("click", () => {
          const u = `${window.location.origin}/presence/${btn.dataset.tok}`;
          navigator.clipboard?.writeText(u);
          toast("Lien pointage mobile copié !", "success");
        });
      });
    }

    const certs = d.certificates || [];
    const certBody = $("acadCertsTbody");
    if (certBody) {
      certBody.innerHTML = certs.length
        ? certs.map((c) => `
            <tr>
              <td><code>${esc(c.certificate_code)}</code></td>
              <td><strong>${esc(c.student_name)}</strong></td>
              <td>${esc(c.course_name || c.cohort_title || "")}</td>
              <td>${esc(c.level_start)} → <strong>${esc(c.level_end || c.level_start)}</strong> (${Math.round(c.score_end || 0)}/100 · ${c.attendance_pct ?? 100} %)</td>
              <td>${esc(c.certificate_issued_at || "")}</td>
              <td><a href="/certificat/${encodeURIComponent(c.certificate_code)}" target="_blank" class="btn btn-primary btn-sm">🏆 Voir / PDF</a></td>
            </tr>`).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucun certificat émis pour le moment.</td></tr>';
    }
  } catch (e) { toast(e.message, "error"); }
}

$("acadRefreshBtn")?.addEventListener("click", loadAcademyHub);

$("acadCohortForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/academy/cohorts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        code: $("cohCode")?.value || "",
        center: $("cohCenter")?.value || "Avédji",
        title: $("cohTitle")?.value || "",
        instructor_name: $("cohInstructor")?.value || "",
        tuition_fee: Number($("cohFee")?.value || 0),
      }),
    });
    if ($("cohTitle")) $("cohTitle").value = "";
    if ($("cohCode")) $("cohCode").value = "";
    toast("Cohorte créée !", "success");
    loadAcademyHub();
  } catch (e) { toast(e.message, "error"); }
});

$("acadEnrollForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/academy/enrollments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cohort_id: Number($("enrCohortSelect")?.value || 0),
        student_name: $("enrName")?.value || "",
        student_phone: $("enrPhone")?.value || "",
        student_email: $("enrEmail")?.value || "",
        level_start: $("enrLevel")?.value || "A1",
      }),
    });
    if ($("enrName")) $("enrName").value = "";
    if ($("enrPhone")) $("enrPhone").value = "";
    if ($("enrEmail")) $("enrEmail").value = "";
    toast("Apprenant inscrit dans la cohorte !", "success");
    loadAcademyHub();
  } catch (e) { toast(e.message, "error"); }
});

$("acadSessionForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/academy/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cohort_id: Number($("sessCohortSelect")?.value || 0),
        session_date: $("sessDate")?.value || "",
        topic: $("sessTopic")?.value || "",
      }),
    });
    if ($("sessTopic")) $("sessTopic").value = "";
    toast("Séance créée avec lien QR de pointage !", "success");
    loadAcademyHub();
  } catch (e) { toast(e.message, "error"); }
});

// ==============================================================================
// PACK AUTONOMIE #3 — GOUVERNANCE, SOP, RH, PORTAILS & CODIR HEBDO AUTO
// ==============================================================================
function switchGovSubtab(sub) {
  document.querySelectorAll("#govSubtabs .subtab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.govSub === sub);
  });
  ["score", "sop", "hr", "portals"].forEach((k) => {
    const p = $(`gov-sub-${k}`);
    if (p) p.classList.toggle("active", k === sub);
  });
}

document.querySelectorAll("#govSubtabs .subtab-btn").forEach((b) => {
  b.addEventListener("click", () => {
    switchGovSubtab(b.dataset.govSub);
    if (b.dataset.govSub === "portals") loadClientValueHub();
  });
});

async function loadGovernanceHub() {
  try {
    const [d, acad] = await Promise.all([
      api("/api/governance/dashboard"),
      api("/api/academy/dashboard"),
    ]);
    const sc = d.score || {};
    const cfg = d.settings || {};

    if ($("govKpiScore")) {
      $("govKpiScore").textContent = `${sc.score_pct ?? 0} %`;
      $("govKpiScore").style.color = (sc.score_pct || 0) >= 75 ? "#059669" : "#d97706";
    }
    if ($("govKpiScoreSub")) $("govKpiScoreSub").textContent = `${sc.passed || 0} / ${sc.total || 8} piliers actifs`;
    if ($("govKpiPending")) $("govKpiPending").textContent = String(d.pending_approvals_count || 0);
    if ($("govKpiAttendance")) $("govKpiAttendance").textContent = String((d.attendance || []).length);
    if ($("govKpiCandidates")) $("govKpiCandidates").textContent = String((d.candidates || []).length);

    if ($("govExpLimit")) $("govExpLimit").value = String(Math.round(cfg.auto_approve_expense_limit ?? 10000));
    if ($("govDiscLimit")) $("govDiscLimit").value = String(cfg.auto_approve_discount_pct ?? 5);
    if ($("govLateCutoff")) $("govLateCutoff").value = cfg.late_cutoff_time || "08:30";
    if ($("govCodirEnabled")) $("govCodirEnabled").checked = Boolean(cfg.codir_weekly_enabled);
    if ($("govCodirHour")) $("govCodirHour").value = cfg.codir_weekly_hour || "08:00";
    if ($("govCodirPreview")) $("govCodirPreview").textContent = d.codir_preview?.whatsapp || "";

    const chkDiv = $("govChecklist");
    if (chkDiv) {
      chkDiv.innerHTML = (sc.checks || []).map((c) => `
        <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-radius:8px;border:1px solid ${c.done ? "#a7f3d0" : "#fed7aa"};background:${c.done ? "#ecfdf5" : "#fff7ed"};">
          <div>
            <div style="font-weight:700;font-size:12.5px;">${c.done ? "✅" : "⏳"} ${esc(c.label)}</div>
            <div class="subtitle" style="font-size:11px;">${esc(c.tip || "")}</div>
          </div>
          <span class="badge">${c.done ? "Actif" : "À activer"}</span>
        </div>`).join("");
    }

    const sopsEl = $("govSopsList");
    if (sopsEl) {
      sopsEl.innerHTML = (d.sops || []).map((s) => `
        <div style="padding:10px 12px;border:1px solid #e2e8f0;border-radius:10px;background:#f8fafc;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <strong><code>${esc(s.code)}</code> · ${esc(s.title)}</strong>
            <span class="badge">${esc(s.owner_role)}</span>
          </div>
          <div style="font-size:12.5px;color:#334155;margin-top:4px;line-height:1.45;">${esc(s.rules_text)}</div>
        </div>`).join("");
    }

    const apBody = $("govApprovalsTbody");
    if (apBody) {
      const aps = d.approvals || [];
      apBody.innerHTML = aps.length
        ? aps.map((a) => `
            <tr>
              <td style="font-size:11.5px;">${esc((a.created_at || "").replace("T", " ").slice(0, 16))}</td>
              <td><strong>${esc(a.requester_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(a.center)}</div></td>
              <td><strong>${esc(a.title)}</strong><div class="subtitle" style="font-size:11px;">${esc(a.kind)}</div></td>
              <td style="font-weight:700;">${a.kind === "discount" ? `${a.amount} %` : _autoFmtF(a.amount)}</td>
              <td><span class="badge">${esc(a.status)}</span></td>
              <td style="white-space:nowrap;">
                ${a.status === "pending" ? `<button type="button" class="btn btn-primary btn-sm gov-ap-dec" data-id="${a.id}" data-dec="approved">✓</button> <button type="button" class="btn btn-secondary btn-sm gov-ap-dec" data-id="${a.id}" data-dec="rejected">✕</button>` : `<span class="subtitle" style="font-size:11px;">${esc(a.decided_by || "")}</span>`}
              </td>
            </tr>`).join("")
        : '<tr><td colspan="6" class="empty-cell">Aucune demande enregistrée.</td></tr>';

      apBody.querySelectorAll(".gov-ap-dec").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/governance/approvals/${btn.dataset.id}/decide`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ decision: btn.dataset.dec }),
            });
            toast("Décision enregistrée.", "success");
            loadGovernanceHub();
          } catch (err) { toast(err.message, "error"); }
        });
      });
    }

    const atBody = $("govAttendanceTbody");
    if (atBody) {
      const att = d.attendance || [];
      atBody.innerHTML = att.length
        ? att.map((x) => `
            <tr>
              <td><strong>${esc(x.full_name)}</strong></td>
              <td>${esc(x.location)}</td>
              <td>${esc(x.check_in_time || "—")}</td>
              <td>${esc(x.check_out_time || "—")}</td>
              <td><span class="badge">${esc(x.status)}</span></td>
            </tr>`).join("")
        : '<tr><td colspan="5" class="empty-cell">Aucun pointage aujourd\'hui.</td></tr>';
    }

    const cBody = $("govCandidatesTbody");
    if (cBody) {
      const cands = d.candidates || [];
      cBody.innerHTML = cands.length
        ? cands.map((c) => `
            <tr>
              <td><strong>${esc(c.full_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(c.phone)}</div></td>
              <td>${esc(c.target_role)}<div class="subtitle" style="font-size:11px;">${esc(c.zone)}</div></td>
              <td>
                <select class="input input-sm gov-cand-stage" data-id="${c.id}" style="width:120px;">
                  ${["new", "interview", "field_test", "hired", "rejected"].map((st) => `<option value="${st}" ${c.stage === st ? "selected" : ""}>${st}</option>`).join("")}
                </select>
              </td>
              <td>${c.stage !== "hired" ? `<button type="button" class="btn btn-primary btn-sm gov-hire-btn" data-id="${c.id}">🤝 Recruter</button>` : '<span class="badge" style="background:#dcfce7;color:#166534;">Dans l\'équipe</span>'}</td>
            </tr>`).join("")
        : '<tr><td colspan="4" class="empty-cell">Aucun candidat pour le moment.</td></tr>';

      cBody.querySelectorAll(".gov-cand-stage").forEach((sel) => {
        sel.addEventListener("change", async () => {
          try {
            await api(`/api/governance/hr/candidates/${sel.dataset.id}`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ stage: sel.value }),
            });
            toast("Étape candidat mise à jour.", "success");
          } catch (err) { toast(err.message, "error"); }
        });
      });

      cBody.querySelectorAll(".gov-hire-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Intégrer ce candidat directement dans l'équipe opérationnelle (Routines Matin/Soir) ?")) return;
          try {
            await api(`/api/governance/hr/candidates/${btn.dataset.id}/hire`, { method: "POST" });
            toast("Candidat recruté et ajouté dans Routines Équipe !", "success");
            loadGovernanceHub();
          } catch (err) { toast(err.message, "error"); }
        });
      });
    }

    const ipBody = $("govInstructorPortalsTbody");
    if (ipBody) {
      const cohorts = acad.cohorts || [];
      ipBody.innerHTML = cohorts.length
        ? cohorts.map((c) => `
            <tr>
              <td><code>${esc(c.code)}</code></td>
              <td><strong>${esc(c.title)}</strong></td>
              <td>${esc(c.center)}</td>
              <td><a href="/espace-formateur/${encodeURIComponent(c.code)}" target="_blank" class="btn btn-secondary btn-sm">👨‍🏫 Ouvrir /espace-formateur/${esc(c.code)}</a></td>
            </tr>`).join("")
        : '<tr><td colspan="4" class="empty-cell">Aucune cohorte active.</td></tr>';
    }
    loadClientValueHub();
  } catch (e) { toast(e.message, "error"); }
}

$("govSettingsForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/governance/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        auto_approve_expense_limit: Number($("govExpLimit")?.value || 10000),
        auto_approve_discount_pct: Number($("govDiscLimit")?.value || 5),
        late_cutoff_time: $("govLateCutoff")?.value || "08:30",
        codir_weekly_enabled: Boolean($("govCodirEnabled")?.checked),
        codir_weekly_hour: $("govCodirHour")?.value || "08:00",
      }),
    });
    toast("Règles de gouvernance enregistrées !", "success");
    loadGovernanceHub();
  } catch (e) { toast(e.message, "error"); }
});

$("govApprovalForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const r = await api("/api/governance/approvals", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        requester_name: $("apReqName")?.value || "",
        kind: $("apKind")?.value || "expense",
        center: $("apCenter")?.value || "Global",
        title: $("apTitle")?.value || "",
        amount: Number($("apAmount")?.value || 0),
      }),
    });
    if ($("apTitle")) $("apTitle").value = "";
    toast(r.status === "auto_approved" ? "✅ Auto-approuvé selon seuil SOP !" : "⏳ Demande soumise à la Direction.", "success");
    loadGovernanceHub();
  } catch (e) { toast(e.message, "error"); }
});

$("govSendCodirBtn")?.addEventListener("click", async () => {
  try {
    const r = await api("/api/governance/codir-digest/send", { method: "POST" });
    toast(`Synthèse CODIR envoyée : ${r.wa_sent || 0} WhatsApp · ${r.email_sent || 0} Email(s)`, "success");
  } catch (e) { toast(e.message, "error"); }
});

// ==============================================================================
// 5 LEVIERS DE VALEUR CLIENT — PORTAILS DRH, AUDITS B2B, BULLETINS, AVIS & PITCH
// ==============================================================================

let _currentGaoPitchData = null;

async function openGoaPitchModal(entryId) {
  try {
    const d = await api(`/api/goafrica/entry/${entryId}/pitch`);
    _currentGaoPitchData = d;
    if ($("gaoPitchTitle")) $("gaoPitchTitle").textContent = `🎯 Pitch & Devis Sectoriel — ${d.entry.company_name}`;
    if ($("gaoPitchOfferBox")) {
      const delivs = (d.offer.deliverables || []).map((x) => `<li>${esc(x)}</li>`).join("");
      $("gaoPitchOfferBox").innerHTML =
        `<div style="font-size:11px;font-weight:800;color:#006e89;text-transform:uppercase;">Offre recommandée · ${esc(d.offer.vertical)}</div>` +
        `<div style="font-size:15px;font-weight:800;margin:2px 0 4px;">${esc(d.offer.offer_title)}</div>` +
        `<ul style="margin:4px 0 0 18px;padding:0;font-size:12.5px;color:#334155;">${delivs}</ul>`;
    }
    if ($("gaoWaPitchText")) $("gaoWaPitchText").value = d.whatsapp_pitch || "";
    if ($("gaoOpenWaPitchBtn")) {
      $("gaoOpenWaPitchBtn").href = d.wa_share_url || `https://wa.me/?text=${encodeURIComponent(d.whatsapp_pitch || "")}`;
    }
    if ($("gaoEmPitchSubject")) $("gaoEmPitchSubject").value = d.email_subject || "";
    if ($("gaoEmPitchBody")) $("gaoEmPitchBody").value = d.email_body || "";
    if ($("gaoQuoteHint")) {
      $("gaoQuoteHint").textContent = `Proposition suggérée : ${d.suggested_quote?.total_fmt || ""}`;
    }
    $("gaoPitchModal")?.classList.remove("hidden");
  } catch (e) {
    toast(e.message || "Erreur chargement pitch sectoriel.", "error");
  }
}

$("closeGaoPitchBtn")?.addEventListener("click", () => $("gaoPitchModal")?.classList.add("hidden"));
$("gaoCopyWaPitchBtn")?.addEventListener("click", () => {
  navigator.clipboard.writeText($("gaoWaPitchText")?.value || "");
  toast("Pitch WhatsApp copié !", "success");
});
$("gaoCopyEmPitchBtn")?.addEventListener("click", () => {
  const txt = `${$("gaoEmPitchSubject")?.value || ""}\n\n${$("gaoEmPitchBody")?.value || ""}`;
  navigator.clipboard.writeText(txt);
  toast("Email B2B copié !", "success");
});
$("gaoSendEmPitchBtn")?.addEventListener("click", () => {
  if (!_currentGaoPitchData) return;
  const e = _currentGaoPitchData.entry;
  if (!e.email) {
    toast("Cette entreprise n'a pas encore d'email — cliquez d'abord sur ✨ Enrichir.", "error");
    return;
  }
  $("gaoPitchModal")?.classList.add("hidden");
  if (typeof openDirectEmailModal === "function") {
    openDirectEmailModal({ email: e.email, name: e.company_name });
    if ($("deSubject")) $("deSubject").value = $("gaoEmPitchSubject")?.value || "";
    if ($("deBody")) $("deBody").value = $("gaoEmPitchBody")?.value || "";
  }
});
$("gaoCreateQuoteBtn")?.addEventListener("click", async () => {
  if (!_currentGaoPitchData?.entry?.id) return;
  const btn = $("gaoCreateQuoteBtn");
  btn.disabled = true;
  try {
    const res = await api(`/api/goafrica/entry/${_currentGaoPitchData.entry.id}/create-quote`, { method: "POST" });
    toast(`Devis ${res.quote?.quote_num} créé !`, "success");
    if (res.quote_url) window.open(res.quote_url, "_blank", "noopener");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
});

async function loadClientValueHub() {
  if (!$("cvPortalsTbody") && !$("cvAuditsTbody")) return;
  try {
    const d = await api("/api/value/dashboard");
    const rs = d.reviews_summary || {};
    if ($("cvReviewsSummaryBadge")) {
      $("cvReviewsSummaryBadge").textContent = rs.total
        ? `★ ${rs.avg_stars}/5 · NPS ${rs.nps_score}${rs.open_alerts_count ? ` · ${rs.open_alerts_count} alerte(s)` : ""}`
        : "Aucun avis";
    }

    const pBody = $("cvPortalsTbody");
    if (pBody) {
      const portals = d.portals || [];
      pBody.innerHTML = portals.length
        ? portals.map((p) => `
            <tr>
              <td><strong>${esc(p.company_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(p.program_focus || "")}</div></td>
              <td>${esc(p.contact_name || "—")}<div class="subtitle" style="font-size:11px;">${esc(p.contact_email || "")}</div></td>
              <td>${p.cohort_code ? `<code>${esc(p.cohort_code)}</code>` : "—"}</td>
              <td><a href="${esc(p.portal_url)}" target="_blank" class="btn btn-secondary btn-xs">🏢 Ouvrir</a> <button type="button" class="btn btn-ghost btn-xs cv-copy-url" data-url="${esc(p.portal_url)}">📋</button></td>
              <td><button type="button" class="icon-btn danger cv-del-portal" data-id="${p.id}" title="Supprimer">🗑</button></td>
            </tr>`).join("")
        : '<tr><td colspan="5" class="empty-cell">Aucun portail DRH créé pour le moment.</td></tr>';
      pBody.querySelectorAll(".cv-copy-url").forEach((b) => {
        b.addEventListener("click", () => {
          navigator.clipboard.writeText(b.dataset.url || "");
          toast("Lien Portail DRH copié !", "success");
        });
      });
      pBody.querySelectorAll(".cv-del-portal").forEach((b) => {
        b.addEventListener("click", async () => {
          if (!confirm("Supprimer ce portail DRH ?")) return;
          await api(`/api/value/corporate-portals/${b.dataset.id}`, { method: "DELETE" });
          loadClientValueHub();
        });
      });
    }

    const aBody = $("cvAuditsTbody");
    if (aBody) {
      const audits = d.audits || [];
      aBody.innerHTML = audits.length
        ? audits.map((a) => `
            <tr>
              <td><strong>${esc(a.company_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(a.sector_label)} · ${esc(a.country)}</div></td>
              <td><span class="badge">${a.overall_score}/100</span></td>
              <td style="font-size:12px;">${esc(a.fcfa_saved_fmt)}/m</td>
              <td><a href="${esc(a.report_url)}" target="_blank" class="btn btn-secondary btn-xs">📄 PDF</a></td>
            </tr>`).join("")
        : '<tr><td colspan="4" class="empty-cell">Aucun diagnostic reçu.</td></tr>';
    }

    const bBody = $("cvBulletinsTbody");
    if (bBody) {
      const buls = d.bulletins || [];
      bBody.innerHTML = buls.length
        ? buls.map((b) => `
            <tr>
              <td><strong>${esc(b.student_name)}</strong><div class="subtitle" style="font-size:11px;">${esc(b.cohort_code || "")}</div></td>
              <td>${esc(b.month_label)}</td>
              <td><strong>${b.avg_score_20}/20</strong></td>
              <td style="white-space:nowrap;">
                <a href="${esc(b.bulletin_url)}" target="_blank" class="btn btn-secondary btn-xs">📄 PDF</a>
                <a href="${esc(b.wa_share_url)}" target="_blank" class="btn btn-primary btn-xs">💬 WA</a>
              </td>
            </tr>`).join("")
        : '<tr><td colspan="4" class="empty-cell">Aucun bulletin émis.</td></tr>';
    }

    const rBody = $("cvReviewsTbody");
    if (rBody) {
      const revs = d.reviews || [];
      rBody.innerHTML = revs.length
        ? revs.map((r) => {
          const isOpenAlert = Number(r.needs_attention) === 1 && !r.resolved_at;
          return `
            <tr style="${isOpenAlert ? "background:#fef2f2;" : ""}">
              <td><strong>${esc(r.reviewer_name)}</strong><div class="subtitle" style="font-size:11px;">${esc((r.created_at || "").slice(0, 10))}</div></td>
              <td style="font-size:12px;">${esc(r.program_name || "—")}</td>
              <td style="white-space:nowrap;"><strong>${"★".repeat(Number(r.rating_stars || 0))}</strong> <span class="badge">NPS ${r.nps_score}</span></td>
              <td style="font-size:12px;max-width:260px;">${esc(r.comment || "")}</td>
              <td>
                ${isOpenAlert
              ? `<button type="button" class="btn btn-danger btn-xs cv-resolve-rev" data-id="${r.id}">⚠️ Traiter</button>`
              : (Number(r.is_public_ready) === 1 ? '<span class="badge badge-st-client">✅ Témoignage</span>' : '<span class="subtitle">OK</span>')}
              </td>
            </tr>`;
        }).join("")
        : '<tr><td colspan="5" class="empty-cell">Aucun avis enregistré pour le moment.</td></tr>';
      rBody.querySelectorAll(".cv-resolve-rev").forEach((b) => {
        b.addEventListener("click", async () => {
          await api(`/api/value/reviews/${b.dataset.id}/resolve`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ note: "Pris en charge par la Direction" }),
          });
          toast("Alerte avis marquée comme traitée.", "success");
          loadClientValueHub();
        });
      });
    }
    loadCommerceSuiteCensus();
  } catch (_) { }
}

$("copyAuditUrlBtn")?.addEventListener("click", () => {
  navigator.clipboard.writeText(`${window.location.origin}/audit-entreprise`);
  toast("Lien Diagnostic Express B2B copié !", "success");
});
$("copyAvisUrlBtn")?.addEventListener("click", () => {
  navigator.clipboard.writeText(clientPublicUrl("/avis"));
  toast("Lien Avis & NPS copié !", "success");
});
$("cvPortalForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const res = await api("/api/value/corporate-portals", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        company_name: $("cvPortalCompany")?.value || "",
        contact_name: $("cvPortalContact")?.value || "",
        contact_email: $("cvPortalEmail")?.value || "",
        cohort_code: $("cvPortalCohort")?.value || "",
      }),
    });
    if ($("cvPortalCompany")) $("cvPortalCompany").value = "";
    if ($("cvPortalContact")) $("cvPortalContact").value = "";
    if ($("cvPortalEmail")) $("cvPortalEmail").value = "";
    if ($("cvPortalCohort")) $("cvPortalCohort").value = "";
    toast(`Portail DRH créé : ${res.portal_url}`, "success");
    loadClientValueHub();
  } catch (e) {
    toast(e.message, "error");
  }
});

// ==============================================================================
// MSF COMMERCE SUITE — RECENSEMENT TERRAIN BOUTIQUES, RESTAURANTS & PRESSINGS
// ==============================================================================

async function loadCommerceSuiteCensus() {
  const tbody = $("csCensusTbody");
  if (!tbody) return;
  const params = new URLSearchParams();
  const bt = ($("csFilterType")?.value || "").trim();
  const il = ($("csFilterInterest")?.value || "").trim();
  const q = ($("csFilterSearch")?.value || "").trim();
  if (bt) params.set("business_type", bt);
  if (il) params.set("interest_level", il);
  if (q) params.set("q", q);
  try {
    const d = await api(`/api/commerce-suite/census?${params.toString()}`);
    const s = d.summary || {};
    if ($("csKpiTotal")) $("csKpiTotal").textContent = String(s.total || 0);
    if ($("csKpiSplitSub")) $("csKpiSplitSub").textContent = `${s.boutiques || 0} bout. · ${s.restaurants || 0} rest. · ${s.pressings || 0} press.`;
    if ($("csKpiHot")) $("csKpiHot").textContent = String(s.hot_count || 0);
    if ($("csKpiDemos")) $("csKpiDemos").textContent = String(s.demos_count || 0);
    if ($("csKpiSigned")) $("csKpiSigned").textContent = String(s.signed_count || 0);
    if ($("csKpiPipeline")) $("csKpiPipeline").textContent = s.pipeline_fmt || "0 FCFA";

    const items = d.items || [];
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Aucune structure recensée avec ces filtres.</td></tr>';
      return;
    }
    const statusOpts = [
      ["recense", "Recensé"],
      ["demo_planifiee", "Démo planifiée"],
      ["devis_envoye", "Devis envoyé"],
      ["client_signe", "Client signé ✅"],
      ["perdu", "Sans suite"],
    ];
    tbody.innerHTML = items.map((it) => {
      const intBadge = it.interest_level === "chaud"
        ? '<span class="badge" style="background:#fef2f2;color:#991b1b;">🔥 Chaud</span>'
        : (it.interest_level === "tiede"
          ? '<span class="badge" style="background:#fffbeb;color:#92400e;">🟡 Tiède</span>'
          : '<span class="badge badge-manual">🔵 Froid</span>');
      return `
        <tr>
          <td>
            <strong>${esc(it.business_icon || "🏪")} ${esc(it.business_name)}</strong>
            <div class="subtitle" style="font-size:11px;">${esc(it.business_type_short)} · ${esc(it.district || it.city || "")} · Score ${it.priority_score}</div>
          </td>
          <td>${esc(it.owner_name || "Gérant")}<div class="subtitle" style="font-size:11px;">${esc(it.owner_phone || it.owner_email || "")}</div></td>
          <td>${intBadge}<div class="subtitle" style="font-size:11px;">${esc(it.pack_setup_fmt)} (${esc(it.recommended_pack)})</div></td>
          <td>${it.rep_username ? `<code>${esc(it.rep_username)}</code>` : '<span class="subtitle">—</span>'}</td>
          <td>
            <select class="select input-sm cs-status-sel" data-id="${it.id}" style="min-width:130px;font-size:11.5px;">
              ${statusOpts.map(([k, lbl]) => `<option value="${k}" ${it.status === k ? "selected" : ""}>${lbl}</option>`).join("")}
            </select>
          </td>
          <td class="col-actions" style="white-space:nowrap;">
            <a href="${esc(it.wa_share_url)}" target="_blank" rel="noopener" class="icon-btn" title="Envoyer la plaquette sur WhatsApp">💬</a>
            ${it.quote_url
          ? `<a href="${esc(it.quote_url)}" target="_blank" rel="noopener" class="icon-btn" title="Ouvrir le devis existant">📄</a>`
          : `<button type="button" class="icon-btn cs-quote-btn" data-id="${it.id}" title="Générer un Devis Proforma 1-clic">🧾</button>`}
          </td>
        </tr>`;
    }).join("");

    tbody.querySelectorAll(".cs-status-sel").forEach((sel) => {
      sel.addEventListener("change", async () => {
        try {
          await api(`/api/commerce-suite/census/${sel.dataset.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: sel.value }),
          });
          toast("Statut mis à jour !", "success");
          loadCommerceSuiteCensus();
        } catch (err) { toast(err.message, "error"); }
      });
    });
    tbody.querySelectorAll(".cs-quote-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          const res = await api(`/api/commerce-suite/census/${btn.dataset.id}/create-quote`, { method: "POST" });
          toast(`Devis ${res.quote?.quote_num} créé !`, "success");
          if (res.quote_url) window.open(res.quote_url, "_blank", "noopener");
          loadCommerceSuiteCensus();
        } catch (err) { toast(err.message, "error"); }
        finally { btn.disabled = false; }
      });
    });
  } catch (_) { }
}

$("copyCsOfferUrlBtn")?.addEventListener("click", () => {
  navigator.clipboard.writeText(`${window.location.origin}/offre-gestion-commerce`);
  toast("Lien Plaquette Mini-App Commerce copié !", "success");
});
$("copyCsCensusUrlBtn")?.addEventListener("click", () => {
  navigator.clipboard.writeText(`${window.location.origin}/recensement-commerce`);
  toast("Lien Fiche Recensement Terrain copié !", "success");
});
$("csRefreshBtn")?.addEventListener("click", loadCommerceSuiteCensus);
$("csFilterType")?.addEventListener("change", loadCommerceSuiteCensus);
$("csFilterInterest")?.addEventListener("change", loadCommerceSuiteCensus);
$("csFilterSearch")?.addEventListener("input", () => {
  clearTimeout(window._csSearchT);
  window._csSearchT = setTimeout(loadCommerceSuiteCensus, 220);
});




