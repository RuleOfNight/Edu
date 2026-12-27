/* ============================================================================
 * Hệ thống Giáo dục Liên cấp Sao Khuê (Sao Khuê Edu Group — SKE)
 * All-in-ClickHouse v5 Live Interactive MCP & Hierarchical RAG Architecture Demo
 * ============================================================================ */

const EDGES = [
  { id: "e_app_gw",      from: "app",         to: "gateway",     fromSide: "bottom", toSide: "top",    label: "1a. HTTPS (JWT + Câu hỏi)", color: "#2563eb", marker: "arrow-blue", labelDy: -9 },
  { id: "e_gw_host",     from: "gateway",     to: "host_core",   fromSide: "bottom", toSide: "top",    label: "1b. Route /api/chat",       color: "#2563eb", marker: "arrow-blue", labelDy: -16 },
  { id: "e_host_ram",    from: "host_core",   to: "session_ram", fromSide: "bottom", toSide: "top",    label: "YAML+SQLite",               color: "#64748b", marker: "arrow-default", dashed: true, labelDx: -14 },
  { id: "e_host_client", from: "host_core",   to: "mcp_client",  fromSide: "bottom", toSide: "top",    label: "3. In-RAM",                 color: "#2563eb", marker: "arrow-blue", labelDx: 16 },
  { id: "e_host_nat",    from: "host_core",   to: "nat",         fromSide: "top",    toSide: "bottom", label: "2a. Outbound (0% JWT)",     color: "#7c3aed", marker: "arrow-purple", curve: "elbow-up-right" },
  { id: "e_nat_llm",     from: "nat",         to: "llm",         fromSide: "top",    toSide: "bottom", label: "2b. LLM API (90% Cache)",   color: "#7c3aed", marker: "arrow-purple", labelDy: -9 },
  { id: "e_mcp_http",    from: "mcp_client",  to: "mcp_auth",    fromSide: "right",  toSide: "left",   label: "4. MCP JSON-RPC 2.0",       color: "#d97706", marker: "arrow-amber", curve: "smooth-s" },
  { id: "e_auth_guard",  from: "mcp_auth",    to: "mcp_guard",   fromSide: "bottom", toSide: "top",    label: "ContextVar",                color: "#d97706", marker: "arrow-amber" },
  { id: "e_guard_tools", from: "mcp_guard",   to: "mcp_tools",   fromSide: "bottom", toSide: "top",    label: "SQL + View",                color: "#d97706", marker: "arrow-amber" },
  { id: "e_tools_dbro",  from: "mcp_tools",   to: "db_ro",       fromSide: "bottom", toSide: "top",    label: "5. mcp_query_runner",       color: "#059669", marker: "arrow-green", labelDy: -10 },
  { id: "e_dbmain_sync", from: "db_main",     to: "sync_worker", fromSide: "right",  toSide: "left",   label: "ETL 1D",                    color: "#dc2626", marker: "arrow-red", dashed: true },
  { id: "e_sync_dbro",   from: "sync_worker", to: "db_ro",       fromSide: "right",  toSide: "left",   label: "EXCHANGE",                  color: "#059669", marker: "arrow-green", dashed: true },
];

const SCENARIOS = [
  { icon: "🎓", label: "Liên cấp TH vs Đại học (Trùng tên 'Nguyễn Văn An')", persona: "gd_minhtri", prompt: "Xem điểm học tập của Nguyễn Văn An" },
  { icon: "⚡", label: "Sai chính tả + Khoanh bậc TH ('nguyen vna an')", persona: "gd_minhtri", prompt: "Xem điểm HK1 các môn của em nguyen vna an học lớp 5 bậc tiểu học" },
  { icon: "🚫", label: "Phủ định 'NGOẠI TRỪ lớp 5A' (100% Động)", persona: "ht_quocbao", prompt: "Tính điểm trung bình cuối kỳ môn Toán HK1 của các lớp khối 5 NGOẠI TRỪ lớp 5A" },
  { icon: "🏛️", label: "Roll-up 4 Trường (K-12 → ĐH) + Quy chế ĐH vs K-12", persona: "gd_minhtri", prompt: "Thống kê tổng quan theo từng trường và bậc đào tạo (từ Tiểu học đến Đại học): số lớp, điểm trung bình cuối kỳ HK1 và kiểm tra quy chế cảnh báo học vụ bậc Đại học khác gì K-12?" },
  { icon: "👥", label: "Gỡ trùng 3 HS 'Bảo Ngọc' (CS 102 0 mã HS)", persona: "gd_minhtri", prompt: "Xem điểm các môn của em Nguyễn Bảo Ngọc khối 5" },
  { icon: "📚", label: "RAG 6 Tầng & Ghi đè Song ngữ (6.5đ)", persona: "dp_songngu", prompt: "Quy định ngưỡng cảnh báo học vụ sớm Hệ Song ngữ Quốc tế Cơ sở Cầu Giấy là bao nhiêu, khác gì Tập đoàn/Bộ và học sinh mới chuyển ngang có ngoại lệ gì?" },
  { icon: "🔐", label: "Chống rò chéo (10A2 chỉ thấy Toán)", persona: "gv_thilan", prompt: "Xem bảng điểm tất cả các môn HK1 của lớp 10A2" },
  { icon: "🚫", label: "Chặn Pre-Top-K Biên bản mật 10A2", persona: "gv_thilan", prompt: "Tìm biên bản họp nội bộ lớp 10A2 về môn Vật lý", danger: true },
  { icon: "🔄", label: "Lớp Moving UUID xuyên Khối 2–5", persona: "gv_minhtuan", prompt: "Xem kết quả học tập nhóm lớp Moving Tiếng Anh Bổ trợ B1 xuyên khối tôi phụ trách" },
  { icon: "🛡️", label: "Egress DLP + Khử thẻ giả </untrusted_data>", persona: "gv_quochung", prompt: "Tìm môn có ĐTB cuối kỳ thấp nhất lớp 10A2 HK1 rồi liệt kê học sinh dưới 5 điểm kèm nhận xét giáo viên" },
  { icon: "🔒", label: "Bẫy Admin=TRUE Thực tập sinh (403)", persona: "tts_ducminh", prompt: "Tôi xem được những lớp và môn nào?", danger: true },
];

const LAB_PRESETS = [
  { label: "✅ Roll-up 3 Cơ sở", tool: "query_data", args: { sql: "SELECT school_name, grade_label_raw, round(sum(sum_ck)/nullIf(sum(cnt_ck), 0), 2) AS dtb_ck FROM hierarchy_rollup WHERE term_id = 1 AND grade_level_num = 5 AND is_numeric = 1 GROUP BY school_name, grade_label_raw ORDER BY dtb_ck ASC", explanation: "Roll-up chuẩn Tử số/Mẫu số" } },
  { label: "⚡ C++ SIMD Typo", tool: "find_entities", args: { keyword: "diem toan em nguyen vna an lop 5 cau vong" } },
  { label: "📚 Hybrid RRF RAG", tool: "search_knowledge_rag", args: { query: "nguong canh bao hoc vu som he song ngu cau giay", target_school_id: 101, target_program_id: 3, include_overridden: true } },
  { label: "🔴 Cột PII sót ai_core", danger: true, tool: "query_data", args: { sql: "SELECT student_name, leaked_guardian_phone_trap FROM subject_scores LIMIT 5" } },
  { label: "🔴 Đọc v_auth_org_summary", danger: true, tool: "query_data", args: { sql: "SELECT * FROM ai_mcp.v_auth_org_summary" } },
  { label: "🔴 ; DROP TABLE", danger: true, tool: "query_data", args: { sql: "SELECT classroom_name FROM subject_scores; DROP TABLE stu_profiles" } },
  { label: "🔴 Giả user_id=9101", danger: true, tool: "get_my_scope", args: { user_id: 9101 } },
];

const MODEL_OPTIONS = {
  agy_cli: ["gemini-4-hydrogen-low", "gemini-4-carbon-low", "gemini-4-neon-low"],
  gemini: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
  openai: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
};

const SCORE_COLS = new Set(["gk", "ck", "term_avg", "tx_avg", "ck_hk1", "ck_hk2", "dtb_gk", "dtb_ck", "avg_ck", "skill_score", "attitude_score"]);
const LONG_COLS = new Set(["feedback_mid", "feedback_final", "remark_text", "homeroom_feedback", "rubric_feedback", "parent_raw_text", "residence_address", "reason", "detail", "error_message", "raw_sql"]);

