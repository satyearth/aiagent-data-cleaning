(() => {
  "use strict";

  const ICONS = {
    table: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M3 15h18M9 10v10"/></svg>',
    panel: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/></svg>',
    plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M12 5v14M5 12h14"/></svg>',
    settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01A1.65 1.65 0 0 0 9 3.09V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
    moon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
    sun: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>',
    upload: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>',
    paperclip: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg>',
    "arrow-up": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>',
    "chevron-down": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><polyline points="6 9 12 15 18 9"/></svg>',
    x: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
    trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14H6L5 6m5 0V4h4v2"/></svg>',
    more: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/></svg>',
  };

  const state = {
    theme: "light",
    chats: [],
    activeId: null,
    chat: null,
    provider: { offline: true, label: "Offline rules", model: "" },
    operations: {},
    formats: ["csv", "xlsx", "json", "parquet"],
    tab: "overview",
    previewRevealed: false,
    previewData: null,
    providersCache: null,
    settingsSection: "providers",
    selectedProviderId: "NVIDIA",
    discoveredModels: [],
  };

  const $ = (sel) => document.querySelector(sel);
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

  function hydrateIcons(root = document) {
    root.querySelectorAll("[data-icon]").forEach((el) => {
      const svg = ICONS[el.dataset.icon];
      if (svg && !el.querySelector("svg")) {
        el.insertAdjacentHTML("afterbegin", svg);
      }
    });
  }

  let toastTimer = null;
  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: opts.body instanceof FormData ? undefined : { "Content-Type": "application/json" },
      ...opts,
    });
    const isJson = (res.headers.get("content-type") || "").includes("application/json");
    const data = isJson ? await res.json() : null;
    if (!res.ok) {
      throw new Error((data && data.detail) || `Request failed (${res.status})`);
    }
    return data;
  }

  function applyTheme(theme) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = state.theme;
    const btn = $("#theme-toggle");
    $("#theme-label").textContent = state.theme === "dark" ? "Light mode" : "Dark mode";
    const iconSpan = btn.querySelector("[data-icon]");
    iconSpan.dataset.icon = state.theme === "dark" ? "sun" : "moon";
    iconSpan.innerHTML = ICONS[iconSpan.dataset.icon];
  }

  async function loadState() {
    const data = await api("/api/state");
    applyTheme(data.theme);
    state.chats = data.chats;
    state.activeId = data.active_id;
    state.chat = data.active_chat;
    state.provider = data.provider;
    state.operations = data.operations;
    state.formats = data.formats;
    render();
  }

  function renderSidebar() {
    const wrap = $("#history");
    wrap.innerHTML = state.chats
      .map(
        (c) => `
      <div class="history-row ${c.id === state.activeId ? "active" : ""}">
        <button type="button" class="chat-link" data-select="${esc(c.id)}">${esc(c.title)}</button>
        <button type="button" class="icon-btn" title="Rename" aria-label="Rename ${esc(c.title)}" data-rename="${esc(c.id)}" data-icon="more"></button>
        <button type="button" class="icon-btn" title="Delete" aria-label="Delete ${esc(c.title)}" data-delete="${esc(c.id)}" data-icon="trash"></button>
      </div>`
      )
      .join("");
    hydrateIcons(wrap);
    wrap.querySelectorAll("[data-select]").forEach((b) =>
      b.addEventListener("click", async () => {
        const id = b.dataset.select;
        await api(`/api/chats/${id}/select`, { method: "POST" });
        state.previewRevealed = false;
        state.previewData = null;
        $("#shell").classList.remove("mobile-open");
        await loadState();
      })
    );
    wrap.querySelectorAll("[data-rename]").forEach((b) =>
      b.addEventListener("click", () => {
        const id = b.dataset.rename;
        const cur = state.chats.find((x) => x.id === id);
        openConfirm("Rename chat", "Use letters, numbers, spaces or hyphens.", async (val) => {
          await api(`/api/chats/${id}`, { method: "PATCH", body: JSON.stringify({ title: val }) });
          await loadState();
        }, { input: cur ? cur.title : "" });
      })
    );
    wrap.querySelectorAll("[data-delete]").forEach((b) =>
      b.addEventListener("click", () => {
        const id = b.dataset.delete;
        openConfirm("Delete chat?", "This removes the conversation and any in-memory dataset for this chat.", async () => {
          await api(`/api/chats/${id}`, { method: "DELETE" });
          await loadState();
        });
      })
    );
  }

  function renderTopbar() {
    $("#chat-title").textContent = state.chat ? state.chat.title : "New chat";
    const p = state.provider;
    $("#model-dot").classList.toggle("off", p.offline);
    $("#model-name").textContent = p.offline ? "Offline rules" : p.model || p.label;
    $("#model-provider").textContent = p.offline ? "Local only" : p.label;
  }

  function renderOverview(chat) {
    const prof = chat.profile;
    const missingCols = prof.details.filter((d) => d.missing > 0).sort((a, b) => b.missing_pct - a.missing_pct).slice(0, 8);
    const typeEntries = Object.entries(prof.type_counts || {});
    const maxType = Math.max(1, ...typeEntries.map(([, v]) => v));

    const missingBars = missingCols.length
      ? missingCols
          .map(
            (c) => `<div class="bar-row"><span>Col ${c.position}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, c.missing_pct)}%"></div></div><span class="num">${c.missing_pct}%</span></div>`
          )
          .join("")
      : '<p class="muted">No missing values detected.</p>';

    const typeBars = typeEntries
      .map(
        ([k, v]) => `<div class="bar-row"><span>${esc(k)}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.round((v / maxType) * 100)}%"></div></div><span class="num">${v}</span></div>`
      )
      .join("");

    $("#tab-overview").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Rows</div><div class="kpi-value">${prof.rows.toLocaleString()}</div></div>
        <div class="kpi-card"><div class="kpi-label">Columns</div><div class="kpi-value">${prof.columns.toLocaleString()}</div></div>
        <div class="kpi-card"><div class="kpi-label">Missing cells</div><div class="kpi-value">${prof.missing.toLocaleString()}</div></div>
        <div class="kpi-card"><div class="kpi-label">Duplicate rows</div><div class="kpi-value">${prof.duplicates.toLocaleString()}</div></div>
      </div>
      <div class="chart-grid">
        <div class="panel"><h3>Missing values by column</h3>${missingBars}</div>
        <div class="panel"><h3>Data type distribution</h3>${typeBars}</div>
      </div>
      <div class="panel">
        <h3>Quick actions</h3>
        <div class="action-row" style="margin-top:0">
          <button type="button" class="btn primary small" id="qa-plan">Review cleaning plan</button>
          <button type="button" class="btn secondary small" id="qa-missing">Missing values</button>
          <button type="button" class="btn secondary small" id="qa-dups">Find duplicates</button>
          <button type="button" class="btn secondary small" id="qa-quality">Quality report</button>
        </div>
      </div>`;

    $("#qa-plan").addEventListener("click", () => runPlan("general"));
    $("#qa-missing").addEventListener("click", () => sendPrompt("Show missing values"));
    $("#qa-dups").addEventListener("click", () => sendPrompt("Find duplicates"));
    $("#qa-quality").addEventListener("click", () => sendPrompt("Generate data quality report"));
  }

  function renderPreview(chat) {
    const el = $("#tab-preview");
    if (!state.previewRevealed) {
      el.innerHTML = `
        <div class="panel">
          <h3>Local data preview</h3>
          <p class="muted" style="margin-bottom:12px">Values stay hidden until you explicitly reveal them on this screen. Headers are shown anonymously by column position.</p>
          <button type="button" class="btn primary small" id="btn-reveal">Reveal up to 50 rows</button>
        </div>`;
      $("#btn-reveal").addEventListener("click", async () => {
        try {
          state.previewData = await api(`/api/chats/${chat.id}/preview?reveal=true&limit=50`);
          state.previewRevealed = true;
          renderPreview(chat);
        } catch (err) { toast(err.message); }
      });
      return;
    }
    const p = state.previewData || { columns: [], rows: [] };
    const head = p.columns.map((c) => `<th>${esc(c)}</th>`).join("");
    const body = p.rows.map((r) => `<tr>${r.map((v) => `<td>${v === null ? '<span class="muted">null</span>' : esc(v)}</td>`).join("")}</tr>`).join("");
    el.innerHTML = `
      <div class="panel" style="display:flex;justify-content:space-between;align-items:center;padding:10px 14px">
        <span class="muted">Showing ${p.rows.length} of ${p.total_rows || 0} rows (anonymous column positions)</span>
        <button type="button" class="btn secondary small" id="btn-hide">Hide values</button>
      </div>
      <div class="table-scroll"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
    $("#btn-hide").addEventListener("click", () => {
      state.previewRevealed = false;
      state.previewData = null;
      renderPreview(chat);
    });
  }

  function renderFindings(chat) {
    const prof = chat.profile;
    const rows = prof.details
      .map(
        (c) => `<tr>
        <td>Col ${c.position}${c.identifier ? ' <span class="badge">ID</span>' : ""}</td>
        <td>${esc(c.kind)}</td>
        <td>${esc(c.dtype)}</td>
        <td class="num">${c.missing} (${c.missing_pct}%)</td>
        <td class="num">${c.unique}</td>
        <td>${c.issues.length ? c.issues.map((i) => `<span class="badge warn">${esc(i)}</span>`).join("") : '<span class="muted">—</span>'}</td>
      </tr>`
      )
      .join("");
    $("#tab-findings").innerHTML = `
      <div class="table-scroll">
        <table>
          <thead><tr><th>Column</th><th>Kind</th><th>Dtype</th><th class="num">Missing</th><th class="num">Unique</th><th>Issues</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function renderPlan(chat) {
    const el = $("#tab-plan");
    if (chat.pending) {
      const p = chat.pending;
      el.innerHTML = `
        <div class="panel">
          <h3>Pending operation: ${esc(p.operation.replace(/_/g, " "))}</h3>
          <p class="muted">${esc(p.reason)}</p>
          <p style="margin-top:8px">Affected rows: <strong>${p.rows}</strong> · Resulting shape: <strong>${p.shape[0]} × ${p.shape[1]}</strong></p>
          ${p.failures ? `<div class="notice danger">${p.failures} conversion failure(s) block this change.</div>` : ""}
          <div class="action-row">
            <button type="button" class="btn primary small" id="op-approve" ${p.executable ? "" : "disabled"}>Approve change</button>
            <button type="button" class="btn secondary small" id="op-cancel">Cancel</button>
          </div>
        </div>`;
      $("#op-approve").addEventListener("click", async () => {
        try {
          await api(`/api/chats/${chat.id}/proposal/resolve`, { method: "POST", body: JSON.stringify({ approved: true }) });
          toast("Change applied.");
          await loadState();
        } catch (err) { toast(err.message); }
      });
      $("#op-cancel").addEventListener("click", async () => {
        await api(`/api/chats/${chat.id}/proposal/resolve`, { method: "POST", body: JSON.stringify({ approved: false }) });
        await loadState();
      });
      return;
    }

    if (!chat.batch) {
      el.innerHTML = `
        <div class="panel">
          <h3>Generate a cleaning plan</h3>
          <p class="muted" style="margin-bottom:12px">Plans run locally and never modify your data until you explicitly approve.</p>
          <div class="action-row" style="margin-top:0">
            <button type="button" class="btn primary small" data-goal="general">General cleanup</button>
            <button type="button" class="btn secondary small" data-goal="missing">Missing values</button>
            <button type="button" class="btn secondary small" data-goal="dates">Dates</button>
            <button type="button" class="btn secondary small" data-goal="sql">Prepare for SQL</button>
            <button type="button" class="btn secondary small" data-goal="text">Text &amp; case</button>
          </div>
        </div>`;
      el.querySelectorAll("[data-goal]").forEach((b) =>
        b.addEventListener("click", () => runPlan(b.dataset.goal))
      );
      return;
    }

    const b = chat.batch;
    const stepsHtml = b.steps.length
      ? b.steps
          .map(
            (s) => `
          <div class="plan-step">
            <input type="checkbox" data-step="${s.index}" ${s.enabled ? "checked" : ""}>
            <div class="plan-step-body">
              <div class="plan-step-title">${esc(s.operation.replace(/_/g, " "))} <span class="badge">${esc(s.group)}</span>${s.columns.length ? `<span class="badge">Col ${s.columns.join(", ")}</span>` : ""}</div>
              <div class="muted">${esc(s.reason)} · ${s.rows} affected row(s)</div>
              ${s.warnings.map((w) => `<div class="muted" style="color:var(--warn)">${esc(w)}</div>`).join("")}
            </div>
          </div>`
          )
          .join("")
      : '<p class="muted">No automated steps needed for this goal.</p>';

    el.innerHTML = `
      <div class="panel">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px">
          <h3>Cleaning plan · ${esc(b.goal)} <span class="badge">${esc(b.source)}</span></h3>
          <span class="muted">${b.before[0]}×${b.before[1]} → ${b.after[0]}×${b.after[1]} · Missing ${b.before[2]} → ${b.after[2]}</span>
        </div>
        ${stepsHtml}
        <div class="action-row">
          <button type="button" class="btn secondary small" id="plan-revise">Preview revised plan</button>
          <button type="button" class="btn primary small" id="plan-apply">Approve and apply plan</button>
          <button type="button" class="btn secondary small" id="plan-discard">Discard</button>
          ${!state.provider.offline ? `<button type="button" class="btn secondary small" id="plan-ai">Ask ${esc(state.provider.label)}</button>` : ""}
        </div>
        <div id="plan-ai-preview"></div>
      </div>`;

    $("#plan-revise").addEventListener("click", async () => {
      const enabled = [...el.querySelectorAll("[data-step]:checked")].map((cb) => Number(cb.dataset.step));
      await api(`/api/chats/${chat.id}/plan/revise`, { method: "POST", body: JSON.stringify({ enabled_indices: enabled }) });
      await loadState();
    });
    $("#plan-apply").addEventListener("click", async () => {
      try {
        await api(`/api/chats/${chat.id}/plan/apply`, { method: "POST", body: JSON.stringify({ approved: true }) });
        toast("Cleaning plan applied.");
        state.tab = "results";
        await loadState();
      } catch (err) { toast(err.message); }
    });
    $("#plan-discard").addEventListener("click", async () => {
      await api(`/api/chats/${chat.id}/plan/discard`, { method: "POST" });
      await loadState();
    });
    const aiBtn = $("#plan-ai");
    if (aiBtn) {
      aiBtn.addEventListener("click", async () => {
        try {
          const prev = await api(`/api/chats/${chat.id}/plan/provider-preview`);
          $("#plan-ai-preview").innerHTML = `
            <div class="notice info" style="margin-top:12px">
              <strong>Anonymous request preview</strong>
              <div class="muted">POST ${esc(prev.endpoint)}</div>
              <pre style="white-space:pre-wrap;font-size:11px;margin:8px 0;max-height:140px;overflow:auto">${esc(prev.body)}</pre>
              <button type="button" class="btn primary small" id="plan-ai-send">Send this request once</button>
            </div>`;
          $("#plan-ai-send").addEventListener("click", async () => {
            try {
              $("#plan-ai-send").disabled = true;
              await api(`/api/chats/${chat.id}/plan/provider-apply`, { method: "POST", body: JSON.stringify({ approved: true }) });
              toast("AI recommendations updated plan preview.");
              await loadState();
            } catch (err) { toast(err.message); }
          });
        } catch (err) { toast(err.message); }
      });
    }
  }

  function renderResults(chat) {
    const hist = chat.history || [];
    if (!hist.length) {
      $("#tab-results").innerHTML = '<div class="panel"><p class="muted">No cleaning changes have been applied yet.</p></div>';
      return;
    }
    const rows = hist
      .slice()
      .reverse()
      .map(
        (h) => `<tr>
        <td>v${h.version}</td>
        <td>${esc(h.operation.replace(/_/g, " "))}</td>
        <td class="num">${h.rows}</td>
        <td class="num">${h.before[0]} → ${h.after[0]}</td>
        <td class="num">${h.before[2]} → ${h.after[2]}</td>
        <td class="num">${h.before[3]} → ${h.after[3]}</td>
      </tr>`
      )
      .join("");
    $("#tab-results").innerHTML = `
      <div class="table-scroll">
        <table>
          <thead><tr><th>Version</th><th>Operation</th><th class="num">Affected</th><th class="num">Rows</th><th class="num">Missing</th><th class="num">Duplicates</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function renderMessages(chat) {
    const wrap = $("#messages");
    wrap.innerHTML = (chat.messages || [])
      .map((m) => `<div class="msg ${esc(m.role)}">${esc(m.text)}</div>`)
      .join("");
  }

  function render() {
    renderSidebar();
    renderTopbar();
    const chat = state.chat;
    const hasData = chat && chat.has_dataset;
    $("#welcome").hidden = Boolean(hasData);
    $("#active-workspace").hidden = !hasData;
    $("#composer-source").textContent = hasData ? `${chat.filename} (${chat.profile.rows} × ${chat.profile.columns})` : chat && chat.requires_reattach ? "Reattach dataset to continue" : "No dataset attached";

    if (!hasData) return;

    $("#dataset-name").textContent = chat.filename || "Dataset";
    $("#dataset-summary").textContent = `${chat.profile.rows.toLocaleString()} rows · ${chat.profile.columns.toLocaleString()} columns · ${chat.history.length ? `v${chat.history.length}` : "Original"}`;
    $("#btn-undo").disabled = !chat.can_undo;
    $("#btn-restore").disabled = !chat.can_restore;

    document.querySelectorAll(".tabs [data-tab]").forEach((t) => {
      const active = t.dataset.tab === state.tab;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", String(active));
      $(`#tab-${t.dataset.tab}`).hidden = !active;
    });

    renderOverview(chat);
    renderPreview(chat);
    renderFindings(chat);
    renderPlan(chat);
    renderResults(chat);
    renderMessages(chat);
  }

  async function runPlan(goal) {
    if (!state.chat || !state.chat.has_dataset) return;
    try {
      await api(`/api/chats/${state.chat.id}/plan`, { method: "POST", body: JSON.stringify({ goal }) });
      state.tab = "plan";
      await loadState();
    } catch (err) { toast(err.message); }
  }

  async function sendPrompt(text) {
    if (!state.chat || !state.chat.has_dataset) {
      toast("Attach a dataset first.");
      return;
    }
    try {
      await api(`/api/chats/${state.chat.id}/message`, { method: "POST", body: JSON.stringify({ text }) });
      await loadState();
      if (state.chat.pending) state.tab = "plan";
      render();
    } catch (err) { toast(err.message); }
  }

  async function uploadFile(file) {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      await api(`/api/chats/${state.activeId}/upload`, { method: "POST", body: fd });
      state.previewRevealed = false;
      state.previewData = null;
      state.tab = "overview";
      toast(`Loaded ${file.name}`);
      await loadState();
    } catch (err) { toast(err.message); }
  }

  function openConfirm(title, text, onOk, opts = {}) {
    const dlg = $("#confirm-modal");
    $("#confirm-title").textContent = title;
    $("#confirm-text").textContent = text;
    const wrap = $("#confirm-input-wrap");
    wrap.innerHTML = opts.input !== undefined ? `<div class="field"><input id="confirm-field" value="${esc(opts.input)}" maxlength="48"></div>` : "";
    const okBtn = $("#confirm-ok");
    const cancelBtn = $("#confirm-cancel");
    const cleanup = () => {
      dlg.close();
      okBtn.onclick = null;
      cancelBtn.onclick = null;
    };
    cancelBtn.onclick = cleanup;
    okBtn.onclick = async () => {
      const val = opts.input !== undefined ? $("#confirm-field").value.trim() : undefined;
      cleanup();
      try { await onOk(val); } catch (err) { toast(err.message); }
    };
    dlg.showModal();
  }

  async function openSettings() {
    state.providersCache = await api("/api/providers");
    if (!state.provider.offline && state.provider.provider) {
      state.selectedProviderId = state.provider.provider;
    }
    setSettingsFeedback("", "");
    renderSettings();
    $("#settings-modal").showModal();
  }

  function setSettingsFeedback(msg, kind) {
    const el = $("#settings-feedback");
    el.hidden = !msg;
    el.textContent = msg;
    el.className = `feedback ${kind || ""}`;
  }

  function renderSettings() {
    document.querySelectorAll(".settings-tab").forEach((b) =>
      b.classList.toggle("active", b.dataset.section === state.settingsSection)
    );
    const body = $("#settings-body");
    if (state.settingsSection === "privacy") {
      body.innerHTML = `
        <h3 style="margin-bottom:8px">Privacy &amp; Workspace</h3>
        <p class="muted" style="margin-bottom:10px">Only approved requests share anonymous summaries (row counts, column positions, coarse types, and issue flags). Raw rows, headers, and chat text are never sent.</p>
        <p class="muted" style="margin-bottom:10px">Saved configurations are stored in local <code>.env</code> in plaintext (excluded from Git). Conversation history stores only chat metadata and text in <code>.cleaner_state.json</code> — never uploaded datasets or API keys.</p>`;
      return;
    }
    if (state.settingsSection === "appearance") {
      body.innerHTML = `
        <h3 style="margin-bottom:8px">Appearance</h3>
        <p class="muted" style="margin-bottom:12px">Switch between the warm neutral light theme and charcoal dark theme.</p>
        <button type="button" class="btn secondary small" id="settings-theme-btn">${state.theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}</button>`;
      $("#settings-theme-btn").addEventListener("click", async () => {
        const next = state.theme === "dark" ? "light" : "dark";
        await api("/api/theme", { method: "POST", body: JSON.stringify({ theme: next }) });
        applyTheme(next);
        renderSettings();
      });
      return;
    }
    if (state.settingsSection === "advanced") {
      body.innerHTML = `
        <h3 style="margin-bottom:8px">Advanced</h3>
        <p class="muted">Local adapters require explicit loopback URLs (port ≥ 1024, <code>/v1</code>). Custom and Azure endpoints enforce HTTPS, public DNS checks, IP pinning, no redirects, and no proxy inheritance.</p>`;
      return;
    }

    const list = (state.providersCache && state.providersCache.providers) || [];
    const cur = list.find((p) => p.id === state.selectedProviderId) || list[0];
    if (!cur) return;

    const options = list.map((p) => `<option value="${esc(p.id)}" ${p.id === cur.id ? "selected" : ""}>${esc(p.label)}</option>`).join("");
    const modelOpts = state.discoveredModels.length
      ? `<div class="field"><label>Discovered models</label><select id="set-model-pick"><option value="">Select a model…</option>${state.discoveredModels.map((m) => `<option value="${esc(m)}" ${m === cur.model ? "selected" : ""}>${esc(m)}</option>`).join("")}</select></div>`
      : "";

    body.innerHTML = `
      <div class="field"><label>AI provider</label><select id="set-provider">${options}</select></div>
      ${cur.local || !cur.base ? `<div class="field"><label>API base URL</label><input id="set-base" value="${esc(cur.base_url || cur.base)}" placeholder="https://..."></div>` : `<div class="muted" style="margin-bottom:10px">Endpoint: <code>${esc(cur.base)}</code></div>`}
      <div class="field"><label>API key ${cur.local ? "(optional)" : ""}</label><input id="set-key" type="password" placeholder="${cur.has_key ? "Saved in .env (leave blank to keep)" : "Enter API key"}"></div>
      ${modelOpts}
      <div class="field"><label>Model ID</label><input id="set-model" value="${esc(cur.model)}" placeholder="e.g. nvidia/nemotron-3.5-lightning-30b-a3b"></div>
      <div class="field"><label>Timeout (seconds)</label><input id="set-timeout" type="number" min="2" max="90" value="${cur.timeout}"></div>
      <div class="action-row">
        <button type="button" class="btn secondary small" id="set-list" ${cur.discovery ? "" : "disabled"}>List models</button>
        <button type="button" class="btn secondary small" id="set-test">Test connection</button>
        <button type="button" class="btn primary small" id="set-save">Save configuration</button>
      </div>
      <div class="action-row" style="margin-top:8px">
        <button type="button" class="btn secondary small" id="set-offline">Go offline for this session</button>
        ${cur.saved_in_env ? `<button type="button" class="btn danger small" id="set-remove">Remove saved .env credentials</button>` : ""}
      </div>`;

    const payload = () => ({
      provider: $("#set-provider").value,
      model: $("#set-model").value.trim(),
      api_key: $("#set-key").value.trim(),
      base_url: $("#set-base") ? $("#set-base").value.trim() : "",
      timeout: Number($("#set-timeout").value) || 30,
    });

    $("#set-provider").addEventListener("change", (e) => {
      state.selectedProviderId = e.target.value;
      state.discoveredModels = [];
      renderSettings();
    });
    if ($("#set-model-pick")) {
      $("#set-model-pick").addEventListener("change", (e) => {
        if (e.target.value) $("#set-model").value = e.target.value;
      });
    }
    $("#set-list").addEventListener("click", async () => {
      try {
        setSettingsFeedback("Fetching models…", "");
        const res = await api("/api/providers/models", { method: "POST", body: JSON.stringify(payload()) });
        state.discoveredModels = res.models || [];
        renderSettings();
        setSettingsFeedback(`Found ${state.discoveredModels.length} chat model(s).`, "ok");
      } catch (err) { setSettingsFeedback(err.message, "err"); }
    });
    $("#set-test").addEventListener("click", async () => {
      try {
        setSettingsFeedback("Testing connection…", "");
        const res = await api("/api/providers/test", { method: "POST", body: JSON.stringify(payload()) });
        setSettingsFeedback(res.message, "ok");
      } catch (err) { setSettingsFeedback(err.message, "err"); }
    });
    $("#set-save").addEventListener("click", async () => {
      try {
        const res = await api("/api/providers/save", { method: "POST", body: JSON.stringify(payload()) });
        state.provider = res.active;
        state.providersCache = await api("/api/providers");
        renderTopbar();
        renderSettings();
        setSettingsFeedback(res.message, "ok");
      } catch (err) { setSettingsFeedback(err.message, "err"); }
    });
    $("#set-offline").addEventListener("click", async () => {
      const res = await api("/api/providers/offline", { method: "POST" });
      state.provider = res.active;
      renderTopbar();
      setSettingsFeedback("Switched to offline rules for this session.", "ok");
    });
    if ($("#set-remove")) {
      $("#set-remove").addEventListener("click", async () => {
        const res = await api("/api/providers/remove", { method: "POST", body: JSON.stringify({ provider: cur.id }) });
        state.provider = res.active;
        state.providersCache = await api("/api/providers");
        renderTopbar();
        renderSettings();
        setSettingsFeedback("Removed saved credentials for this provider.", "ok");
      });
    }
  }

  function openExport() {
    if (!state.chat || !state.chat.has_dataset) return;
    const id = state.chat.id;
    const links = state.formats
      .map((f) => `<a class="btn secondary small" href="/api/chats/${esc(id)}/export/${esc(f)}" download>Download ${f.toUpperCase()}</a>`)
      .join("");
    $("#export-body").innerHTML = `
      <div class="action-row" style="margin-top:0">${links}</div>
      <div class="action-row">
        <a class="btn secondary small" href="/api/chats/${esc(id)}/report/md" download>Quality report (Markdown)</a>
        <a class="btn secondary small" href="/api/chats/${esc(id)}/report/json" download>Quality report (JSON)</a>
      </div>`;
    $("#export-modal").showModal();
  }

  // Event bindings
  document.addEventListener("DOMContentLoaded", () => {
    hydrateIcons();
    loadState().catch((err) => toast(err.message));

    $("#collapse-sidebar").addEventListener("click", () => $("#shell").classList.add("collapsed"));
    $("#open-sidebar").addEventListener("click", () => {
      if (window.innerWidth <= 820) $("#shell").classList.toggle("mobile-open");
      else $("#shell").classList.remove("collapsed");
    });
    $("#scrim").addEventListener("click", () => $("#shell").classList.remove("mobile-open"));

    $("#new-chat").addEventListener("click", async () => {
      await api("/api/chats", { method: "POST" });
      state.previewRevealed = false;
      state.previewData = null;
      await loadState();
    });
    $("#clear-history").addEventListener("click", () =>
      openConfirm("Clear all chats?", "This removes all conversations and in-memory datasets.", async () => {
        await api("/api/chats", { method: "DELETE" });
        await loadState();
      })
    );
    $("#theme-toggle").addEventListener("click", async () => {
      const next = state.theme === "dark" ? "light" : "dark";
      await api("/api/theme", { method: "POST", body: JSON.stringify({ theme: next }) });
      applyTheme(next);
    });
    $("#settings-nav").addEventListener("click", openSettings);
    $("#model-button").addEventListener("click", openSettings);
    $("#close-settings").addEventListener("click", () => $("#settings-modal").close());
    document.querySelectorAll(".settings-tab").forEach((b) =>
      b.addEventListener("click", () => {
        state.settingsSection = b.dataset.section;
        renderSettings();
      })
    );
    $("#btn-export").addEventListener("click", openExport);
    $("#close-export").addEventListener("click", () => $("#export-modal").close());

    $("#sample-btn").addEventListener("click", async () => {
      try {
        await api(`/api/chats/${state.activeId}/sample`, { method: "POST" });
        state.tab = "overview";
        toast("Sample dataset loaded.");
        await loadState();
      } catch (err) { toast(err.message); }
    });
    $("#welcome-file").addEventListener("change", (e) => { uploadFile(e.target.files[0]); e.target.value = ""; });
    $("#composer-file").addEventListener("change", (e) => { uploadFile(e.target.files[0]); e.target.value = ""; });

    document.querySelectorAll("[data-sample-prompt]").forEach((b) =>
      b.addEventListener("click", async () => {
        await api(`/api/chats/${state.activeId}/sample`, { method: "POST" });
        await loadState();
        await sendPrompt(b.dataset.samplePrompt);
      })
    );
    document.querySelectorAll("[data-sample-plan]").forEach((b) =>
      b.addEventListener("click", async () => {
        await api(`/api/chats/${state.activeId}/sample`, { method: "POST" });
        await loadState();
        await runPlan(b.dataset.samplePlan);
      })
    );

    document.querySelectorAll(".tabs [data-tab]").forEach((t) =>
      t.addEventListener("click", () => {
        state.tab = t.dataset.tab;
        render();
      })
    );

    $("#btn-undo").addEventListener("click", async () => {
      try {
        await api(`/api/chats/${state.chat.id}/undo`, { method: "POST" });
        toast("Undid last change.");
        await loadState();
      } catch (err) { toast(err.message); }
    });
    $("#btn-restore").addEventListener("click", () =>
      openConfirm("Restore original dataset?", "This replaces the working copy with the original upload.", async () => {
        await api(`/api/chats/${state.chat.id}/restore`, { method: "POST" });
        toast("Restored original dataset.");
        await loadState();
      })
    );
    $("#btn-detach").addEventListener("click", () =>
      openConfirm("Detach dataset?", "This removes the dataset and unsaved edits from this chat.", async () => {
        await api(`/api/chats/${state.chat.id}/dataset`, { method: "DELETE" });
        state.previewRevealed = false;
        state.previewData = null;
        await loadState();
      })
    );

    const q = $("#question");
    const send = $("#send");
    q.addEventListener("input", () => { send.disabled = !q.value.trim(); });
    q.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (q.value.trim()) $("#composer").requestSubmit();
      }
    });
    $("#composer").addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = q.value.trim();
      if (!text) return;
      q.value = "";
      send.disabled = true;
      await sendPrompt(text);
    });
    document.addEventListener("keydown", (e) => {
      if (e.altKey && e.key.toLowerCase() === "n") {
        e.preventDefault();
        $("#new-chat").click();
      }
    });
  });
})();
