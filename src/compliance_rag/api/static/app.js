(() => {
  const state = {
    role: "analyst",
    engine: "native",
    compare: false,
    token: "",
    demoMode: false,
    sources: [],
    busy: false,
  };

  const els = {
    roleBtns: document.querySelectorAll(".role-btn"),
    engineBtns: document.querySelectorAll(".engine-btn"),
    compareToggle: document.getElementById("compare-mode"),
    jwtBadge: document.getElementById("jwt-badge"),
    rlsBanner: document.getElementById("rls-banner"),
    rlsScopeText: document.getElementById("rls-scope-text"),
    manualTokenInput: document.getElementById("manual-token-input"),
    applyManualToken: document.getElementById("apply-manual-token"),
    apiHealthPill: document.getElementById("api-health-pill"),
    statPublic: document.getElementById("stat-public"),
    statRestricted: document.getElementById("stat-restricted"),
    llmStatusPill: document.getElementById("llm-status-pill"),
    llmModelName: document.getElementById("llm-model-name"),
    langfusePill: document.getElementById("langfuse-pill"),
    sourcesCount: document.getElementById("sources-count"),
    sourcesList: document.getElementById("sources-list"),
    globalNotice: document.getElementById("global-notice"),
    feed: document.getElementById("feed"),
    emptyState: document.getElementById("empty-state"),
    form: document.getElementById("query-form"),
    input: document.getElementById("question-input"),
    sendBtn: document.getElementById("send-btn"),
    clearBtn: document.getElementById("clear-history"),
    chips: document.querySelectorAll(".chip"),
  };

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderMarkdown(raw) {
    let html = escapeHtml(raw || "");
    // Citations inline [source: ... | section: ... | page: ...]
    html = html.replace(
      /\[\s*source\s*:([^\]]+)\]/gi,
      (_, body) => '<span class="cite-inline">source:' + body.trim() + "</span>"
    );
    // Bold & inline code
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
    // Lines -> headings, lists, paragraphs
    const lines = html.split(/\r?\n/);
    const out = [];
    let inList = false;
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) {
        if (inList) { out.push("</ul>"); inList = false; }
        continue;
      }
      if (trimmed.startsWith("### ")) {
        if (inList) { out.push("</ul>"); inList = false; }
        out.push("<h3>" + trimmed.slice(4) + "</h3>");
      } else if (/^[-*]\s+/.test(trimmed) || /^\d+\.\s+/.test(trimmed)) {
        if (!inList) { out.push("<ul>"); inList = true; }
        out.push("<li>" + trimmed.replace(/^(?:[-*]|\d+\.)\s+/, "") + "</li>");
      } else {
        if (inList) { out.push("</ul>"); inList = false; }
        out.push("<p>" + trimmed + "</p>");
      }
    }
    if (inList) out.push("</ul>");
    return out.join("");
  }

  function renderSources() {
    els.sourcesList.innerHTML = "";
    els.sourcesCount.textContent = String(state.sources.length);
    const canSeeRestricted = state.role === "auditor" || state.role === "admin";
    for (const s of state.sources) {
      const accessible = s.access_level === "public" || canSeeRestricted;
      const li = document.createElement("li");
      li.className = "source-item" + (accessible ? "" : " locked");
      li.title = s.title + " (" + s.chunks + " chunks)";
      const badgeClass = s.access_level === "restricted" ? "pill-warn" : "pill-ok";
      const icon = accessible ? (s.access_level === "restricted" ? "🔓" : "🌐") : "🔒";
      li.innerHTML =
        '<span class="source-title">' + icon + " " + escapeHtml(s.source) + "</span>" +
        '<span class="pill ' + badgeClass + '">' + s.chunks + "</span>";
      els.sourcesList.appendChild(li);
    }
  }

  function updateRlsBanner() {
    const scope = state.role === "analyst" ? "public uniquement" : "public + restricted";
    els.rlsBanner.querySelector("code").textContent = "SET LOCAL app.role = '" + state.role + "'";
    els.rlsScopeText.textContent = "Périmètre SQL : " + scope;
    els.roleBtns.forEach((b) => b.classList.toggle("active", b.dataset.role === state.role));
    renderSources();
  }

  async function selectRole(role) {
    state.role = role;
    updateRlsBanner();
    if (!state.demoMode) {
      els.jwtBadge.textContent = "JWT manuel requis";
      els.jwtBadge.className = "pill pill-warn";
      return;
    }
    try {
      const res = await fetch("/v1/demo-token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role }),
      });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      state.token = data.token;
      els.jwtBadge.textContent = "JWT HS256 · " + data.role;
      els.jwtBadge.className = data.role === "analyst" ? "pill pill-info" : "pill pill-warn";
    } catch (err) {
      els.jwtBadge.textContent = "Erreur JWT";
      els.jwtBadge.className = "pill pill-danger";
      console.error(err);
    }
  }

  async function loadStatus() {
    try {
      const res = await fetch("/v1/status");
      const data = await res.json();
      state.demoMode = Boolean(data.demo_mode);
      state.sources = (data.corpus && data.corpus.sources) || [];
      state.engine = data.default_engine || "native";

      els.engineBtns.forEach((b) => b.classList.toggle("active", b.dataset.engine === state.engine));

      els.apiHealthPill.textContent = data.status === "ok" ? "PG + RLS OK" : "Dégradé";
      els.apiHealthPill.className = "pill " + (data.status === "ok" ? "pill-ok" : "pill-danger");

      const pub = data.corpus.by_access_level.public || { documents: 0, chunks: 0 };
      const rst = data.corpus.by_access_level.restricted || { documents: 0, chunks: 0 };
      els.statPublic.textContent = pub.documents + " docs · " + pub.chunks + " chunks";
      els.statRestricted.textContent = rst.documents + " docs · " + rst.chunks + " chunks";

      const configured = data.llm && data.llm.status === "configured";
      els.llmStatusPill.textContent = configured ? "LLM actif" : "Recherche seule";
      els.llmStatusPill.className = "pill " + (configured ? "pill-ok" : "pill-warn");
      els.llmModelName.textContent = (data.llm && data.llm.model) || "—";

      els.langfusePill.textContent = data.langfuse_enabled ? "Actif" : "Inactif";
      els.langfusePill.className = "pill " + (data.langfuse_enabled ? "pill-ok" : "pill-muted");

      if (!configured) {
        els.globalNotice.textContent =
          "Mode Recherche & Reranking (sans LLM) : HF_TOKEN n'est pas encore configuré. " +
          "La recherche hybride, le cloisonnement PostgreSQL RLS et le reranking bge-reranker-v2-m3 " +
          "sont 100 % actifs. Ajoutez HF_TOKEN dans les Secrets du Space pour activer la génération LLM complète.";
        els.globalNotice.classList.remove("hidden");
      } else {
        els.globalNotice.classList.add("hidden");
      }

      await selectRole(state.role);
    } catch (err) {
      els.apiHealthPill.textContent = "Hors ligne";
      els.apiHealthPill.className = "pill pill-danger";
      console.error(err);
    }
  }

  function buildAnswerCard(data) {
    const card = document.createElement("article");
    card.className =
      "answer-card" +
      (data.abstained ? " abstained" : "") +
      (data.retrieval_only ? " retrieval-only" : "");

    const verifiedCount = (data.citations || []).filter((c) => c.verified).length;
    const chunksCount = (data.retrieved_chunks || []).length;
    const restrictedReturned = (data.retrieved_chunks || []).filter(
      (c) => c.access_level === "restricted"
    ).length;

    const badges = [
      '<span class="pill pill-info">moteur: ' + escapeHtml(data.engine) + "</span>",
      '<span class="pill ' + (data.role === "analyst" ? "pill-muted" : "pill-warn") + '">rôle: ' + escapeHtml(data.role) + "</span>",
      '<span class="pill pill-muted">' + Math.round(data.latency_ms || 0) + " ms</span>",
      '<span class="pill pill-muted">' + chunksCount + " extraits</span>",
    ];

    if (data.abstained) {
      badges.push('<span class="pill pill-danger">Abstention</span>');
    } else if (data.retrieval_only) {
      badges.push('<span class="pill pill-warn">Recherche &amp; Rerank</span>');
    } else {
      badges.push('<span class="pill pill-ok">' + verifiedCount + " citation(s) vérifiée(s)</span>");
    }

    if (restrictedReturned > 0) {
      badges.push('<span class="pill pill-warn">' + restrictedReturned + " restreint(s)</span>");
    } else {
      badges.push('<span class="pill pill-ok">0 fuite restreinte</span>');
    }

    if (data.pii_redacted && data.pii_redacted.length > 0) {
      badges.push('<span class="pill pill-danger">PII masquée: ' + escapeHtml(data.pii_redacted.join(", ")) + "</span>");
    }

    let bannerHtml = "";
    if (data.abstained && data.abstention_reason) {
      bannerHtml = '<div class="card-banner danger"><strong>Abstention :</strong> ' + escapeHtml(data.abstention_reason) + "</div>";
    } else if (data.notice) {
      bannerHtml = '<div class="card-banner warn">' + escapeHtml(data.notice) + "</div>";
    }

    let evidenceHtml = "";
    if (chunksCount > 0) {
      const items = data.retrieved_chunks
        .map((c) => {
          const lvlClass = c.access_level === "restricted" ? "pill-warn" : "pill-ok";
          const sec = c.article_ou_section ? " · " + escapeHtml(c.article_ou_section) : "";
          const page = c.page != null ? " · p." + c.page : "";
          return (
            '<div class="evidence-card">' +
            '  <div class="evidence-head">' +
            "    <div><strong>" + escapeHtml(c.source) + "</strong>" + sec + page + "</div>" +
            '    <div><span class="pill ' + lvlClass + '">' + escapeHtml(c.access_level) + "</span> " +
            '    <span class="pill pill-muted">score ' + Number(c.score || 0).toFixed(2) + "</span></div>" +
            "  </div>" +
            '  <p class="evidence-excerpt">' + escapeHtml(c.content) + "</p>" +
            "</div>"
          );
        })
        .join("");
      evidenceHtml =
        '<details class="evidence-section" ' + (data.retrieval_only ? "open" : "") + ">" +
        "  <summary>Preuves &amp; citations vérifiées (" + chunksCount + " extraits)</summary>" +
        '  <div class="evidence-list">' + items + "</div>" +
        "</details>";
    }

    card.innerHTML =
      '<div class="metrics-bar">' + badges.join("") + "</div>" +
      bannerHtml +
      '<div class="answer-body">' + renderMarkdown(data.answer) + "</div>" +
      evidenceHtml;
    return card;
  }

  async function runSingleQuery(question, engine) {
    const res = await fetch("/v1/query", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + state.token,
      },
      body: JSON.stringify({ question, engine }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "HTTP " + res.status);
    }
    return data;
  }

  async function handleSubmit(question) {
    if (!question || state.busy) return;
    if (!state.token) {
      alert("Aucun jeton JWT actif. Sélectionnez un rôle ou collez un jeton manuel.");
      return;
    }

    state.busy = true;
    els.sendBtn.disabled = true;
    els.sendBtn.querySelector(".spinner").classList.remove("hidden");
    els.emptyState.classList.add("hidden");

    const turn = document.createElement("div");
    turn.className = "turn";
    const qBubble = document.createElement("div");
    qBubble.className = "question-bubble";
    qBubble.textContent = question;
    turn.appendChild(qBubble);

    const placeholder = document.createElement("div");
    placeholder.className = "answer-card";
    placeholder.textContent = state.compare
      ? "Exécution comparative native puis langchain…"
      : "Recherche hybride RLS + reranking en cours…";
    turn.appendChild(placeholder);
    els.feed.appendChild(turn);
    els.feed.scrollTop = els.feed.scrollHeight;

    try {
      if (state.compare) {
        const nativeRes = await runSingleQuery(question, "native");
        const lcRes = await runSingleQuery(question, "langchain");
        const grid = document.createElement("div");
        grid.className = "compare-grid";
        grid.appendChild(buildAnswerCard(nativeRes));
        grid.appendChild(buildAnswerCard(lcRes));
        turn.replaceChild(grid, placeholder);
      } else {
        const res = await runSingleQuery(question, state.engine);
        turn.replaceChild(buildAnswerCard(res), placeholder);
      }
    } catch (err) {
      placeholder.classList.add("abstained");
      placeholder.innerHTML =
        '<div class="card-banner danger"><strong>Erreur :</strong> ' +
        escapeHtml(err.message || String(err)) +
        "</div>";
    } finally {
      state.busy = false;
      els.sendBtn.disabled = false;
      els.sendBtn.querySelector(".spinner").classList.add("hidden");
      els.feed.scrollTop = els.feed.scrollHeight;
    }
  }

  // Events
  els.roleBtns.forEach((btn) =>
    btn.addEventListener("click", () => selectRole(btn.dataset.role))
  );
  els.engineBtns.forEach((btn) =>
    btn.addEventListener("click", () => {
      state.engine = btn.dataset.engine;
      els.engineBtns.forEach((b) => b.classList.toggle("active", b.dataset.engine === state.engine));
    })
  );
  els.compareToggle.addEventListener("change", () => {
    state.compare = els.compareToggle.checked;
  });
  els.applyManualToken.addEventListener("click", () => {
    const val = els.manualTokenInput.value.trim();
    if (!val) return;
    state.token = val;
    els.jwtBadge.textContent = "JWT manuel actif";
    els.jwtBadge.className = "pill pill-info";
  });
  els.chips.forEach((chip) =>
    chip.addEventListener("click", () => {
      const q = chip.dataset.question;
      els.input.value = q;
      handleSubmit(q);
    })
  );
  els.clearBtn.addEventListener("click", () => {
    els.feed.querySelectorAll(".turn").forEach((n) => n.remove());
    els.emptyState.classList.remove("hidden");
  });
  els.form.addEventListener("submit", (e) => {
    e.preventDefault();
    const q = els.input.value.trim();
    if (!q) return;
    els.input.value = "";
    handleSubmit(q);
  });
  els.input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      els.form.requestSubmit();
    }
  });

  loadStatus();
})();
