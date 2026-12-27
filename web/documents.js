// Files and drafts live only in this page. Server status determines the active access rights.
function createDocumentLibrary() {
  "use strict";
  const $ = id => document.getElementById(`docs-${id}`);
  const sizeLimit = 256 * 1024;
  const shortVersion = value => String(value ?? "").slice(0, 12);
  const safeName = name => typeof name === "string" && [...name].length <= 128 && name === name.trim()
    && !name.includes("..") && !/^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])\s*\./i.test(name)
    && /^[\p{L}\p{N}_()-][\p{L}\p{N}_. ()-]*\.(txt|md)$/iu.test(name);
  const canRead = file => (file.readable ?? file.editable) && safeName(file.source);
  const validText = text => text.trim() && !text.includes("\0") && new TextEncoder().encode(text).length <= sizeLimit;
  let context, visible = false, request, timer;
  let files = [], editable = false, selected = null, dirty = false;

  function status(text, error = false) {
    $("status").textContent = text;
    $("status").classList.toggle("error", error);
  }

  function note(text, error = false) {
    $("note").textContent = text;
    $("note").classList.toggle("error", error);
  }

  function canLeave() {
    return !dirty || window.confirm("Bỏ các thay đổi chưa lưu trong tài liệu này?");
  }

  function reset() {
    selected = null;
    dirty = false;
    $("editor").hidden = true;
    $("name").value = $("text").value = $("file").value = "";
    $("version").textContent = $("version").title = "";
    $("reload").hidden = true;
    note("");
  }

  function setContext(persona, schema) {
    const blocked = schema?.issue || (schema?.kind === "live" ? "Nguồn DB trực tiếp chưa gắn kho tài liệu."
      : schema && !schema.connected ? "DDL này chỉ có cấu trúc, không có kho tài liệu." : "");
    if (context?.persona === persona && context.schema_id === schema?.schema_id && context.blocked === blocked) return;
    request?.abort();
    request = null;
    context = { persona, schema_id: schema?.schema_id, blocked };
    reset();
    editable = false;
    files = [];
    $("actions").hidden = true;
    $("list").replaceChildren();
    $("title").textContent = `Tài liệu · ${schema?.label || "Học vụ"}`;
    $("refresh").disabled = !!blocked;
    $("role").textContent = $("status").title = "";
    status(blocked || "Đang chờ đồng bộ", !!blocked);
    if (visible) refresh();
  }

  function show(open) {
    if (visible === open) return;
    visible = open;
    clearInterval(timer);
    if (open) {
      refresh();
      timer = setInterval(() => { if (!document.hidden) refresh(); }, 3000);
    }
  }

  async function api(path, params = {}, save = false) {
    const args = { persona: context.persona, ...params };
    if (context.schema_id) args.schema_id = context.schema_id;
    const url = `/api/documents${path}` + (save ? "" : "?" + new URLSearchParams(args));
    const response = await fetch(url, {
      mode: "same-origin", redirect: "error", cache: "no-store", credentials: "same-origin",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(20000)]),
      ...(save && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(args) }),
    });
    const result = await response.json().catch(() => null);
    if (!response.ok || !result) {
      const message = typeof result?.detail === "string" ? result.detail : `Không thể tải tài liệu (HTTP ${response.status}).`;
      throw Object.assign(new Error(message), { status: response.status });
    }
    return result;
  }

  // A manual action can supersede a poll. A poll never replaces an active edit or save.
  async function run(operation, polling = false) {
    if (!context || context.blocked || (request && (polling || !request.polling))) return;
    request?.abort();
    const controller = new AbortController();
    controller.polling = polling;
    request = controller;
    const current = () => controller === request;
    if (!polling) controls(true);
    try {
      await operation(current);
    } catch (error) {
      if (!current()) return;
      const message = error.name === "TimeoutError" ? "Máy chủ phản hồi chậm. Hãy làm mới để kiểm tra." : error.message;
      if (error.status === 403 || (polling && [404, 409, 410].includes(error.status))) {
        reset();
        files = [];
        editable = false;
        $("role").textContent = "";
        $("actions").hidden = true;
        $("list").replaceChildren();
      }
      if (polling || $("editor").hidden) status(message, true);
      else if (error.status === 409) {
        $("reload").hidden = !selected;
        note("Tệp đã thay đổi hoặc trùng tên. Bản nháp còn nguyên. Đọc lại bản mới hoặc chọn tên khác.", true);
      } else note(message, true);
    } finally {
      if (current()) {
        request = null;
        controls(false);
      }
    }
  }

  function controls(busy) {
    for (const key of ["refresh", "save", "reload", "new", "upload", "name", "text"]) $(key).disabled = busy;
    $("save").disabled = busy || !dirty || !editable || !$("reload").hidden;
  }

  function markSelection() {
    for (const button of $("list").querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.source === selected?.source));
    }
  }

  function renderFiles() {
    $("list").replaceChildren();
    for (const file of files) {
      const button = document.createElement("button");
      const version = document.createElement("small");
      button.type = "button";
      button.textContent = file.source;
      button.dataset.source = file.source;
      button.disabled = !canRead(file);
      version.textContent = `${shortVersion(file.version)}${button.disabled ? " · Chỉ tra trong chat" : ""}`;
      version.title = String(file.version ?? "");
      button.append(version);
      button.onclick = () => openFile(file.source);
      $("list").append(button);
    }
    markSelection();
  }

  function display(source, text, version, isNew = false) {
    reset();
    selected = isNew ? null : { source, version };
    $("editor").hidden = false;
    $("name").value = source;
    $("name").readOnly = !isNew;
    $("text").value = text;
    $("text").readOnly = !editable;
    $("version").textContent = isNew ? "Tệp mới" : `Phiên bản · ${shortVersion(version)}`;
    $("version").title = String(version ?? "");
    $("save").hidden = !editable;
    dirty = isNew && !!(text || source);
    controls(false);
    markSelection();
  }

  async function read(name, current) {
    if (!safeName(name)) return;
    const data = await api("/read", { name });
    if (current() && !dirty && (data.source || data.name) === name) display(name, data.text, data.version);
  }

  function openFile(name) {
    if (!safeName(name) || !files.some(file => file.source === name && canRead(file)) || !canLeave()) return;
    run(async current => {
      reset();
      await read(name, current);
    });
  }

  function refresh() {
    if (!visible) return;
    return run(async current => {
      const data = await api("");
      if (!current()) return;
      const changed = JSON.stringify(data.files) !== JSON.stringify(files);
      files = data.files;
      editable = data.editable === true;
      $("actions").hidden = !editable;
      $("role").textContent = editable
        ? "Bạn có thể tạo và sửa tệp dùng chung. Sau khi lưu, chat tự tra nội dung mới."
        : ["school", "retail"].includes(data.space)
          ? "Bạn có quyền đọc. Chọn vai trò giám đốc (gd_minhtri) để tạo hoặc sửa tài liệu dùng chung."
          : "Tài liệu do đơn vị quản lý. Bạn có thể tra cứu trong chat theo quyền được cấp.";
      const skipped = data.skipped ? ` · Bỏ qua ${data.skipped} tệp` : "";
      status(`Đã đồng bộ · ${files.length} tệp · ${shortVersion(data.revision)}${skipped}`);
      $("status").title = (data.issues || []).map(issue => `${issue.source} · ${issue.reason}`).join("\n");
      if (changed) renderFiles();
      if (!$("editor").hidden && !$("text").readOnly && !editable) reset();
      if (selected) {
        const latest = files.find(file => file.source === selected.source && canRead(file));
        if (!latest || latest.version !== selected.version) {
          if (dirty) {
            $("reload").hidden = !latest;
            note(latest ? "Tệp đã thay đổi. Đọc lại bản mới trước khi sửa tiếp." : "Tệp không còn trong danh sách. Hãy sao chép bản nháp trước khi tạo tệp khác.", true);
          } else if (latest) await read(latest.source, current);
          else reset();
        }
      }
      if (current() && $("editor").hidden) {
        const first = files.find(canRead);
        if (first) await read(first.source, current);
      }
    }, true);
  }

  $("new").onclick = () => {
    if (!editable || !canLeave()) return;
    run(() => { display("", "", null, true); $("name").focus(); });
  };
  $("upload").onclick = () => { if (editable) $("file").click(); };
  $("file").onchange = () => {
    const file = $("file").files[0];
    $("file").value = "";
    if (!editable || !file || !canLeave()) return;
    run(async current => {
      if (!safeName(file.name) || file.size > sizeLimit) throw new Error("Chọn một tệp .txt hoặc .md hợp lệ, tối đa 256 KiB.");
      let text;
      try { text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); }
      catch { throw new Error("Không đọc được tệp. Hãy dùng văn bản UTF-8."); }
      if (!current()) return;
      if (!validText(text)) throw new Error("Tệp cần có nội dung văn bản thuần.");
      display(file.name, text, null, true);
      note("Kiểm tra nội dung rồi bấm Lưu tài liệu.");
    });
  };
  $("editor").oninput = () => {
    dirty = true;
    if ($("reload").hidden) note("Chưa lưu");
    controls(false);
  };
  $("editor").onsubmit = async event => {
    event.preventDefault();
    if (!editable || !dirty || $("save").disabled) return;
    const name = $("name").value;
    const text = $("text").value;
    if (!safeName(name) || (selected && name !== selected.source)) {
      note("Dùng tên .txt hoặc .md tối đa 128 ký tự, không kèm đường dẫn.", true);
      return;
    }
    if (!validText(text)) {
      note("Nhập văn bản không trống, tối đa 256 KiB.", true);
      return;
    }
    await run(async current => {
      note("Đang lưu…");
      const result = await api("/save", { name, text, ...(selected && { version: selected.version }) }, true);
      if (!current()) return;
      display(name, text, result.version);
      note("Đã lưu. Chat có thể tra cứu nội dung mới.");
    });
    refresh();
  };
  $("reload").onclick = () => { if (selected) openFile(selected.source); };
  $("refresh").onclick = refresh;
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  window.addEventListener("beforeunload", event => { if (dirty) { event.preventDefault(); event.returnValue = ""; } });
  return { setContext, show, canLeave };
}