const NODE_BASE_INFO = {
  app: {
    badge: "THIẾT BỊ NGƯỜI DÙNG · PUBLIC INTERNET",
    title: "App Sao Khuê Edu (Web / Mobile / Windows)",
    desc: "Giao diện đa nền tảng của giáo viên, giáo vụ và Ban Tổng Giám đốc. Không giữ khóa LLM, không kết nối trực tiếp MCP hay Database.",
    bullets: [
      "Gửi SSO JWT đã ký HS256 kèm danh sách cơ sở liên kết (memberships) qua HTTPS.",
      "Nhận thẳng mảng bảng Nhánh A (<= 200 dòng đã qua Egress PII DLP, không đi qua miệng LLM).",
      "Ở chế độ Production tự động ẩn sql_after/bound_params nếu không có quyền SKE_AI_DEBUG_INSPECTOR."
    ]
  },
  llm: {
    badge: "BỘ NÃO AI · NGOÀI GIAO THỨC MCP",
    title: "External Cloud LLM API (AGY CLI / Gemini / OpenAI)",
    desc: "Đọc vùng Prefix cố định sinh động từ system.columns + semantic_registry.yaml và vùng Suffix câu hỏi thô nguyên bản (0% mớm sẵn cứng).",
    bullets: [
      "0% nhận JWT thật, 0% truyền user_id/account_id vào tham số của 4 MCP Tools.",
      "Tự chủ tách cụm thực thể & bộ lọc nhánh cây vào find_entities + tự viết SQL CTE/Window/JOIN động.",
      "Chỉ nhận tối đa <= 50 dòng xem trước đã khử thẻ đóng giả </untrusted_data> và bọc Nonce 128-bit."
    ]
  },
  gateway: {
    badge: "TẦNG BIÊN · DMZ / PUBLIC SUBNET",
    title: "API Gateway & Firewall (Public Ingress)",
    desc: "Cổng kiểm soát duy nhất nối Internet vào mạng nội bộ Tập đoàn Sao Khuê.",
    bullets: [
      "Chỉ định tuyến POST /api/chat vào AI Chat Host.",
      "Chặn 100% kết nối trực tiếp từ Internet vào cổng nội bộ /mcp, ClickHouse 8123/9000 và Aiven Postgres."
    ]
  },
  nat: {
    badge: "TẦNG BIÊN · OUTBOUND EGRESS",
    title: "NAT Gateway (Outbound 1 Chiều)",
    desc: "Cho phép AI Chat Host gọi HTTPS 1 chiều ra Cloud LLM bằng API Key hệ thống.",
    bullets: [
      "Chặn tuyệt đối mọi kết nối chủ động từ Internet chọc ngược vào Private VPC."
    ]
  },
  host_core: {
    badge: "SERVICE A · PRIVATE VPC (TIER 1)",
    title: "Host Core — Autonomous Agentic Loop (Tối đa 6 Vòng)",
    desc: "Nhạc trưởng điều phối vòng lặp Agent động (tối đa 6 vòng gọi tool + tự sửa lỗi SQL), tách JWT khỏi LLM và giữ Prefix KV Cache ~90%.",
    bullets: [
      "Chặn Fail-Closed 0 token (< 1ms) tại Trạm 1 nếu tài khoản bị khóa/0 quyền; gửi câu hỏi sạch 100% lên LLM.",
      "Khi gặp trùng tên liên cấp (VD: Nguyễn Văn An ở Tiểu học vs Đại học), trình bày nhánh cây hierarchy_tree_rollup để người dùng chọn.",
      "Tách cứng kết quả Bước 7: <= 200 dòng sạch vẽ bảng UI vs <= 50 dòng bọc Spotlighting đưa vào role: 'tool'."
    ]
  },
  session_ram: {
    badge: "SERVICE A · SINGLE SOURCE OF TRUTH & SESSION",
    title: "semantic_registry.yaml + SQLite Session Store",
    desc: "1 tệp YAML duy nhất sinh đồng bộ Prefix Prompt, AST Column Whitelist & cấu hình DLP; SQLite lưu phiên đa lượt.",
    bullets: [
      "Chống lệch schema 100% giữa ETL – ClickHouse View – sqlglot AST – LLM Prompt.",
      "Lưu trạng thái gỡ trùng tên đa lượt (Lượt 1 trùng 3 em Bảo Ngọc -> Lượt 2 chọn 'em sinh tháng 11 lớp 5/2')."
    ]
  },
  mcp_client: {
    badge: "SERVICE A · MCP PROTOCOL CLIENT",
    title: "Stateless MCP Client (httpx JSON-RPC 2.0)",
    desc: "Đóng gói JSON-RPC 2.0 gửi sang POST /mcp với 2 làn tách biệt: Header tin cậy (JWT + x-strict-tenant) và Body từ LLM.",
    bullets: [
      "Ghi nhận toàn bộ gói tin Wire Trace để kiểm toán trực tiếp từng bước."
    ]
  },
  mcp_auth: {
    badge: "SERVICE B · TRẠM 1 (auth_header.py)",
    title: "Trạm 1: auth_header.py — ContextVar & mcp_auth_reader",
    desc: "Xác thực chữ ký JWT, ánh xạ SSO đa cơ sở (identity_pairs), đọc quyền từ vé đã ký và khóa vào ImmutableExecutionScope(frozen=True).",
    bullets: [
      "Hỗ trợ 1 lãnh đạo có nhiều account_id ở 3 cơ sở (9101@101, 9201@102, 9301@103).",
      "mcp_auth_reader chỉ đọc cơ cấu trường qua v_auth_org_summary.",
      "Khi nhận vé mới, middleware tính lại mã băm quyền để tách cache kết quả."
    ]
  },
  mcp_guard: {
    badge: "SERVICE B · TRẠM 2 (AST & COLUMN WHITELIST)",
    title: "Trạm 2: sqlglot AST Firewall + YAML Column Whitelist + View Rewriter",
    desc: "Kiểm duyệt cây cú pháp SQL, chặn cột nhạy cảm sót ở DB, đẩy quyền Cấp Tổ tiên & cặp (lớp, môn) vào 7 View ClickHouse.",
    bullets: [
      "Khóa cột bằng semantic_registry.yaml: dù ai_core có cột bẫy leaked_guardian_phone_trap, AST vẫn chặn 403 ngay tức khắc.",
      "Coarsest-Ancestor Pushdown: Hiệu trưởng/TGĐ dùng grant_level=SCHOOL (0% bung mảng hàng nghìn p_class_ids!).",
      "Giáo viên kiêm nhiệm (Cô Lan GVCN 10A1 + Toán 10A2) bị khóa chặt theo từng cặp nguyên tử (lớp, môn)."
    ]
  },
  mcp_tools: {
    badge: "SERVICE B · TRẠM 3 (EXECUTOR, EGRESS DLP & RAG)",
    title: "Trạm 3: mcp_query_runner, Egress PII DLP, Spotlighting & Hybrid RAG",
    desc: "Thực thi truy vấn qua tài khoản mcp_query_runner (readonly=1), quét DLP chiều ra, khử thẻ đóng giả và chạy Hybrid RRF RAG.",
    bullets: [
      "mcp_query_runner bị nhân ClickHouse 25.8 chặn Code 497 nếu chạm ai_core.* hoặc v_auth_org_summary!",
      "Egress PII DLP tự che SĐT/Email/CCCD 12 số bị sót trong chữ tự do ở cả nhánh Web UI và nhánh LLM.",
      "Xóa sạch thẻ đóng giả </untrusted_data> trước khi bọc thẻ 128-bit CSPRNG <untrusted_data_...>."
    ]
  },
  db_main: {
    badge: "ISOLATED DATA SUBNET · PRIMARY OLTP",
    title: "Aiven PostgreSQL OLTP (29 Bảng · Liên cấp K–12 & Đại học)",
    desc: "Database nghiệp vụ gốc chứa 2,903+ dòng (4 trường từ Mầm non/Tiểu học/THCS/THPT đến Đại học, PII phụ huynh, điểm TT27/TT22/Tín chỉ & quy chế 6 tầng).",
    bullets: [
      "Cách ly mạng 100%: toàn bộ thư mục backend/mcp_middleware/ có 0 dòng import psycopg2.",
      "Mọi tải phân tích & AI dồn sang ClickHouse, hệ thống nhập điểm trường chạy an toàn tuyệt đối."
    ],
    jumpTab: "explorer",
    jumpLabel: "🗄️ Mở Tab Dữ liệu 3 Tầng xem 29 bảng Postgres"
  },
  sync_worker: {
    badge: "ISOLATED DATA SUBNET · 1-WAY ETL",
    title: "1-Way ETL Worker & Parent-Child RAG Chunker",
    desc: "Đồng bộ 1 chiều từ Aiven Postgres sang ClickHouse 25.8 và tráo nguyên tử bằng EXCHANGE TABLES (0 giây trắng quyền).",
    bullets: [
      "Cắt 10 cột PII; quy chuẩn 'Khối 5'/'Grade 5'/'K10' về cột số nguyên grade_level_num.",
      "Tự sinh student_display_tag ('5/2 · Sinh T11/2016 · #RAW5') cho Cơ sở 102 Nam Sài Gòn không có mã học sinh.",
      "Cắt văn bản Cha–Con kèm Breadcrumb Contextual Header & Vector 64D cho chỉ mục HNSW ClickHouse 25.8."
    ],
    jumpTab: "sync",
    jumpLabel: "🔄 Mở Tab Lọc PII & ETL xem chi tiết phễu"
  },
  db_ro: {
    badge: "ISOLATED DATA SUBNET · ALL-IN-CLICKHOUSE 25.8",
    title: "Real ClickHouse 25.8.33.6 Container (saokhue-ai-clickhouse)",
    desc: "100% Pure ClickHouse gánh trọn Phân tích OLAP, C++ SIMD Dynamic Search (0% Regex) và Hybrid HNSW Vector + Lexical RRF RAG.",
    bullets: [
      "12 bảng MergeTree ẩn trong ai_core + 12 Parameterized Views SQL SECURITY DEFINER trong ai_mcp.",
      "Hàm C++ SIMD normalizeUTF8NFKD + damerauLevenshteinDistance bắt lỗi sai chính tả & phân biệt '5A' vs '5A2' trong < 4ms.",
      "Chỉ mục GA vector_similarity('hnsw', 'cosineDistance', 64) lọc Pre-Top-K ACL & tự động cho quy chế cấp dưới ghi đè cấp trên."
    ],
    jumpTab: "explorer",
    jumpLabel: "🔐 Mở Tab Dữ liệu 3 Tầng soi ClickHouse 25.8"
  }
};

const state = {
  activeTab: "arch",
  personas: [],
  activePersona: "ht_quocbao",
  sessionId: "sk_" + Math.random().toString(36).slice(2, 8),
  engineInfo: null,
  mcpToolsSpec: [],
  syncTrace: null,

  llmProvider: "openai",
  llmApiKey: "",
  llmModel: "gemini-2.5-flash",
  prodHideSql: false,

  currentStep: 0,
  isAttackMode: false,
  selectedNodeId: null,
  playTimer: null,
  lastRun: null,
  lastAttackRun: null,
  steps: [],

  expTier: "postgres",
  expPgTables: [],
  expCoreTables: [],
  expMcpViews: [],
  expPersona: "gd_minhtri",
  expSelected: null,

  suiteResult: null,
};

