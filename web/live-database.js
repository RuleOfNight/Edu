'use strict';
// A tab can resume only the same role and opaque id. The server also checks its HttpOnly cookie.
function getLiveBinding() {
  try {
    const item = JSON.parse(sessionStorage.getItem('mcp.live'));
    if (typeof item?.persona === 'string' && item.persona && /^[A-Za-z0-9_-]{32}$/.test(item.schema_id)) {
      return { persona: item.persona, schema_id: item.schema_id };
    }
  } catch { /* Storage may be disabled. */ }
  return null;
}

function storeLiveBinding(binding) {
  try {
    if (binding) sessionStorage.setItem('mcp.live', JSON.stringify({ persona: binding.persona, schema_id: binding.schema_id }));
    else sessionStorage.removeItem('mcp.live');
  } catch { /* Keep in-memory operation available. */ }
}

// The database form sends credentials once to the same-origin connection endpoint.
// Only an opaque binding and public catalog metadata are shared with the chat.
function createLiveDatabase({ panel, persona, systems, request, run, resetCatalog, displayCatalog, openChat }) {
  const $ = name => panel.querySelector(`#ls-db-${name}`);
  const chatDisconnect = document.getElementById('chat-disconnect');
  const ddl = document.getElementById('ls-ddl');
  const announce = (name, detail) => document.dispatchEvent(new CustomEvent(name, { detail }));
  const emptyPreview = 'Chọn mẫu hoặc nhập tệp .sql để xem bảng và khóa ngoại.';
  let active = null, attempt = 0, timer;

  $('panel').innerHTML = `
    <div class="ls-row">
      <div><h3>Kết nối DB</h3><p id="ls-db-hint">MCP tự đọc bảng, cột và khóa ngoại theo quyền của tài khoản DB.</p></div>
      <div class="ls-actions">
        <label class="ls-role">Vai trò chat <select class="ctrl-select" id="ls-db-role"></select></label>
        <button class="btn" type="button" id="ls-db-demo">Thử DB mẫu</button>
      </div>
    </div>
    <form id="ls-db-form" autocomplete="off" method="post" spellcheck="false">
      <div class="ls-fields">
        <label>Hệ quản trị<select class="ctrl-select" id="ls-db-dialect"></select></label>
        <label data-remote>Máy chủ<input class="ctrl-input" id="ls-db-host" required maxlength="253" placeholder="127.0.0.1" autocapitalize="none"></label>
        <label data-remote>Cổng<input class="ctrl-input" id="ls-db-port" type="number" min="1" max="65535" inputmode="numeric"></label>
        <label><span id="ls-db-name">Tên cơ sở dữ liệu</span><input class="ctrl-input" id="ls-db-database" maxlength="256" autocapitalize="none" required></label>
        <label data-remote>Tài khoản DB<input class="ctrl-input" id="ls-db-user" maxlength="256" autocomplete="off" autocapitalize="none" required></label>
        <label data-remote>Mật khẩu<input class="ctrl-input" type="password" id="ls-db-password" maxlength="4096" autocomplete="new-password"></label>
      </div>
      <div class="ls-row ls-submit">
        <p id="ls-db-policy"></p>
        <div class="ls-actions">
          <label data-remote class="ls-tls"><input id="ls-db-tls" type="checkbox" checked> TLS</label>
          <button class="btn btn-primary" type="submit" id="ls-db-submit">Kết nối</button>
        </div>
      </div>
    </form>
    <div id="ls-db-active" class="ls-row" hidden>
      <div><strong id="ls-db-label"></strong><p id="ls-db-sync"></p></div>
      <div class="ls-actions">
        <button class="btn" id="ls-db-refresh" type="button">Làm mới</button>
        <button class="btn" id="ls-db-disconnect" type="button">Ngắt kết nối</button>
      </div>
    </div>
    <div id="ls-db-status" role="status" aria-live="polite"></div>`;

  for (const [value, label] of Object.entries(systems)) $('dialect').add(new Option(label, value));
  function configure() {
    const dialect = $('dialect').value;
    const sqlite = dialect === 'sqlite';
    for (const field of $('form').querySelectorAll('[data-remote]')) field.hidden = sqlite;
    $('host').required = $('user').required = !sqlite;
    $('port').value = '';
    $('port').placeholder = { postgres: '5432', mysql: '3306', clickhouse: $('tls').checked ? '8443' : '8123' }[dialect] || '';
    $('name').textContent = sqlite ? 'Tên tệp SQLite' : 'Tên cơ sở dữ liệu';
    $('database').placeholder = sqlite ? 'banhang.db' : 'banhang';
    $('policy').textContent = sqlite
      ? 'Nhập tên tệp .db, .sqlite hoặc .sqlite3 trong data/mcp_sources trên máy chủ (hoặc MCP_SQLITE_DIR). Chỉ nhập tên tệp, bỏ đường dẫn.'
      : 'Dùng tài khoản chỉ đọc. Máy chủ cho phép địa chỉ loopback hoặc máy trong MCP_DB_ALLOWED_HOSTS. Mật khẩu chỉ gửi tới máy chủ ứng dụng.';
  }

  function clearCredentials() {
    $('password').value = $('user').value = '';
  }

  function connectionForm() {
    const dialect = $('dialect').value;
    const database = $('database').value.trim();
    if (dialect === 'sqlite') return { dialect, database };
    return {
      dialect, database, host: $('host').value.trim(), user: $('user').value.trim(),
      password: $('password').value, tls: $('tls').checked,
      ...($('port').value && { port: $('port').valueAsNumber }),
    };
  }

  function syncRole() {
    $('role').replaceChildren(...Array.from(persona.options, item => new Option(item.text, item.value)));
    $('role').value = persona.value;
  }
  function showState(connected) {
    $('form').hidden = $('demo').hidden = ddl.hidden = connected;
    $('active').hidden = !connected;
    $('hint').textContent = connected ? 'Tự cập nhật bảng, cột và khóa ngoại theo quyền đọc hiện tại.'
      : 'MCP tự đọc bảng, cột và khóa ngoại theo quyền của tài khoản DB.';
    $('label').textContent = $('sync').textContent = $('status').textContent = '';
    $('refresh').disabled = $('disconnect').disabled = chatDisconnect.disabled = false;
  }
  function invalidate(issue) {
    if (!active.revision && $('status').textContent === issue) return;
    resetCatalog(emptyPreview);
    $('status').classList.add('ls-error');
    $('status').textContent = issue;
    $('sync').textContent = '';
    active.revision = null;
    announce('mcp-live-update', { ...active.binding, issue });
  }
  function verify(data, role, id) {
    if (!data.schema_id || (id && data.schema_id !== id) || data.persona !== role
        || data.kind !== 'live' || data.connected !== true || !data.revision || !Array.isArray(data.tables)) {
      throw new Error('Không xác minh được nguồn dữ liệu. Hãy kết nối lại.');
    }
  }
  function render(data, first = false) {
    const changed = active.revision !== data.revision;
    if (changed) {
      displayCatalog(data);
      active.revision = data.revision;
      const label = [systems[data.dialect], data.source_label].filter(Boolean).join(' · ');
      $('label').textContent = label;
      announce(first ? 'mcp-schema-active' : 'mcp-live-update', { ...data, source_label: label });
    }
    $('status').textContent = '';
    $('sync').textContent = `${changed ? 'Đã cập nhật' : 'Đã kiểm tra'} lúc ${new Date().toLocaleTimeString('vi-VN')}`;
  }
  function detach() {
    attempt++;
    clearInterval(timer);
    const old = active;
    storeLiveBinding(null);
    active = null;
    clearCredentials();
    showState(false);
    resetCatalog(emptyPreview);
    return old.binding;
  }
  async function disconnect() {
    if (!active || active.closing) return;
    const current = active;
    current.closing = true;
    $('refresh').disabled = $('disconnect').disabled = chatDisconnect.disabled = true;
    invalidate('Đang ngắt kết nối DB…');
    try {
      await request('disconnect', current.binding);
    } catch (error) {
      if (active !== current) return;
      if (error.status !== 404) {
        current.closing = false;
        $('refresh').disabled = $('disconnect').disabled = chatDisconnect.disabled = false;
        invalidate('Chưa ngắt được DB. Hãy thử ngắt kết nối lại.');
        return;
      }
    }
    if (active !== current) return;
    announce('mcp-live-closed', detach());
    $('status').classList.remove('ls-error');
    $('status').textContent = 'Đã ngắt kết nối DB.';
  }

  async function refresh(event) {
    const current = active;
    if (!current || current.closing || current.binding.persona !== persona.value || currentPageHidden()) return;
    if (current.checking) {
      if (event?.type === 'mcp-live-check') current.repeat = true;
      return;
    }
    current.checking = $('refresh').disabled = true;
    try {
      const data = await request('connection?' + new URLSearchParams(current.binding));
      if (active !== current || current.closing) return;
      verify(data, current.binding.persona, current.binding.schema_id);
      render(data);
    } catch (error) {
      if (active !== current || current.closing) return;
      if (error.status === 404 || error.status === 403) {
        announce('mcp-live-closed', { ...detach(), issue: 'Phiên DB đã hết hạn hoặc bị thay thế. Hãy kết nối lại.' });
        $('status').textContent = 'Phiên DB đã hết hạn hoặc bị thay thế. Hãy kết nối lại.';
        $('status').classList.add('ls-error');
      } else {
        invalidate('Không kiểm tra được quyền đọc DB. Đang thử lại.');
      }
    } finally {
      current.checking = false;
      if (active === current && !current.closing) {
        $('refresh').disabled = false;
        if (current.repeat) {
          current.repeat = false;
          refresh();
        }
      }
    }
  }

  function begin(binding) {
    active = { binding };
    storeLiveBinding(binding);
    showState(true);
    timer = setInterval(() => {
      if (!currentPageHidden() && !active?.checking) refresh();
    }, 10000);
  }

  function currentPageHidden() {
    return document.hidden || document.getElementById('simulation-panel').hidden === false;
  }

  function connect(spec) {
    const role = persona.value;
    clearCredentials();
    if (!role || active || panel.hidden) return;
    const ticket = ++attempt;
    run('db-status', 'Đang đọc cấu trúc và kiểm tra quyền…', async () => {
      const pending = request('database', { ...spec, persona: role });
      spec = null;
      const result = await pending;
      verify(result, role);
      if (ticket !== attempt || role !== persona.value || panel.hidden) {
        await request('disconnect', { persona: role, schema_id: result.schema_id }).catch(() => {});
        return;
      }
      begin({ persona: role, schema_id: result.schema_id });
      $('form').reset();
      configure();
      render(result, true);
      openChat();
    });
  }

  $('role').onchange = () => {
    persona.value = $('role').value;
    persona.dispatchEvent(new Event('change'));
    syncRole();
  };
  $('dialect').onchange = () => { clearCredentials(); $('database').value = ''; configure(); };
  $('tls').onchange = () => {
    if ($('dialect').value === 'clickhouse') $('port').placeholder = $('tls').checked ? '8443' : '8123';
  };
  $('form').onsubmit = event => { event.preventDefault(); connect(connectionForm()); };
  $('demo').onclick = () => connect({ dialect: 'demo' });
  $('refresh').onclick = refresh;
  $('disconnect').onclick = chatDisconnect.onclick = disconnect;
  document.addEventListener('mcp-persona-ready', () => {
    attempt++;
    clearCredentials();
    syncRole();
    if (active && active.binding.persona !== persona.value) request('disconnect', detach()).catch(() => {});
    else if (active) refresh();
  });
  document.addEventListener('mcp-schema-open', refresh);
  document.addEventListener('mcp-live-check', refresh);
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('hashchange', () => {
    if (panel.hidden) { attempt++; clearCredentials(); }
    if (location.hash === '#chat' && active && !active.revision) refresh();
  });
  window.addEventListener('pagehide', clearCredentials);
  syncRole();
  configure();
  const saved = getLiveBinding();
  if (saved) {
    begin(saved);
    refresh();
  }
}
