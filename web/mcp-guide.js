// Documentation for the demo. The server still supplies the actual tool schemas.
function renderMcpGuide(tools, esc) {
  const guides = {
    get_my_scope: [
      'Tôi được xem những gì?', 'Kiểm tra quyền theo trường, năm học, lớp, môn và loại dữ liệu.',
      'Backend thường gửi sẵn bản tóm tắt quyền cho AI. Khi thiếu chi tiết, AI gửi {}. Máy chủ xác minh JWT, ghép mã trường với tài khoản tại trường đó và tra các dòng quyền còn hiệu lực theo tài khoản SSO và năm học. Nếu không có quyền hợp lệ, máy chủ dừng và trả lỗi 403.',
      'Không cần tham số. Kết quả gồm cây tổ chức, các nhánh quyền và năm học. Mỗi nhánh giữ nguyên quan hệ giữa lớp, môn và loại dữ liệu.',
      {}, 'Máy chủ nạp quyền một lần trong phiên và kiểm tra phiên bản trước khi dùng lại. ClickHouse áp dụng RLS khi đọc dữ liệu.'
    ],
    describe_data: [
      'Tôi được xem những nguồn nào?', 'Xem danh mục theo quyền, cấu trúc bảng và quy ước nghiệp vụ.',
      'Gửi {} để xem tóm tắt tất cả nguồn được phép đọc. AI tự chọn bảng theo câu hỏi. Máy chủ kiểm tra SQL và ClickHouse áp dụng RLS khi đọc dữ liệu.',
      'Dùng tables để xem mô tả cột, kiểu dữ liệu và đơn vị của từng bảng. Khi chọn nhiều bảng, bạn còn có thể xem gợi ý khóa nối. Dùng definitions để tra quy ước theo tên, ví dụ distinct_students.',
      {tables:['org_hierarchy','subject_scores']}, 'Sĩ số đang theo học gồm cả học sinh chưa có điểm. Xem active_student_count trong org_hierarchy để biết sĩ số. Muốn đếm học sinh đã có điểm, cần kiểm tra điểm thực tế trong subject_scores vì bảng này có thể có dòng tạo sẵn.'
    ],
    find_entities: [
      '“10A2” là lớp nào?', 'Tìm mã chính xác của trường, chương trình, lớp, nhóm học, môn hoặc học sinh.',
      'ClickHouse tìm gần đúng, xếp hạng theo độ khớp rồi thu hẹp theo trường và lớp. Kết quả có tên chuẩn, mã và thông tin phân biệt. Nếu nhiều em trùng tên, cần hỏi lại lớp hoặc mã trước khi lấy điểm.',
      'Dùng keyword cho một từ khóa hoặc queries cho nhiều cụm. Công cụ xét tối đa 3 cụm khác nhau. Chọn loại bằng entity_type. Lọc thêm bằng school_id, edu_level_code, program_id, grade_level_num hoặc classroom_id.',
      {keyword:'10A2',entity_type:'classroom',school_id:101}, 'Ở cơ sở Cầu Giấy, 10A2 có classroom_id là 10102. Dùng mã này để tránh nhầm với lớp cùng tên ở trường khác. Tìm thấy tên lớp chưa có nghĩa là được xem mọi môn.'
    ],
    query_data: [
      'Số liệu thực tế là bao nhiêu?', 'Đọc, lọc, nối bảng và tính toán trên các nguồn được cấp quyền.',
      'Máy chủ phân tích SQL, kiểm tra bảng và cột, áp giới hạn quyền cho từng nguồn rồi mới chạy trên ClickHouse. Kết quả có tên cột, số dòng, dữ liệu và thông báo về phạm vi. Kết quả rỗng có thể do bộ lọc hoặc quyền, chưa đủ để kết luận không có dữ liệu.',
      'sql bắt buộc. Dùng SELECT, WITH hoặc JOIN và ghi rõ cột. Không dùng SELECT *, sửa hay xóa dữ liệu. explanation mô tả thao tác. column_labels đặt tiêu đề cột. preview_rows giới hạn số dòng AI đọc trước. Đặt 0 vẫn cho phép chọn bảng để hiển thị.',
      {explanation:'Đếm học sinh theo môn ở lớp 10A2, học kỳ 1.',sql:'SELECT subject_name, countDistinct(student_id) AS student_count FROM subject_scores WHERE classroom_id = 10102 AND term_id = 1 GROUP BY subject_name',column_labels:{subject_name:'Môn',student_count:'Số học sinh'}}, 'Kết quả phụ thuộc vào quyền theo lớp và môn trong bảng permission.'
    ],
    search_documents: [
      'Tài liệu nội bộ ghi gì?', 'Tìm nội dung liên quan trong tài liệu đang được phép đọc.',
      'Máy chủ xác định phạm vi theo tài khoản và nguồn dữ liệu. Khi tệp thay đổi, lần tra cứu tiếp theo sử dụng nội dung đã đồng bộ. Chat có thể kết hợp đoạn trích với kết quả truy vấn dữ liệu.',
      'Nhập từ khóa hoặc câu hỏi trong query, tối đa 512 ký tự.',
      {query:'thời hạn nộp đơn phúc khảo'}, 'Đối chiếu đoạn trích với tên tệp và phiên bản trong tab Tài liệu.'
    ],
    search_knowledge_rag: [
      'Văn bản nào làm căn cứ?', 'Tìm đoạn quy chế, hướng dẫn hoặc biên bản mà tài khoản được đọc.',
      'Sau khi lọc quyền, ClickHouse kết hợp tìm theo từ khóa và độ tương đồng nội dung. Với cùng chủ đề, demo ưu tiên cấp cụ thể hơn rồi đến phiên bản mới hơn. Sáu tầng gồm Bộ GD&ĐT, tập đoàn, cơ sở, cấp học, hệ đào tạo và biên bản lớp hoặc hồ sơ học sinh.',
      'query bắt buộc. Có thể chọn trường, cấp học và chương trình bằng target_school_id, target_edu_level và target_program_id. Mặc định include_overridden là true để đối chiếu cả các đoạn bị thay thế. Đặt false để chỉ lấy quy tắc được hệ thống ưu tiên.',
      {query:'học bổng danh dự',target_school_id:101,target_edu_level:'THPT',include_overridden:false}, 'Đọc tên tài liệu, đề mục, nội dung và override_status. EFFECTIVE_ACTIVE_RULE đánh dấu đoạn được demo ưu tiên. Hãy kiểm tra đối tượng áp dụng trước khi dùng quy chế để xét từng em.'
    ]
  };
  const grid = document.getElementById('tools-spec-grid');
  const specs = new Map(tools.map(tool => [tool.name, tool]));
  grid.innerHTML = Object.entries(guides).filter(([name]) => specs.has(name)).map(([name, [title, purpose, flow, params, args, example]]) => {
    const spec = specs.get(name);
    const option = document.querySelector(`#lab-tool-select option[value="${name}"]`);
    if (option) option.textContent = `${name} · ${title}`;
    return `<details class="mcp-guide">
      <summary><strong>${esc(title)}</strong> <code>${esc(name)}</code><span>${esc(purpose)}</span></summary>
      <div><h4>Cách hoạt động</h4><p>${esc(flow)}</p>
      <h4>Tham số đầu vào</h4><p>${esc(params)}</p>
      <h4>Ví dụ cho tài khoản đang chọn</h4><pre class="mini-output">${esc(JSON.stringify(args,null,2))}</pre>
      <p>${esc(example)}</p><button type="button" class="btn btn-primary btn-sm" data-example="${name}">Nạp ví dụ vào ô chạy thử</button>
      <details><summary>Xem cấu trúc JSON gốc</summary><pre class="mini-output">${esc(JSON.stringify(spec.inputSchema,null,2))}</pre></details></div></details>`;
  }).join('');
  grid.onclick = event => {
    const name = event.target.closest('[data-example]')?.dataset.example;
    if (name) loadMcpExample(name, guides[name][4]);
  };
}
function loadMcpExample(name, args) {
  const field = document.getElementById('lab-tool-args');
  document.getElementById('lab-tool-select').value = name;
  field.value = JSON.stringify(args, null, 2);
  document.getElementById('lab-tool-output').textContent = 'Đã nạp ví dụ. Kiểm tra vai trò đang chọn rồi nhấn Chạy MCP Tool.';
  document.getElementById('rls-result').hidden = true;
  field.focus({preventScroll:true});
  document.querySelector('.tool-runner').scrollIntoView({block:'start'});
}
function renderBusinessGuide(biz, esc) {
  const grid = document.getElementById('biz-defs-grid');
  grid.innerHTML = Object.entries(biz).map(([name, rule]) => `<article class="biz-card">
    <h4>${esc(rule.label)}</h4><p>${esc(rule.formula)}${rule.provisional ? " <b>Ngưỡng tạm, chờ nhà trường chốt.</b>" : ""}</p>
    <details><summary>Xem công thức và bảng áp dụng</summary><code>${esc(name)}</code>
    <p>${esc(rule.tables.join(', '))}</p><pre class="mini-output">${esc(rule.sql_rule)}</pre></details>
    <button type="button" class="btn btn-sm" data-rule="${esc(name)}">Nạp ví dụ tra quy ước</button></article>`).join('');
  grid.onclick = event => {
    const name = event.target.closest('[data-rule]')?.dataset.rule;
    if (name) loadMcpExample('describe_data', {definitions:[name]});
  };
}