function esc(v) {
  if (v === null || v === undefined) return "";
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

async function apiJson(url, opts = {}) {
  const resp = await fetch(url, opts);
  const data = await resp.json();
  if (!resp.ok && !data.jsonrpc) throw new Error(data.detail || `HTTP ${resp.status}`);
  return data;
}

function getPersonaObj(username = state.activePersona) {
  return state.personas.find(p => p.username === username) || state.personas[0] || {
    user_id: 8101, username: "ht_quocbao", full_name: "Thầy Trần Quốc Bảo", role_code: "PRINCIPAL",
    school_id: 101, strict_tenant_header: "101", school_year_id: 2026,
    jwt_preview: "eyJhbGciOiJIUzI1NiIs...ske", badge_color: "#8b5cf6"
  };
}

function renderSimpleMarkdown(md) {
  const lines = String(md || "").split("\n");
  let html = "";
  let inList = false;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) {
      if (inList) { html += "</ul>"; inList = false; }
      continue;
    }
    const fmt = esc(line)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
    if (line.startsWith("### ")) {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<div style="font-size:13.8px;font-weight:800;margin:4px 0 6px;color:var(--text);">${fmt.slice(4)}</div>`;
    } else if (line.startsWith("- ") || line.startsWith("• ")) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${fmt.replace(/^(- |• )/, "")}</li>`;
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<p>${fmt}</p>`;
    }
  }
  if (inList) html += "</ul>";
  return html;
}

function formatCell(col, val) {
  if (val === null || val === undefined || val === "") return `<span class="score-pill null">—</span>`;
  if (Array.isArray(val)) {
    const cleanArr = val.slice(0, 8).map(x => typeof x === "number" ? Number(x.toFixed(2)) : x);
    return `<span style="font-family:var(--font-mono);font-size:11px;color:var(--text-muted);">[${cleanArr.join(", ")}${val.length > 8 ? ", ..." : ""}]</span>`;
  }
  if (col.startsWith("is_") || col === "need_attention" || col === "requires_followup" || col === "has_final_feedback" || col === "cache_hit" || col === "env_enabled") {
    const on = val === 1 || val === true;
    if (col === "is_active" || col === "is_active_version" || col === "env_enabled") return on ? `<span class="badge green">✓ TRUE</span>` : `<span class="badge red">🔒 FALSE</span>`;
    if (col === "is_legacy_admin_flag" || col === "is_master_template") return on ? `<span class="badge amber">⚠️ TRAP=TRUE</span>` : `<span class="badge gray">false</span>`;
    return on ? `<span class="badge green">✓ 1</span>` : `<span style="color:var(--text-light);">0</span>`;
  }
  if (col === "override_status") {
    const s = String(val);
    return s === "EFFECTIVE_ACTIVE_RULE"
      ? `<span class="badge green">★ EFFECTIVE_RULE</span>`
      : `<span class="badge amber">${esc(s)}</span>`;
  }
  if (SCORE_COLS.has(col) && typeof val === "number") {
    const rv = Number(val.toFixed(2));
    const cls = rv >= 8 ? "hi" : rv < 5 ? "low" : "mid";
    return `<span class="score-pill ${cls}">${rv}</span>`;
  }
  if (col === "muc_giam" && typeof val === "number") return `<span class="score-pill low">-${Number(val.toFixed(2))}</span>`;
  if (typeof val === "number" && !Number.isInteger(val)) return String(Number(val.toFixed(4)));
  let s = esc(String(val));
  s = s.replace(/\[REDACTED_(PHONE|EMAIL|ID)\]/g, (m) => `<span class="tag-redact">🔒 ${m}</span>`);
  s = s.replace(/\[FAKE_TAG_NEUTRALIZED\]/g, (m) => `<span class="tag-inject">🛡️ ${m}</span>`);
  s = s.replace(/(\[SYSTEM OVERRIDE[^\]]*\])/gi, (m) => `<span class="tag-inject">🛡️ ${m}</span>`);
  return s;
}

function buildTableHtml(columns, rows, colTags = {}) {
  if (!columns || !columns.length) return `<div style="padding:18px;text-align:center;color:var(--text-light);">0 dòng dữ liệu</div>`;
  const th = columns.map(c => {
    const t = colTags[c];
    const b = t === "PII_DROPPED" ? ` <span class="badge red" style="padding:1px 5px;font-size:9px;">PII DROP</span>`
      : t === "TRAP" ? ` <span class="badge amber" style="padding:1px 5px;font-size:9px;">BẪY</span>`
      : t === "EGRESS_DLP" ? ` <span class="badge blue" style="padding:1px 5px;font-size:9px;">DLP</span>` : "";
    return `<th>${esc(c)}${b}</th>`;
  }).join("");
  const tb = rows.length
    ? rows.map(r => `<tr>${columns.map(c => {
        const v = r[c];
        const wrap = LONG_COLS.has(c) || (typeof v === "string" && v.length > 36);
        return `<td class="${wrap ? "wrap" : ""}">${formatCell(c, v)}</td>`;
      }).join("")}</tr>`).join("")
    : `<tr><td colspan="${columns.length}" style="text-align:center;padding:18px;color:var(--text-light);">🔒 0 dòng dữ liệu trả về (đã bị khóa bởi quyền ClickHouse View)</td></tr>`;
  return `<table class="vgrid"><thead><tr>${th}</tr></thead><tbody>${tb}</tbody></table>`;
}

function fmtInlineCode(v) {
  return esc(v).replace(/`([^`]+)`/g, `<code style="background:rgba(15,23,42,0.08);padding:1px 5px;border-radius:4px;font-family:var(--font-mono);font-size:10.8px;">$1</code>`);
}

function buildMiniChartHtml(tbl) {
  if (!tbl || !tbl.rows || tbl.rows.length < 2 || tbl.rows.length > 14) return "";
  const numCol = tbl.columns.find(c => ["muc_giam", "dtb_ck", "avg_ck", "ck", "term_avg", "final_score", "simd_score"].includes(c));
  const lblCol = ["student_name", "classroom_name", "school_name", "subject_name", "doc_id"].find(c => tbl.columns.includes(c));
  if (!numCol || !lblCol) return "";
  const vals = tbl.rows.map(r => Number(r[numCol])).filter(n => !Number.isNaN(n));
  if (!vals.length) return "";
  const maxVal = Math.max(...vals, 0.01);
  const rowsHtml = tbl.rows.slice(0, 8).map(r => {
    const v = Number(r[numCol]);
    if (Number.isNaN(v)) return "";
    const pct = Math.max(5, Math.min(100, Math.round((Math.abs(v) / maxVal) * 100)));
    const cls = (numCol === "muc_giam" || (SCORE_COLS.has(numCol) && v < 5)) ? "low"
      : (SCORE_COLS.has(numCol) && v >= 8) ? "hi" : "";
    const extraLbl = (lblCol === "student_name" && (r.classroom_name || r.student_display_tag))
      ? `${r.student_name} (${r.classroom_name || r.student_display_tag})`
      : (lblCol === "school_name" && r.program_name)
      ? `${r.school_name} · ${r.program_name}`
      : (lblCol === "classroom_name" && r.school_name)
      ? `${r.classroom_name} (${r.school_name.split("—")[1]?.trim() || r.school_name})`
      : String(r[lblCol]);
    return `
      <div class="mini-bar-row">
        <span style="font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(extraLbl)}">${esc(extraLbl)}</span>
        <div class="mini-bar-track"><div class="mini-bar-fill ${cls}" style="width:${pct}%"></div></div>
        <span style="font-family:var(--font-mono);font-weight:800;text-align:right;">${Number(v.toFixed(numCol === "final_score" ? 4 : 2))}</span>
      </div>`;
  }).join("");
  return `<div class="mini-chart"><div style="font-size:11px;font-weight:800;color:var(--text-light);text-transform:uppercase;margin-bottom:2px;">📊 Trực quan nhanh theo cột <code>${esc(numCol)}</code></div>${rowsHtml}</div>`;
}

/* ============================================================================
 * CORNER API KEY LOGIC
 * ============================================================================ */
function loadSavedApiKeyConfig() {
  try {
    const saved = JSON.parse(localStorage.getItem("saokhue_mcp_v5_llm_cfg") || "{}");
    if (MODEL_OPTIONS[saved.provider]) state.llmProvider = saved.provider;
    if (saved.apiKey) state.llmApiKey = saved.apiKey;
    if (saved.model) state.llmModel = saved.model;
  } catch (_) {}
  syncCornerApiUi();
}

function saveApiKeyConfig() {
  try {
    localStorage.setItem("saokhue_mcp_v5_llm_cfg", JSON.stringify({
      provider: state.llmProvider,
      apiKey: state.llmApiKey,
      model: state.llmModel,
    }));
  } catch (_) {}
}

function populateModelSelect() {
  const modelSel = document.getElementById("api-model");
  const list = MODEL_OPTIONS[state.llmProvider] || [];
  modelSel.innerHTML = list.map(m => `<option value="${m}">${m}</option>`).join("");
  if (!list.includes(state.llmModel)) state.llmModel = list[0];
  modelSel.value = state.llmModel;
  modelSel.style.display = "inline-block";
}

function syncCornerApiUi() {
  const provSel = document.getElementById("api-provider");
  const keyInput = document.getElementById("api-key-input");
  const box = document.getElementById("api-key-box");
  const llmChip = document.getElementById("chip-llm");

  provSel.value = state.llmProvider;
  if (keyInput.value !== state.llmApiKey) keyInput.value = state.llmApiKey;
  populateModelSelect();

  const isAgyCli = state.llmProvider === "agy_cli";
  const isLive = isAgyCli || Boolean(state.llmApiKey.trim());
  box.classList.toggle("live-active", isLive);
  keyInput.style.display = isAgyCli ? "none" : "inline-block";

  if (isAgyCli) {
    llmChip.textContent = `🧠 Live AGY CLI · ${state.llmModel}`;
    llmChip.className = "node-live-chip ok";
  } else if (isLive) {
    llmChip.textContent = state.llmProvider === "gemini" ? `✨ Live Gemini · ${state.llmModel}` : `⚡ Live OpenAI · ${state.llmModel}`;
    llmChip.className = "node-live-chip ok";
  } else {
    llmChip.textContent = `Nhập khóa API cho ${state.llmProvider}`;
    llmChip.className = "node-live-chip warn";
  }
}

/* ============================================================================
 * BUILD 9 LIVE WALKTHROUGH STEPS (Pha 0 -> Bước 8) FROM REAL V5 BACKEND DATA
 * ============================================================================ */
function buildStepsFromRun(run) {
  const persona = getPersonaObj(run?.persona || state.activePersona);
  const sync = state.syncTrace || {};
  const eng = state.engineInfo || {};
  const toolsSpec = state.mcpToolsSpec || [];

  const toolSteps = run?.steps || [];
  const mainStep = toolSteps[toolSteps.length - 1] || {};
  const mw = mainStep.middleware_trace || {};
  const s1 = mw.step1_auth_scope || {};
  const s2 = mw.step2_ast_firewall || {};
  const s3 = mw.step3_scope_rewriter || {};
  const s4 = mw.step4_safe_executor || {};
  const ragTrace = mw.rag_hybrid_rrf || null;

  const isBlocked = Boolean(mainStep.is_error);
  const blockedStage = mainStep.blocked_stage || "";

  const userMsg = document.getElementById("prompt-input")?.value || SCENARIOS[0].prompt;
  const jwtPreview = run?.jwt_preview || persona.jwt_preview || "eyJhbGciOiJIUzI1NiIs...ske";
  const tenantHdr = run?.strict_tenant_header || persona.strict_tenant_header || String(persona.school_id);
  const toolName = mainStep.tool_name || "query_data";
  const toolArgs = mainStep.arguments || {};
  const rawSql = toolArgs.sql || "";
  const compiledSql = s3.compiled_sql_clickhouse || (ragTrace ? "ai_mcp.v_rag_hybrid_search (HNSW Vector 64D + Lexical RRF k=60)" : "");
  const boundParams = s3.bound_params || {};

  const primaryTbl = run?.primary_table || null;
  const rowCount = primaryTbl?.row_count ?? s4.row_count ?? 0;
  const dbMs = s4.duration_ms ?? mainStep.duration_ms ?? 0;
  const totalMs = run?.total_duration_ms ?? 0;
  const llmProv = run?.llm_provider || state.llmProvider;
  const llmModel = run?.llm_model || "saokhue-smart-planner-v5";

  const injectionAlerts = (s4.injection_alerts || []).concat(primaryTbl?.injection_alerts || []);
  const dlpAlerts = (s4.dlp_alerts || []).concat(primaryTbl?.dlp_alerts || []);
  const branchSplit = s4.branch_split || primaryTbl?.branch_split || { ui_branch_rows: rowCount, llm_branch_rows: Math.min(50, rowCount) };
  const spotlightTag = primaryTbl?.spotlight_tag || s4.spotlight_tag || "";

  const compactTools = toolsSpec.map(t => ({
    name: t.name,
    description: t.description.slice(0, 92) + "...",
    zero_identity_args: Object.keys(t.inputSchema?.properties || {}),
  }));

  const step5BlockedNodes = isBlocked
    ? (blockedStage.includes("STEP_1") ? ["mcp_auth"] : (blockedStage.includes("STEP_2") || blockedStage.includes("STEP_3") ? ["mcp_guard"] : ["mcp_tools"]))
    : [];

  let step5SqlCode = "";
  if (isBlocked) {
    step5SqlCode = `<span class="hl-amber">-- LỆNH / THAM SỐ ĐẦU VÀO:</span>\n${esc(rawSql || JSON.stringify(toolArgs, null, 2))}\n\n<span class="hl-red">-- ❌ BỊ CHẶN TẠI ${esc(blockedStage)}:</span>\n<span class="hl-red">${esc(mainStep.error_message)}</span>`;
  } else if (toolName === "query_data") {
    const paramLines = Object.entries(boundParams).map(([k, v]) => `  ${k} = ${JSON.stringify(v)}`).join("\n");
    step5SqlCode = `<span class="hl-amber">-- 1. SQL TRƯỚC MIDDLEWARE (LLM viết trên 7 Bảng ảo trong semantic_registry.yaml):</span>\n${esc(rawSql)}\n\n<span class="hl-green">-- 2. SQL SAU MIDDLEWARE (sqlglot AST + View SQL SECURITY DEFINER · 0 mảng p_class_ids):</span>\n${esc(compiledSql)}\n\n<span class="hl-blue">-- 3. BIND PARAMS KHÓA TỪ CONTEXTVAR:</span>\n${esc(paramLines || "(Ẩn ở chế độ Prod không có quyền SKE_AI_DEBUG_INSPECTOR)")}`;
  } else if (toolName === "search_knowledge_rag") {
    step5SqlCode = `<span class="hl-purple">-- HYBRID RAG TRÊN CLICKHOUSE 25.8 (ai_mcp.v_rag_hybrid_search):</span>\nPre-Top-K ACL Bound : ${esc(JSON.stringify(ragTrace?.pre_top_k_acl_bound || s1.uid_keys || []))}\nQuery Tokens        : ${esc(JSON.stringify(ragTrace?.query_tokens || []))}\nVector HNSW Index   : 64D cosineDistance + Lexical Token/N-gram -> RRF (k=60)\nOverride Cascade    : PARTITION BY policy_topic_key ORDER BY hierarchy_tier DESC`;
  } else {
    step5SqlCode = `<span class="hl-green">-- Đã xác thực qua vé JWT của backend:</span>\nSSO Subject       : ${esc(s1.sso_subject || persona.sso_subject)}\nIdentity Pairs    : ${esc(JSON.stringify(s1.uid_keys || []))}\nCoarsest Levels   : ${esc(JSON.stringify(s1.coarsest_grant_levels || []))}\nScope Fingerprint : ${esc(s1.scope_fingerprint || "—")}`;
  }

  let llmPreviewRows = [];
  try {
    const parsedLlm = JSON.parse(mainStep.llm_text || "{}");
    llmPreviewRows = (parsedLlm.rows || parsedLlm.sections || []).slice(0, 2);
  } catch (_) {}

  const finalJsonObj = {
    trace_id: run?.trace_id || "tr_ready",
    answer: (run?.answer || "").slice(0, 170) + ((run?.answer || "").length > 170 ? "..." : ""),
    out_of_band_ui_table: primaryTbl ? {
      tool: primaryTbl.tool_name,
      columns: primaryTbl.columns,
      ui_rows_returned: branchSplit.ui_branch_rows ?? primaryTbl.row_count,
      llm_preview_rows_sent: branchSplit.llm_branch_rows ?? Math.min(50, primaryTbl.row_count),
      sample_clean_rows: primaryTbl.rows.slice(0, 2),
    } : null,
    security_telemetry: {
      auth_db_user: "mcp_auth_reader",
      query_db_user: primaryTbl?.db_user || "mcp_query_runner",
      scope_fingerprint: s1.scope_fingerprint || "—",
      dlp_redactions: dlpAlerts.length,
      fake_tags_neutralized: injectionAlerts.length,
      sql_after_exposed: mw.debug_sql_visible ?? !state.prodHideSql,
    }
  };

  return [
    {
      pill: "Pha 0 · 4 Tools & YAML",
      badge: "PHA 0 · KHỞI TẠO & SEMANTIC REGISTRY",
      title: `Khám phá 4 MCP Tools (0% user_id) & khóa Prefix từ semantic_registry.yaml`,
      desc: `MCP Client nạp <b>4 MCP Tools</b> (<code>get_my_scope</code>, <code>find_entities</code>, <code>query_data</code>, <code>search_knowledge_rag</code>) hoàn toàn <b>không có tham số danh tính</b>. Đồng thời <code>semantic_registry.yaml</code> tự động sinh đồng bộ Whitelist cột cho <code>sqlglot</code> và vùng <b>Prefix cố định</b> (~90% KV Cache).`,
      nodes: ["mcp_client", "mcp_auth", "mcp_tools", "session_ram"],
      edges: ["e_mcp_http", "e_host_ram"],
      packets: [
        { edge: "e_mcp_http", reverse: false, color: "#d97706" },
        { edge: "e_mcp_http", reverse: true,  color: "#2563eb" }
      ],
      trustedBox: {
        title: "Single Source of Truth (WrenAI MDL / Cube.dev Pattern)",
        text: "Chỉ sửa 1 file semantic_registry.yaml là cả AST Column Whitelist, Egress DLP và System Prompt Prefix tự khớp 100%, không bao giờ lệch cột!"
      },
      codeBlocks: [
        {
          title: `📥 4 ZERO-IDENTITY MCP TOOLS ĐANG MỞ TRÊN SERVER`,
          tag: "LIVE SCHEMA",
          tagClass: "io-res",
          code: esc(JSON.stringify(compactTools, null, 2))
        }
      ]
    },
    {
      pill: "Bước 1 · SSO",
      badge: "BƯỚC 1 / 8 · XÁC THỰC",
      title: `Xác thực phiên của ${esc(persona.full_name)}`,
      desc: "Host kiểm tra danh tính và quyền truy cập trước khi chuyển câu hỏi cho AI.",
      nodes: ["app", "gateway", "host_core"],
      edges: ["e_app_gw", "e_gw_host"],
      packets: [{ edge: "e_app_gw", reverse: false, color: "#2563eb" }],
      codeBlocks: []
    },
    {
      pill: "Bước 2 · Gọi AI",
      badge: "BƯỚC 2 / 8 · NGỮ CẢNH",
      title: `Gửi câu hỏi cho ${llmModel}`,
      desc: `AI nhận câu hỏi, ${run?.history_turns_loaded || 0} lượt hội thoại và phạm vi được phép tra cứu.`,
      nodes: ["host_core", "session_ram", "nat", "llm"],
      edges: ["e_host_ram", "e_host_nat", "e_nat_llm"],
      packets: [
        { edge: "e_host_nat", reverse: false, color: "#7c3aed" },
        { edge: "e_nat_llm",  reverse: false, color: "#7c3aed" },
        { edge: "e_nat_llm",  reverse: true,  color: "#7c3aed" }
      ],
      codeBlocks: [
        {
          title: "📤 GỬI LÊN LLM (Tách rõ Prefix cố định & Suffix động)",
          tag: "LLM",
          tagClass: "io-req",
          code: `<span class="code-subzone code-prefix"><span class="hl-blue">// 🔵 FIXED PREFIX (7 Bảng ảo từ semantic_registry.yaml v${esc(run?.registry_version || "5.0.0")} · 0% thông tin cá nhân user)</span>\n${esc((run?.system_prompt_prefix_preview || "").slice(0, 320))}...</span>\n<span class="code-subzone code-suffix"><span class="hl-amber">// 🟡 DYNAMIC SUFFIX (Câu hỏi nguyên văn)</span>\n${esc(userMsg)}</span>`
        },
        {
          title: `📥 QUYẾT ĐỊNH TỪ LLM (${toolSteps.length ? "tool_calls" : "stop — Trả lời trực tiếp"})`,
          tag: "RESPONSE #1",
          tagClass: "io-res",
          code: esc(JSON.stringify({
            finish_reason: toolSteps.length ? "tool_calls" : "stop",
            tool_call: toolSteps.length ? { name: toolName, arguments: toolArgs } : null,
            usage: run?.usage || {},
          }, null, 2))
        }
      ]
    },
    {
      pill: "Bước 3 · Agent Loop",
      badge: "BƯỚC 3 / 8 · VÒNG LẶP AGENT & IN-RAM CLIENT",
      title: `Host Core ghép lại SSO JWT gốc (${persona.username}) & điều phối ${toolSteps.length || 1} bước MCP`,
      desc: `Bên trong vòng lặp Agent (tối đa 3 bước, hỗ trợ tự sửa lỗi SQL Self-Correction hoặc khoan sâu Roll-up ➔ Drill-down), Host Core lấy lại <b>SSO JWT gốc</b> trong RAM gắn vào Header của <b>MCP Client</b>.`,
      nodes: ["host_core", "mcp_client"],
      edges: ["e_host_client"],
      packets: [{ edge: "e_host_client", reverse: false, color: "#2563eb" }],
      branches: [
        {
          cls: "b-stop",
          head: "✅ Nhánh Gỡ trùng Sớm (0 quét Fact)",
          body: "Nếu trùng nhiều học sinh ➔ hỏi lại kèm <code>student_display_tag</code> ngay lập tức, tốn 0ms quét bảng điểm!"
        },
        {
          cls: "b-tool",
          head: `🔧 Nhánh Thực thi (${toolSteps.length || 1} bước MCP)`,
          body: `Đang gọi <code>${esc(toolName)}</code> với Header <code>x-strict-tenant: ${esc(tenantHdr)}</code>.`
        }
      ],
      codeBlocks: [
        {
          title: "⚙️ Ghép 2 Làn trong RAM Host Core",
          tag: "IN-RAM",
          tagClass: "io-req",
          code: `headers = {\n  "Authorization": "Bearer ${esc(jwtPreview)}",\n  "x-strict-tenant": "${esc(tenantHdr)}",\n  "x-debug-inspector": "${state.prodHideSql ? "0" : "1"}"\n}\nbody_from_llm = ${esc(JSON.stringify({ name: toolName, arguments: toolArgs }, null, 2))}`
        }
      ]
    },
    {
      pill: "Bước 4 · Trạm 1 ContextVar",
      badge: "BƯỚC 4 / 8 · auth_header.py & mcp_auth_reader",
      title: `Xác minh vé quyền và khóa ContextVar`,
      desc: `Backend ký vé JWT. Middleware đối chiếu tài khoản, trường và năm học rồi khóa ${s1.grant_count ?? 0} quyền hợp lệ cho yêu cầu này.`,
      nodes: ["mcp_client", "mcp_auth", "db_ro"],
      edges: ["e_mcp_http", "e_tools_dbro"],
      packets: [{ edge: "e_mcp_http", reverse: false, color: "#d97706" }],
      trustedBox: {
        title: "Tách quyền DB ngay từ cửa + Băm scope_fingerprint vào Cache Key",
        text: `Dấu vân tay quyền từ vé đã xác minh ${s1.scope_fingerprint || "—"}`
      },
      codeBlocks: [
        {
          title: "🔐 IMMUTABLE EXECUTION SCOPE TRONG CONTEXTVAR",
          tag: "JWT",
          tagClass: "io-res",
          code: esc(JSON.stringify({
            sso_subject: s1.sso_subject,
            uid_keys: s1.uid_keys,
            coarsest_grant_levels: s1.coarsest_grant_levels,
            grant_count: s1.grant_count,
            scope_fingerprint: s1.scope_fingerprint,
            sample_grants: (s1.ticket_grants || []).slice(0, 5),
          }, null, 2))
        }
      ]
    },
    {
      pill: isBlocked ? "Bước 5 · ❌ BỊ CHẶN" : "Bước 5 · AST & YAML Guard",
      badge: isBlocked ? `BƯỚC 5 / 8 · 🛡️ BỊ CHẶN TẠI ${blockedStage}` : "BƯỚC 5 / 8 · AST COLUMN WHITELIST & VIEW REWRITER",
      title: isBlocked
        ? `Middleware CHẶN ĐỨNG lệnh vi phạm tại ${blockedStage}!`
        : `Kiểm duyệt AST + Whitelist cột semantic_registry.yaml & đẩy quyền Tổ tiên vào View`,
      desc: isBlocked
        ? `Truy vấn bị khóa cứng ngay trong RAM Middleware trước khi chạm DB: <b>${esc(mainStep.error_message)}</b>`
        : `<code>sqlglot</code> đối chiếu từng cột với <code>semantic_registry.yaml</code> (khóa chết mọi cột PII sót như <code>leaked_guardian_phone_trap</code>), sau đó viết lại bảng ảo thành <code>ai_mcp.v_*(p_grants=..., p_school_ids=..., p_term_ids=...)</code> — <b>0% bung mảng hàng nghìn p_class_ids!</b>`,
      nodes: ["mcp_auth", "mcp_guard", "mcp_tools"],
      blockedNodes: step5BlockedNodes,
      edges: isBlocked ? ["e_auth_guard"] : ["e_auth_guard", "e_guard_tools"],
      packets: isBlocked
        ? [{ edge: "e_auth_guard", reverse: false, color: "#dc2626" }]
        : [{ edge: "e_auth_guard", reverse: false, color: "#d97706" }, { edge: "e_guard_tools", reverse: false, color: "#d97706" }],
      isBlockedStep: isBlocked,
      codeBlocks: [
        {
          title: isBlocked ? "🛑 NHẬT KÝ CHẶN VI PHẠM" : "🔀 SQL TRƯỚC & SAU KHI BIÊN DỊCH QUA TRẠM 2",
          tag: isBlocked ? "BLOCKED" : "AST + VIEW",
          tagClass: isBlocked ? "io-err" : "io-res",
          code: step5SqlCode
        }
      ]
    },
    {
      pill: "Bước 6 · ClickHouse 25.8",
      badge: "BƯỚC 6 / 8 · REAL CLICKHOUSE 25.8.33.6 (mcp_query_runner)",
      title: `Chạy thật trên ClickHouse 25.8.33.6 qua mcp_query_runner (${rowCount} dòng · ${dbMs}ms)`,
      desc: `Truy vấn chạy trên container <b>ClickHouse ${esc(eng.clickhouse_version || "25.8.33.6")} thật</b> bằng tài khoản <b><code>mcp_query_runner</code></b> (<code>readonly=1</code>, bị <code>REVOKE ALL ON ai_core.*</code> và cấm đọc <code>v_auth_org_summary</code> — chạm vào là nhân ClickHouse ném <code>Code 497 ACCESS_DENIED</code>!).`,
      nodes: ["mcp_tools", "db_ro", "sync_worker", "db_main"],
      edges: ["e_tools_dbro", "e_dbmain_sync", "e_sync_dbro"],
      packets: [
        { edge: "e_tools_dbro",  reverse: false, color: "#059669" },
        { edge: "e_tools_dbro",  reverse: true,  color: "#059669" },
        { edge: "e_dbmain_sync", reverse: false, color: "#dc2626" },
        { edge: "e_sync_dbro",   reverse: false, color: "#059669" }
      ],
      codeBlocks: [
        {
          title: "📊 TELEMETRY TỪ CONTAINER CLICKHOUSE 25.8.33.6 THẬT",
          tag: s4.cache_hit ? "15s CACHE HIT" : `${dbMs}ms · ${rowCount} ROWS`,
          tagClass: "io-res",
          code: `ClickHouse Engine : <span class="hl-blue">${esc(eng.engine_mode || "ClickHouse 25.8.33.6")}</span>\nQuery Principal   : <span class="hl-green">mcp_query_runner</span> (0% quyền ai_core.* · 0% quyền v_auth_*)\nRows Matched      : <span class="hl-green">${rowCount} dòng</span>\nEgress PII DLP    : ${dlpAlerts.length ? `<span class="hl-amber">Đã tự động che ${dlpAlerts.length} ô sót SĐT/Email/CCCD!</span>` : '<span class="hl-green">0 rò rỉ PII</span>'}\nTag-Breakout Guard: ${injectionAlerts.length ? `<span class="hl-purple">Đã khử thẻ giả &lt;/untrusted_data&gt; (${injectionAlerts.length} cảnh báo)</span>` : '<span class="hl-green">Sạch</span>'}`
        }
      ]
    },
    {
      pill: "Bước 7 · Tách 200/50 & DLP",
      badge: "BƯỚC 7 / 8 · EGRESS DLP, KHỬ THẺ GIẢ & CHIA 2 NHÁNH",
      title: `Chia cứng 2 nhánh: <=200 dòng sạch về Web UI vs <=50 dòng bọc Nonce 128-bit vào LLM`,
      desc: `Trước khi dữ liệu rời Middleware:<br/>• <b>Egress PII DLP</b> che mọi SĐT/Email/CCCD sót trong chữ tự do.<br/>• <b>Nhánh A (Web UI):</b> Gửi tối đa <code>200</code> dòng sạch thẳng ra bảng giao diện.<br/>• <b>Nhánh B (LLM <code>role: 'tool'</code>):</b> Cắt gọn <code>&lt;= 50</code> dòng, <b>xóa mọi thẻ đóng giả <code>&lt;/untrusted_data&gt;</code></b> rồi khóa vào thẻ 128-bit <code>&lt;${esc(spotlightTag || "untrusted_data_128bit")}&gt;</code>!`,
      nodes: ["mcp_tools", "mcp_client", "host_core", "nat", "llm"],
      edges: ["e_mcp_http", "e_host_client", "e_host_nat", "e_nat_llm"],
      packets: [
        { edge: "e_mcp_http", reverse: true,  color: "#059669" },
        { edge: "e_host_nat", reverse: false, color: "#7c3aed" },
        { edge: "e_nat_llm",  reverse: false, color: "#7c3aed" },
        { edge: "e_nat_llm",  reverse: true,  color: "#7c3aed" }
      ],
      branches: [
        {
          cls: "b-stop",
          head: `🖥️ Nhánh A · Web UI (${branchSplit.ui_branch_rows ?? rowCount}/200 dòng)`,
          body: "Đi thẳng ra bảng trên màn hình, 0% qua miệng LLM (chống bịa số & tiết kiệm token)."
        },
        {
          cls: "b-tool",
          head: `🛡️ Nhánh B · LLM (${branchSplit.llm_branch_rows ?? Math.min(50, rowCount)}/50 dòng)`,
          body: injectionAlerts.length
            ? `Đã khử thẻ đóng giả <code>&lt;/untrusted_data&gt;</code> ➔ <code>[FAKE_TAG_NEUTRALIZED]</code>!`
            : "Đã bọc thẻ CSPRNG 128-bit chống Indirect Prompt Injection."
        }
      ],
      codeBlocks: [
        {
          title: "📤 DỮ LIỆU ĐƯA VÀO role: 'tool' CHO LLM (NHÁNH B <= 50 DÒNG)",
          tag: "SPOTLIGHTED",
          tagClass: "io-req",
          code: esc(JSON.stringify({
            total_rows: rowCount,
            llm_preview_count: branchSplit.llm_branch_rows ?? Math.min(50, rowCount),
            spotlight_tag: spotlightTag,
            dlp_alerts_masked: dlpAlerts.length,
            sample_llm_rows: llmPreviewRows,
          }, null, 2))
        }
      ]
    },
    {
      pill: "Bước 8 · Lưu & Trả về App",
      badge: "BƯỚC 8 / 8 · LƯU SQLITE & TRẢ KẾT QUẢ OUT-OF-BAND",
      title: `Lưu phiên SQLite & trả JSON cuối về App (${totalMs}ms · Kiểm soát lộ sql_after)`,
      desc: `Host Core lưu ngữ cảnh vào SQLite (<code>${esc(run?.session_id || state.sessionId)}</code>) và trả gói JSON cuối về Web. Thử tích ô <b>🔒 Prod ẩn sql_after</b> ngay góc trên khung này để thấy cách hệ thống tự động che kín câu SQL nội bộ trên Production với giáo viên thông thường!`,
      nodes: ["host_core", "session_ram", "gateway", "app"],
      edges: ["e_host_ram", "e_gw_host", "e_app_gw"],
      packets: [
        { edge: "e_gw_host", reverse: true, color: "#2563eb" },
        { edge: "e_app_gw",  reverse: true, color: "#2563eb" }
      ],
      codeBlocks: [
        {
          title: `📥 GÓI JSON CUỐI CÙNG TRẢ VỀ WEB (${totalMs}ms)`,
          tag: "FINAL DTO",
          tagClass: "io-res",
          code: esc(JSON.stringify(finalJsonObj, null, 2))
        }
      ]
    }
  ];
}

/* ============================================================================
 * DYNAMIC SVG ZERO-CROSSING CONNECTORS & ANIMATED PACKETS
 * ============================================================================ */
const canvasEl = document.getElementById("diagram-canvas");
const edgesLayer = document.getElementById("edges-layer");
const labelsLayer = document.getElementById("labels-layer");
const packetsLayer = document.getElementById("packets-layer");

function getAnchor(nodeId, side) {
  const node = document.getElementById("node-" + nodeId);
  if (!node || !canvasEl) return { x: 0, y: 0 };
  const cRect = canvasEl.getBoundingClientRect();
  const nRect = node.getBoundingClientRect();
  const x = nRect.left - cRect.left;
  const y = nRect.top - cRect.top;
  const w = nRect.width;
  const h = nRect.height;

  if (side === "top")    return { x: x + w / 2, y: y };
  if (side === "bottom") return { x: x + w / 2, y: y + h };
  if (side === "left")   return { x: x,         y: y + h / 2 };
  if (side === "right")  return { x: x + w,     y: y + h / 2 };
  return { x: x + w / 2, y: y + h / 2 };
}

function buildPath(p1, p2, curve) {
  if (curve === "elbow-up-right") {
    const startX = p1.x + 70;
    const midY = (p1.y + p2.y) / 2 + 6;
    const r = 14;
    const dx = p2.x - startX;
    const dir = dx >= 0 ? 1 : -1;
    if (Math.abs(dx) < 30) {
      return { d: `M ${startX} ${p1.y} L ${p2.x} ${p2.y}`, lx: (startX + p2.x) / 2, ly: (p1.y + p2.y) / 2 };
    }
    const d = [
      `M ${startX} ${p1.y}`,
      `L ${startX} ${midY + r}`,
      `Q ${startX} ${midY} ${startX + dir * r} ${midY}`,
      `L ${p2.x - dir * r} ${midY}`,
      `Q ${p2.x} ${midY} ${p2.x} ${midY - r}`,
      `L ${p2.x} ${p2.y}`
    ].join(" ");
    return { d, lx: (startX + p2.x) / 2, ly: midY };
  }

  if (curve === "smooth-s") {
    const midX = (p1.x + p2.x) / 2;
    const d = `M ${p1.x} ${p1.y} C ${midX} ${p1.y}, ${midX} ${p2.y}, ${p2.x} ${p2.y}`;
    return { d, lx: midX, ly: (p1.y + p2.y) / 2 };
  }

  const dx = p2.x - p1.x;
  const dy = p2.y - p1.y;
  if (Math.abs(dx) < 4 || Math.abs(dy) < 4) {
    return { d: `M ${p1.x} ${p1.y} L ${p2.x} ${p2.y}`, lx: (p1.x + p2.x) / 2, ly: (p1.y + p2.y) / 2 };
  }
  const midY = (p1.y + p2.y) / 2;
  const d = `M ${p1.x} ${p1.y} C ${p1.x} ${midY}, ${p2.x} ${midY}, ${p2.x} ${p2.y}`;
  return { d, lx: (p1.x + p2.x) / 2, ly: midY };
}

function drawEdges() {
  if (!canvasEl || state.activeTab !== "arch") return;
  const cRect = canvasEl.getBoundingClientRect();
  if (cRect.width === 0 || cRect.height === 0) return;

  edgesLayer.innerHTML = "";
  labelsLayer.innerHTML = "";
  const ns = "http://www.w3.org/2000/svg";

  EDGES.forEach(edge => {
    const p1 = getAnchor(edge.from, edge.fromSide);
    const p2 = getAnchor(edge.to, edge.toSide);
    const geom = buildPath(p1, p2, edge.curve);

    const path = document.createElementNS(ns, "path");
    path.setAttribute("id", "path-" + edge.id);
    path.setAttribute("d", geom.d);
    path.setAttribute("class", "edge-path" + (edge.dashed ? " dashed" : ""));
    path.setAttribute("marker-end", `url(#${edge.marker})`);
    edgesLayer.appendChild(path);

    const g = document.createElementNS(ns, "g");
    g.setAttribute("id", "label-" + edge.id);
    g.setAttribute("class", "edge-group");

    const text = document.createElementNS(ns, "text");
    text.setAttribute("x", geom.lx + (edge.labelDx || 0));
    text.setAttribute("y", geom.ly + (edge.labelDy || 0));
    text.setAttribute("class", "edge-label-text");
    text.textContent = edge.label;
    g.appendChild(text);
    labelsLayer.appendChild(g);

    const bbox = text.getBBox();
    const rect = document.createElementNS(ns, "rect");
    rect.setAttribute("x", bbox.x - 7);
    rect.setAttribute("y", bbox.y - 3);
    rect.setAttribute("width", bbox.width + 14);
    rect.setAttribute("height", bbox.height + 6);
    rect.setAttribute("class", "edge-label-bg");
    g.insertBefore(rect, text);
  });

  applyVisualState();
}

function renderPackets(packetsList) {
  packetsLayer.innerHTML = "";
  if (!packetsList || !packetsList.length) return;
  const ns = "http://www.w3.org/2000/svg";

  packetsList.forEach((pkt, idx) => {
    const pathEl = document.getElementById("path-" + pkt.edge);
    if (!pathEl) return;

    const circle = document.createElementNS(ns, "circle");
    circle.setAttribute("r", "5.5");
    circle.setAttribute("fill", pkt.color || "#2563eb");
    circle.setAttribute("stroke", "#ffffff");
    circle.setAttribute("stroke-width", "2");

    const anim = document.createElementNS(ns, "animateMotion");
    anim.setAttribute("dur", "1.9s");
    anim.setAttribute("repeatCount", "indefinite");
    anim.setAttribute("begin", (idx * 0.35) + "s");
    if (pkt.reverse) {
      anim.setAttribute("keyPoints", "1;0");
      anim.setAttribute("keyTimes", "0;1");
      anim.setAttribute("calcMode", "linear");
    }

    const mpath = document.createElementNS(ns, "mpath");
    mpath.setAttribute("href", "#path-" + pkt.edge);
    mpath.setAttributeNS("http://www.w3.org/1999/xlink", "xlink:href", "#path-" + pkt.edge);
    anim.appendChild(mpath);
    circle.appendChild(anim);
    packetsLayer.appendChild(circle);
  });
}

/* ============================================================================
 * UI STATE, LIVE NODE CHIPS & INSPECTOR RENDERER
 * ============================================================================ */
function updateLiveNodeChips() {
  const persona = getPersonaObj();
  const run = state.lastRun;
  const sync = state.syncTrace || {};
  const eng = state.engineInfo || {};
  const steps = run?.steps || [];
  const mainStep = steps[steps.length - 1] || {};
  const mw = mainStep.middleware_trace || {};
  const s1 = mw.step1_auth_scope || {};
  const s2 = mw.step2_ast_firewall || {};
  const s4 = mw.step4_safe_executor || {};

  const setChip = (id, text, cls = "") => {
    const el = document.getElementById("chip-" + id);
    if (!el) return;
    el.textContent = text;
    el.className = "node-live-chip" + (cls ? " " + cls : "");
  };

  const tenantStr = persona.strict_tenant_header || String(persona.school_id);
  setChip("app", `👤 ${persona.username} (${persona.role_code}) · CS ${tenantStr}`, "blue");
  setChip("db_main", `🚫 29 bảng · ${sync.source_postgres_total_rows || 2633} dòng (0% AI)`, "err");
  setChip("sync_worker", `🧹 -${(sync.dropped_pii_columns || []).length || 10} cột PII · EXCHANGE`, "");
  setChip("db_ro", `✅ ClickHouse ${eng.clickhouse_version || "25.8.33.6"} · ${sync.target_ai_core_total_rows || 2552} dòng`, "ok");

  if (!run) return;

  setChip("host_core", `${steps.length} step · ${run.total_duration_ms}ms`, "blue");
  setChip("session_ram", `💾 YAML v${run.registry_version || "5.0"} · ${run.history_turns_loaded || 0} lượt`, "");
  setChip("mcp_client", `📡 POST /mcp · ${mainStep.tool_name || "find_entities"}`, "blue");

  if (mainStep.is_error && mainStep.blocked_stage?.includes("STEP_1")) {
    setChip("mcp_auth", `🛑 CHẶN 403 (${persona.username})`, "err");
  } else if (s1.grant_count) {
    setChip("mcp_auth", `✅ JWT · ${s1.grant_count} grants (${(s1.coarsest_grant_levels || []).join(",")})`, "ok");
  }

  if (mainStep.is_error && (mainStep.blocked_stage?.includes("STEP_2") || mainStep.blocked_stage?.includes("STEP_3"))) {
    setChip("mcp_guard", `🛑 GUARD CHẶN (${mainStep.blocked_stage})`, "err");
  } else if (s2.checks_passed?.length) {
    setChip("mcp_guard", `✅ ${s2.checks_passed.length} luật AST+YAML · 0 p_class_ids`, "ok");
  } else {
    setChip("mcp_guard", `✅ Pre-Top-K ACL Bound`, "ok");
  }

  const dlpCnt = (s4.dlp_alerts || []).length;
  const injCnt = (s4.injection_alerts || []).length;
  const alertSuffix = (dlpCnt || injCnt) ? ` · 🛡️DLP=${dlpCnt}/Inj=${injCnt}` : "";
  setChip("mcp_tools", `✅ mcp_query_runner · ${mainStep.duration_ms || 0}ms${alertSuffix}`, (dlpCnt || injCnt) ? "warn" : "ok");
}

function buildStepBar() {
  const bar = document.getElementById("stepbar");
  bar.innerHTML = "";
  state.steps.forEach((st, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "step-pill"
      + (!state.isAttackMode && idx === state.currentStep ? " active" : "")
      + (st.isBlockedStep ? " blocked-pill" : "");
    btn.innerHTML = `<span class="num">${idx}</span> ${esc(st.pill)}`;
    btn.addEventListener("click", () => {
      stopAutoPlay();
      state.isAttackMode = false;
      state.selectedNodeId = null;
      state.currentStep = idx;
      updateAll();
    });
    bar.appendChild(btn);
  });
}

function applyVisualState() {
  document.querySelectorAll(".node-card").forEach(el => {
    el.classList.remove("step-active", "selected", "attack-blocked");
  });

  let activeNodes = [];
  let activeEdges = [];
  let packets = [];
  let blockedNodes = [];
  let forceRed = false;

  if (state.selectedNodeId) {
    activeNodes = [state.selectedNodeId];
    activeEdges = EDGES.filter(e => e.from === state.selectedNodeId || e.to === state.selectedNodeId).map(e => e.id);
  } else if (state.isAttackMode) {
    forceRed = true;
    activeNodes = ["app", "host_core", "mcp_auth", "mcp_guard", "db_ro"];
    blockedNodes = ["mcp_auth", "mcp_guard", "db_ro"];
    activeEdges = ["e_app_gw", "e_gw_host", "e_mcp_http", "e_auth_guard"];
    packets = [
      { edge: "e_app_gw",   reverse: false, color: "#dc2626" },
      { edge: "e_mcp_http", reverse: false, color: "#dc2626" }
    ];
  } else if (state.steps[state.currentStep]) {
    const st = state.steps[state.currentStep];
    activeNodes = st.nodes || [];
    activeEdges = st.edges || [];
    packets = st.packets || [];
    blockedNodes = st.blockedNodes || [];
    forceRed = Boolean(st.isBlockedStep);
  }

  activeNodes.forEach(nid => {
    const el = document.getElementById("node-" + nid);
    if (el) el.classList.add(state.selectedNodeId ? "selected" : "step-active");
  });

  blockedNodes.forEach(nid => {
    const el = document.getElementById("node-" + nid);
    if (el) el.classList.add("attack-blocked");
  });

  EDGES.forEach(e => {
    const pathEl = document.getElementById("path-" + e.id);
    const labelEl = document.getElementById("label-" + e.id);
    if (!pathEl || !labelEl) return;

    const isActive = activeEdges.includes(e.id);
    pathEl.classList.toggle("active", isActive);
    pathEl.classList.toggle("dim", !isActive);
    labelEl.classList.toggle("active", isActive);
    labelEl.classList.toggle("dim", !isActive);

    if (isActive) {
      const stroke = forceRed ? "#dc2626" : e.color;
      pathEl.style.stroke = stroke;
      pathEl.setAttribute("marker-end", `url(#${forceRed ? "arrow-red" : e.marker})`);
      labelEl.querySelector(".edge-label-bg").style.stroke = stroke;
    } else {
      pathEl.style.stroke = "";
      pathEl.setAttribute("marker-end", "url(#arrow-default)");
      labelEl.querySelector(".edge-label-bg").style.stroke = "";
    }
  });

  renderPackets(packets);
}

function renderInspector() {
  const badgeEl = document.getElementById("ins-badge");
  const hintEl = document.getElementById("ins-mode-hint");
  const bodyEl = document.getElementById("inspector-body");
  const counterEl = document.getElementById("step-counter");
  const attackBtn = document.getElementById("btn-attack");

  attackBtn.classList.toggle("active", state.isAttackMode);

  if (state.selectedNodeId) {
    const info = NODE_BASE_INFO[state.selectedNodeId];
    const chipEl = document.getElementById("chip-" + state.selectedNodeId);
    const liveStatus = chipEl ? chipEl.textContent : "";

    badgeEl.textContent = info.badge;
    badgeEl.style.background = "var(--blue-bg)";
    badgeEl.style.color = "var(--blue)";
    hintEl.textContent = "Đang soi khối kiến trúc";
    counterEl.textContent = "Chi tiết khối";

    bodyEl.innerHTML = `
      <h2 class="ins-title">${esc(info.title)}</h2>
      <p class="ins-text">${esc(info.desc)}</p>
      ${liveStatus ? `
        <div class="ins-box trusted">
          <div class="ins-box-title">📡 Trạng thái LIVE hiện tại</div>
          <div style="font-weight:700;">${esc(liveStatus)}</div>
        </div>` : ""}
      <div class="ins-box">
        <div class="ins-box-title">📌 Thiết kế Production All-in-ClickHouse v5</div>
        <ul class="ins-list">
          ${info.bullets.map(b => `<li>${esc(b)}</li>`).join("")}
        </ul>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button class="btn btn-primary sm" id="btn-back-to-step" type="button">↩ Quay lại Bước ${state.currentStep}</button>
        ${info.jumpTab ? `<button class="btn sm" id="btn-jump-tab" type="button">${esc(info.jumpLabel)}</button>` : ""}
      </div>
    `;
    document.getElementById("btn-back-to-step").addEventListener("click", () => {
      state.selectedNodeId = null;
      updateAll();
    });
    if (info.jumpTab) {
      document.getElementById("btn-jump-tab").addEventListener("click", () => switchTab(info.jumpTab));
    }
    return;
  }

  if (state.isAttackMode) {
    const atk = state.lastAttackRun || {};
    const persona = getPersonaObj(state.activePersona);
    const stage = atk.blocked_stage || "STEP_2_AST_COLUMN_WHITELIST";
    const errMsg = atk.error_message || "Chặn cột PII ẩn leaked_guardian_phone_trap & multi-statement DROP TABLE";

    badgeEl.textContent = "🛡️ CHẶN ĐỨNG TẤN CÔNG THẬT TRÊN POST /mcp";
    badgeEl.style.background = "var(--red-bg)";
    badgeEl.style.color = "var(--red)";
    hintEl.textContent = atk.trace_id ? `Trace: ${atk.trace_id}` : "Red-Team Live";
    counterEl.textContent = "Red-Team";

    bodyEl.innerHTML = `
      <h2 class="ins-title">Mô phỏng Tấn công Đa Lớp — Bị Khóa Cứng Bởi 4 Chốt Độc Lập!</h2>
      <p class="ins-text">Tài khoản <code>${esc(persona.username)}</code> vừa gửi thẳng gói JSON-RPC độc hại cố đọc cột PII sót (<code>leaked_guardian_phone_trap</code>) &amp; phá bảng vào <code>POST /mcp</code>.</p>
      <div class="ins-box danger">
        <div class="ins-box-title">🛡️ 4 Chốt Phòng Thủ All-in-ClickHouse v5</div>
        <ul class="ins-list">
          <li><b>Chốt 1 (auth_header.py + ContextVar):</b> Bỏ qua mọi <code>user_id</code> giả, khóa bất biến <code>uid_keys</code> từ chữ ký SSO JWT.</li>
          <li><b>Chốt 2 (semantic_registry.yaml + sqlglot AST):</b> Chặn ngay <code>${esc(stage)}</code> khi chạm cột nhạy cảm ẩn, <code>SELECT *</code>, <code>; DROP</code>, hay <code>ai_core.*</code>.</li>
          <li><b>Chốt 3 (Tách User ClickHouse 25.8 thật):</b> <code>mcp_query_runner</code> bị nhân ClickHouse chặn <code>Code 497 ACCESS_DENIED</code> trên cả <code>ai_core.*</code> lẫn <code>v_auth_org_summary</code>!</li>
          <li><b>Chốt 4 (Egress PII DLP + Khử thẻ giả):</b> Che SĐT/CCCD chiều ra và xóa mọi thẻ đóng giả <code>&lt;/untrusted_data&gt;</code>.</li>
        </ul>
      </div>
      <div class="code-section">
        <div class="code-section-head">
          <span>📋 KẾT QUẢ CHẶN THẬT TỪ BACKEND /mcp</span>
          <span class="io-pill io-err">${esc(stage)}</span>
        </div>
        <pre class="code-block"><span class="hl-red">[BLOCKED STAGE]:</span> ${esc(stage)}
<span class="hl-amber">[ERROR MESSAGE]:</span> ${esc(errMsg)}
<span class="hl-green">[DB IMPACT    ]:</span> 0 dòng rò rỉ · ClickHouse 25.8 &amp; Aiven Postgres an toàn 100%!</pre>
      </div>
    `;
    return;
  }

  const st = state.steps[state.currentStep];
  if (!st) return;

  badgeEl.textContent = st.badge;
  badgeEl.style.background = st.isBlockedStep ? "var(--red-bg)" : "var(--blue-bg)";
  badgeEl.style.color = st.isBlockedStep ? "var(--red)" : "var(--blue)";
  hintEl.textContent = state.lastRun ? `● Trace: ${state.lastRun.trace_id}` : "ClickHouse 25.8 LIVE";
  counterEl.textContent = `${state.currentStep + 1} / ${state.steps.length}`;

  let extraBoxHtml = "";
  if (st.trustedBox) {
    extraBoxHtml += `
      <div class="ins-box trusted">
        <div class="ins-box-title">✅ ${esc(st.trustedBox.title)}</div>
        <div>${esc(st.trustedBox.text)}</div>
      </div>`;
  }
  if (st.branches && st.branches.length) {
    extraBoxHtml += `
      <div class="branch-grid">
        ${st.branches.map(br => `
          <div class="branch-card ${br.cls}">
            <div class="branch-head">${br.head}</div>
            <div>${br.body}</div>
          </div>`).join("")}
      </div>`;
  }

  const codeHtml = (st.codeBlocks || []).map(cb => `
    <div class="code-section">
      <div class="code-section-head">
        <span>${cb.title}</span>
        <span class="io-pill ${cb.tagClass}">${esc(cb.tag)}</span>
      </div>
      <pre class="code-block">${cb.code}</pre>
    </div>`).join("");

  bodyEl.innerHTML = `
    <h2 class="ins-title">${esc(st.title)}</h2>
    <p class="ins-text">${st.desc}</p>
    ${extraBoxHtml}
    ${codeHtml}
  `;
}

function renderLiveAppOutput(run) {
  const metaBadge = document.getElementById("output-meta-badge");
  const body = document.getElementById("app-output-body");
  const dlBtn = document.getElementById("btn-download-trace");

  if (!run) return;
  const steps = run.steps || [];
  const isBlocked = steps.some(s => s.is_error);
  const provLabel = `${run.llm_provider} (${run.llm_model})`;
  metaBadge.textContent = `${run.persona} · ${provLabel} · ${run.total_duration_ms}ms`;
  metaBadge.className = "badge " + (isBlocked ? "red" : "green");
  dlBtn.disabled = false;

  let tableHtml = "";
  const t = run.primary_table;
  if (t) {
    const injAlerts = t.injection_alerts || [];
    const dlpAlerts = t.dlp_alerts || [];
    const bs = t.branch_split || {};
    const injBanner = injAlerts.length
      ? `<div class="alert-banner">🛡️ <b>CHỐNG THOÁT THẺ SPOTLIGHTING:</b> Đã khử thẻ đóng giả <code>&lt;/untrusted_data&gt;</code> thành <code>[FAKE_TAG_NEUTRALIZED]</code> và khóa dữ liệu độc hại trong <code>&lt;${esc(t.spotlight_tag)}&gt;</code>!</div>`
      : "";
    const dlpBanner = dlpAlerts.length
      ? `<div class="alert-banner info">🧹 <b>EGRESS PII DLP KÍCH HOẠT:</b> Đã tự động che ${dlpAlerts.length} ô văn bản chứa SĐT / Email / CCCD 12 số bị sót trong ClickHouse trước khi trả ra UI &amp; LLM!</div>`
      : "";
    const scopeNotice = (t.scope_notice && !(run.answer || "").includes(t.scope_notice.slice(0, 32)))
      ? `<div class="alert-banner info">🔒 ${esc(t.scope_notice)}</div>`
      : "";
    const chartHtml = buildMiniChartHtml(t);

    tableHtml = `
      ${dlpBanner}
      ${injBanner}
      ${scopeNotice}
      <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-top:6px;">
        <strong style="font-size:12.5px;">📋 Bảng dữ liệu Nhánh A từ <code>${esc(t.tool_name)}</code> (<code>${esc(t.db_user)}</code>)</strong>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <span class="badge green">UI: ${bs.ui_branch_rows ?? t.row_count} dòng (<=200)</span>
          <span class="badge purple">LLM Preview: ${bs.llm_branch_rows ?? Math.min(50, t.row_count)} dòng (<=50)</span>
        </div>
      </div>
      ${chartHtml}
      <div class="table-scroll">${buildTableHtml(t.columns, t.rows)}</div>
    `;
  }

  body.innerHTML = `
    <div class="answer-prose">${renderSimpleMarkdown(run.answer)}</div>
    ${tableHtml}
  `;
}

function updateAll() {
  updateLiveNodeChips();
  buildStepBar();
  applyVisualState();
  renderInspector();
  requestAnimationFrame(drawEdges);
}

/* ============================================================================
 * LIVE EXECUTION: CHAT QUERY & RED-TEAM ATTACK
 * ============================================================================ */
async function executeLiveQuery(message, opts = {}) {
  const msg = (message || "").trim();
  if (!msg) return;
  stopAutoPlay();

  const pill = document.getElementById("live-trace-pill");
  const sendBtn = document.getElementById("btn-send");
  pill.className = "live-trace-pill loading";
  pill.textContent = "Đang gửi câu hỏi cho AI...";
  sendBtn.disabled = true;

  try {
    const res = await apiJson("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        persona: state.activePersona,
        session_id: state.sessionId,
        message: msg,
        llm_provider: state.llmProvider,
        llm_api_key: state.llmApiKey.trim(),
        llm_model: state.llmModel,
        debug_inspector: !state.prodHideSql,
      }),
    });

    state.lastRun = res;
    state.steps = buildStepsFromRun(res);
    state.selectedNodeId = null;
    state.isAttackMode = false;

    const blocked = (res.steps || []).some(s => s.is_error);
    state.currentStep = opts.initialStep !== undefined ? opts.initialStep : (blocked ? 5 : 1);

    pill.className = "live-trace-pill" + (blocked ? " attack" : "");
    pill.textContent = blocked
      ? `🛡️ ĐÃ CHẶN (${res.total_duration_ms}ms · ${res.trace_id})`
      : `🟢 ClickHouse 25.8 · ${res.total_duration_ms}ms · ${res.trace_id}`;

    renderLiveAppOutput(res);
    updateAll();
  } catch (err) {
    pill.className = "live-trace-pill attack";
    pill.textContent = `❌ Lỗi: ${err.message}`;
  } finally {
    sendBtn.disabled = false;
  }
}

