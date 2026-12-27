// Offline companion to examples/core_demo.py and examples/federated/test_flow.py.
// The browser runs parameterized SQLite queries. Login, tickets and failures are examples.
(() => {
  'use strict';
  const lab = document.getElementById('core-lab');
  const legacy = document.getElementById('legacy-lab');
  const school = lab.dataset.demo === 'school';
  // Only the standalone SDK demo serves these exercises below /docs/.
  // Chat uses the self-contained SQL and classroom exercises on the same pages.
  if (!location.pathname.startsWith('/docs/')) return;
  lab.hidden = false;
  legacy.hidden = true;

  const tenant = school ? '101' : 'retail-a';
  const question = school ? 'Số học sinh và số nhận xét theo lớp' : 'Doanh thu và phí vận chuyển theo khu vực';
  const scenarios = school ? [
    ['ok', 'Được xem lớp 6A, 6B và 6C'],
    ['login', 'Chưa đăng nhập'],
    ['empty', 'Chưa có quyền đọc'],
    ['tenant', 'Phiên thuộc trường 202'],
    ['expired', 'Vé hết hạn'],
    ['scope', 'Thiếu mã lớp bắt buộc'],
    ['join', 'JOIN khác phạm vi trường'],
    ['missing', 'Thiếu khóa lớp khi đọc dữ liệu'],
  ] : [
    ['ok', 'Quản lý · Đủ quyền hai nguồn'],
    ['cashier', 'Thu ngân · Chỉ có quyền bán hàng'],
    ['domain', 'Hai nguồn khác miền khu vực'],
    ['emptyRows', 'Không có dòng nào trong phạm vi'],
  ];
  const grants = school ? [
    {resource:'students', action:'read', scope:{homeroom_classroom_id:[1,2,3], classroom:['6A','6B','6C']}},
    {resource:'notes', action:'read', scope:{classroom_id:[1,2,3], classroom:['6A','6B','6C']}},
  ] : [
    {resource:'sales', action:'read', scope:{store_code:['HN','DN']}},
    {resource:'freight', action:'read', scope:{hub_id:[10,20]}},
  ];
  // Trim the fixtures to the columns used by these two reports.
  function seed(SQL) {
    const a = new SQL.Database();
    if (school) {
      a.run(`CREATE TABLE acad_classrooms(school_id INT,id INT,name TEXT,PRIMARY KEY(school_id,id));
        CREATE TABLE stu_profiles(school_id INT,id INT,homeroom_classroom_id INT);
        CREATE TABLE acad_weekly_notes(school_id INT,id INT,classroom_id INT);`);
      for (const [org,id,name,pupils,notes] of [
        [101,1,'6A',32,8], [101,2,'6B',29,5], [101,3,'6C',31,4],
        [101,4,'6D',23,9], [202,1,'6A',37,12],
      ]) {
        a.run('INSERT INTO acad_classrooms VALUES (?,?,?)',[org,id,name]);
        for (let n=0;n<pupils;n++) a.run('INSERT INTO stu_profiles VALUES (?,?,?)',[org,id*100+n,id]);
        for (let n=0;n<notes;n++) a.run('INSERT INTO acad_weekly_notes VALUES (?,?,?)',[org,id*100+n,id]);
      }
      return [a,a];
    }
    const b = new SQL.Database();
    a.run(`CREATE TABLE stores(org TEXT,code TEXT,zone TEXT,PRIMARY KEY(org,code));
      CREATE TABLE orders(org TEXT,store_code TEXT,amount INT);
      INSERT INTO stores VALUES ('retail-a','HN','Bắc'),('retail-a','DN','Trung'),
        ('retail-a','CT','Tây'),('retail-b','HN','Đông');
      INSERT INTO orders VALUES ('retail-a','HN',120000),('retail-a','HN',180000),
        ('retail-a','DN',90000),('retail-a','CT',850000),('retail-b','HN',930000);`);
    b.run(`CREATE TABLE hubs(org TEXT,id INT,zone TEXT,PRIMARY KEY(org,id));
      CREATE TABLE parcels(org TEXT,hub_id INT,fee INT);
      INSERT INTO hubs VALUES ('retail-a',10,'Bắc'),('retail-a',20,'Nam'),
        ('retail-a',30,'Tây'),('retail-b',10,'Đông');
      INSERT INTO parcels VALUES ('retail-a',10,22000),('retail-a',10,28000),
        ('retail-a',20,16000),('retail-a',30,710000),('retail-b',10,990000);`);
    return [a,b];
  }
  const resources = school ? [
    ['stu_profiles', 'homeroom_classroom_id', 'COUNT(DISTINCT f.id)'],
    ['acad_weekly_notes', 'classroom_id', 'COUNT(f.id)'],
  ] : [
    ['orders', 'store_code', 'SUM(f.amount)', 'stores', 'code'],
    ['parcels', 'hub_id', 'SUM(f.fee)', 'hubs', 'id'],
  ];
  // Identifiers come from the fixed fixture. Each list of grant values is bound separately.
  function read(db, index, grant) {
    const [table,key,metric,parent='acad_classrooms',ref='id'] = resources[index];
    const org = school ? 'school_id' : 'org';
    const field = school ? 'name' : 'zone';
    const values = {':tenant': school ? Number(tenant) : tenant};
    function bindList(name) {
      return grant.scope[name].map((value,i) => {
        const param = `:${name}${i}`;
        values[param] = value;
        return param;
      }).join(', ');
    }
    const byName = school ? `\n  AND (p.name IN (${bindList('classroom')}) OR p.id IS NULL)` : '';
    const typeCheck = alias => school ? ` AND typeof(${alias}.school_id) = 'integer'` : '';
    const sql = `SELECT p.${field}, ${metric}, MAX(p.${ref} IS NULL)
FROM ${table} AS f
LEFT JOIN ${parent} AS p
  ON f.${key} = p.${ref} AND f.${org} = p.${org}
  AND p.${org} = :tenant${typeCheck('p')}
WHERE f.${org} = :tenant${typeCheck('f')}
  AND f.${key} IN (${bindList(key)})${byName}
GROUP BY p.${field}`;
    const rows = db.exec(sql, values)[0]?.values ?? [];
    return {sql, values, rows, invalid:rows.some(row => row[2])};
  }

  function merge(results) {
    const grouped = new Map();
    results.forEach(({rows},index) => {
      for (const [key, value] of rows) {
        if (!grouped.has(key)) grouped.set(key,[null,null]);
        grouped.get(key)[index] = value;
      }
    });
    return Array.from(grouped.keys()).sort().map(key => [key,...grouped.get(key)]);
  }
  const showJson = value => JSON.stringify(value,null,2);
  const steps = school
    ? ['Cấu hình trường','Đăng nhập','Quyền từ backend','Kiểm tra vé','Đọc từng bảng','Ghép theo lớp']
    : ['Cấu hình hai nguồn','Đăng nhập','Quyền từ backend','Kiểm tra kế hoạch','Tính từng nguồn','Ghép theo khu vực'];
  function run(databases, test) {
    const stages = [];
    const add = (status, explanation, data='') => stages.push({status,explanation,data});
    const stop = (status, explanation, data) => {
      add(status,explanation,data);
      return {stages, blocked:true, title:status, message:explanation};
    };
    if (test === 'join') return stop('Dừng khi tạo cấu hình',
      'Bảng lớp dùng group_id của tập đoàn, còn hồ sơ dùng school_id của trường. Core chặn JOIN này trước khi chạy. Hãy xác nhận lại khóa ngoại và phạm vi tenant trên cả hai bảng.',
      'stu_profiles.school_id → org_schools.id\nacad_classrooms.group_id → org_groups.id');
    add(school ? 'school_id INT' : 'shop.sqlite + ops.sqlite', school
      ? 'Hai bảng dữ liệu và bảng lớp đều dùng school_id INT. Trong cấu hình và vé, tenant_id phải là chuỗi thập phân chuẩn “101”. Core chỉ chuyển thành số 101 khi gắn tham số SQL. “0101”, “+101” hay số JSON 101 đều sai ở đầu vào này.'
      : 'Mỗi nguồn có danh mục khu vực riêng. Cấu hình cho phép tra cứu từ đơn hàng sang cửa hàng và từ kiện hàng sang kho bằng khóa ngoại cùng doanh nghiệp.',
      school ? 'stu_profiles → acad_classrooms\nacad_weekly_notes → acad_classrooms\ntenant_id = "101" · tenant_type = "integer"'
        : 'shop · orders → stores · org + store_code\nops  · parcels → hubs · org + hub_id');
    if (test === 'login') return stop('401 · Cần đăng nhập',
      'Backend không tìm thấy phiên đã xác thực. Yêu cầu dừng trước khi lấy quyền hoặc ký vé.');
    add('Phiên hợp lệ', 'Ứng dụng xác thực người dùng và kiểm tra CSRF. Trình duyệt gửi câu hỏi qua POST /api/assistant/chat. Mã session_id xác định hội thoại. Máy chủ chạy thử dùng phiên mẫu, không yêu cầu tài khoản trường.',
      showJson({message:question,session_id:'demo',stream:false}));
    const access = structuredClone(grants);
    if (test === 'empty') return stop('403 · Không có grant',
      'resolve_access trả về danh sách grants rỗng. SDK từ chối ký vé, nên Core chưa nhận được yêu cầu.');
    if (test === 'tenant') return stop('403 · Sai tenant',
      'Backend xác định phiên thuộc trường 202. SDK được cấu hình cho trường 101 nên từ chối ký vé. Đổi nội dung câu hỏi không thay đổi trường.');
    if (test === 'scope') delete access[0].scope.homeroom_classroom_id;
    if (test === 'cashier') access.pop();
    if (test === 'emptyRows') {
      access[0].scope.store_code = ['ZZ'];
      access[1].scope.hub_id = [99];
    }
    add(`${access.length} quyền đọc`, 'Mỗi lượt, backend gọi resolve_access để lấy chủ thể, tenant_id và grants. Một grant có tài nguyên, thao tác read và phạm vi. SDK ký JWT bằng khóa riêng rồi gửi vé Bearer tới POST /v1/chat. Dưới đây là dữ liệu giả lập trước khi ký.',
      showJson({sub:test === 'cashier' ? 'cashier' : 'manager',tenant_id:tenant,grants:access}));
    if (test === 'expired') return stop('401 · Vé hết hạn',
      'Core xác minh chữ ký và hạn dùng. Vé đã hết 300 giây nên Core từ chối trước khi truy vấn.');
    if (test === 'scope') return stop('403 · Grant chưa đủ',
      'students bắt buộc giới hạn theo homeroom_classroom_id. Chỉ ghi tên lớp trong scope chưa đủ. Core từ chối toàn bộ vé.', showJson(access[0]));
    if (test === 'cashier') return stop('Thiếu quyền vận chuyển',
      'Vé hợp lệ cho sales nhưng thiếu grant freight. Core không trả bảng hay số liệu cho câu hỏi gồm cả hai chỉ tiêu. Thu ngân có thể hỏi riêng doanh thu.');
    if (test === 'domain') return stop('Không thể ghép khu vực',
      'Cùng tên zone nhưng khác miền dữ liệu. Cần duyệt cùng dimension_domains và kiểu khóa nhóm, rồi mới ghép kết quả.');
    add('RS256 · 300 giây', 'Core dùng khóa công khai theo kid để kiểm tra chữ ký, nơi cấp, bên nhận, thời hạn, tenant và từng grant. Kế hoạch chỉ dùng chiều nhóm đã duyệt và cùng kỳ. Core kiểm tra lại quyền trước mỗi lần đọc.',
      showJson(access.map(g=>({resource:g.resource,by:school?'classroom':'zone',when:'all',filters:{}}))));
    const results = [];
    // Roll back the fault before switching back to the normal case.
    if (test === 'missing') databases[0].run('SAVEPOINT lab');
    try {
      if (test === 'missing') databases[0].run('DELETE FROM acad_classrooms WHERE school_id = 101 AND id = 2');
      for (let index = 0; index < access.length; index++) {
        const result = read(databases[index], index, access[index]);
        if (result.invalid) return stop('409 · Khóa nối không hợp lệ',
          'Ví dụ tạm bỏ lớp 6B khỏi danh mục. Một dòng trong phạm vi không tìm thấy đúng một lớp. Core dừng báo cáo khi khóa liên kết thiếu hoặc trùng. Đây là mã lỗi nội bộ tại Core.', result.sql);
        results.push(result);
      }
    } finally {
      if (test === 'missing') databases[0].run('ROLLBACK TO lab; RELEASE lab');
    }
    add(school ? 'Đếm theo lớp' : 'Cộng theo khu vực', school
      ? 'Mỗi truy vấn lọc trường trên cả hai bảng rồi áp mã và tên lớp trong grant. Lớp 6D nằm ngoài quyền. Lớp 6A ở trường 202 bị loại dù trùng tên. Bộ mẫu chỉ chứa nhận xét tuần 20.'
      : 'Core lọc retail-a trên bảng dữ liệu và danh mục. Mỗi truy vấn chỉ đọc các mã cửa hàng hoặc kho trong grant đã chọn rồi cộng riêng theo khu vực.',
      results.map(({sql,values},i) => `${access[i].resource}\n${sql}\n${showJson(values)}`).join('\n\n'));
    const rows = merge(results);
    const explanation = !rows.length ? 'Cả hai nguồn đều trả danh sách rỗng. Core trả thông báo và để table bằng null.' : school
      ? 'Hai chỉ tiêu dùng chung miền classroom. Số học sinh đếm theo mã học sinh riêng biệt. Số nhận xét đếm theo từng lượt ghi nhận.'
      : 'Hai nguồn dùng chung miền region cho zone. Core ghép các tổng theo khu vực. Nếu nối trực tiếp từng đơn hàng với từng kiện hàng, hai đơn và hai kiện ở miền Bắc sẽ tạo bốn dòng và làm sai tổng.';
    add(rows.length ? `${rows.length} nhóm` : 'Không có nhóm',explanation);
    return {stages,rows,title:rows.length ? 'Kết quả trong phạm vi được cấp' : 'Chưa có dữ liệu phù hợp',
      message: rows.length ? '' : 'Ví dụ cấp quyền cho cửa hàng ZZ và kho 99. Không nguồn nào có dòng tương ứng. Chưa đủ dữ liệu để kết luận doanh thu hoặc phí bằng 0.'};
  }
  function table(rows) {
    if (!rows?.length) return '';
    const headers = school ? ['Lớp','Số học sinh','Nhận xét tuần 20'] : ['Khu vực','Doanh thu (đ)','Phí vận chuyển (đ)'];
    const cells = rows.map(([label,...values]) => `<tr><td>${label}</td>${values.map(value => value == null
      ? '<td class="lab-missing" aria-label="Không có dữ liệu">—</td>'
      : `<td>${value.toLocaleString('vi-VN')}</td>`).join('')}</tr>`);
    return `<table aria-label="${question}"><thead><tr>${headers.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead>
      <tbody>${cells.join('')}</tbody></table>${school ? '' : '<p class="lab-note">Dấu — nghĩa là nguồn này không có số liệu cho khu vực trong phạm vi được cấp. Giá trị bằng 0 vẫn hiển thị là 0.</p>'}`;
  }

  function mount(databases) {
    lab.innerHTML = `<div class="lab-card lab-top">
        <div><small>Mô phỏng Core 1.4.1 · ${school ? 'Trường 101' : 'Hai nguồn SQLite'}</small><h2>${question}</h2></div>
        <label>Thử tình huống<select id="core-case">${scenarios.map(([id,label])=>`<option value="${id}">${label}</option>`).join('')}</select></label>
      </div><div class="lab-layout">
        <div class="lab-card lab-steps" role="group" aria-label="Xem từng bước"></div>
        <div class="lab-card"><div id="core-output" role="status"></div><div class="lab-detail" aria-live="polite"></div></div>
      </div><p class="lab-note">Chọn một bước để xem chi tiết. SQLite chạy trên máy bạn với dữ liệu mẫu. Trang mô phỏng đăng nhập, ký vé và kiểm tra quyền. Trở về trang ứng dụng để gửi câu hỏi cho máy chủ cục bộ.</p>`;
    const menu = lab.querySelector('.lab-steps');
    const output = lab.querySelector('#core-output');
    const detail = lab.querySelector('.lab-detail');
    const select = lab.querySelector('#core-case');
    let result;
    function focusStage(index) {
      const {explanation,data} = result.stages[index];
      Array.from(menu.children).forEach((button,i) => button.setAttribute('aria-pressed',String(i === index)));
      detail.hidden = result.blocked && index === result.stages.length - 1 && !data;
      detail.innerHTML = `<h3>${index+1} · ${steps[index]}</h3>${explanation === result.message ? '' : `<p>${explanation}</p>`}`;
      if (data) {
        const pre = document.createElement('pre');
        pre.textContent = data;
        detail.append(pre);
        if (index === 4) detail.insertAdjacentHTML('beforeend','<p class="lab-note">SQL rút gọn cho dữ liệu mẫu có khóa chính. Core thực tế còn kiểm tra khóa liên kết bị trùng.</p>');
      }
    }
    function update() {
      result = run(databases, select.value);
      const current = result.stages.length - 1;
      menu.innerHTML = steps.map((label,i) => `<button type="button" ${i>current?'disabled':''} class="${result.blocked && i===current ? 'lab-denied' : ''}">
        <span class="lab-index">${i+1}</span><span>${label}<em>${result.stages[i]?.status ?? 'Chưa chạy'}</em></span></button>`).join('');
      output.innerHTML = `<div class="lab-lead ${result.blocked?'lab-denied':''}"><strong>${result.title}</strong>${result.message?`<p>${result.message}</p>`:''}</div>${table(result.rows)}`;
      focusStage(current);
    }
    menu.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (button && !button.disabled) focusStage(Array.from(menu.children).indexOf(button));
    });
    select.addEventListener('change',update);
    update();
  }
  lab.textContent = 'Đang chuẩn bị dữ liệu mẫu…';
  initSqlJs().then(SQL => mount(seed(SQL))).catch(error => {
    lab.textContent = 'Không thể mở dữ liệu SQLite. Hãy tải lại trang hoặc dùng bản chạy thử Core.';
    console.error(error);
  });
})();
