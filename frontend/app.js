/* BriefReady frontend logic — stateless, vanilla JS connected to FastAPI backend */

(() => {
  "use strict";

  const state = {
    samples: [],
    activeSampleId: null,
    originalText: "",
    replies: [],
    analysis: null,
    reqFilter: "all",
    catFilter: "all",
    redactedText: "",
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);
  const esc = (str) =>
    String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  let toastTimer = null;
  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.hidden = true;
    }, 2600);
  }

  async function apiFetch(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    if (!res.ok) {
      let detail = `Request failed (${res.status})`;
      try {
        const body = await res.json();
        if (body.detail) {
          detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
        }
      } catch (_) {}
      throw new Error(detail);
    }
    return res.json();
  }

  // Initialization
  async function init() {
    bindEvents();
    try {
      const health = await apiFetch("/api/health");
      const badge = $("engineBadge");
      const dot = badge.querySelector(".status-dot");
      if (health.gemini_configured) {
        $("engineLabel").textContent = "Gemini AI Live";
        dot.classList.remove("demo");
      } else {
        $("engineLabel").textContent = "Demo Analyzer (No Key)";
        dot.classList.add("demo");
      }
    } catch (_) {
      $("engineLabel").textContent = "Offline";
    }

    try {
      const data = await apiFetch("/api/samples");
      state.samples = data.samples || [];
      const select = $("sampleSelect");
      state.samples.forEach((s) => {
        const opt = document.createElement("option");
        opt.value = s.id;
        opt.textContent = s.label;
        select.appendChild(opt);
      });
    } catch (_) {
      // Ignore silently if samples fail
    }
  }

  function bindEvents() {
    // Intake controls
    $("clientTextInput").addEventListener("input", onInputChanged);
    $("loadSampleBtn").addEventListener("click", loadSelectedSample);
    $("redactPiiBtn").addEventListener("click", applyRedaction);
    $("analyzeBtn").addEventListener("click", runAnalyze);

    // Header actions
    $("resetBtn").addEventListener("click", resetWorkspace);
    $("toggleInspectorBtn").addEventListener("click", () => {
      updateInspector();
      $("inspectorDrawer").hidden = false;
    });
    $("closeInspectorBtn").addEventListener("click", () => {
      $("inspectorDrawer").hidden = true;
    });
    $("drawerBackdrop").addEventListener("click", () => {
      $("inspectorDrawer").hidden = true;
    });

    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Filters
    document.querySelectorAll(".pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".pill-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.reqFilter = btn.dataset.filter;
        renderRequirements();
      });
    });
    $("categoryFilter").addEventListener("change", (e) => {
      state.catFilter = e.target.value;
      renderRequirements();
    });
    $("addReqBtn").addEventListener("click", addCustomRequirement);

    // Editable project title & brief inputs
    $("projectTitleInput").addEventListener("input", (e) => {
      if (!state.analysis) return;
      state.analysis.project_title = e.target.value;
      state.analysis.brief.project_title = e.target.value;
      renderMarkdownPreview();
    });
    [
      "briefSummaryInput",
      "briefDeliverablesInput",
      "briefFeaturesInput",
      "briefConstraintsInput",
      "briefTimelineInput",
      "briefResponsibilitiesInput",
    ].forEach((id) => {
      $(id).addEventListener("input", syncBriefEditsFromForm);
    });

    // Checklist custom task
    $("addChecklistForm").addEventListener("submit", (e) => {
      e.preventDefault();
      if (!state.analysis) return;
      const input = $("newTaskInput");
      const text = input.value.trim();
      if (!text) return;
      state.analysis.checklist.push({
        id: `CHK-${String(state.analysis.checklist.length + 1).padStart(2, "0")}`,
        task: text,
        category: "feature",
        related_requirement_id: null,
        priority: "medium",
        status: "ready",
        completed: false,
      });
      input.value = "";
      renderChecklist();
      renderMarkdownPreview();
    });

    // Questions copy
    $("copyQuestionsBtn").addEventListener("click", copyQuestionsForClient);

    // Follow-up reply
    $("loadSampleReplyBtn").addEventListener("click", () => {
      const sample = state.samples.find((s) => s.id === state.activeSampleId);
      if (sample && sample.sample_reply) {
        $("clientReplyInput").value = sample.sample_reply;
        showToast("Sample client reply loaded.");
      }
    });
    $("refineBtn").addEventListener("click", runRefine);
    $("dismissChangeLogBtn").addEventListener("click", () => {
      $("changeLogBanner").hidden = true;
    });

    // Human verification gate
    document.querySelectorAll(".human-gate-cb").forEach((cb) => {
      cb.addEventListener("change", updateExportGate);
    });
    $("copyBriefMdBtn").addEventListener("click", () => {
      copyText(buildFinalMarkdown(), "Finalized Markdown brief copied!");
    });
    $("downloadMdBtn").addEventListener("click", () => {
      downloadFile(slugify(state.analysis?.project_title) + "-brief.md", buildFinalMarkdown(), "text/markdown");
    });
    $("downloadJsonBtn").addEventListener("click", () => {
      downloadFile(
        slugify(state.analysis?.project_title) + "-brief.json",
        JSON.stringify(state.analysis, null, 2),
        "application/json"
      );
    });
  }

  let piiTimer = null;
  function onInputChanged() {
    const val = $("clientTextInput").value;
    $("charCount").textContent = `${val.length} characters`;
    clearTimeout(piiTimer);
    if (val.trim().length < 5) {
      $("piiAlertBox").hidden = true;
      return;
    }
    piiTimer = setTimeout(async () => {
      try {
        const res = await apiFetch("/api/pii-check", {
          method: "POST",
          body: JSON.stringify({ text: val }),
        });
        if (res.has_warnings) {
          state.redactedText = res.redacted_text;
          $("piiList").innerHTML = res.warnings
            .map((w) => `<li><strong>${esc(w.kind)}</strong> (${esc(w.match_preview)}): ${esc(w.message)}</li>`)
            .join("");
          $("piiAlertBox").hidden = false;
        } else {
          $("piiAlertBox").hidden = true;
        }
      } catch (_) {}
    }, 300);
  }

  function applyRedaction() {
    if (!state.redactedText) return;
    $("clientTextInput").value = state.redactedText;
    $("piiAlertBox").hidden = true;
    onInputChanged();
    showToast("Detected personal info redacted.");
  }

  function loadSelectedSample() {
    const id = $("sampleSelect").value;
    const sample = state.samples.find((s) => s.id === id) || state.samples[0];
    if (!sample) return;
    $("sampleSelect").value = sample.id;
    state.activeSampleId = sample.id;
    $("clientTextInput").value = sample.client_text;
    onInputChanged();
    showToast(`Loaded sample: ${sample.project_title}`);
  }

  async function runAnalyze() {
    const text = $("clientTextInput").value.trim();
    if (text.length < 15) {
      showToast("Please paste at least 15 characters describing the project.");
      return;
    }

    const btn = $("analyzeBtn");
    btn.disabled = true;
    btn.querySelector("span").textContent = "Analyzing…";

    try {
      const data = await apiFetch("/api/analyze", {
        method: "POST",
        body: JSON.stringify({ client_text: text }),
      });
      state.originalText = text;
      state.replies = [];
      state.analysis = data;
      enterWorkspace();
      showToast("Analysis complete — evidence quotes verified.");
    } catch (err) {
      showToast(`Analysis error: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.querySelector("span").textContent = "Analyze Request";
    }
  }

  async function runRefine() {
    const reply = $("clientReplyInput").value.trim();
    if (reply.length < 5) {
      showToast("Paste the client's reply before updating the brief.");
      return;
    }
    const btn = $("refineBtn");
    btn.disabled = true;
    btn.textContent = "Updating Brief…";

    try {
      const data = await apiFetch("/api/refine", {
        method: "POST",
        body: JSON.stringify({
          original_text: state.originalText,
          client_reply: reply,
          current_requirements: state.analysis.requirements,
          previous_replies: state.replies,
          project_title: state.analysis.project_title,
        }),
      });
      state.replies.push(reply);
      state.analysis = data;
      $("clientReplyInput").value = "";
      renderAll();
      renderChangeLog(data.change_log || []);
      // Reset human verification gate whenever brief changes
      document.querySelectorAll(".human-gate-cb").forEach((cb) => {
        cb.checked = false;
      });
      updateExportGate();
      switchTab("requirements");
      showToast("Brief updated from client reply!");
    } catch (err) {
      showToast(`Update error: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Update Brief from Reply";
    }
  }

  function enterWorkspace() {
    $("intakeSection").hidden = true;
    $("workspaceSection").hidden = false;
    $("resetBtn").hidden = false;
    $("toggleInspectorBtn").hidden = false;

    const sample = state.samples.find((s) => s.id === state.activeSampleId);
    $("loadSampleReplyBtn").hidden = !(sample && sample.sample_reply);

    $("changeLogBanner").hidden = true;
    document.querySelectorAll(".human-gate-cb").forEach((cb) => {
      cb.checked = false;
    });
    switchTab("requirements");
    renderAll();
    updateExportGate();
  }

  function resetWorkspace() {
    state.analysis = null;
    state.originalText = "";
    state.replies = [];
    $("workspaceSection").hidden = true;
    $("intakeSection").hidden = false;
    $("resetBtn").hidden = true;
    $("toggleInspectorBtn").hidden = true;
    $("changeLogBanner").hidden = true;
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function switchTab(name) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      const isActive = b.dataset.tab === name;
      b.classList.toggle("active", isActive);
      b.setAttribute("aria-selected", String(isActive));
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      const isActive = p.id === `panel-${name}`;
      p.hidden = !isActive;
      p.classList.toggle("active", isActive);
    });
    if (name === "export") {
      renderMarkdownPreview();
    }
  }

  function recomputeLocalMetrics() {
    const reqs = state.analysis.requirements;
    const confirmed = reqs.filter((r) => r.status === "confirmed").length;
    const unclear = reqs.filter((r) => r.status === "unclear").length;
    const missing = reqs.filter((r) => r.status === "missing").length;
    const conflict = reqs.filter((r) => r.status === "conflict").length;
    const total = reqs.length;
    const penalty = Math.min(15, conflict * 8);
    const score = total ? Math.max(0, Math.min(100, Math.round(((confirmed + unclear * 0.45) / total) * 100 - penalty))) : 0;

    state.analysis.metrics.total_requirements = total;
    state.analysis.metrics.confirmed_count = confirmed;
    state.analysis.metrics.unclear_count = unclear;
    state.analysis.metrics.missing_count = missing;
    state.analysis.metrics.conflict_count = conflict;
    state.analysis.metrics.readiness_score = score;
    renderKPIs();
  }

  function renderAll() {
    if (!state.analysis) return;
    $("projectTitleInput").value = state.analysis.project_title;
    $("engineNoticeText").textContent = state.analysis.engine_notice;
    renderKPIs();
    renderRequirements();
    renderAnnotatedSource();
    renderBriefForm();
    renderChecklist();
    renderQuestions();
    renderMarkdownPreview();
  }

  function renderKPIs() {
    const m = state.analysis.metrics;
    $("kpiConfirmed").textContent = m.confirmed_count;
    $("kpiUnclear").textContent = m.unclear_count;
    $("kpiMissing").textContent = m.missing_count;
    $("kpiConflicts").textContent = m.conflict_count;
    $("kpiVague").textContent = m.vague_term_count;
    $("kpiVerified").textContent = `${m.verified_quotes}${m.downgraded_claims ? ` (${m.downgraded_claims}↓)` : ""}`;

    $("readinessScoreValue").textContent = `${m.readiness_score}%`;
    $("readinessBar").style.width = `${m.readiness_score}%`;

    $("tabCountReq").textContent = m.total_requirements;
    $("tabCountVague").textContent = state.analysis.vague_terms.length;
    $("tabCountQ").textContent = state.analysis.questions.length;
  }

  function renderChangeLog(entries) {
    if (!entries.length) {
      $("changeLogBanner").hidden = true;
      return;
    }
    $("changeLogList").innerHTML = entries
      .map(
        (e) =>
          `<li><strong>${esc(e.title)}</strong> — ${esc(e.summary)}</li>`
      )
      .join("");
    $("changeLogBanner").hidden = false;
  }

  function renderRequirements() {
    const container = $("requirementsList");
    const filtered = state.analysis.requirements.filter((r) => {
      const okStatus = state.reqFilter === "all" || r.status === state.reqFilter;
      const okCat = state.catFilter === "all" || r.category === state.catFilter;
      return okStatus && okCat;
    });

    if (!filtered.length) {
      container.innerHTML = `<div class="empty-state">No requirements match the selected filter.</div>`;
      return;
    }

    container.innerHTML = filtered
      .map((r) => {
        const verifyBadge =
          r.verification_state === "verified"
            ? `<span class="verify-chip verify-verified" title="${esc(r.verification_note || "")}">✓ Quote verified</span>`
            : r.verification_state === "downgraded"
              ? `<span class="verify-chip verify-downgraded" title="${esc(r.verification_note || "")}">⚠ Downgraded</span>`
              : "";

        const vagueRow = (r.vague_terms || []).length
          ? `<div class="vague-chip-row">${r.vague_terms
              .map((t) => `<span class="vague-pill">Vague: "${esc(t)}"</span>`)
              .join("")}</div>`
          : "";

        const conflictBlock = r.conflict_detail
          ? `<div class="evidence-box conflict"><strong>Conflict detected:</strong> ${esc(r.conflict_detail)}</div>`
          : "";

        const evidenceBlock = r.evidence_quote
          ? `<div class="evidence-box ${r.verification_state === "verified" ? "verified" : ""}">
              <strong>Evidence (${esc(r.source)}):</strong>
              <span class="evidence-quote">“${esc(r.evidence_quote)}”</span>
            </div>`
          : r.status === "missing"
            ? `<div class="evidence-box">No supporting text found in the client request — ask for confirmation before scheduling work.</div>`
            : "";

        return `
          <article class="req-card" data-req-id="${esc(r.id)}">
            <div class="req-card-top">
              <div class="req-badges">
                <span class="req-id">${esc(r.id)}</span>
                <span class="status-badge status-${esc(r.status)}">${esc(r.status)}</span>
                <span class="category-tag">${esc(r.category)}</span>
                ${verifyBadge}
              </div>
              <div class="req-controls">
                <select class="select-input select-sm req-status-select" data-id="${esc(r.id)}" aria-label="Status for ${esc(r.id)}">
                  <option value="confirmed" ${r.status === "confirmed" ? "selected" : ""}>Confirmed</option>
                  <option value="unclear" ${r.status === "unclear" ? "selected" : ""}>Unclear</option>
                  <option value="missing" ${r.status === "missing" ? "selected" : ""}>Missing</option>
                  <option value="conflict" ${r.status === "conflict" ? "selected" : ""}>Conflict</option>
                </select>
                <button type="button" class="btn btn-ghost btn-sm req-delete-btn" data-id="${esc(r.id)}" title="Delete requirement">✕</button>
              </div>
            </div>
            <input class="req-title-input" data-id="${esc(r.id)}" value="${esc(r.title)}" aria-label="Requirement title" />
            <textarea class="req-desc-input" data-id="${esc(r.id)}" rows="2" aria-label="Requirement description">${esc(r.description)}</textarea>
            ${conflictBlock}
            ${evidenceBlock}
            ${vagueRow}
          </article>`;
      })
      .join("");

    // Bind inline edits
    container.querySelectorAll(".req-status-select").forEach((sel) => {
      sel.addEventListener("change", (e) => {
        const item = state.analysis.requirements.find((x) => x.id === e.target.dataset.id);
        if (!item) return;
        item.status = e.target.value;
        recomputeLocalMetrics();
        renderRequirements();
        renderMarkdownPreview();
      });
    });

    container.querySelectorAll(".req-title-input").forEach((inp) => {
      inp.addEventListener("input", (e) => {
        const item = state.analysis.requirements.find((x) => x.id === e.target.dataset.id);
        if (item) item.title = e.target.value;
      });
    });

    container.querySelectorAll(".req-desc-input").forEach((ta) => {
      ta.addEventListener("input", (e) => {
        const item = state.analysis.requirements.find((x) => x.id === e.target.dataset.id);
        if (item) item.description = e.target.value;
      });
    });

    container.querySelectorAll(".req-delete-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        state.analysis.requirements = state.analysis.requirements.filter(
          (x) => x.id !== e.target.dataset.id
        );
        recomputeLocalMetrics();
        renderRequirements();
        renderMarkdownPreview();
      });
    });
  }

  function addCustomRequirement() {
    if (!state.analysis) return;
    const nextNum = state.analysis.requirements.length + 1;
    state.analysis.requirements.unshift({
      id: `REQ-${String(nextNum).padStart(2, "0")}`,
      category: "feature",
      title: "New Custom Requirement",
      description: "Describe the expected deliverable or acceptance criteria.",
      status: "unclear",
      evidence_quote: null,
      source: "inferred",
      verification_state: "not_applicable",
      verification_note: "Manually added during human review.",
      vague_terms: [],
    });
    recomputeLocalMetrics();
    renderRequirements();
    showToast("Custom requirement added.");
  }

  function renderAnnotatedSource() {
    let html = esc(state.originalText);

    // Subtle underline for verified quotes from original text
    state.analysis.requirements
      .filter((r) => r.verification_state === "verified" && r.evidence_quote && r.source === "original")
      .forEach((r) => {
        const q = esc(r.evidence_quote);
        if (q.length >= 6 && html.includes(q)) {
          html = html.replace(
            q,
            `<span class="hl-verified" title="Verified evidence for ${esc(r.id)}: ${esc(r.title)}">${q}</span>`
          );
        }
      });

    // Highlight vague terms with suggestion tooltips
    state.analysis.vague_terms.forEach((vt) => {
      const escapedTerm = vt.term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const re = new RegExp(`\\b(${escapedTerm})\\b`, "gi");
      html = html.replace(
        re,
        `<mark class="hl-vague" title="${esc(vt.category + ": " + vt.suggestion)}">$1</mark>`
      );
    });

    $("annotatedSourceBox").innerHTML = html;

    if (state.replies.length) {
      $("repliesHistoryBox").hidden = false;
      $("repliesHistoryList").innerHTML = state.replies
        .map((rep, i) => `<div class="reply-item"><strong>Reply #${i + 1}:</strong> ${esc(rep)}</div>`)
        .join("");
    } else {
      $("repliesHistoryBox").hidden = true;
    }

    const vList = $("vagueTermsList");
    if (!state.analysis.vague_terms.length) {
      vList.innerHTML = `<div class="empty-state">No vague terms detected in this request.</div>`;
    } else {
      vList.innerHTML = state.analysis.vague_terms
        .map(
          (v) => `
          <div class="vague-item">
            <div class="vague-item-head">
              <span class="hl-vague">${esc(v.term)}</span>
              <span class="category-tag">${esc(v.category)} · ×${v.count}</span>
            </div>
            <p>${esc(v.suggestion)}</p>
          </div>`
        )
        .join("");
    }
  }

  function renderBriefForm() {
    const b = state.analysis.brief;
    $("briefSummaryInput").value = b.summary;
    $("briefDeliverablesInput").value = b.deliverables.join("\n");
    $("briefFeaturesInput").value = b.key_features.join("\n");
    $("briefConstraintsInput").value = b.constraints.join("\n");
    $("briefTimelineInput").value = b.timeline;
    $("briefResponsibilitiesInput").value = b.responsibilities.join("\n");
    $("briefGuardrailText").textContent = b.assumptions_warning;
  }

  function syncBriefEditsFromForm() {
    if (!state.analysis) return;
    const splitLines = (v) =>
      v
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean);
    state.analysis.brief.summary = $("briefSummaryInput").value;
    state.analysis.brief.deliverables = splitLines($("briefDeliverablesInput").value);
    state.analysis.brief.key_features = splitLines($("briefFeaturesInput").value);
    state.analysis.brief.constraints = splitLines($("briefConstraintsInput").value);
    state.analysis.brief.timeline = $("briefTimelineInput").value;
    state.analysis.brief.responsibilities = splitLines($("briefResponsibilitiesInput").value);
    renderMarkdownPreview();
  }

  function renderChecklist() {
    const items = state.analysis.checklist;
    const done = items.filter((i) => i.completed).length;
    const pct = items.length ? Math.round((done / items.length) * 100) : 0;

    $("checklistProgressText").textContent = `${done} / ${items.length} done`;
    $("checklistProgressBar").style.width = `${pct}%`;

    $("checklistContainer").innerHTML = items
      .map(
        (item, idx) => `
        <div class="checklist-item ${item.completed ? "done" : ""}">
          <input type="checkbox" class="chk-toggle" data-idx="${idx}" ${item.completed ? "checked" : ""} />
          <div class="task-body">
            <span class="task-text">${esc(item.task)}</span>
            <div class="task-meta">
              <span>${esc(item.category)}</span>
              <span>·</span>
              <span>${esc(item.priority)} priority</span>
              <span>·</span>
              <span>${esc(item.status.replace("_", " "))}</span>
            </div>
          </div>
          <button type="button" class="btn btn-ghost btn-sm chk-del" data-idx="${idx}" title="Remove task">✕</button>
        </div>`
      )
      .join("");

    document.querySelectorAll(".chk-toggle").forEach((cb) => {
      cb.addEventListener("change", (e) => {
        const i = Number(e.target.dataset.idx);
        state.analysis.checklist[i].completed = e.target.checked;
        renderChecklist();
        renderMarkdownPreview();
      });
    });

    document.querySelectorAll(".chk-del").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        const i = Number(e.target.dataset.idx);
        state.analysis.checklist.splice(i, 1);
        renderChecklist();
        renderMarkdownPreview();
      });
    });
  }

  function renderQuestions() {
    const list = $("questionsList");
    const qs = state.analysis.questions;
    if (!qs.length) {
      list.innerHTML = `<div class="empty-state">All requirements are confirmed! No open clarification questions remain.</div>`;
      return;
    }
    list.innerHTML = qs
      .map(
        (q) => `
        <article class="question-card">
          <span class="priority-tag priority-${esc(q.priority)}">${esc(q.priority)}</span>
          <div>
            <p class="question-text">${esc(q.id)}. ${esc(q.question)}</p>
            <p class="question-reason"><strong>Why it matters:</strong> ${esc(q.reason)} (${esc(q.source_status)})</p>
          </div>
        </article>`
      )
      .join("");
  }

  function copyQuestionsForClient() {
    const qs = state.analysis?.questions || [];
    if (!qs.length) {
      showToast("No open questions to copy.");
      return;
    }
    const lines = [
      `Hi, thanks for sharing the details for ${state.analysis.project_title}!`,
      "To make sure we build exactly what you expect, could you clarify a few quick points?",
      "",
      ...qs.map((q, i) => `${i + 1}. [${q.priority.toUpperCase()}] ${q.question}`),
      "",
      "Once confirmed, we'll finalize the development brief and share the delivery plan.",
    ];
    copyText(lines.join("\n"), "Client questions copied to clipboard!");
  }

  function updateExportGate() {
    const boxes = [...document.querySelectorAll(".human-gate-cb")];
    const allChecked = boxes.every((b) => b.checked);
    $("copyBriefMdBtn").disabled = !allChecked;
    $("downloadMdBtn").disabled = !allChecked;
    $("downloadJsonBtn").disabled = !allChecked;

    const banner = $("exportStatusBanner");
    if (allChecked) {
      banner.className = "alert-box alert-success";
      banner.textContent = "Human review complete — Finalized Export is unlocked.";
    } else {
      const remaining = boxes.filter((b) => !b.checked).length;
      banner.className = "alert-box alert-info";
      banner.textContent = `Complete ${remaining} remaining verification check${remaining === 1 ? "" : "s"} to unlock Finalized Export.`;
    }
  }

  function buildFinalMarkdown() {
    if (!state.analysis) return "";
    const b = state.analysis.brief;
    const m = state.analysis.metrics;
    const sections = [
      `# ${b.project_title} — Development Brief`,
      ``,
      `> Generated with **BriefReady** (Engine: \`${state.analysis.engine}\` | Readiness: **${m.readiness_score}%** | Confirmed: ${m.confirmed_count}, Unclear: ${m.unclear_count}, Missing: ${m.missing_count}, Conflicts: ${m.conflict_count})`,
      ``,
      `## Summary`,
      b.summary,
      ``,
      `## Deliverables`,
      ...b.deliverables.map((x) => `- ${x}`),
      ``,
      `## Key Features`,
      ...b.key_features.map((x) => `- ${x}`),
      ``,
      `## Constraints & Non-Functional Requirements`,
      ...b.constraints.map((x) => `- ${x}`),
      ``,
      `## Timeline & Milestones`,
      b.timeline,
      ``,
      `## Responsibilities`,
      ...b.responsibilities.map((x) => `- ${x}`),
      ``,
      `## Development Checklist`,
      ...state.analysis.checklist.map((c) => `- [${c.completed ? "x" : " "}] ${c.task} _(${c.priority}, ${c.status.replace("_", " ")})_`),
      ``,
    ];

    if (state.analysis.questions.length) {
      sections.push(`## Open Clarification Questions`);
      state.analysis.questions.forEach((q, i) => {
        sections.push(`${i + 1}. **[${q.priority.toUpperCase()}]** ${q.question}`);
      });
      sections.push(``);
    }

    sections.push(`---`, `*${b.assumptions_warning}*`);
    return sections.join("\n");
  }

  function renderMarkdownPreview() {
    $("markdownPreview").textContent = buildFinalMarkdown();
  }

  function updateInspector() {
    if (!state.analysis) return;
    const audit = state.analysis.verification_audit || [];
    $("auditLogList").innerHTML = audit.length
      ? audit
          .map(
            (a) => `
            <div class="audit-item ${a.verified ? "" : "fail"}">
              <strong>${esc(a.requirement_id)}: ${esc(a.title)}</strong>
              (${esc(a.original_status)} → ${esc(a.final_status)})<br/>
              ${esc(a.note)}
            </div>`
          )
          .join("")
      : `<div class="empty-state">No quote verification entries recorded.</div>`;

    $("jsonInspector").textContent = JSON.stringify(state.analysis, null, 2);
  }

  function copyText(text, successMsg) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        () => showToast(successMsg),
        () => fallbackCopy(text, successMsg)
      );
    } else {
      fallbackCopy(text, successMsg);
    }
  }

  function fallbackCopy(text, successMsg) {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    showToast(successMsg);
  }

  function downloadFile(filename, content, mimeType) {
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    showToast(`Downloaded ${filename}`);
  }

  function slugify(str) {
    return (str || "briefready")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "") || "briefready";
  }

  init();
})();