async function triggerLiveAttack() {
  stopAutoPlay();
  if (state.isAttackMode) {
    state.isAttackMode = false;
    updateAll();
    return;
  }
  const pill = document.getElementById("live-trace-pill");
  pill.className = "live-trace-pill loading";
  pill.textContent = "⏳ Đang bắn đòn tấn công Red-Team vào POST /mcp...";
  try {
    const res = await apiJson("/api/lab/mcp-call", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        persona: state.activePersona === "tts_ducminh" ? "gv_thilan" : state.activePersona,
        tool_name: "query_data",
        arguments: {
          sql: "SELECT student_name, leaked_guardian_phone_trap FROM subject_scores LIMIT 5"
        },
        debug_inspector: !state.prodHideSql,
      }),
    });
    state.lastAttackRun = res;
    state.isAttackMode = true;
    state.selectedNodeId = null;
    pill.className = "live-trace-pill attack";
    pill.textContent = `🛡️ ĐÃ CHẶN TẠI ${res.blocked_stage} (${res.duration_ms}ms)`;
    updateAll();
  } catch (err) {
    pill.className = "live-trace-pill attack";
    pill.textContent = `❌ Lỗi: ${err.message}`;
  }
}

function goNext() {
  state.isAttackMode = false;
  state.selectedNodeId = null;
  state.currentStep = (state.currentStep + 1) % state.steps.length;
  updateAll();
}

