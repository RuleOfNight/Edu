(() => {
  "use strict";

  // =========================================================================
  // IN-MEMORY SESSION STATE ONLY (API KEY IS NEVER PERSISTED TO STORAGE/DISK!)
  // =========================================================================
  let SESSION_API_KEY = ""; // Strictly RAM only — gone on reload or Clear!
  let bootstrapData = null;
  const resume = getLiveBinding();
  let currentPersona = resume?.persona || "gv_thilan";
  let sessionId = "v1_sess_" + Math.random().toString(36).slice(2, 10);
  let activeTraceId = null;
  let wireLogs = [];
  let activeStream = null;
  let schema = resume ? { ...resume, kind: "live", label: "Kết nối DB", questions: [], issue: "Đang kiểm tra kết nối DB…" } : null;
  const documents = createDocumentLibrary();
  let compactJsonLogs = true;

  // Database Explorer state
  let currentDbTier = "ai_core";
  let currentDbTable = null;
  let currentDbPayload = null;

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 1800);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatInlineMd(raw) {
    let s = escapeHtml(raw || "");
    s = s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    s = s.replace(/`([^`]+)`/g, '<code class="inline">$1</code>');
    return s;
  }

  function isMdTableSep(line) {
    const t = line.trim();
    return /^\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?$/.test(t);
  }

  function splitMdTableRow(line) {
    let t = line.trim();
    if (t.startsWith("|")) t = t.slice(1);
    if (t.endsWith("|")) t = t.slice(0, -1);
    return t.split("|").map((c) => c.trim());
  }

  function formatSimpleMarkdown(text) {
    const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i++;
        continue;
      }

      // Markdown Table
      if (trimmed.includes("|") && i + 1 < lines.length && isMdTableSep(lines[i + 1])) {
        const headers = splitMdTableRow(line);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
          bodyRows.push(splitMdTableRow(lines[i]));
          i++;
        }
        const thead = headers.map((h) => `<th>${formatInlineMd(h)}</th>`).join("");
        const tbody = bodyRows
          .map((r) => `<tr>${headers.map((_, idx) => `<td>${formatInlineMd(r[idx] ?? "")}</td>`).join("")}</tr>`)
          .join("");
        out.push(`<div class="md-table-wrap"><table class="data-table"><thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody></table></div>`);
        continue;
      }

      // Headings
      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        const lvl = Math.min(4, hMatch[1].length + 1);
        out.push(`<h${lvl} class="md-h">${formatInlineMd(hMatch[2])}</h${lvl}>`);
        i++;
        continue;
      }

      // Bullet list
      if (/^[-•*]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-•*]\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInlineMd(lines[i].trim().replace(/^[-•*]\s+/, ""))}</li>`);
          i++;
        }
        out.push(`<ul class="md-list">${items.join("")}</ul>`);
        continue;
      }

      // Numbered list
      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInlineMd(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`);
          i++;
        }
        out.push(`<ol class="md-list">${items.join("")}</ol>`);
        continue;
      }

      // Regular paragraph lines
      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^[-•*]\s+/.test(lines[i].trim()) &&
        !/^\d+\.\s+/.test(lines[i].trim()) &&
        !/^#{1,4}\s+/.test(lines[i].trim()) &&
        !(lines[i].includes("|") && i + 1 < lines.length && isMdTableSep(lines[i + 1]))
      ) {
        para.push(formatInlineMd(lines[i]));
        i++;
      }
      out.push(`<p class="md-p">${para.join("<br/>")}</p>`);
    }

    return out.join("");
  }

  function copyText(text) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (_) {}
    document.body.removeChild(ta);
    showToast("Đã sao chép vào clipboard!");
  }

  function prettyJson(val) {
    if (typeof val === "string") return val;
    try { return JSON.stringify(val ?? {}, null, 2); }
    catch (_) { return String(val); }
  }

  // =========================================================================
  // The explicit provider selection determines which host receives a submitted key.
  // =========================================================================
  function activeConfig() {
    const host = $("api-base-url").selectedOptions[0];
    return {
      provider: host.dataset.provider,
      model: $("api-model-input").value || host.dataset.defaultModel,
      api_key: SESSION_API_KEY,
      base_url: host.value,
      role: currentPersona,
    };
  }

  function updateApiKeyUi() {
    const badge = $("key-status-badge");
    badge.className = SESSION_API_KEY ? "key-badge active" : "key-badge idle";
    badge.textContent = SESSION_API_KEY ? "Đã nhận khóa · Chỉ RAM" : "Dùng cục bộ · Không cần khóa";
    $("btn-clear-key").hidden = !SESSION_API_KEY;
    renderPersonaBanner();
    $("api-key-input").placeholder = SESSION_API_KEY ? "Nhập khóa mới để thay" : "API key (tùy chọn)";
  }

  function resetKeyInput() {
    const input = $("api-key-input");
    input.value = "";
    input.type = "password";
    $("btn-toggle-key").setAttribute("aria-pressed", "false");
    updateApiKeyUi();
  }

  $("apikey-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const value = $("api-key-input").value.trim();
    if (!value) {
      $("api-key-input").focus();
      showToast("Nhập API key cho máy chủ đã chọn.");
      return;
    }
    SESSION_API_KEY = value;
    resetKeyInput();
    showToast("Đã nhận khóa cho tab này. Tải lại trang sẽ xóa khóa.");
    if (!$("split-workspace").hidden) $("chat-input").focus();
  });

  $("btn-clear-key").addEventListener("click", () => {
    SESSION_API_KEY = "";
    resetKeyInput();
    showToast("Đã xóa khóa khỏi phiên.");
  });

  $("btn-toggle-key").addEventListener("click", (event) => {
    const input = $("api-key-input");
    input.type = input.type === "password" ? "text" : "password";
    event.currentTarget.setAttribute("aria-pressed", String(input.type === "text"));
  });

  $("api-base-url").addEventListener("change", () => {
    const host = $("api-base-url").selectedOptions[0];
    const models = $("api-model-input");
    for (const item of models.options) {
      item.disabled = host.dataset.provider === "anthropic" && item.value.startsWith("gpt-");
    }
    models.value = host.dataset.defaultModel;
    // Never forward credentials across endpoints on a provider change.
    if (SESSION_API_KEY || $("api-key-input").value) {
      SESSION_API_KEY = "";
      resetKeyInput();
      showToast("Đã đổi máy chủ. Hãy nhập khóa cho máy chủ vừa chọn.");
    }
  });

  // =========================================================================
  // LEFT PANE: LIVE WIRE LOGS (HEADERS, BODY SENT/RECEIVED & PROCESSING)
  // =========================================================================
  function clearLogs() {
    wireLogs = [];
    activeTraceId = null;
    $("logs-count-badge").textContent = "0 bước";
    $("logs-trace-info").textContent = "Đã xóa log — gửi câu hỏi mới để ghi lại từng bước.";
    $("btn-download-logs").disabled = true;
    $("logs-feed").innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">🧾</div>
        <div class="empty-title">Nhật ký gói tin thời gian thực</div>
        <div class="empty-desc">Gửi 1 câu hỏi ở khung Chat bên cạnh hoặc chạy 1 MCP Tool để xem đầy đủ Header, Body và xử lý từng bước.</div>
      </div>`;
  }

  function classifyLogCard(entry) {
    const st = String(entry.status || "").toUpperCase();
    const ep = String(entry.endpoint || "");
    if (st === "ERROR" || st === "BLOCKED") return "st-error";
    if (ep.includes("chat/completions")) return "st-llm";
    if (ep.includes("/mcp")) return "st-mcp";
    if (st === "OK") return "st-ok";
    return "";
  }

  function statusBadgeClass(status) {
    const st = String(status || "").toUpperCase();
    if (st === "OK") return "badge-green";
    if (st === "BLOCKED" || st === "ERROR") return "badge-red";
    if (st === "RECEIVED" || st === "SENT") return "badge-blue";
    return "badge-slate";
  }

  function formatBodyForDisplay(body) {
    if (!compactJsonLogs || !body || typeof body !== "object") return prettyJson(body ?? {});
    try {
      const cloned = JSON.parse(JSON.stringify(body));
      if (Array.isArray(cloned.tools)) {
        cloned.tools = `[${cloned.tools.length} MCP Tools: ${cloned.tools.map((t) => t?.function?.name || "?").join(", ")} — bấm "JSON Full" để xem nguyên schema]`;
      }
      if (Array.isArray(cloned.messages)) {
        cloned.messages = cloned.messages.map((m) => {
          if (m && m.role === "system" && typeof m.content === "string" && m.content.length > 300) {
            return {
              ...m,
              content: `[System Prompt Prefix cố định: ${m.content.length} ký tự — bấm "JSON Full" để xem nguyên văn]`,
            };
          }
          return m;
        });
      }
      return prettyJson(cloned);
    } catch (_) {
      return prettyJson(body ?? {});
    }
  }

  function renderWireLogCard(entry, seq) {
    const card = document.createElement("div");
    card.className = `log-card ${classifyLogCard(entry)}`;
    const reqHdrStr = prettyJson(entry.request_headers || {});
    const reqBodyStr = formatBodyForDisplay(entry.request_body ?? {});
    const reqBodyFullStr = prettyJson(entry.request_body ?? {});
    const resHdrStr = prettyJson(entry.response_headers || {});
    const resBodyStr = prettyJson(entry.response_body ?? {});
    const procList = Array.isArray(entry.processing) ? entry.processing : [];

    card.innerHTML = `
      <div class="log-card-head">
        <div class="log-head-left">
          <span class="log-seq">${seq}</span>
          <div class="log-title-col">
            <div class="log-stage">${escapeHtml(entry.stage || entry.direction || "Bước " + seq)}</div>
            <div class="log-endpoint">${escapeHtml(entry.protocol || "")} · ${escapeHtml(entry.endpoint || "")}</div>
          </div>
        </div>
        <div class="log-head-right">
          ${entry.http_status !== undefined && entry.http_status !== null ? `<span class="badge badge-slate">HTTP ${escapeHtml(entry.http_status)}</span>` : ""}
          <span class="badge ${statusBadgeClass(entry.status)}">${escapeHtml(entry.status || "OK")}</span>
          <span class="badge badge-slate">${escapeHtml(entry.duration_ms ?? 0)}ms</span>
        </div>
      </div>
      <div class="log-card-summary">${escapeHtml(entry.summary || entry.direction || "")}</div>
      <div class="log-card-body">
        ${procList.length ? `
          <div class="log-proc-box">
            <strong>⚙️ Xử lý bên trong bước này</strong>
            <ul>${procList.map((p) => `<li>${escapeHtml(p)}</li>`).join("")}</ul>
          </div>
        ` : ""}

        <div>
          <div class="io-tabs">
            <button type="button" class="io-tab-btn active" data-panel="req">📤 Gửi đi (Request)</button>
            <button type="button" class="io-tab-btn" data-panel="res">📥 Nhận về (Response)</button>
          </div>

          <div class="io-grid">
            <div class="io-panel" data-panel="req">
              <div class="code-box" style="margin-bottom:6px;">
                <div class="code-box-bar"><span>📤 REQUEST HEADERS</span><button type="button" class="copy-btn" data-copy="req-hdr">📋 Copy</button></div>
                <pre class="code-pre">${escapeHtml(reqHdrStr)}</pre>
              </div>
              <div class="code-box">
                <div class="code-box-bar"><span>📤 REQUEST BODY ${compactJsonLogs ? "(Gọn)" : "(Full)"}</span><button type="button" class="copy-btn" data-copy="req-body">📋 Copy Full</button></div>
                <pre class="code-pre">${escapeHtml(reqBodyStr)}</pre>
              </div>
            </div>

            <div class="io-panel" data-panel="res" style="display:none;">
              <div class="code-box" style="margin-bottom:6px;">
                <div class="code-box-bar"><span>📥 RESPONSE HEADERS</span><button type="button" class="copy-btn" data-copy="res-hdr">📋 Copy</button></div>
                <pre class="code-pre">${escapeHtml(resHdrStr)}</pre>
              </div>
              <div class="code-box">
                <div class="code-box-bar"><span>📥 RESPONSE BODY</span><button type="button" class="copy-btn" data-copy="res-body">📋 Copy</button></div>
                <pre class="code-pre">${escapeHtml(resBodyStr)}</pre>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    card.querySelector(".log-card-head").addEventListener("click", () => {
      card.classList.toggle("collapsed");
    });

    card.querySelectorAll(".io-tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.panel;
        card.querySelectorAll(".io-tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
        card.querySelectorAll(".io-panel").forEach((p) => {
          p.style.display = p.dataset.panel === target ? "block" : "none";
        });
      });
    });

    const copyMap = { "req-hdr": reqHdrStr, "req-body": reqBodyFullStr, "res-hdr": resHdrStr, "res-body": resBodyStr };
    card.querySelectorAll(".copy-btn").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        copyText(copyMap[btn.dataset.copy] || "");
      });
    });
    return card;
  }

  function rerenderAllWireLogs() {
    const feed = $("logs-feed");
    if (!wireLogs.length) return;
    feed.innerHTML = "";
    wireLogs.forEach((item) => feed.appendChild(renderWireLogCard(item, item.seq)));
  }

  function appendWireLog(entry) {
    const feed = $("logs-feed");
    if (wireLogs.length === 0) {
      feed.innerHTML = "";
    }
    const seq = wireLogs.length + 1;
    const item = { seq, ...entry };
    wireLogs.push(item);
    $("logs-count-badge").textContent = `${wireLogs.length} bước`;
    $("btn-download-logs").disabled = false;

    feed.appendChild(renderWireLogCard(item, seq));
    feed.scrollTop = feed.scrollHeight;
  }

  $("btn-toggle-compact-json").addEventListener("click", (e) => {
    compactJsonLogs = !compactJsonLogs;
    e.target.textContent = compactJsonLogs ? "📦 JSON Gọn" : "📄 JSON Full";
    rerenderAllWireLogs();
  });

  $("btn-zoom-logs").addEventListener("click", (e) => {
    const ws = $("split-workspace");
    const zoomed = ws.classList.toggle("logs-zoomed");
    e.target.textContent = zoomed ? "⤡ Thu lại 2 cột" : "⤢ Phóng to";
  });

  // Draggable vertical splitter between Left Logs and Center Main pane
  (() => {
    const resizer = $("split-resizer");
    const ws = $("split-workspace");
    let dragging = false;
    resizer.addEventListener("mousedown", (e) => {
      dragging = true;
      resizer.classList.add("dragging");
      document.body.style.cursor = "col-resize";
      e.preventDefault();
    });
    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      const rect = ws.getBoundingClientRect();
      const pct = Math.min(76, Math.max(26, ((e.clientX - rect.left) / rect.width) * 100));
      ws.style.setProperty("--logs-width", pct.toFixed(1) + "%");
    });
    window.addEventListener("mouseup", () => {
      if (!dragging) return;
      dragging = false;
      resizer.classList.remove("dragging");
      document.body.style.cursor = "";
    });
  })();

  $("btn-expand-logs").addEventListener("click", () => {
    document.querySelectorAll(".log-card").forEach((c) => c.classList.remove("collapsed"));
  });
  $("btn-collapse-logs").addEventListener("click", () => {
    document.querySelectorAll(".log-card").forEach((c) => c.classList.add("collapsed"));
  });
  $("btn-clear-logs").addEventListener("click", clearLogs);
  $("btn-download-logs").addEventListener("click", () => {
    const blob = new Blob([JSON.stringify({ trace_id: activeTraceId, steps: wireLogs }, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `wire_logs_${activeTraceId || "session"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  });

  // =========================================================================
  // The outer navigation preserves the live chat DOM, active stream and schema state.
  // =========================================================================
  const simulationLinks = [...document.querySelectorAll(".simulation-nav a")];
  const liveTabs = [...document.querySelectorAll(".main-tabbar .tab-btn")];
  function selectLiveTab(target) {
    if (schema?.kind === "live") target = "chat";
    liveTabs.forEach((button) => {
      const active = button.dataset.tab === target;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
      $("tab-" + button.dataset.tab).classList.toggle("active", active);
    });
    documents.show(target === "documents" && !$("split-workspace").hidden);
    if (target === "database" && !currentDbTable) loadDbTier(currentDbTier);
    if (target === "reviews") feedback.load();
  }
  liveTabs.forEach((button) => button.addEventListener("click", () => selectLiveTab(button.dataset.tab)));

  function showWorkspace() {
    const example = simulationLinks.find((link) => link.hash === location.hash);
    const mode = example ? "simulation" : location.hash === "#schema" ? "schema" : "chat";
    if (mode === "schema" && !documents.canLeave()) {
      history.replaceState(null, "", "#chat");
      showWorkspace();
      selectLiveTab("documents");
      return;
    }
    document.querySelectorAll(".workspace-nav a").forEach((link) => {
      if (link.dataset.workspace === mode) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    $("split-workspace").hidden = mode !== "chat";
    $("live-schema-panel").hidden = mode !== "schema";
    $("simulation-panel").hidden = !example;
    $("apikey-form").hidden = mode !== "chat";
    documents.show(mode === "chat" && $("tab-documents").classList.contains("active"));
    if (example) {
      simulationLinks.forEach((link) => {
        if (link === example) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      });
      const frame = $("simulation-frame");
      frame.title = "Mô phỏng · " + example.textContent;
      // Only local paths declared by the application are allowed. No key or query string.
      if (frame.getAttribute("src") !== example.dataset.src) frame.src = example.dataset.src;
      $("open-simulation").href = example.dataset.src;
    } else if (mode === "schema") {
      document.dispatchEvent(new CustomEvent("mcp-schema-open"));
    } else if (location.hash === "#chat") {
      selectLiveTab("chat");
    }
  }
  window.addEventListener("hashchange", showWorkspace);
  document.addEventListener("DOMContentLoaded", showWorkspace, { once: true });
  document.addEventListener("mcp-chat-open", () => {
    if ($("split-workspace").classList.contains("logs-zoomed")) $("btn-zoom-logs").click();
    selectLiveTab("chat");
    location.hash = "chat";
  });
  document.querySelector('[data-workspace="chat"]').addEventListener("click", () => {
    if (location.hash === "#chat") selectLiveTab("chat");
  });

  // =========================================================================
  // PERSONAS & QUICK PROMPTS
  // =========================================================================
  const QUICK_PROMPTS_BY_ROLE = {
    gv_thilan: [
      { label: "📊 Điểm CK1 Toán 10A2 & HS tụt điểm", text: "Thống kê điểm cuối kỳ 1 môn Toán Song ngữ lớp 10A2 và tìm các học sinh tụt điểm mạnh so với giữa kỳ" },
      { label: "🚫 Hỏi Vật lý 10A2 (Ngoài quyền)", text: "Cho tôi xem điểm môn Vật lý lớp 10A2 học kỳ 1" },
      { label: "🚫 Hỏi Chuyên cần (Ngoài phạm vi)", text: "Tháng này lớp 10A2 có học sinh nào nghỉ học nhiều nhất?" },
      { label: "📘 Quyền của tôi", text: "Tôi đang được phân công quản lý những lớp và môn nào?" },
    ],
    gd_minhtri: [
      { label: "🔀 Tìm 'Văn An' (Gỡ trùng liên cấp)", text: "Tìm thông tin học sinh hoặc sinh viên tên Văn An" },
      { label: "🎓 SV104 + Quy chế học lại ĐH", text: "Xem bảng điểm sv104 cntt501 và tra quy chế học lại bậc Đại học xem môn nào phải học lại" },
      { label: "🏫 So sánh ĐTB khối 5 các cơ sở", text: "So sánh điểm trung bình cuối kỳ 1 khối 5 giữa các cơ sở trường" },
      { label: "🚫 Hỏi Học phí (Ngoài phạm vi)", text: "Tổng hợp công nợ học phí tháng này của toàn hệ thống" },
    ],
    default: [
      { label: "📘 Phạm vi phân quyền", text: "Tôi có quyền xem dữ liệu của những trường, lớp và môn nào?" },
      { label: "📊 Tiến độ nhập điểm", text: "Kiểm tra tiến độ nhập điểm và các lớp còn thiếu cột điểm thường xuyên" },
      { label: "📖 Tra quy chế học vụ", text: "Tra quy chế ngưỡng điểm đạt và cảnh báo học vụ áp dụng cho phạm vi của tôi" },
      { label: "🚫 Hỏi Điểm danh (Ngoài phạm vi)", text: "Lớp tôi tuần này ai đi học muộn nhiều nhất?" },
    ],
  };

  function renderPersonaBanner() {
    if (!bootstrapData) return;
    if ($("tab-reviews").classList.contains("active")) feedback.load();
    const p = bootstrapData.personas.find((x) => x.username === currentPersona) || bootstrapData.personas[0];
    if (!p) return;
    $("persona-dot").style.background = p.badge_color || "#2563eb";
    const showSchool = !schema || schema.kind === "school";
    $("engine-status-text").textContent = showSchool
      ? `ClickHouse · ${bootstrapData.mcp_tools_spec.length} công cụ MCP · ${bootstrapData.engine?.host || "máy cục bộ"}`
      : schema.issue ? "Cần kết nối lại schema" : schema.label;
    $("persona-summary").innerHTML = `<b>${escapeHtml(p.full_name)}</b> (${escapeHtml(p.role_label)})` +
      (showSchool ? ` · ${escapeHtml(p.rbac_note)}` : "");

    const prompts = [];
    if (!schema?.issue) {
      if (showSchool) {
        prompts.push(
          { label: "Thời hạn phúc khảo", text: "Thời hạn nộp đơn phúc khảo là bao lâu?" },
          { label: "Số học sinh", text: "Có bao nhiêu học sinh?" },
          { label: "Số học sinh và hạn phúc khảo", text: "Có bao nhiêu học sinh và thời hạn nộp đơn phúc khảo là bao lâu?" },
        );
        if (!schema && SESSION_API_KEY) prompts.push(...(QUICK_PROMPTS_BY_ROLE[p.username] || QUICK_PROMPTS_BY_ROLE.default));
      } else if (schema.kind === "data" && schema.connected && /bán lẻ|bán hàng|retail/i.test(schema.label)) {
        prompts.push(
          { label: "Thời hạn đổi trả", text: "Thời hạn đổi trả là bao lâu?" },
          { label: "Doanh thu và hạn đổi trả", text: "Tổng doanh thu theo chi nhánh và thời hạn đổi trả là bao lâu?" },
        );
      }
      if (schema) {
        const questions = [...schema.questions];
        if (schema.kind === "live") questions.sort((a, b) => Number(/ theo /i.test(b)) - Number(/ theo /i.test(a)));
        prompts.push(...questions.map(text => ({ label: text, text })));
      }
    }
    const qp = $("quick-prompts");
    qp.innerHTML = prompts
      .map((item, idx) => `<button type="button" class="q-chip" data-idx="${idx}">${escapeHtml(item.label)}</button>`)
      .join("");
    qp.querySelectorAll(".q-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = prompts[Number(btn.dataset.idx)];
        $("chat-input").value = item.text;
        $("chat-input").focus();
      });
    });
  }

  const schoolWelcome = $("chat-messages").innerHTML;
  function updateComposer() {
    const blocked = !!schema?.issue;
    $("chat-input").disabled = blocked;
    $("btn-send").disabled = blocked || !!activeStream;
    $("chat-input").placeholder = blocked ? "Hãy kết nối lại schema"
      : schema?.kind === "live" ? "Hỏi về số liệu, bảng hoặc khóa ngoại…"
      : schema?.kind === "metadata" ? "Hỏi về bảng, cột hoặc liên kết…" : "Hỏi về tài liệu hoặc dữ liệu…";
  }

  function renderSource() {
    const live = schema?.kind === "live";
    const label = live ? `${schema.label} · ${schema.table_count} bảng · ${schema.fk_count} khóa ngoại`
      : schema ? `${schema.label} · ${schema.connected ? "Có dữ liệu" : "Chỉ cấu trúc"}` : "Học vụ · ClickHouse";
    // The other tabs operate on the school demo or its document library.
    for (const button of liveTabs) button.hidden = live && button.dataset.tab !== "chat";
    if (live && !$("tab-chat").classList.contains("active")) selectLiveTab("chat");
    $("chat-source-bar").classList.toggle("blocked", !!schema?.issue);
    $("chat-source").textContent = `Nguồn · ${schema?.issue || label}`;
    $("chat-schema-link").textContent = live && schema.schema_id ? "Xem schema" : schema?.issue ? "Kết nối lại" : "Chọn schema";
    $("chat-disconnect").hidden = !live || !schema.schema_id;
    $("chat-school").hidden = !schema || (live && !!schema.schema_id);
    documents.setContext(currentPersona, schema);
    renderPersonaBanner();
    updateComposer();
  }

  function schemaWelcome() {
    const hint = schema.issue ? 'Mở <a href="#schema">Schema</a> để kiểm tra kết nối hoặc chọn nguồn.'
      : schema.kind === "live" ? 'Hỏi trực tiếp theo quyền của tài khoản DB. Xem bảng, cột và đường JOIN trong <a href="#schema">Schema</a>.'
      : schema.connected ? "Hỏi về bảng, số liệu hoặc tài liệu của nguồn đang chọn. Chat tự kết hợp các nguồn khi cần."
      : "DDL chỉ mô tả bảng, cột và khóa ngoại. Nguồn này không có bản ghi hoặc tài liệu đi kèm.";
    return `<div class="chat-welcome">
      <div class="welcome-title">${escapeHtml(schema.label)}</div>
      <p>${hint}</p>
      ${schema.issue ? "" : "<p>Chọn gợi ý rồi bấm <b>Gửi</b> để thử ngay. Khi dùng khóa, mô hình có thể tính phí.</p>"}
    </div>`;
  }

  function startSession() {
    activeStream?.abort();
    activeStream = null;
    sessionId = "v1_sess_" + currentPersona + "_" + Math.random().toString(36).slice(2, 10);
    $("chat-input").value = "";
    $("chat-messages").innerHTML = schema ? schemaWelcome() : schoolWelcome;
    clearLogs();
    renderSource();
  }

  // A stale binding stays blocked until the user explicitly reconnects or chooses school data.
  function invalidateSchema(issue) {
    if (schema?.kind === "live") schema = { kind: "live", label: "Chưa kết nối DB", questions: [], issue };
    else if (schema) schema = { label: schema.label, questions: [], issue };
  }
  document.addEventListener("mcp-schema-invalid", () => {
    if (!schema?.schema_id) return;
    invalidateSchema("Schema đã thay đổi. Hãy kết nối lại MCP.");
    startSession();
  });
  function selectedSchema(detail) {
    return {
      schema_id: detail.schema_id,
      kind: detail.kind,
      dialect: detail.dialect,
      connected: detail.connected === true,
      label: (!detail.connected && detail.sourceName) || detail.source_label || detail.dialect || "Schema SQL",
      questions: stringList(detail.questions),
      table_count: detail.table_count,
      fk_count: detail.fk_count,
    };
  }
  document.addEventListener("mcp-schema-active", ({ detail }) => {
    if ($("live-schema-panel").hidden || detail.persona !== currentPersona || !detail.schema_id) return;
    schema = selectedSchema(detail);
    startSession();
  });
  function matchesLive(detail) {
    return schema?.kind === "live" && detail.persona === currentPersona && detail.schema_id === schema.schema_id;
  }
  document.addEventListener("mcp-live-update", ({ detail }) => {
    if (!matchesLive(detail)) return;
    if (detail.issue) {
      schema = { ...schema, issue: detail.issue, questions: [] };
      startSession();
      return;
    }
    const replaceWelcome = !!schema.issue;
    schema = selectedSchema(detail);
    if (replaceWelcome) $("chat-messages").innerHTML = schemaWelcome();
    renderSource();
  });
  document.addEventListener("mcp-live-closed", ({ detail }) => {
    if (!matchesLive(detail)) return;
    schema = { kind: "live", label: "Chưa kết nối DB", issue: detail.issue || "Đã ngắt kết nối DB. Hãy chọn nguồn.", questions: [] };
    startSession();
  });
  $("chat-school").addEventListener("click", () => {
    if (!documents.canLeave()) return;
    schema = null;
    startSession();
  });

  $("btn-new-session").addEventListener("click", startSession);

  $("persona-select").addEventListener("change", (e) => {
    if (currentPersona === e.target.value) return;
    if (!documents.canLeave()) {
      e.target.value = currentPersona;
      return;
    }
    currentPersona = e.target.value;
    invalidateSchema("Vai trò đã thay đổi. Hãy kết nối lại MCP.");
    document.dispatchEvent(new CustomEvent("mcp-persona-ready"));
    $("rls-result").hidden = true;
    $("lab-tool-output").textContent = "Chạy lại công cụ với vai trò vừa chọn.";
    startSession();
    if (currentDbTier === "ai_mcp") loadDbTier("ai_mcp");
  });

  startSession();

  // =========================================================================
  // CHAT STREAMING (SSE: thinking_step, wire_log, table_ready, answer_delta, done)
  // =========================================================================
  const FRIENDLY_COL_LABELS = {
    term_id: "Học kỳ",
    school_year_label: "Năm học",
    school_year_id: "Mã năm",
    school_name: "Cơ sở",
    edu_level_code: "Cấp học",
    program_name: "Hệ đào tạo",
    grade_level_num: "Khối",
    classroom_name: "Lớp",
    subject_name: "Môn học",
    student_name: "Học sinh / SV",
    student_display_tag: "Mã định danh",
    so_hs: "Sĩ số",
    student_count: "Sĩ số",
    tx_avg: "ĐTB TX",
    gk: "Điểm GK",
    ck: "Điểm CK",
    term_avg: "ĐTB Học kỳ",
    dtb_gk: "ĐTB GK",
    dtb_ck: "ĐTB CK",
    avg_ck: "ĐTB CK",
    ck_min: "CK thấp nhất",
    min_ck: "CK thấp nhất",
    ck_max: "CK cao nhất",
    drop_gk_ck: "Mức tụt (GK-CK)",
    sl_ck_duoi_5: "SL CK < 5.0",
    sl_dtb_duoi_5: "SL ĐTB < 5.0",
    sl_chua_ck: "Chưa có CK",
    cnt_ck_lt_5: "SL CK < 5.0",
    cnt_ck_ge_8: "SL CK ≥ 8.0",
    cnt_term_ge_8: "SL ĐTB ≥ 8.0",
    cnt_term_lt_5: "SL ĐTB < 5.0",
    cnt_missing_tx: "Thiếu ĐĐGtx",
    missing_tx_count: "Thiếu TX",
    missing_gk_count: "Thiếu GK",
    missing_ck_count: "Thiếu CK",
    missing_eval_count: "Thiếu đánh giá",
    missing_feedback_count: "Thiếu nhận xét",
    is_locked_mid: "Khóa sổ GK",
    is_locked_final: "Khóa sổ CK",
    is_missing_tx: "Tình trạng ĐĐGtx",
    is_missing_gk: "Tình trạng GK",
    is_missing_ck: "Tình trạng CK",
    is_missing_eval: "Tình trạng đánh giá",
    has_final_feedback: "Nhận xét CK",
    achievement_level: "Mức đạt (TT27)",
    pass_fail_grade: "Đạt / Chưa đạt",
    conduct_rating: "Rèn luyện",
    academic_rating: "Học tập",
    skill_score: "Điểm kỹ năng",
    attitude_score: "Điểm thái độ",
    overall_band: "Xếp loại năng lực",
    rubric_feedback: "Nhận xét năng lực",
    feedback_mid: "Nhận xét GK",
    feedback_final: "Nhận xét CK",
    homeroom_feedback: "Nhận xét GVCN",
    remark_text: "Nhận xét tuần",
    week_no: "Tuần",
    need_attention: "Cần lưu ý",
    loai: "Hạng mục",
    gia_tri: "Kết quả",
    nhan_xet: "Nhận xét",
  };

  const TECHNICAL_FLAG_COLS = new Set([
    "is_numeric",
    "is_missing_tx",
    "is_missing_gk",
    "is_missing_ck",
    "is_missing_eval",
    "has_final_feedback",
    "feedback_final_hash",
    "is_moving_class",
  ]);

  function formatCellValue(col, val) {
    if (val === null || val === undefined || val === "") return "—";
    if (col === "term_id" && (val === 1 || val === "1")) return "HK1";
    if (col === "term_id" && (val === 2 || val === "2")) return "HK2";
    if (col.startsWith("is_missing_")) return Number(val) === 1 ? "Thiếu" : "Đủ";
    if (col.startsWith("is_locked_")) return Number(val) === 1 ? "Đã khóa" : "Đang mở";
    if (col === "has_final_feedback" || col === "need_attention") return Number(val) === 1 ? "Có" : "Không";
    if (typeof val === "object") return JSON.stringify(val);
    return String(val);
  }

  function schoolColumns(allCols, aiLabels, rows) {
    const colSet = new Set(allCols);
    // Hide raw technical ID columns if their human-readable name column is already present
    const hiddenIfNamed = [
      ["classroom_id", "classroom_name"],
      ["subject_id", "subject_name"],
      ["school_id", "school_name"],
      ["student_id", "student_name"],
      ["program_id", "program_name"],
      ["school_year_id", "school_year_label"],
    ];
    const hiddenSet = new Set();
    for (const [idCol, nameCol] of hiddenIfNamed) {
      if (colSet.has(idCol) && colSet.has(nameCol)) hiddenSet.add(idCol);
    }

    // Hide internal technical flags unless AI explicitly labeled them for the user
    for (const c of allCols) {
      if (TECHNICAL_FLAG_COLS.has(c) && !aiLabels[c]) {
        hiddenSet.add(c);
      }
    }

    // Automatically hide columns whose values are 100% empty/null across all rows (e.g. TT27 cols on numeric subjects)
    for (const c of allCols) {
      if (hiddenSet.has(c)) continue;
      const allEmpty = rows.every((r) => r[c] === null || r[c] === undefined || r[c] === "");
      if (allEmpty) hiddenSet.add(c);
    }

    const visible = allCols.filter((c) => !hiddenSet.has(c));
    return visible.length ? visible : allCols;
  }

  function buildInlineTableHtml(pt, opts = {}) {
    if (!pt || !Array.isArray(pt.rows) || pt.rows.length === 0) return "";
    const allCols = pt.columns && pt.columns.length ? pt.columns : Object.keys(pt.rows[0]);
    const aiLabels = pt.column_labels && typeof pt.column_labels === "object" ? pt.column_labels : {};

    const cols = opts.generic ? allCols : schoolColumns(allCols, aiLabels, pt.rows);
    const head = cols
      .map((c) => {
        const label = (Object.hasOwn(aiLabels, c) && aiLabels[c]) || (opts.generic ? c : FRIENDLY_COL_LABELS[c]) || c.replace(/_/g, " ").replace(/^\w/, (ch) => ch.toUpperCase());
        return `<th title="${escapeHtml(c)}">${escapeHtml(label)}</th>`;
      })
      .join("");
    const rows = pt.rows
      .map((r) => `<tr>${cols.map((c) => `<td>${escapeHtml(formatCellValue(opts.generic ? "" : c, r[c]))}</td>`).join("")}</tr>`)
      .join("");
    const rowCnt = pt.row_count ?? pt.rows.length;
    const titleText = pt.explanation || "Kết quả truy vấn";
    const engine = opts.generic
      ? ({ sqlite: "SQLite", postgres: "PostgreSQL", mysql: "MySQL" }[opts.dialect] || "MCP")
      : pt.engine_mode || "ClickHouse";
    const isCollapsed = !!opts.collapsed;
    return `
      <div class="inline-table-card${isCollapsed ? " collapsed" : ""}">
        <div class="inline-table-head" title="Bấm để mở rộng / thu gọn bảng dữ liệu">
          <span class="inline-table-title">📊 <span>${escapeHtml(titleText)}</span> (${escapeHtml(rowCnt)} dòng)</span>
          <span class="inline-table-right">
            <span class="inline-table-engine">${escapeHtml(engine)}</span>
            <span class="inline-table-toggle">${isCollapsed ? "▼ Xem bảng" : "▲ Thu gọn"}</span>
          </span>
        </div>
        <div class="inline-table-scroll" style="display:${isCollapsed ? "none" : "block"};">
          <table class="data-table"><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table>
        </div>
      </div>`;
  }

  function bindTableToggles(container) {
    container.querySelectorAll(".inline-table-head").forEach((headEl) => {
      if (headEl.dataset.bound) return;
      headEl.dataset.bound = "1";
      headEl.addEventListener("click", () => {
        const card = headEl.closest(".inline-table-card");
        if (!card) return;
        const collapsed = card.classList.toggle("collapsed");
        const scrollEl = card.querySelector(".inline-table-scroll");
        if (scrollEl) scrollEl.style.display = collapsed ? "none" : "block";
        const tog = headEl.querySelector(".inline-table-toggle");
        if (tog) tog.textContent = collapsed ? "▼ Xem bảng" : "▲ Thu gọn";
      });
    });
  }

  function keepAnswerTopVisible(feed, asstRow) {
    if (!feed || !asstRow) return;
    const maxScroll = Math.max(0, asstRow.offsetTop - 16);
    const target = Math.min(feed.scrollHeight - feed.clientHeight, maxScroll);
    if (target > feed.scrollTop) {
      feed.scrollTop = target;
    }
  }

  function createAssistantMessageShell() {
    const feed = $("chat-messages");
    const welcome = feed.querySelector(".chat-welcome");
    if (welcome) welcome.remove();

    const row = document.createElement("div");
    row.className = "msg-row assistant";
    row.innerHTML = `
      <div class="msg-bubble">
        <div class="thinking-box">
          <button type="button" class="thinking-head" aria-expanded="true">
            <div class="thinking-head-left">
              <div class="think-spinner"></div>
              <span class="think-title" aria-live="polite">Đang tiếp nhận câu hỏi</span>
            </div>
            <span class="think-toggle">Thu gọn ▴</span>
          </button>
          <div class="thinking-body"></div>
        </div>
        <div class="msg-answer"></div>
        <div class="msg-table-slot"></div>
        <div class="msg-extra"></div>
        <div class="msg-sources"></div>
        <div class="msg-meta" style="display:none;"></div>
      </div>`;

    const tBox = row.querySelector(".thinking-box");
    const tToggle = row.querySelector(".think-toggle");
    tBox.querySelector(".thinking-head").addEventListener("click", () => {
      const col = tBox.classList.toggle("collapsed");
      tBox.dataset.touched = 'yes';
      tToggle.textContent = col ? 'Xem chi tiết ▾' : 'Thu gọn ▴';
      tBox.querySelector('.thinking-head').setAttribute('aria-expanded',String(!col));
    });

    feed.appendChild(row);
    feed.scrollTop = feed.scrollHeight;
    return row;
  }

  function usageLabel(u) {
    if (!u) return '';
    const reads = Number(u.cached_tokens) || 0;
    const writes = Number(u.cache_write_tokens) || 0;
    const fresh = Math.max(0, Number(u.prompt_tokens || 0) - reads - writes);
    const lines = [ (u.estimated ? '≈ ' : '') + fresh + ' đầu vào mới', reads + ' từ cache', Number(u.completion_tokens || 0) + ' đầu ra'];
    if (u.model_calls !== undefined) lines.unshift(Number(u.model_calls) + ' lượt AI');
    if (writes) lines.splice(-1, 0, writes + ' ghi cache');
    let price = '';
    if (u.response_cache_hit) price = 'Cache ứng dụng · 0 ₫';
    else if (Number.isFinite(u.cost_vnd)) {
      const value = u.cost_vnd > 0 && u.cost_vnd < 0.01 ? '&lt; 0,01' :
        u.cost_vnd.toLocaleString('vi-VN', {maximumFractionDigits: 2});
      price = `Giá hãng ≈ ${value} ₫`;
    } else if (u.model_calls) price = 'Chưa đủ dữ liệu tính phí';
    const tip = u.usd_vnd ? `Giá API tiêu chuẩn · Vietcombank ${u.rate_date} · ${Number(u.usd_vnd).toLocaleString('vi-VN')} ₫/USD` : '';
    return '<span class="badge badge-slate">' + lines.join(' · ') + '</span>' +
      (price ? `<span class="badge badge-blue" title="${escapeHtml(tip)}">${price}</span>` : '');
  }

  function upsertThinkingStep(row, step) {
    const box = row.querySelector('.thinking-box');
    const heading = box.querySelector('.think-title');
    const label = step.label || 'Đang tra cứu';
    if (step.status === 'running') heading.textContent = label;
    if (step.step_id === 'model' && step.status === 'running') return;
    let item = [...box.querySelectorAll('.think-item')].find(el => el.dataset.step === step.step_id);
    if (!item) {
      item = document.createElement('div');
      item.dataset.step = step.step_id;
      item.className = 'think-item';
      box.querySelector('.thinking-body').append(item);
    }
    item.dataset.status = step.status;
    const duration = parseFloat(step.ms);
    const time = !Number.isFinite(duration) ? '' : duration >= 1000 ? (duration/1000).toFixed(1)+' s' : Math.round(duration)+' ms';
    const mark = {running:'·', error:'!', blocked:'!', done:'✓'}[step.status] || '·';
    item.innerHTML = '<span class="think-check" aria-hidden="true">'+mark+'</span>' +
      '<div class="think-text-col"><div class="think-step-label">'+escapeHtml(label)+'</div>' +
      (step.detail ? '<div class="think-detail">'+escapeHtml(step.detail)+'</div>' : '') +
      '</div><span class="think-ms">'+time+'</span>';
  }

  function endActivity(box, total, failed = false) {
    if (!box.querySelector(".think-item")) {
      box.classList.add("done");
      box.hidden = true;
      return;
    }
    const warnings = box.querySelectorAll('[data-status=error],[data-status=blocked]').length;
    const queries = box.querySelectorAll('[data-step^=mcp_]').length;
    const parts = [failed ? 'Đã dừng' : 'Đã xử lý'];
    if (queries) parts.push(queries+' lần tra cứu');
    if (warnings) parts.push(warnings+' lần bị chặn hoặc lỗi');
    if (total) parts.push((total/1000).toFixed(1)+' giây');
    box.classList.add('done');
    box.classList.toggle('has-warnings', !!warnings || failed);
    box.querySelector('.think-spinner')?.remove();
    box.querySelector('.think-title').textContent = parts.join(' · ');
    if (!box.dataset.touched && !failed) box.classList.add('collapsed');
    const closed = box.classList.contains('collapsed');
    box.querySelector('.think-toggle').textContent = closed ? 'Xem chi tiết ▾' : 'Thu gọn ▴';
    box.querySelector('.thinking-head').setAttribute('aria-expanded',String(!closed));
  }

  function stringList(values) {
    return Array.isArray(values) ? values.filter(value => typeof value === "string" && value.trim()) : [];
  }

  function renderEvidence(row, { sources, tools_used }) {
    const slot = row.querySelector(".msg-sources");
    const names = new Set();
    for (const entry of Array.isArray(sources) ? sources : []) {
      const name = typeof entry === "string" ? entry : entry?.source;
      if (typeof name !== "string" || !name.trim()) continue;
      const version = entry?.version;
      names.add(version ? `${name} · ${version}` : name);
    }
    slot.replaceChildren();
    for (const [label, values] of [["Nguồn", names], ["Công cụ", new Set(stringList(tools_used))]]) {
      if (!values.size) continue;
      const line = document.createElement("div");
      const heading = document.createElement("strong");
      heading.textContent = label;
      line.append(heading, document.createTextNode(" · " + [...values].join(", ")));
      slot.append(line);
    }
  }

  async function sendChatMessage(message, local) {
    if (activeStream || !message.trim() || schema?.issue) return;
    const controller = new AbortController();
    activeStream = controller;
    const binding = schema;
    updateComposer();

    clearLogs();
    const cfg = activeConfig();
    $("logs-trace-info").textContent = local ? `Cục bộ · ${cfg.role}` : `Đang chạy · ${cfg.role} · ${cfg.provider} · ${cfg.model}`;

    const feed = $("chat-messages");
    const welcome = feed.querySelector(".chat-welcome");
    if (welcome) welcome.remove();

    const userRow = document.createElement("div");
    userRow.className = "msg-row user";
    userRow.innerHTML = `<div class="msg-bubble">${escapeHtml(message)}</div>`;
    feed.appendChild(userRow);

    const asstRow = createAssistantMessageShell();
    const answerEl = asstRow.querySelector(".msg-answer");
    const tableSlot = asstRow.querySelector(".msg-table-slot");
    const metaEl = asstRow.querySelector(".msg-meta");
    const thinkBox = asstRow.querySelector(".thinking-box");

    const reqPayload = {
      persona: currentPersona,
      ...(binding && { schema_id: binding.schema_id }),
      session_id: sessionId,
      message,
      ...(!local && {
        llm_provider: cfg.provider,
        llm_api_key: cfg.api_key,
        llm_model: cfg.model,
        llm_base_url: cfg.base_url,
      }),
      debug_inspector: true,
    };

    // Also protect the inspector and JSON export if an upstream error echoes credentials.
    const redact = (value) => typeof value === "string" && cfg.api_key
      ? value.replaceAll(cfg.api_key, "••••") : value;
    function safeValue(field, value) {
      if (/^(authorization|x-api-key|(?:llm_)?api_key)$/i.test(field)) return "••••";
      return redact(value);
    }
    function showChatError(status, text, invalidSession = false) {
      const error = redact(text || "Không nhận được phản hồi từ máy chủ.");
      answerEl.textContent = error;
      answerEl.setAttribute("role", "alert");
      $("logs-trace-info").textContent = `Đã dừng · ${status || ""}`;
      if (binding && invalidSession && binding.kind !== "live") {
        invalidateSchema("Phiên schema không còn hợp lệ. Hãy kết nối lại MCP.");
        renderSource();
      }
    }
    try {
      const resp = await fetch("/api/chat/stream", {
        method: "POST", mode: "same-origin", credentials: "same-origin", cache: "no-store", redirect: "error",
        signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(reqPayload),
      });

      if (!resp.ok || !resp.body) {
        const raw = await resp.text();
        if (controller.signal.aborted) return;
        let detail = raw;
        try {
          const body = JSON.parse(raw, safeValue);
          detail = typeof body.detail === "string" ? body.detail : body.message || "Yêu cầu không hợp lệ.";
        } catch (_) { /* plain text HTTP error */ }
        showChatError(resp.status, `Lỗi HTTP ${resp.status} · ${detail}`, [403, 404, 409, 410].includes(resp.status));
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      let streamedAnswer = "";
      const evidence = {};
      let usage;

      while (true) {
        const { done, value } = await reader.read();
        if (controller.signal.aborted) return;
        if (done) throw new Error("Kết nối kết thúc trước khi có kết quả đầy đủ.");
        buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");

        let idx;
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          const rawEvent = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);

          let evType = "message";
          let evDataStr = "";
          for (const line of rawEvent.split("\n")) {
            if (line.startsWith("event:")) evType = line.slice(6).trim();
            else if (line.startsWith("data:")) evDataStr += line.slice(5).trim();
          }
          if (!evDataStr) continue;

          let evData;
          try { evData = JSON.parse(evDataStr, safeValue); }
          catch (_) { continue; }

          if ((evData.sources || evData.tools_used) && ["answer", "answer_delta", "done"].includes(evType)) {
            if (Array.isArray(evData.sources)) evidence.sources = evData.sources;
            if (Array.isArray(evData.tools_used)) evidence.tools_used = evData.tools_used;
            renderEvidence(asstRow, evidence);
          }
          if (!local && (evType === "usage" || evData.usage)) {
            usage = evData.usage || evData;
            metaEl.style.display = "flex";
            metaEl.innerHTML = usageLabel(usage);
          }
          if (evType === "thinking_step") {
            upsertThinkingStep(asstRow, evData);
          } else if (evType === "wire_log") {
            appendWireLog(evData);
          } else if (evType === "thinking_done") {
            endActivity(thinkBox, evData.total_ms, !!evData.failed);
          } else if (evType === "table_ready") {
            if (!evData.suppress_ui_table) {
              const tblList = Array.isArray(evData.tables) && evData.tables.length
                ? evData.tables
                : (evData.primary_table ? [evData.primary_table] : []);
              if (tblList.length) {
                const collapseAll = tblList.length > 1;
                tableSlot.innerHTML = tblList
                  .map((t) => {
                    const cnt = t.row_count ?? (Array.isArray(t.rows) ? t.rows.length : 0);
                    return buildInlineTableHtml(t, { collapsed: collapseAll || cnt > 5, generic: binding && binding.kind !== "school", dialect: binding?.dialect });
                  })
                  .join("");
                bindTableToggles(tableSlot);
              }
            }
          } else if (evType === "answer") {
            streamedAnswer = evData.answer || evData.text || streamedAnswer;
            answerEl.innerHTML = formatSimpleMarkdown(streamedAnswer);
          } else if (evType === "answer_delta") {
            if (evData.append) {
              streamedAnswer += (evData.delta || "");
            } else {
              streamedAnswer = (evData.delta || "");
            }
            answerEl.innerHTML = formatSimpleMarkdown(streamedAnswer);
          } else if (evType === "done") {
            if (evData.answer?.trim()) streamedAnswer = evData.answer;
            // Keep the document name once in the verified source list for a single local citation.
            if (local && evidence.sources?.length === 1 && evidence.sources[0]?.source) {
              const citation = `Theo ${evidence.sources[0].source}`;
              streamedAnswer = streamedAnswer.split("\n\n").filter(part => part !== citation).join("\n\n");
            }
            answerEl.innerHTML = formatSimpleMarkdown(streamedAnswer);
            feedback.show(asstRow, evData);
            // Local tables arrive before the answer. Keep their scope and drop only a repeated note.
            if (local && streamedAnswer) {
              tableSlot.querySelectorAll(".inline-table-title > span").forEach(title => {
                const text = title.textContent;
                if (streamedAnswer.includes(text)) {
                  title.textContent = "Kết quả truy vấn";
                  return;
                }
                for (const separator of text.matchAll(/[.!?]\s+/g)) {
                  const note = text.slice(separator.index + separator[0].length);
                  if (note && streamedAnswer.includes(note)) {
                    title.textContent = text.slice(0, separator.index + 1);
                    break;
                  }
                }
              });
            }
            if (!thinkBox.classList.contains("done")) endActivity(thinkBox, evData.total_duration_ms);
            activeTraceId = evData.trace_id || activeTraceId;
            const model = local ? "Cục bộ"
              : `${evData.llm_provider || cfg.provider} · ${evData.llm_model || cfg.model}`;
            const duration = evData.total_duration_ms != null ? `${evData.total_duration_ms} ms` : "";
            $("logs-trace-info").textContent = [activeTraceId, model, duration].filter(Boolean).join(" · ");
            metaEl.style.display = "flex";
            metaEl.innerHTML = `
              <span class="badge badge-blue">${escapeHtml(model)}</span>
              ${duration ? `<span class="badge badge-slate">${escapeHtml(duration)}</span>` : ""}
              ${local ? "" : usageLabel(usage)}
              ${activeTraceId ? `<span class="badge badge-slate">Trace ${escapeHtml(activeTraceId)}</span>` : ""}
            `;
            keepAnswerTopVisible(feed, asstRow);
            return;
          } else if (evType === "error") {
            showChatError(evData.status, evData.message, evData.invalid_schema === true);
            keepAnswerTopVisible(feed, asstRow);
            return;
          }
          if (evType === "thinking_step") {
            feed.scrollTop = feed.scrollHeight;
          } else if (evType === "answer_delta" || evType === "table_ready") {
            keepAnswerTopVisible(feed, asstRow);
          }
        }
      }
    } catch (err) {
      if (!controller.signal.aborted) showChatError(null, `Lỗi kết nối · ${err.message}`);
    } finally {
      controller.abort();
      if (activeStream === controller) {
        if (!thinkBox.classList.contains("done")) endActivity(thinkBox, 0, true);
        activeStream = null;
        updateComposer();
        if (binding?.kind === "live") document.dispatchEvent(new CustomEvent("mcp-live-check"));
        if (!$("split-workspace").hidden && $("tab-chat").classList.contains("active")) $("chat-input").focus();
      }
    }
  }

  const feedback = window.createFeedback({
    $, toast: showToast, getPersona: () => currentPersona,
    send(text) {
      if (activeStream) return;
      $("chat-input").value = text;
      submitQuestion();
    },
  });

  function submitQuestion() {
    if (activeStream || schema?.issue) return;
    const inp = $("chat-input");
    const msg = inp.value.trim();
    if (!msg) {
      inp.focus();
      showToast("Nhập câu hỏi hoặc chọn một gợi ý.");
      return;
    }
    const pendingKey = $("api-key-input").value.trim();
    const local = !SESSION_API_KEY;
    if (!local && pendingKey) {
      showToast("Bấm Dùng khóa để đổi khóa hoặc xóa nội dung khóa đang nhập.");
      $("api-key-input").focus();
      return;
    }
    if ([SESSION_API_KEY, pendingKey].some(key => key.length >= 8 && msg.includes(key))) {
      showToast("Hãy bỏ API key khỏi nội dung câu hỏi trước khi gửi.");
      return;
    }
    inp.value = "";
    sendChatMessage(msg, local);
  }
  $("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitQuestion();
  });

  // =========================================================================
  // TAB 2: DATABASE EXPLORER (CLICKHOUSE ai_core / ai_mcp / POSTGRES OLTP)
  // =========================================================================
  async function loadDbTier(tier) {
    currentDbTier = tier;
    document.querySelectorAll(".db-tier-pills .pill-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tier === tier);
    });
    const listEl = $("db-table-list");
    listEl.innerHTML = `<div class="muted-note">Đang tải danh sách bảng (${escapeHtml(tier)})...</div>`;

    try {
      let items = [];
      if (tier === "ai_core") {
        const data = await fetch("/api/explorer/ai-core/tables").then((r) => r.json());
        items = (data.tables || []).map((t) => ({ name: t.name, count: t.row_count, note: t.note }));
      } else if (tier === "ai_mcp") {
        const views = (bootstrapData && bootstrapData.ai_mcp_views) || [];
        items = views.map((v) => ({ name: v, count: "view", note: `Xem theo quyền ${currentPersona}` }));
      } else {
        const data = await fetch("/api/explorer/postgres/tables").then((r) => r.json());
        items = (data.tables || []).map((t) => ({ name: t.name, count: t.row_count, note: t.note || "" }));
      }

      listEl.innerHTML = items
        .map(
          (t) => `
          <button type="button" class="db-tbl-item" data-name="${escapeHtml(t.name)}" title="${escapeHtml(t.note || t.name)}">
            <span class="db-tbl-name">${escapeHtml(t.name)}</span>
            <span class="badge badge-slate">${escapeHtml(t.count)}</span>
          </button>`
        )
        .join("");

      listEl.querySelectorAll(".db-tbl-item").forEach((btn) => {
        btn.addEventListener("click", () => loadDbTable(btn.dataset.name));
      });
      if (items.length) {
        loadDbTable(items[0].name);
      }
    } catch (err) {
      listEl.innerHTML = `<div class="muted-note" style="color:var(--red);">Lỗi tải bảng: ${escapeHtml(err.message)}</div>`;
    }
  }

  function renderCurrentDbTable(filterKw = "") {
    const box = $("db-table-container");
    if (!currentDbPayload) return;
    const cols = currentDbPayload.columns || [];
    const allRows = currentDbPayload.rows || [];
    const kw = filterKw.trim().toLowerCase();
    const rows = kw
      ? allRows.filter((r) => JSON.stringify(r).toLowerCase().includes(kw))
      : allRows;

    if (!rows.length) {
      box.innerHTML = `<div class="muted-note" style="padding:18px;">0 dòng phù hợp (${currentDbTier === "ai_mcp" ? `vai trò ${escapeHtml(currentPersona)} không có dòng nào trong view này` : "bảng trống hoặc không khớp bộ lọc"}).</div>`;
      return;
    }

    const head = cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
    const body = rows
      .map((r) => `<tr>${cols.map((c) => `<td>${escapeHtml(typeof r[c] === "object" && r[c] !== null ? JSON.stringify(r[c]) : r[c] ?? "")}</td>`).join("")}</tr>`)
      .join("");
    box.innerHTML = `<table class="data-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
  }

  async function loadDbTable(name) {
    currentDbTable = name;
    document.querySelectorAll(".db-tbl-item").forEach((b) => {
      b.classList.toggle("active", b.dataset.name === name);
    });
    $("db-cur-title").textContent = `${currentDbTier}.${name}`;
    $("db-cur-meta").textContent = "Đang truy vấn dữ liệu thật...";
    $("db-table-container").innerHTML = `<div class="muted-note" style="padding:18px;">Đang tải...</div>`;

    try {
      let url = "";
      if (currentDbTier === "ai_core") url = `/api/explorer/ai-core/${encodeURIComponent(name)}?limit=100`;
      else if (currentDbTier === "ai_mcp") url = `/api/explorer/ai-mcp/${encodeURIComponent(name)}?persona=${encodeURIComponent(currentPersona)}&limit=100`;
      else url = `/api/explorer/postgres/${encodeURIComponent(name)}?limit=100`;

      const data = await fetch(url).then((r) => r.json());
      currentDbPayload = data;
      $("db-cur-meta").textContent =
        `Hiển thị ${(data.rows || []).length} / ${data.total_rows ?? (data.rows || []).length} dòng · ${(data.columns || []).length} cột · ${data.duration_ms ?? 0}ms` +
        (currentDbTier === "ai_mcp" ? ` · Vai trò: ${currentPersona}` : "");
      renderCurrentDbTable($("db-filter-input").value);
    } catch (err) {
      $("db-table-container").innerHTML = `<div class="muted-note" style="padding:18px;color:var(--red);">Lỗi: ${escapeHtml(err.message)}</div>`;
    }
  }

  document.querySelectorAll(".db-tier-pills .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => loadDbTier(btn.dataset.tier));
  });
  $("db-filter-input").addEventListener("input", (e) => renderCurrentDbTable(e.target.value));

  $("btn-run-sync").addEventListener("click", async () => {
    const btn = $("btn-run-sync");
    btn.disabled = true;
    btn.textContent = "⏳ Đang đồng bộ...";
    try {
      const res = await fetch("/api/sync/run", { method: "POST" }).then((r) => r.json());
      showToast(`Đồng bộ xong ${res.target_ai_core_total_rows || 0} dòng sang ClickHouse!`);
      loadDbTier(currentDbTier);
    } catch (err) {
      showToast("Lỗi đồng bộ: " + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "🔄 Chạy Đồng bộ 1 chiều (ETL)";
    }
  });

  // =========================================================================
  // TAB 3: MCP TOOLS RUNNER & BUSINESS DEFINITIONS
  // =========================================================================
  const LAB_PRESETS = {
    describe_data: {query: "thành tích lớp và nhận xét tuần cần chú ý"},
    get_my_scope: {},
    find_entities: { queries: ["Văn An"], entity_type: "student" },
    query_data: {
      sql: "SELECT classroom_name, subject_name, student_name, gk, ck, term_avg FROM subject_scores WHERE term_id = 1 AND is_numeric = 1 ORDER BY ck DESC LIMIT 15",
      explanation: "Kiểm tra danh sách điểm cuối kỳ 1 theo phạm vi quyền hiện tại",
    },
    search_documents: { query: "thời hạn nộp đơn phúc khảo" },
    search_knowledge_rag: { query: "quy chế ngưỡng điểm đạt học lại", target_edu_level: "DH" },
  };

  $("lab-tool-select").addEventListener("change", (e) => {
    $("lab-tool-args").value = JSON.stringify(LAB_PRESETS[e.target.value] || {}, null, 2);
  });

  $("rls-example").addEventListener("click", () => {
    $("lab-tool-select").value = "query_data";
    $("lab-tool-args").value = JSON.stringify({
      sql: "SELECT subject_name, count() AS so_dong FROM subject_scores WHERE classroom_name = '10A2' AND term_id = 1 GROUP BY subject_name ORDER BY subject_name"
    }, null, 2);
    $("btn-run-lab-tool").click();
  });

  $("btn-run-lab-tool").addEventListener("click", async () => {
    const runPersona = currentPersona;
    $("rls-result").hidden = true;
    const toolName = $("lab-tool-select").value;
    let args = {};
    try {
      args = JSON.parse($("lab-tool-args").value || "{}");
    } catch (_) {
      showToast("JSON tham số không hợp lệ!");
      return;
    }

    $("lab-tool-output").textContent = "⏳ Đang gửi POST /mcp...";
    try {
      const res = await fetch("/api/lab/mcp-call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          persona: currentPersona,
          tool_name: toolName,
          arguments: args,
          debug_inspector: true,
        }),
      }).then((r) => r.json());

      if (runPersona !== currentPersona || schema?.kind === "live") return;
      const summary = $("rls-result");
      const data = res.structured;
      if (res.is_error || data?.rows?.length && data.columns?.join() === "subject_name,so_dong") {
        summary.hidden = false;
        summary.dataset.error = String(Boolean(res.is_error));
        summary.textContent = res.is_error ? `HTTP ${res.http_status} · ${res.error_message}` :
          `ai_core.permission · ${data.cache_hit ? "Bộ nhớ đệm theo quyền" : "ClickHouse"} · ` +
          data.rows.map(r => `${r.subject_name} (${r.so_dong})`).join(" · ");
      }
      $("lab-tool-output").textContent = prettyJson(res.error_message || data || res);
      clearLogs();
      $("logs-trace-info").textContent = `Direct MCP Tool Test · ${toolName} · Vai trò: ${currentPersona}`;
      appendWireLog({
        stage: `Direct MCP Tool · ${toolName}`,
        direction: "Tool Tester → POST /mcp",
        protocol: "HTTP POST JSON-RPC 2.0",
        endpoint: "POST /mcp",
        status: res.is_error ? "BLOCKED" : "OK",
        http_status: res.http_status || 200,
        duration_ms: res.duration_ms || 0,
        summary: res.is_error ? `🛑 ${res.error_message}` : `✅ ${toolName} hoàn tất (${res.duration_ms}ms)`,
        request_headers: { "Content-Type": "application/json", "MCP-Protocol-Version": "2025-03-26", persona: currentPersona },
        request_body: { jsonrpc: "2.0", method: "tools/call", params: { name: toolName, arguments: args } },
        processing: [
          `Thực thi trực tiếp công cụ \`${toolName}\` bằng tài khoản \`${currentPersona}\`.`,
          res.is_error ? `Bị chặn ở ${res.blocked_stage}: ${res.error_message}` : "Máy chủ MCP đã trả kết quả.",
        ],
        response_headers: { "Content-Type": "application/json" },
        response_body: res.structured || { error: res.error_message, trace: res.middleware_trace },
      });
    } catch (err) {
      $("lab-tool-output").textContent = "Lỗi: " + err.message;
    }
  });

  function renderToolsAndBizDefs() {
    if (!bootstrapData) return;
    renderBusinessGuide(bootstrapData.business_definitions || {}, escapeHtml);
    renderMcpGuide(bootstrapData.mcp_tools_spec || [], escapeHtml);
  }

  // =========================================================================
  // BOOTSTRAP APP
  // =========================================================================
  async function init() {
    updateApiKeyUi();
    try {
      const response = await fetch("/api/bootstrap");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      bootstrapData = await response.json();
      const sel = $("persona-select");
      sel.innerHTML = (bootstrapData.personas || [])
        .map((p) => `<option value="${escapeHtml(p.username)}">${escapeHtml(p.full_name)} — ${escapeHtml(p.role_label)}</option>`)
        .join("");
      if (!bootstrapData.personas.some(p => p.username === currentPersona) && bootstrapData.personas.length) {
        currentPersona = bootstrapData.personas[0].username;
        invalidateSchema("Vai trò đã thay đổi. Hãy kết nối lại MCP.");
        startSession();
      }
      sel.value = currentPersona;
      document.dispatchEvent(new CustomEvent("mcp-persona-ready"));
      renderPersonaBanner();
      renderToolsAndBizDefs();
      if (location.hash === "#rls" && schema?.kind !== "live") {
        document.querySelector('[data-tab="tools"]').click();
        $("rls-example").click();
      }
    } catch (err) {
      $("engine-status-text").textContent = "Không tải được dữ liệu MCP · " + err.message;
      $("persona-summary").textContent = "Vui lòng kiểm tra kết nối máy chủ ClickHouse rồi tải lại trang.";
    }
  }

  init();
})();
