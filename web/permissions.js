"use strict";

// Read-only, account-scoped view. No grant data is kept after leaving the panel.
window.createPermissionsPanel = ({ $, el, icon }) => {
  const panel = $("tab-permissions");
  const content = $("perm-content");
  const refresh = $("perm-refresh");
  const sections = { grants: $("perm-grants"), source: $("perm-source") };
  const dialog = $("perm-detail");
  const columns = {
    domain: "Nhóm dữ liệu", grant_level: "Phạm vi", school_name: "Trường",
    classroom_name: "Lớp", subject_name: "Môn học", moving_group_name: "Nhóm học",
    edu_level_code: "Mã cấp học", program_name: "Chương trình", grade_level_num: "Khối",
    school_year_id: "ID năm học", school_id: "ID trường", user_id: "ID tài khoản tại trường",
    program_id: "ID chương trình", classroom_id: "ID lớp", moving_group_id: "ID nhóm học",
    subject_id: "ID môn học", is_active: "Hiệu lực",
  };
  const fields = Object.keys(columns);
  const domains = {
    diem_mon_th: "Điểm môn tiểu học", diem_mon_thcs_thpt: "Điểm môn trung học",
    diem_hs_kqht: "Kết quả học tập", tien_do_khoa_diem: "Tiến độ khóa điểm",
    rubric_he_daotao: "Tiêu chí đánh giá", nhanxet_tuan: "Nhận xét tuần",
    nhanxet_gvcn_th: "Nhận xét chủ nhiệm tiểu học", nhanxet_gvcn_thcs_thpt: "Nhận xét chủ nhiệm trung học",
  };
  const levels = {
    GROUP: "Tập đoàn", SCHOOL: "Trường", PROGRAM: "Chương trình", EDU_LEVEL: "Cấp học",
    GRADE: "Khối", CLASS: "Lớp", MOVING: "Nhóm học",
  };
  const number = new Intl.NumberFormat("vi-VN");
  const fold = (value) => value.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replace(/đ/g, "d");
  const raw = (value) => value === "" ? '""' : String(value ?? "NULL");
  let context = null;
  let request = null;
  let unavailable = "";

  function scope(row) {
    const value = { PROGRAM: row.program_name, EDU_LEVEL: row.edu_level_code, GRADE: row.grade_level_num,
      CLASS: row.classroom_name, MOVING: row.moving_group_name }[row.grant_level];
    const level = Object.hasOwn(levels, row.grant_level) ? levels[row.grant_level] : "";
    return [[level, value].filter(Boolean).join(" "), row.subject_name].filter(Boolean).join(" · ");
  }

  function showRow(row, index) {
    const title = el("h3", "", `Chi tiết dòng ${index} · ai_core.permission`);
    title.id = "perm-detail-title";
    const close = el("button", "btn btn-sm", "Đóng");
    close.addEventListener("click", () => dialog.close());
    const header = el("header", "perm-toolbar");
    header.append(title, close);
    const list = el("dl");
    for (const key of fields) {
      const label = el("dt", "", columns[key]);
      label.append(el("code", "", key));
      list.append(label, el("dd", "", raw(row[key])));
    }
    dialog.replaceChildren(header, list);
    dialog.showModal();
    dialog.scrollTop = 0;
  }

  function grantTable(grants) {
    const section = el("section", "perm-card");
    const head = el("div", "perm-toolbar perm-table-head");
    const total = el("span", "perm-total");
    total.setAttribute("role", "status");
    const search = el("input", "ctrl-input");
    search.type = "search";
    search.placeholder = "Tìm trường, lớp, môn, mã…";
    search.setAttribute("aria-label", "Tìm trong các dòng quyền");
    search.autocomplete = "off";
    head.append(el("h3", "", "ai_core.permission"), total, search);
    section.append(head);
    const empty = el("p", "perm-empty");
    if (!grants.length) {
      total.textContent = "0 dòng";
      search.hidden = true;
      empty.textContent = "Tài khoản này chưa có dòng quyền nào trong năm học đang chọn.";
      section.append(empty);
      return section;
    }

    const scroll = el("div", "perm-scroll");
    scroll.tabIndex = 0;
    scroll.setAttribute("role", "region");
    scroll.setAttribute("aria-label", "Bảng quyền, cuộn ngang để xem các cột gốc");
    const table = el("table");
    table.setAttribute("aria-label", "Các dòng quyền của tài khoản đang chọn");
    const header = table.createTHead().insertRow();
    header.append(el("th", "", "Dòng"));
    for (const key of fields) {
      const th = el("th", "", columns[key]);
      th.scope = "col";
      th.append(el("code", "", key));
      header.append(th);
    }
    const body = table.createTBody();
    scroll.append(table);
    const footer = el("div", "perm-toolbar perm-footer");
    const previous = el("button", "btn btn-sm", "Trước");
    const next = el("button", "btn btn-sm", "Sau");
    const range = el("span");
    footer.append(el("span", "", "Chọn số thứ tự để xem đủ các cột."), previous, range, next);
    section.append(scroll, empty, footer);

    // Keep the DOM small. The filter always runs on the complete response.
    const rows = grants.map((row, index) => {
      const domain = Object.hasOwn(domains, row.domain) ? domains[row.domain] : "";
      const level = scope(row);
      const text = fold([domain, level, ...fields.map(key => row[key])].join(" "));
      return { row, index: index + 1, domain, level, text };
    });
    let matches = rows;
    let start = 0;
    const pageSize = 50;
    function draw() {
      const n = matches.length;
      const end = Math.min(start + pageSize, n);
      total.textContent = `${n === rows.length ? "" : number.format(n) + " / "}${number.format(rows.length)} dòng`;
      empty.textContent = "Không có dòng khớp với từ khóa.";
      empty.hidden = n > 0;
      scroll.hidden = footer.hidden = n === 0;
      previous.hidden = range.hidden = next.hidden = n <= pageSize;
      previous.disabled = !start;
      next.disabled = end === n;
      range.textContent = `${start + 1}–${end}`;
      body.replaceChildren();
      for (const {row, index, domain, level} of matches.slice(start, end)) {
        const tr = body.insertRow();
        const inspect = el("button", "perm-line", String(index));
        inspect.setAttribute("aria-label", `Xem chi tiết dòng ${index}`);
        inspect.append(icon("chevron-right"));
        inspect.addEventListener("click", () => showRow(row, index));
        tr.insertCell().append(inspect);
        for (const key of fields) {
          const td = tr.insertCell();
          const label = key === "domain" ? domain : key === "grant_level" ? level : "";
          if (label) td.append(el("strong", "", label), el("code", "", raw(row[key])));
          else td.textContent = raw(row[key]);
        }
      }
      scroll.scrollTop = scroll.scrollLeft = 0;
    }
    search.addEventListener("input", () => {
      const words = fold(search.value.trim()).split(/\s+/);
      matches = rows.filter(item => words.every(word => item.text.includes(word)));
      start = 0;
      draw();
    });
    previous.addEventListener("click", () => { start -= pageSize; draw(); });
    next.addEventListener("click", () => { start += pageSize; draw(); });
    draw();
    return section;
  }

  function explanation({ policies, tables, probe }) {
    const section = el("section", "perm-card perm-rls");
    const title = el("h3", "", "Bảo mật theo dòng (RLS) hoạt động thế nào?");
    title.prepend(icon("shield-check"));
    const steps = el("ol");
    for (const [label, text] of [
      ["Xác định người hỏi", "Máy chủ xác minh danh tính và năm học rồi chọn tài khoản ClickHouse tương ứng. AI không tự chọn user_id."],
      ["Đối chiếu quyền", "ClickHouse lọc ai_core.permission theo danh tính, năm cấp quyền và cặp school_id, user_id. Chỉ dòng có is_active = 1 mới cấp quyền."],
      ["Đọc qua view", "MCP truy vấn các view ai_mcp. Với điểm môn, mỗi dòng phải khớp ít nhất một quyền về trường, nhóm dữ liệu và phạm vi, kể cả môn khi có giới hạn. Các view còn có điều kiện lọc riêng."],
    ]) {
      const item = el("li");
      item.append(el("strong", "", label + ". "), text);
      steps.append(item);
    }
    section.append(title, steps);
    if (probe) {
      const result = el("div", "perm-probe");
      result.append(el("strong", "", `${number.format(probe.count)} dòng`), " trong ", el("code", "", probe.view),
        el("div", "", "Phép đếm dùng tài khoản truy vấn của AI. Đây là số dòng của view, không phải số người."));
      section.append(result);
    } else {
      section.append(el("div", "perm-note", "Chưa có kết quả đếm số dòng qua view của AI."));
    }
    section.append(el("h4", "", `Chính sách lọc trong ClickHouse (${policies.length})`));
    if (!policies.length) section.append(el("div", "perm-note", "Máy chủ không trả về chính sách nào."));
    for (const policy of policies) {
      const details = el("details");
      const summary = el("summary");
      summary.append(el("strong", "", policy.name), " · ", el("code", "", policy.table));
      details.append(summary, el("div", "perm-note", `Áp dụng cho ${policy.applies_to.join(", ") || "—"}`),
        el("pre", "", policy.filter));
      section.append(details);
    }
    const catalog = el("details", "perm-views");
    catalog.append(el("summary", "", `Bảng ảo của AI và view ClickHouse (${tables.length})`));
    for (const table of tables) {
      const item = el("div", "perm-mapping");
      item.append(el("code", "", table.name), " → ", el("code", "", table.view));
      if (table.domains.length) item.append(el("div", "perm-note", table.domains.join(" · ")));
      catalog.append(item);
    }
    section.append(catalog);
    return section;
  }

  // Only structural metadata is expected here. No table preview or row query is made.
  function renderDatabase(data, persona) {
    if (typeof data?.database !== "string" || !data.database || !Array.isArray(data.tables)
        || !data.tables.every(table => typeof table.name === "string" && Array.isArray(table.columns)
          && table.columns.every(column => typeof column.name === "string" && typeof column.type === "string"))) {
      throw new Error("Invalid database metadata");
    }
    const summary = el("div", "perm-account");
    summary.append(el("strong", "", data.database), el("code", "", persona));
    const section = el("section", "perm-card perm-catalog");
    const head = el("div", "perm-toolbar perm-table-head");
    const total = el("span", "perm-total");
    total.setAttribute("role", "status");
    const search = el("input", "ctrl-input");
    search.type = "search";
    search.placeholder = "Tìm bảng, cột, kiểu dữ liệu…";
    search.setAttribute("aria-label", "Tìm trong cấu trúc bảng nguồn ClickHouse");
    search.autocomplete = "off";
    head.append(el("h3", "", "Cấu trúc bảng ClickHouse"), total, search);
    const note = el("p", "perm-note", "Chỉ hiển thị tên bảng, cột và kiểu dữ liệu. AI đọc qua các view được cấp quyền. Xem ai_core.permission và các view đó ở mục Quyền tài khoản.");
    const empty = el("p", "perm-empty");
    section.append(head, note, empty);
    const tables = data.tables.map(({ name, columns }) => {
      const details = el("details");
      const title = el("summary");
      title.append(el("code", "", name), el("span", "", `${number.format(columns.length)} cột`));
      details.append(title);
      // Materialize the columns only when the user opens this table.
      details.addEventListener("toggle", () => {
        if (!details.open || details.childElementCount > 1) return;
        const table = el("table");
        table.setAttribute("aria-label", `Cột của ${name}`);
        table.createTHead().insertRow().append(el("th", "", "Tên cột"), el("th", "", "Kiểu dữ liệu"));
        const body = table.createTBody();
        for (const column of columns) {
          const row = body.insertRow();
          row.insertCell().textContent = column.name;
          row.insertCell().textContent = column.type;
        }
        details.append(table);
      });
      section.append(details);
      return { details, text: fold([name, ...columns.map(column => `${column.name} ${column.type}`)].join(" ")) };
    });
    function filter() {
      const words = fold(search.value.trim()).split(/\s+/);
      let count = 0;
      for (const { text, details } of tables) {
        details.hidden = !words.every(word => text.includes(word));
        if (!details.hidden) count++;
      }
      total.textContent = `${count === tables.length ? "" : number.format(count) + " / "}${number.format(tables.length)} bảng`;
      empty.hidden = count > 0;
      empty.textContent = tables.length ? "Không có bảng khớp với từ khóa." : "ClickHouse không trả về bảng nào.";
    }
    search.addEventListener("input", filter);
    filter();
    content.replaceChildren(summary, section);
    if (tables.length) tables[0].details.open = true;
  }

  function render(data) {
    const { account, database, grants } = data;
    const summary = el("div", "perm-account");
    const name = el("div");
    name.append(el("strong", "", account.full_name), " · ", el("code", "", account.username));
    const db = el("div");
    db.append("ClickHouse · ", el("code", "", database));
    summary.append(name, el("div", "", [account.role_label, account.school_year_label].filter(Boolean).join(" · ")), db);
    content.replaceChildren(summary, grantTable(grants), explanation(data));
  }

  function clear() {
    request?.abort();
    request = null;
    if (dialog.open) dialog.close();
    dialog.replaceChildren();
    content.replaceChildren();
    panel.scrollTop = 0;
  }

  async function reload() {
    clear();
    if (!context) return;
    const { persona, schemaId, section } = context;
    for (const [key, button] of Object.entries(sections)) button.setAttribute("aria-pressed", String(key === section));
    const source = section === "source";
    const endpoint = source ? "school-database" : "permissions";
    const loading = source ? "Đang đọc cấu trúc bảng ClickHouse…" : "Đang đọc quyền từ ClickHouse…";
    const status = el("p", "perm-status", persona ? loading : unavailable || "Đang chờ tài khoản Học vụ…");
    status.setAttribute("role", "status");
    content.append(status);
    refresh.disabled = true;
    if (!persona) return;
    request = new AbortController();
    const {signal} = request;
    const params = new URLSearchParams({ persona });
    if (schemaId) params.set("schema_id", schemaId);
    try {
      const response = await fetch(`/api/debug/${endpoint}?${params}`, { cache: "no-store", signal });
      const data = await response.json().catch(() => null);
      if (signal.aborted) return;
      if (!response.ok) {
        status.textContent = `Không đọc được ${source ? "cấu trúc bảng ClickHouse" : "quyền"} (HTTP ${response.status}). ` +
          (typeof data?.detail === "string" ? data.detail : "Kiểm tra kết nối và thử lại.");
        status.classList.add("perm-error");
        return;
      }
      if (source) return renderDatabase(data, persona);
      if (data?.source !== "ai_core.permission" || data?.account?.username !== persona || !data.database
          || !Array.isArray(data.grants) || !Array.isArray(data.policies) || !Array.isArray(data.tables)
          || (data.probe && (!Number.isSafeInteger(data.probe.count) || data.probe.count < 0 || !data.probe.view))) {
        throw new Error("Invalid permission response");
      }
      render(data);
    } catch {
      if (signal.aborted) return;
      status.classList.add("perm-error");
      status.textContent = source ? "Không xác minh được cấu trúc bảng ClickHouse. Hãy tải lại để thử lại."
        : "Không xác minh được dữ liệu quyền cho tài khoản này. Hãy tải lại để thử lại.";
    } finally {
      if (!signal.aborted) refresh.disabled = false;
    }
  }

  refresh.addEventListener("click", reload);
  for (const [section, button] of Object.entries(sections)) {
    button.addEventListener("click", () => {
      if (!context || context.section === section) return;
      context.section = section;
      reload();
    });
  }
  return {
    unavailable(message) {
      unavailable = message;
      if (context && !context.persona) reload();
    },
    show(active, persona, schemaId, section = context?.section || "grants") {
      if (!active) {
        if (context) clear();
        context = null;
        return;
      }
      if (context && context.persona === persona && context.schemaId === schemaId && context.section === section) return;
      context = { persona, schemaId, section };
      reload();
    },
  };
};