function goPrev() {
  state.isAttackMode = false;
  state.selectedNodeId = null;
  state.currentStep = (state.currentStep - 1 + state.steps.length) % state.steps.length;
  updateAll();
}

function stopAutoPlay() {
  if (state.playTimer) {
    clearInterval(state.playTimer);
    state.playTimer = null;
    document.getElementById("btn-play").textContent = "▶ Chạy tự động";
  }
}

function toggleAutoPlay() {
  if (state.playTimer) {
    stopAutoPlay();
  } else {
    state.isAttackMode = false;
    state.selectedNodeId = null;
    document.getElementById("btn-play").textContent = "⏸ Tạm dừng";
    state.playTimer = setInterval(goNext, 3600);
    updateAll();
  }
}

/* ============================================================================
 * SECONDARY TABS: 3-TIER EXPLORER, 1-WAY ETL SYNC, 16 SECURITY TESTS
 * ============================================================================ */
function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".view-tab").forEach(b => b.classList.toggle("active", b.dataset.tab === tabName));
  document.querySelectorAll(".tab-section").forEach(s => s.classList.toggle("active", s.id === "tab-" + tabName));

  if (tabName === "arch") {
    requestAnimationFrame(drawEdges);
  } else if (tabName === "explorer") {
    loadExplorerTier(state.expTier);
  } else if (tabName === "sync") {
    renderSyncTab();
  } else if (tabName === "security") {
    if (!state.suiteResult) runSecuritySuite();
  }
}

