(() => {
  'use strict';
  const panel = document.getElementById('live-schema-panel');
  if (!panel) return;

  const $ = name => panel.querySelector(`#ls-${name}`);
  const systems = { postgres: 'PostgreSQL', mysql: 'MySQL', sqlite: 'SQLite', clickhouse: 'ClickHouse' };
  const persona = document.getElementById('persona-select');
  const maxBytes = 256 * 1024;
  const dbName = item => [item.schema_name, item.name || item.table].filter(Boolean).join('.');
  let catalog, graph, selected, busy = false;
  let connectionAttempt = 0;
  const openChat = () => document.dispatchEvent(new CustomEvent('mcp-chat-open'));

  // Only the static shell uses HTML. Identifiers and filenames stay text nodes.
  function mount() {
    panel.innerHTML = `
      <div class="ls-wrap">
        <div class="ls-row ls-head">
          <h2>Chọn nguồn cho MCP</h2>
          <button type="button" class="btn" id="ls-chat">Về chat</button>
        </div>
        <section class="ls-card ls-db" id="ls-db-panel" aria-label="Kết nối DB"></section>
        <section class="ls-card ls-source" id="ls-ddl" aria-label="Nhập cấu trúc cơ sở dữ liệu">
          <div class="ls-row">
            <div><h3>Xem trước DDL</h3><p id="ls-source">Chọn mẫu hoặc nhập tệp .sql để xem bảng và khóa ngoại.</p></div>
            <div class="ls-actions">
              <button class="btn" type="button" id="ls-demo">Mẫu bán hàng</button>
              <button class="btn" type="button" id="ls-sample">Mẫu học vụ</button>
              <button class="btn" type="button" id="ls-toggle" aria-controls="ls-editor" aria-expanded="false">Nhập DDL (.sql)</button>
            </div>
          </div>
          <form id="ls-editor" hidden autocomplete="off">
            <div class="ls-row">
              <label>Tệp SQL · UTF-8, tối đa 256 KiB <input type="file" id="ls-file" accept=".sql"></label>
              <label>Hệ quản trị <select id="ls-dialect" class="ctrl-select"><option value="auto">Tự nhận diện</option></select></label>
            </div>
            <textarea id="ls-sql" spellcheck="false" aria-label="Nội dung DDL" placeholder="CREATE TABLE ..."></textarea>
            <div class="ls-row"><p>Chỉ gửi DDL tới máy chủ ứng dụng. Hãy bỏ dữ liệu bản ghi, mật khẩu và khóa truy cập trước khi gửi.</p>
              <button type="submit" class="btn btn-primary" id="ls-inspect">Đọc DDL</button></div>
          </form>
          <div id="ls-status" role="status" aria-live="polite"></div>
          <div id="ls-clarify" hidden><strong>Xác nhận hệ quản trị</strong><p id="ls-reason"></p><div id="ls-choices" class="ls-actions"></div></div>
          <div class="ls-row" id="ls-mcp" hidden>
            <p id="ls-mcp-hint"></p>
            <button type="button" class="btn btn-primary" id="ls-connect">Hỏi MCP về schema này</button>
          </div>
        </section>
        <div id="ls-totals" hidden></div>
        <div class="ls-workspace" id="ls-workspace" hidden>
          <section class="ls-card ls-explorer" aria-label="Danh sách bảng và khóa ngoại">
            <div class="ls-row"><h3>Bảng và đường JOIN</h3><span class="ls-badge" id="ls-count"></span></div>
            <input type="search" id="ls-filter" class="ctrl-input" placeholder="Tìm bảng hoặc cột…" aria-label="Tìm bảng hoặc cột">
            <div class="ls-browser">
              <div id="ls-list"></div>
              <div class="ls-table">
                <h4 id="ls-name" tabindex="-1"></h4>
                <p id="ls-keys"></p>
                <div class="ls-scroll"><table><thead><tr><th>Cột</th><th>Kiểu</th><th>Khóa</th><th>Cho NULL</th></tr></thead><tbody id="ls-cols"></tbody></table></div>
              </div>
            </div>
            <div class="ls-join">
              <label for="ls-target">Đường JOIN từ bảng đang chọn tới</label>
              <select class="ctrl-select" id="ls-target"></select>
              <div id="ls-route" aria-live="polite"></div>
              <p>Chỉ dùng khóa ngoại đã khai báo. Các cột trùng tên chưa đủ để xác định quan hệ.</p>
            </div>
          </section>
        </div>
      </div>`;
    for (const [value, label] of Object.entries(systems)) $('dialect').add(new Option(label, value));
    $('chat').onclick = openChat;
    $('toggle').onclick = () => edit($('editor').hidden);
    $('sample').onclick = () => loadSample('sample');
    $('demo').onclick = () => loadSample('demo');
    $('connect').onclick = connect;
    document.addEventListener('mcp-persona-ready', updateConnect);
    window.addEventListener('hashchange', () => { connectionAttempt++; });
    $('file').onchange = readFile;
    $('sql').oninput = () => {
      $('file').value = '';
      if (catalog && $('source').textContent === 'postgres_oltp_schema.sql') $('dialect').value = 'auto';
      invalidate('DDL đã nhập');
    };
    $('dialect').onchange = () => invalidate($('source').textContent);
    $('editor').onsubmit = event => { event.preventDefault(); run('status', 'Đang đọc DDL…', inspect); };
    $('filter').oninput = listTables;
    $('target').onchange = showRoute;
  }

  function el(tag, text, className) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function edit(open) {
    $('editor').hidden = !open;
    $('toggle').setAttribute('aria-expanded', String(open));
    $('toggle').textContent = open ? 'Ẩn ô nhập DDL' : 'Nhập DDL (.sql)';
  }

  function message(id, text, error = false) {
    $(id).classList.toggle('ls-error', error);
    $(id).textContent = text;
  }

  function invalidate(source) {
    connectionAttempt++;
    document.dispatchEvent(new CustomEvent('mcp-schema-invalid'));
    resetCatalog(source);
  }

  function resetCatalog(source) {
    catalog = graph = selected = null;
    $('source').textContent = source;
    for (const id of ['totals', 'clarify', 'workspace', 'mcp']) $(id).hidden = true;
    for (const id of ['list', 'cols', 'route', 'target', 'choices', 'keys', 'name', 'totals']) $(id).replaceChildren();
    message('status', '');
  }

  async function request(action, body) {
    const response = await fetch(`/api/live-schema/${action}`, {
      mode: 'same-origin', cache: 'no-store', redirect: 'error',
      signal: AbortSignal.timeout(30000),
      ...(body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      const detail = data?.detail;
      const text = typeof detail === 'string' ? detail : `Máy chủ không trả được kết quả (HTTP ${response.status}).`;
      throw Object.assign(new Error(text), { status: response.status });
    }
    return data;
  }

  // Keep the displayed catalog and connection tied to the inspected DDL.
  async function run(statusId, pending, operation) {
    if (busy) return;
    busy = true;
    panel.setAttribute('aria-busy', 'true');
    const controls = panel.querySelectorAll('#ls-ddl :is(input,select,textarea,button), #ls-db-form :is(input,select,button), #ls-db-demo, #ls-db-role');
    controls.forEach(control => { control.disabled = true; });
    message(statusId, pending);
    try {
      await operation();
      message(statusId, '');
    } catch (error) {
      message(statusId, error.name === 'TimeoutError' ? 'Máy chủ phản hồi quá lâu. Hãy thử lại.'
        : error instanceof TypeError ? 'Không nhận được phản hồi hợp lệ. Hãy kiểm tra máy chủ ứng dụng.' : error.message, true);
    } finally {
      busy = false;
      panel.setAttribute('aria-busy', 'false');
      controls.forEach(control => { control.disabled = false; });
      updateConnect();
    }
  }

  function updateConnect() {
    const available = catalog?.kind !== 'live' && catalog?.tables.length && !catalog.needs_dialect && $('sql').value.trim();
    $('db-demo').disabled = $('db-submit').disabled = busy || !persona.value;
    $('mcp').hidden = !available;
    $('connect').disabled = !available || busy || !persona.value;
    $('mcp-hint').textContent = persona.value
      ? `Vai trò · ${persona.selectedOptions[0].textContent}. Bạn có thể hỏi ngay về bảng, cột và liên kết.`
      : 'Đang tải vai trò cho MCP…';
  }

  function connect() {
    if (busy || panel.hidden || $('connect').disabled) return;
    const attempt = ++connectionAttempt;
    const role = persona.value;
    run('status', 'Đang kết nối MCP…', async () => {
      const result = await request('connect', { ...source(), persona: role });
      if (attempt !== connectionAttempt || panel.hidden || role !== persona.value) return;
      if (!result.schema_id?.trim() || (result.persona && result.persona !== role)) {
        throw new Error('Phiên schema không hợp lệ. Hãy kết nối lại với vai trò hiện tại.');
      }
      const sourceName = [$('source').textContent, systems[result.dialect]].filter(Boolean).join(' · ');
      document.dispatchEvent(new CustomEvent('mcp-schema-active', { detail: { ...result, sourceName, persona: role } }));
      openChat();
    });
  }

  function loadSample(action) {
    const label = action === 'demo' ? 'mẫu bán hàng' : 'mẫu học vụ';
    run('status', `Đang đọc ${label}…`, async () => {
      const sample = await request(action);
      invalidate(sample.filename || label);
      $('file').value = '';
      $('sql').value = sample.sql;
      $('dialect').value = sample.dialect;
      await inspect();
    });
  }

  function readFile() {
    const file = $('file').files[0];
    if (!file) return;
    run('status', 'Đang đọc tệp…', async () => {
      invalidate('Chưa đọc tệp');
      $('sql').value = '';
      $('dialect').value = 'auto';
      if (!/\.sql$/i.test(file.name) || file.size > maxBytes) throw new Error('Chọn tệp .sql tối đa 256 KiB.');
      try {
        $('sql').value = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
      } catch {
        throw new Error('Không đọc được tệp. Hãy lưu lại DDL ở dạng UTF-8.');
      }
      $('source').textContent = file.name;
    });
  }

  function source() {
    return { sql: $('sql').value, dialect: $('dialect').value };
  }

  async function inspect() {
    const input = source();
    invalidate($('source').textContent);
    if (!input.sql.trim()) throw new Error('Nhập DDL có khai báo CREATE TABLE.');
    if (new TextEncoder().encode(input.sql).length > maxBytes) throw new Error('DDL vượt quá 256 KiB. Hãy tách theo nhóm bảng.');
    displayCatalog(await request('inspect', input));
  }

  function displayCatalog(result) {
    const sameSource = result.kind === 'live' && catalog?.schema_id === result.schema_id;
    const previousTable = sameSource && selected && dbName(selected);
    const previousTarget = sameSource && $('target').value;
    if (!sameSource) resetCatalog($('source').textContent);
    catalog = result;
    const { tables, dialect, needs_dialect: unclear } = catalog;
    $('totals').replaceChildren(el('strong', systems[dialect] || (dialect === 'generic' ? 'Cấu trúc chung' : 'Chưa rõ hệ quản trị')),
      el('span', `${catalog.table_count} bảng`), el('span', `${catalog.column_count} cột`), el('span', `${catalog.fk_count} khóa ngoại`));
    $('totals').hidden = false;
    if (unclear || dialect === 'generic') {
      $('reason').textContent = catalog.reason || 'Cú pháp này dùng được ở nhiều hệ quản trị. Hãy chọn hệ đã xuất DDL.';
      for (const value of catalog.candidates) {
        const button = el('button', systems[value] || value, 'btn');
        button.type = 'button';
        button.onclick = () => { $('dialect').value = value; run('status', 'Đang đọc lại DDL…', inspect); };
        $('choices').append(button);
      }
      $('clarify').hidden = false;
    }
    edit(unclear && !catalog.candidates.length);
    $('workspace').hidden = !tables.length;
    if (!tables.length) {
      selected = graph = null;
      for (const id of ['list', 'cols', 'route', 'target', 'keys', 'name']) $(id).replaceChildren();
      return;
    }
    graph = buildGraph(tables);
    if (!sameSource) $('filter').value = '';
    const retained = tables.find(t => dbName(t) === previousTable);
    selectTable(retained || tables.find(table => table.name === 'stu_profiles') || tables.find(table => table.foreign_keys.length) || tables[0]);
    if (retained && tables.some(t => dbName(t) === previousTarget)) {
      $('target').value = previousTarget;
      showRoute();
    }
    const active = $('list').querySelector('[aria-pressed=true]');
    if (active) $('list').scrollTop = active.offsetTop - $('list').offsetTop;
  }

  function buildGraph(tables) {
    const edges = new Map(tables.map(table => [table, []]));
    for (const table of tables) {
      for (const key of table.foreign_keys) {
        const matches = tables.filter(t => t.name === key.table && (!key.schema_name || key.schema_name === t.schema_name));
        if (matches.length !== 1) continue;
        const parent = matches[0];
        const refs = key.references.length ? key.references : parent.primary_key;
        if (!refs.length || refs.length !== key.columns.length || !refs.every(ref => parent.columns.some(c => c.name === ref))) continue;
        const condition = refs.map((ref, i) => `${dbName(table)}.${key.columns[i]} = ${dbName(parent)}.${ref}`).join(' AND ');
        edges.get(table).push({ parent, condition });
      }
    }
    return edges;
  }

  function listTables() {
    const query = $('filter').value.trim().toLowerCase();
    const matches = catalog.tables.filter(table => dbName(table).toLowerCase().includes(query)
      || table.columns.some(column => column.name.toLowerCase().includes(query)));
    $('count').textContent = `${matches.length} / ${catalog.tables.length} bảng`;
    $('list').replaceChildren(...matches.map(table => {
      const button = el('button', dbName(table));
      button.type = 'button';
      button.setAttribute('aria-pressed', String(table === selected));
      button.onclick = () => { selectTable(table); $('name').focus({ preventScroll: true }); };
      return button;
    }));
    if (!matches.length) $('list').append(el('p', 'Không có kết quả.'));
  }

  function selectTable(table) {
    selected = table;
    listTables();
    $('name').textContent = dbName(table);
    $('keys').textContent = `${table.columns.length} cột · Khóa chính ${table.primary_key.join(', ') || 'chưa khai báo'} · ${table.foreign_keys.length} khóa ngoại`;
    $('cols').replaceChildren(...table.columns.map(column => {
      const row = document.createElement('tr');
      const keys = [];
      if (table.primary_key.includes(column.name)) keys.push('PK');
      if (table.foreign_keys.some(fk => fk.columns.includes(column.name))) keys.push('FK');
      if (table.unique_keys.some(key => key.includes(column.name))) keys.push('UQ');
      row.append(el('td', column.name), el('td', column.type), el('td', keys.join(' · ') || '—'), el('td', column.nullable ? 'Có' : 'Không'));
      return row;
    }));
    $('cols').closest('.ls-scroll').scrollTop = 0;
    const target = $('target');
    target.replaceChildren(...catalog.tables.filter(t => t !== table).map(t => new Option(dbName(t), dbName(t))));
    const first = graph.get(table).find(edge => edge.parent !== table);
    if (first) target.value = dbName(first.parent);
    target.disabled = !target.options.length;
    showRoute();
  }

  function showRoute() {
    const target = $('target').value;
    const route = $('route');
    route.replaceChildren();
    // Follow declared child-to-parent references only. Preserve alternative routes up to four hops.
    const queue = [{ table: selected, seen: [selected], steps: [] }];
    const routes = [];
    for (let i = 0; i < queue.length && routes.length < 4; i++) {
      const { table, seen, steps } = queue[i];
      for (const { parent, condition } of graph.get(table)) {
        if (seen.includes(parent)) continue;
        const path = [...steps, condition];
        if (dbName(parent) === target) routes.push(path);
        else if (path.length < 4 && queue.length < 1000) queue.push({ table: parent, seen: [...seen, parent], steps: path });
        if (routes.length === 4) break;
      }
    }
    if (!routes.length) route.append(el('p', 'Chưa thấy đường từ bảng con tới bảng cha qua tối đa 4 khóa ngoại.'));
    if (routes.length > 1) route.append(el('strong', 'Có nhiều đường nối. Hãy kiểm tra ý nghĩa của từng đường.'));
    routes.forEach((path, index) => {
      if (routes.length > 1) route.append(el('span', `Đường ${index + 1}`));
      for (const step of path) route.append(el('code', step));
    });
    if (routes.length === 4 || queue.length >= 1000) route.append(el('p', 'Đã giới hạn số đường minh họa.'));
  }

  mount();
  createLiveDatabase({ panel, persona, systems, request, run, resetCatalog, displayCatalog, openChat });
  updateConnect();
})();