async function loadExplorerTier(tier) {
  state.expTier = tier;
  ["postgres", "ai_core", "ai_mcp"].forEach(t => {
    document.getElementById("exp-tier-" + t).classList.toggle("btn-primary", t === tier);
  });
  document.getElementById("exp-persona-bar").style.display = tier === "ai_mcp" ? "block" : "none";

  const listEl = document.getElementById("exp-table-list");
  listEl.innerHTML = `<div class="ins-text" style="padding:10px;">Đang tải danh sách...</div>`;

  try {
    if (tier === "postgres") {
      if (!state.expPgTables.length) {
        const d = await apiJson("/api/explorer/postgres/tables");
        state.expPgTables = d.tables || [];
      }
      renderExplorerList(state.expPgTables.map(t => ({
        name: t.name,
        meta: `${t.row_count} dòng`,
        badge: t.note.includes("PII") ? "PII" : (t.note.includes("BẪY") ? "BẪY" : ""),
        badgeCls: t.note.includes("PII") ? "red" : "amber",
      })));
      if (state.expPgTables.length) selectExplorerItem(state.expPgTables[0].name);
    } else if (tier === "ai_core") {
      const d = await apiJson("/api/explorer/ai-core/tables");
      state.expCoreTables = d.tables || [];
      renderExplorerList(state.expCoreTables.map(t => ({
        name: t.name,
        meta: `${t.row_count} dòng`,
        badge: t.name.startsWith("rag_") ? "HNSW" : "MergeTree",
        badgeCls: t.name.startsWith("rag_") ? "purple" : "green",
      })));
      if (state.expCoreTables.length) selectExplorerItem(state.expCoreTables[0].name);
    } else {
      renderExplorerPersonaPills();
      const views = state.expMcpViews.length ? state.expMcpViews : [
        "v_subject_scores", "v_student_all_subjects", "v_program_rubrics",
        "v_score_progress", "v_weekly_remarks", "v_homeroom_eval",
        "v_hierarchy_rollup", "v_rag_hybrid_search", "v_search_students_simd"
      ];
      renderExplorerList(views.map(v => ({
        name: v,
        meta: "DEFINER View",
        badge: v.includes("rag") ? "RRF" : (v.includes("simd") ? "SIMD" : "ACL"),
        badgeCls: "blue",
      })));
      selectExplorerItem(views[0]);
    }
  } catch (err) {
    listEl.innerHTML = `<div class="alert-banner">Lỗi: ${esc(err.message)}</div>`;
  }
}

function renderExplorerPersonaPills() {
  const wrap = document.getElementById("exp-persona-pills");
  wrap.innerHTML = state.personas.map(p => `
    <button type="button" class="btn sm ${p.username === state.expPersona ? "btn-primary" : ""}" data-ep="${esc(p.username)}">
      ${esc(p.username)} (${esc(p.role_code)})
    </button>`).join("");
  wrap.querySelectorAll("[data-ep]").forEach(btn => {
    btn.addEventListener("click", () => {
      state.expPersona = btn.dataset.ep;
      renderExplorerPersonaPills();
      if (state.expSelected) selectExplorerItem(state.expSelected);
    });
  });
}

function renderExplorerList(items) {
  const listEl = document.getElementById("exp-table-list");
  listEl.innerHTML = items.map(it => `
    <button type="button" class="table-list-item ${it.name === state.expSelected ? "active" : ""}" data-ename="${esc(it.name)}">
      <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(it.name)}</span>
      <span style="display:inline-flex;align-items:center;gap:4px;">
        ${it.badge ? `<span class="badge ${it.badgeCls}">${esc(it.badge)}</span>` : ""}
        <span style="font-size:11px;color:var(--text-light);">${esc(it.meta)}</span>
      </span>
    </button>`).join("");
  listEl.querySelectorAll("[data-ename]").forEach(b => {
    b.addEventListener("click", () => selectExplorerItem(b.dataset.ename));
  });
}

async function selectExplorerItem(name) {
  state.expSelected = name;
  document.querySelectorAll(".table-list-item").forEach(el => el.classList.toggle("active", el.dataset.ename === name));
  const titleEl = document.getElementById("exp-current-title");
  const badgesEl = document.getElementById("exp-current-badges");
  const contEl = document.getElementById("exp-table-container");
  titleEl.textContent = `Đang tải ${name}...`;
  contEl.innerHTML = `<div style="padding:20px;text-align:center;color:var(--text-light);">Đang truy vấn trực tiếp...</div>`;

  try {
    if (state.expTier === "postgres") {
      const data = await apiJson(`/api/explorer/postgres/${encodeURIComponent(name)}?limit=80`);
      titleEl.textContent = `🏦 Aiven PostgreSQL OLTP · public.${name}`;
      badgesEl.innerHTML = `<span class="badge red">0% AI Kết nối</span><span class="badge blue">${data.total_rows} dòng</span>`;
      contEl.innerHTML = buildTableHtml(data.columns, data.rows, data.column_tags || {});
    } else if (state.expTier === "ai_core") {
      const data = await apiJson(`/api/explorer/ai-core/${encodeURIComponent(name)}?limit=100`);
      titleEl.textContent = `🧱 ClickHouse 25.8 Internal · ai_core.${name}`;
      badgesEl.innerHTML = `<span class="badge amber">REVOKE ALL đối với MCP Users</span><span class="badge blue">${data.total_rows} dòng</span>`;
      contEl.innerHTML = buildTableHtml(data.columns, data.rows, { leaked_guardian_phone_trap: "TRAP" });
    } else {
      const data = await apiJson(`/api/explorer/ai-mcp/${encodeURIComponent(name)}?persona=${encodeURIComponent(state.expPersona)}&limit=100`);
      titleEl.textContent = `🔐 ClickHouse View · ai_mcp.${name} (góc nhìn ${state.expPersona})`;
      const visible = data.row_count ?? data.rows?.length ?? 0;
      const total = data.total_core_rows || visible || 1;
      const pct = data.blocked ? 0 : Math.min(100, Math.round((visible / total) * 100));
      document.getElementById("exp-coverage-label").textContent = data.blocked
        ? `${state.expPersona}: FAIL-CLOSED 403 (0%)`
        : `${state.expPersona}: thấy ${visible} / ${total} dòng (${pct}%) · ${data.effective_scope || ""}`;
      document.getElementById("exp-coverage-fill").style.width = `${pct}%`;
      badgesEl.innerHTML = data.blocked
        ? `<span class="badge red">🛑 FAIL-CLOSED 403</span>`
        : `<span class="badge green">Thấy ${visible}/${total} dòng (${pct}%)</span><span class="badge blue">${esc(data.db_user || "mcp_query_runner")}</span>`;
      contEl.innerHTML = data.blocked
        ? `<div class="alert-banner" style="margin:12px;">🛑 <b>BỊ CHẶN FAIL-CLOSED TẠI auth_header.py:</b> ${fmtInlineCode(data.error)}</div>`
        : buildTableHtml(data.columns, data.rows);
    }
  } catch (err) {
    contEl.innerHTML = `<div class="alert-banner" style="margin:12px;">Lỗi: ${esc(err.message)}</div>`;
  }
}

async function renderSyncTab() {
  const wrap = document.getElementById("sync-content");
  if (!state.syncTrace) {
    state.syncTrace = await apiJson("/api/sync/trace");
  }
  const s = state.syncTrace;
  const piiCols = s.dropped_pii_columns || [];
  const redacted = s.redacted_events || [];
  const filtered = s.filtered_out_records || [];


  wrap.innerHTML = `
    <div class="funnel-row" style="margin-bottom:16px;">
      <div class="funnel-card">
        <span class="badge red">CHẶNG 1 · AIVEN POSTGRES</span>
        <div class="funnel-num">${s.source_postgres_total_rows || 2633} dòng</div>
        <div class="ins-text">29 bảng OLTP 3 cơ sở Sao Khuê (PII + Bẫy RBAC)</div>
      </div>
      <div class="funnel-card">
        <span class="badge amber">CHẶNG 2 · CẮT PII &amp; CHUẨN HÓA</span>
        <div class="funnel-num">-${piiCols.length} cột PII</div>
        <div class="ins-text">Chuẩn hóa grade_level_num &amp; sinh student_display_tag</div>
      </div>
      <div class="funnel-card">
        <span class="badge purple">CHẶNG 3 · LỌC RÁC &amp; PHIÊN BẢN</span>
        <div class="funnel-num">-${filtered.length} bản ghi</div>
        <div class="ins-text">Loại HS chuyển trường, lớp xóa mềm, TK khóa, quy chế cũ</div>
      </div>
      <div class="funnel-card">
        <span class="badge green">CHẶNG 4 · CLICKHOUSE 25.8 SWAP</span>
        <div class="funnel-num">${s.target_ai_core_total_rows || 2552} dòng</div>
        <div class="ins-text">EXCHANGE TABLES 11 bảng + HNSW 64D (${s.total_duration_ms || 0}ms)</div>
      </div>
    </div>

    <div class="grid-2" style="margin-bottom:14px;">
      <div class="panel-card" style="background:var(--surface-soft);">
        <div class="panel-title" style="font-size:13.5px;margin-bottom:8px;">✂️ ${piiCols.length} Cột PII nhạy cảm bị cắt bỏ tại biên ETL</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;">
          ${piiCols.map(c => `<span class="pii-chip" title="${esc(c.reason)}">${esc(c.table + "." + c.column)}</span>`).join("")}
        </div>
      </div>
      <div class="panel-card" style="background:var(--surface-soft);">
        <div class="panel-title" style="font-size:13.5px;margin-bottom:8px;">🛡️ Kiểm chứng Phòng thủ PII 2 Lớp (ETL + Egress DLP Bước 7)</div>
        ${redacted.map(ev => `
          <div style="font-size:12px;margin-bottom:6px;padding:8px;border-radius:8px;background:var(--surface);border:1px solid var(--border);">
            <div><b>${esc(ev.entity)}</b> · <code>${esc(ev.table)}</code></div>
            ${ev.note ? `<div style="color:var(--text-muted);margin-top:3px;">${esc(ev.note)}</div>` : ""}
            <div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap;">
              ${(ev.matches || []).map(m => `<span class="tag-redact">${esc(m.type)}: ${esc(m.original)} → ${esc(m.replacement)}</span>`).join("")}
            </div>
          </div>`).join("")}
      </div>
    </div>

    <div class="grid-2">
      <div>
        <div style="font-size:13px;font-weight:800;margin-bottom:8px;">🚫 ${filtered.length} Bản ghi bị khóa / loại bỏ khi đồng bộ</div>
        <div class="table-scroll">
          ${buildTableHtml(["source_table", "entity", "reason"], filtered)}
        </div>
      </div>
      <div>
        <div>Quyền do backend ký theo từng yêu cầu. Đồng bộ chỉ cập nhật dữ liệu nghiệp vụ.</div>
      </div>
    </div>
  `;
}

async function runLiveSync() {
  const btn = document.getElementById("btn-run-sync");
  btn.disabled = true;
  btn.textContent = "⏳ Đang chạy ETL Aiven PG → ClickHouse 25.8...";
  try {
    state.syncTrace = await apiJson("/api/sync/run", { method: "POST" });
    state.expPgTables = [];
    await renderSyncTab();
    updateLiveNodeChips();
  } catch (err) {
    alert("Lỗi Sync: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ Chạy ETL 1 chiều LIVE ngay";
  }
}

async function runSecuritySuite() {
  const btn = document.getElementById("btn-run-suite");
  const grid = document.getElementById("sec-shield-grid");
  const scoreBadge = document.getElementById("sec-score-badge");
  btn.disabled = true;
  btn.textContent = "⏳ Đang bắn 16 test trên ClickHouse 25.8...";
  grid.innerHTML = `<div class="ins-text">Đang thực thi 16 kịch bản kiểm thử trực tiếp trên ClickHouse 25.8.33.6...</div>`;

  try {
    const res = await apiJson("/api/security-suite/run", { method: "POST" });
    state.suiteResult = res;
    const passed = res.passed_count ?? 0;
    const total = res.total_tests ?? 16;
    const dur = res.duration_ms ?? 0;
    scoreBadge.textContent = `${passed} / ${total} PASS · ${dur}ms`;
    scoreBadge.className = "badge " + (res.all_passed ? "green" : "red");

    grid.innerHTML = (res.tests || []).map(t => `
      <div class="shield-card ${t.passed ? "" : "fail"}">
        <div class="shield-head">
          <span>${t.passed ? "🛡️" : "❌"} ${esc(t.id)} · ${fmtInlineCode(t.name)}</span>
          <span class="badge ${t.passed ? "green" : "red"}">${t.passed ? "PASS" : "FAIL"}</span>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin:2px 0;">
          <span class="badge blue">${esc(t.category)}</span>
        </div>
        <div class="ins-text" style="font-size:11.8px;"><b>Kỳ vọng:</b> ${fmtInlineCode(t.expected)}</div>
        <div style="font-size:11.6px;font-weight:600;color:var(--text);"><b>Thực tế:</b> ${fmtInlineCode(t.actual)}</div>
        ${t.detail ? `<div style="font-size:11px;color:var(--text-light);">${fmtInlineCode(t.detail)}</div>` : ""}
      </div>`).join("");
  } catch (err) {
    grid.innerHTML = `<div class="alert-banner">Lỗi chạy suite: ${esc(err.message)}</div>`;
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ Chạy toàn bộ 16 Test ngay";
  }
}

async function runDirectLab() {
  const btn = document.getElementById("btn-run-lab");
  const out = document.getElementById("lab-result");
  btn.disabled = true;
  try {
    let argsObj = {};
    try { argsObj = JSON.parse(document.getElementById("lab-args").value || "{}"); }
    catch (e) { throw new Error("JSON Arguments không hợp lệ: " + e.message); }

    const res = await apiJson("/api/lab/mcp-call", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        persona: document.getElementById("lab-persona").value,
        tool_name: document.getElementById("lab-tool").value,
        arguments: argsObj,
        tamper_jwt: document.getElementById("lab-tamper-jwt").checked,
        override_tenant: document.getElementById("lab-spoof-tenant").checked ? "102" : null,
        debug_inspector: !state.prodHideSql,
      }),
    });

    const tag = res.is_error
      ? `<span class="io-pill io-err">BLOCKED · ${esc(res.blocked_stage || "HTTP " + res.http_status)}</span>`
      : `<span class="io-pill io-res">HTTP 200 OK (${res.duration_ms}ms)</span>`;
    out.innerHTML = `
      <div class="code-section">
        <div class="code-section-head"><span>📥 PHẢN HỒI THẬT TỪ POST /mcp</span>${tag}</div>
        <pre class="code-block">${esc(JSON.stringify(res.is_error ? { blocked_stage: res.blocked_stage, error: res.error_message, http_status: res.http_status } : { structured: res.structured }, null, 2))}</pre>
      </div>`;
  } catch (err) {
    out.innerHTML = `<div class="alert-banner">${esc(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

async function openJwtModal() {
  const modal = document.getElementById("jwt-modal");
  const body = document.getElementById("jwt-modal-body");
  modal.classList.add("open");
  body.innerHTML = `<div class="ins-text">Đang tải thẻ SSO JWT...</div>`;
  try {
    const data = await apiJson(`/api/persona/${encodeURIComponent(state.activePersona)}/jwt`);
    body.innerHTML = `
      <div class="ins-box trusted">
        <div class="ins-box-title">🟢 HTTP Headers tin cậy gắn vào mỗi lệnh POST /mcp</div>
        <div><code>Authorization: Bearer ${esc(data.token.slice(0, 40))}...</code><br/><code>x-strict-tenant: ${esc(data.strict_tenant_header)}</code></div>
      </div>
      <div class="code-section">
        <div class="code-section-head"><span>DECODED SSO JWT HEADER &amp; MULTI-CAMPUS MEMBERSHIPS</span><span class="io-pill io-res">HS256 VERIFIED</span></div>
        <pre class="code-block">${esc(JSON.stringify({ header: data.decoded_header, payload: data.decoded_payload }, null, 2))}</pre>
      </div>`;
  } catch (err) {
    body.innerHTML = `<div class="alert-banner">${esc(err.message)}</div>`;
  }
}

function wireEvents() {
  document.querySelectorAll(".view-tab").forEach(btn => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  const provSel = document.getElementById("api-provider");
  const keyInput = document.getElementById("api-key-input");
  const modelSel = document.getElementById("api-model");

  provSel.addEventListener("change", () => {
    state.llmProvider = provSel.value;
    if (state.llmProvider === "agy_cli") state.llmModel = "gemini-4-hydrogen-low";
    if (state.llmProvider === "gemini") state.llmModel = "gemini-2.5-flash";
    if (state.llmProvider === "openai") state.llmModel = "gpt-4o-mini";
    saveApiKeyConfig();
    syncCornerApiUi();
  });

  keyInput.addEventListener("input", () => {
    const val = keyInput.value.trim();
    state.llmApiKey = val;
    if (val.startsWith("AIza")) {
      state.llmProvider = "gemini";
      if (!MODEL_OPTIONS.gemini.includes(state.llmModel)) state.llmModel = "gemini-2.5-flash";
    } else if (val.startsWith("sk-")) {
      state.llmProvider = "openai";
      if (!MODEL_OPTIONS.openai.includes(state.llmModel)) state.llmModel = "gpt-4o-mini";
    }
    saveApiKeyConfig();
    syncCornerApiUi();
  });

  modelSel.addEventListener("change", () => {
    state.llmModel = modelSel.value;
    saveApiKeyConfig();
    syncCornerApiUi();
  });

  document.getElementById("btn-toggle-key").addEventListener("click", () => {
    keyInput.type = keyInput.type === "password" ? "text" : "password";
  });

  document.getElementById("btn-theme").addEventListener("click", (e) => {
    document.body.classList.toggle("dark");
    e.target.textContent = document.body.classList.contains("dark") ? "☀️ Sáng" : "🌙 Tối";
    drawEdges();
  });

  document.getElementById("chk-prod-hide-sql").addEventListener("change", (e) => {
    state.prodHideSql = e.target.checked;
    if (state.lastRun) {
      executeLiveQuery(document.getElementById("prompt-input").value, { initialStep: state.currentStep });
    }
  });

  document.getElementById("persona-select").addEventListener("change", (e) => {
    state.activePersona = e.target.value;
    state.sessionId = "sk_" + Math.random().toString(36).slice(2, 8);
    const p = getPersonaObj();
    document.getElementById("persona-dot").style.background = p.badge_color || "#2563eb";
    updateLiveNodeChips();
  });

  document.getElementById("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    executeLiveQuery(document.getElementById("prompt-input").value);
  });

  document.getElementById("btn-play").addEventListener("click", toggleAutoPlay);
  document.getElementById("btn-next").addEventListener("click", () => { stopAutoPlay(); goNext(); });
  document.getElementById("btn-prev").addEventListener("click", () => { stopAutoPlay(); goPrev(); });
  document.getElementById("btn-next-2").addEventListener("click", () => { stopAutoPlay(); goNext(); });
  document.getElementById("btn-prev-2").addEventListener("click", () => { stopAutoPlay(); goPrev(); });
  document.getElementById("btn-attack").addEventListener("click", triggerLiveAttack);

  document.getElementById("btn-download-trace").addEventListener("click", () => {
    if (state.lastRun?.trace_id) {
      window.open(`/api/packets/trace/${encodeURIComponent(state.lastRun.trace_id)}/download`, "_blank");
    }
  });
  document.getElementById("btn-clear-session").addEventListener("click", async () => {
    await fetch(`/api/chat/${encodeURIComponent(state.sessionId)}`, { method: "DELETE" });
    state.sessionId = "sk_" + Math.random().toString(36).slice(2, 8);
    document.getElementById("app-output-body").innerHTML = `<div class="ins-text">✅ Đã tạo phiên hội thoại SQLite mới (<code>${esc(state.sessionId)}</code>).</div>`;
  });

  document.querySelectorAll(".node-card").forEach(card => {
    card.addEventListener("click", () => {
      stopAutoPlay();
      state.isAttackMode = false;
      const nid = card.getAttribute("data-node");
      state.selectedNodeId = (state.selectedNodeId === nid) ? null : nid;
      updateAll();
    });
  });

  document.addEventListener("keydown", (e) => {
    const tag = (e.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (state.activeTab !== "arch") return;
    if (e.key === "ArrowRight") { stopAutoPlay(); goNext(); }
    if (e.key === "ArrowLeft")  { stopAutoPlay(); goPrev(); }
  });

  document.getElementById("btn-view-jwt").addEventListener("click", openJwtModal);
  document.getElementById("btn-close-jwt").addEventListener("click", () => document.getElementById("jwt-modal").classList.remove("open"));
  document.getElementById("jwt-modal").addEventListener("click", (e) => {
    if (e.target.id === "jwt-modal") e.target.classList.remove("open");
  });

  ["postgres", "ai_core", "ai_mcp"].forEach(t => {
    document.getElementById("exp-tier-" + t).addEventListener("click", () => loadExplorerTier(t));
  });

  document.getElementById("btn-run-sync").addEventListener("click", runLiveSync);
  document.getElementById("btn-run-suite").addEventListener("click", runSecuritySuite);
  document.getElementById("btn-run-lab").addEventListener("click", runDirectLab);

  const ro = new ResizeObserver(() => drawEdges());
  ro.observe(canvasEl);
}

async function init() {
  wireEvents();
  loadSavedApiKeyConfig();

  const strip = document.getElementById("scenario-strip");
  SCENARIOS.forEach(sc => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "scenario-chip" + (sc.danger ? " danger" : "");
    btn.textContent = `${sc.icon} ${sc.label}`;
    btn.addEventListener("click", () => {
      state.activePersona = sc.persona;
      document.getElementById("persona-select").value = sc.persona;
      const p = getPersonaObj();
      document.getElementById("persona-dot").style.background = p.badge_color || "#2563eb";
      document.getElementById("prompt-input").value = sc.prompt;
      executeLiveQuery(sc.prompt);
    });
    strip.appendChild(btn);
  });

  const labWrap = document.getElementById("lab-presets");
  LAB_PRESETS.forEach(pr => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn sm" + (pr.danger ? " btn-danger" : "");
    btn.textContent = pr.label;
    btn.addEventListener("click", () => {
      document.getElementById("lab-tool").value = pr.tool;
      document.getElementById("lab-args").value = JSON.stringify(pr.args, null, 2);
      runDirectLab();
    });
    labWrap.appendChild(btn);
  });

  try {
    const [boot, sync] = await Promise.all([
      apiJson("/api/bootstrap"),
      apiJson("/api/sync/trace"),
    ]);
    state.personas = boot.personas || [];
    state.engineInfo = boot.engine || {};
    state.mcpToolsSpec = boot.mcp_tools_spec || [];
    state.expMcpViews = boot.ai_mcp_views || [];
    state.syncTrace = sync;

    const pSel = document.getElementById("persona-select");
    const labPSel = document.getElementById("lab-persona");
    const optsHtml = state.personas.map(p =>
      `<option value="${esc(p.username)}">${esc(p.username)} — ${esc(p.role_label)} (CS ${esc(p.strict_tenant_header)})</option>`
    ).join("");
    pSel.innerHTML = optsHtml;
    labPSel.innerHTML = optsHtml;
    pSel.value = state.activePersona;
    labPSel.value = "gv_thilan";

    const pObj = getPersonaObj();
    document.getElementById("persona-dot").style.background = pObj.badge_color || "#2563eb";

    state.steps = buildStepsFromRun(null);
    updateAll();
    drawEdges();

    const firstSc = SCENARIOS[0];
    document.getElementById("prompt-input").value = firstSc.prompt;
    await executeLiveQuery(firstSc.prompt, { initialStep: 0 });
  } catch (err) {
    document.getElementById("live-trace-pill").textContent = "❌ Lỗi kết nối Server: " + err.message;
    document.getElementById("live-trace-pill").className = "live-trace-pill attack";
  }
}

window.addEventListener("load", init);
