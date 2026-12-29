'use strict';

// Ví dụ cố định dùng chung cho sơ đồ và từng bước. Không gọi máy chủ.
const queryCases = (() => {
  const escape = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
  const code = value => `<pre>${escape(typeof value === 'string' ? value : JSON.stringify(value, null, 2))}</pre>`;
  const table = (headers, rows) => `<div class="table"><table><thead><tr>${headers.map(h => `<th scope="col">${escape(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(row => `<tr>${row.map(value => `<td>${escape(value)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  const step = (icon, short, nodes, title, description, label, exhibit, note) =>
    ({ icon, short, nodes, title, description, label, exhibit, note });
  const appeals = 'Thời hạn nộp đơn phúc khảo là 5 ngày làm việc kể từ ngày công bố điểm.';
  const returns = 'Thời hạn đổi trả là 7 ngày kể từ ngày nhận hàng.';
  const search = retail => step('file', 'Tra tài liệu', ['Chat', 'MCP', 'Chỉ mục'],
    'search_documents tìm đoạn có liên quan',
    `Công cụ tìm trong tài liệu mà tài khoản được đọc ở nguồn ${retail ? 'bán hàng' : 'học vụ'}. Mỗi đoạn kết quả có tên tệp và phiên bản để đối chiếu.`,
    retail ? 'doi-tra.md · Chính sách đổi trả hàng mẫu' : 'huong-dan.md · Hướng dẫn phúc khảo điểm mẫu',
    code(retail ? returns : appeals),
    'Cần giữ đúng mốc bắt đầu tính hạn. Nếu thiếu bằng chứng, hãy kiểm tra tên tệp, quyền và lần cập nhật gần nhất.');
  const selectTools = (topic, measure) => step('plan', 'Chọn công cụ', ['Câu hỏi', 'Mô hình', 'MCP'],
    'Một câu hỏi cần hai loại thông tin',
    'Khi dùng AI, mô hình có thể gọi <code>search_documents</code>, <code>query_data</code> hoặc cả hai. Trong ví dụ này, thời hạn nằm trong tài liệu và số liệu phải được tính từ bảng.',
    'Công cụ cần cho câu hỏi này', table(['Cần biết', 'Công cụ'], [[topic, 'search_documents'], [measure, 'query_data']]),
    'Khi không có API key, máy chủ nhận diện các mẫu câu hỗ trợ. Thứ tự gọi công cụ trong mô phỏng chỉ là ví dụ.');
  const school = {
    label: 'Học vụ · Số liệu và tài liệu', run: 'Học vụ · ClickHouse',
    question: 'Có bao nhiêu học sinh và thời hạn nộp đơn phúc khảo là bao lâu?',
    reference: 'Sĩ số hai lớp giả định · Thời hạn theo data/company_docs/school/huong-dan.md',
    steps: () => [
      step('chat', 'Gửi câu hỏi', ['Chat', 'Máy chủ', 'Học vụ'], 'Hỏi ngay trên nguồn học vụ',
        'Chọn vai trò, kiểm tra tên nguồn trong Chat rồi bấm <b>Gửi</b>. Học vụ là nguồn mặc định. Khi đổi nguồn, bạn vẫn hỏi trong cùng ô chat.',
        'Một lượt hỏi', table(['Thông tin', 'Phạm vi'], [['Số học sinh', 'Các dòng được phép đọc'], ['Thời hạn phúc khảo', 'Tài liệu học vụ']]),
        'Thử câu mẫu này không cần API key. Để tính số học sinh trên ứng dụng, dịch vụ ClickHouse phải hoạt động.'),
      selectTools('Hạn phúc khảo', 'Số học sinh'),
      search(false),
      step('db', 'Đếm học sinh', ['MCP', 'ClickHouse', 'Số học sinh'], 'query_data cộng sĩ số các lớp được xem',
        'Với câu mẫu cục bộ, máy chủ đọc sĩ số từ org_hierarchy theo quyền. Đếm các dòng điểm có thể bỏ sót học sinh chưa có điểm.',
        'Dữ liệu giả định sau khi lọc', code('active_student_count    30, 32\nsum(active_student_count) = 62'),
        'Sĩ số hai lớp này chỉ để minh họa phép cộng. Kết quả thực tế phụ thuộc vai trò và dữ liệu hiện tại.'),
      step('table', 'Xem kết quả', ['Số liệu', 'Tài liệu', 'Chat'], '62 học sinh trong ví dụ và 5 ngày làm việc để nộp đơn',
        'Số học sinh là tổng sĩ số được xem. Hạn nộp đơn tính từ ngày công bố điểm. Mở tệp được trích dẫn để xem nơi nộp đơn và các thông tin cần ghi.',
        'Đối chiếu từng ý', table(['Kết quả minh họa', 'Căn cứ'], [['62 học sinh', 'query_data'], ['5 ngày làm việc', 'huong-dan.md']]),
        'Số liệu có thể thay đổi khi đổi vai trò. Hãy kiểm tra phiên bản tài liệu trước khi áp dụng thời hạn.'),
    ],
  };
  const documents = {
    label: 'Học vụ · Cập nhật tài liệu', run: 'Học vụ · Tài liệu', live: '/#chat',
    question: 'Thời hạn nộp đơn phúc khảo là bao lâu?',
    reference: 'Bài tập với huong-dan.md · Mọi thay đổi trên sơ đồ đều là giả lập',
    steps: () => [
      step('file', 'Mở tài liệu', ['Học vụ', 'Tài liệu', 'Tệp mẫu'], 'Xem hướng dẫn theo nguồn đang chọn',
        'Ở nguồn học vụ, mở <b>Tài liệu</b> rồi tìm <code>huong-dan.md</code>. Trong bản demo cục bộ, vai trò <code>gd_minhtri</code> có thể lưu tệp văn bản dùng chung.',
        'huong-dan.md · Trích đoạn mẫu', code(appeals),
        'Bạn có thể làm bài tập với tệp có sẵn. Nếu thử tạo tệp, chỉ dùng nội dung mẫu được phép chia sẻ.'),
      step('db', 'Lập chỉ mục', ['Tệp đã lưu', 'Máy chủ', 'Chỉ mục'], 'Sau khi lưu, máy chủ tự cập nhật chỉ mục',
        'Khi thêm hoặc sửa tệp, máy chủ đọc văn bản và chia thành các đoạn để tìm kiếm. Trong thư mục nguồn, tệp thay đổi được quét lại tự động. Nội dung đã xóa sẽ rời chỉ mục sau khi đồng bộ.',
        'Những thông tin cần kiểm tra', table(['Mục', 'Ví dụ'], [['Nguồn', 'Học vụ'], ['Tên tệp', 'huong-dan.md'], ['Phiên bản', 'Theo nội dung đã lưu']]),
        'Nếu hai người cùng sửa một phiên bản, hãy mở bản mới nhất và đối chiếu thay đổi trước khi lưu lại.'),
      step('chat', 'Gửi câu hỏi', ['Chat', 'Mô hình', 'MCP'], 'Mô hình nhận ra câu hỏi về quy định',
        'Trở về Chat và hỏi hạn nộp đơn. Câu hỏi này chỉ cần tìm tài liệu. Mô hình có thể chọn <code>search_documents</code> mà không cần truy vấn bảng điểm.',
        'Cụm từ cần tìm', code('thời hạn nộp đơn phúc khảo'),
        'Tìm kiếm dựa vào từ khóa và cụm từ. Nếu chưa tìm thấy, thử lại bằng từ xuất hiện trong tệp.'),
      search(false),
      step('table', 'Kiểm tra nguồn', ['Tệp mẫu', 'Trích dẫn', 'Chat'], 'Nộp đơn trong 5 ngày làm việc',
        'Thời hạn bắt đầu từ ngày công bố điểm. Học sinh nộp đơn cho phòng giáo vụ, ghi rõ môn học và kỳ kiểm tra.',
        'Nguồn của câu trả lời', code('huong-dan.md\n' + appeals),
        'Hãy so sánh tên và phiên bản tệp với hướng dẫn học vụ đang áp dụng.'),
    ],
  };
  function salesSteps({ restricted }, mixed) {
    const role = restricted ? 'gv_thilan' : 'gd_minhtri';
    const totals = [['Hà Nội', '400.000']];
    if (!restricted) totals.push(['Đà Nẵng', '500.000']);
    const option = (id, name, description) => `<button class="lab-option" type="button" data-role="${id}" aria-pressed="${(id === 'one') === restricted}"><b>${name}</b><span>${description}</span></button>`;
    return [
      step('chat', 'Chọn nguồn', ['Chat', 'Máy chủ', 'SQLite'], 'Đổi sang mẫu bán hàng',
        'Trong Chat, mở <b>Chọn schema</b>, chọn <b>Mẫu bán hàng</b> và xác nhận dùng nguồn này. Kiểm tra nhãn nguồn trước khi gửi câu hỏi.',
        'Nguồn của phiên', table(['Nội dung', 'Nơi đọc'], [['Đơn hàng và chi nhánh', 'SQLite chỉ đọc'], ['Chính sách đổi trả', 'doi-tra.md']]),
        'Cùng một ô chat dùng cho cả câu hỏi về số liệu và tài liệu. Máy chủ kiểm tra nguồn, phiên và vai trò mỗi lượt.'),
      ...(mixed ? [selectTools('Hạn đổi trả', 'Doanh thu'), search(true)] : []),
      step('db', 'Tính doanh thu', ['Câu hỏi', 'MCP', 'SQLite'], 'query_data cộng giá trị đơn theo chi nhánh',
        'Cộng cột <code>orders.amount</code> rồi nhóm theo <code>branches.name</code>. Khi không lọc trạng thái, doanh thu mẫu bao gồm cả đơn đang giao.',
        'Đối số của query_data', code({ table: 'orders', metric: 'sum', column: 'amount', group_by: 'branches.name' }),
        'Bộ đọc SQLite kiểm tra tên bảng, cột, phép tính và quyền. Nếu chỉ cần doanh thu, mô hình có thể gọi riêng query_data.'),
      step('shield', 'So sánh quyền', ['Tài khoản', 'MCP', 'Phạm vi'], 'Thử đổi vai trò trong mô phỏng',
        'Máy chủ lọc cả đơn hàng và chi nhánh, sau đó nối bằng cặp mã doanh nghiệp và mã chi nhánh. Cùng mã chi nhánh có thể xuất hiện ở nhiều doanh nghiệp.',
        'Chọn vai trò rồi bấm Tiếp', option('all', 'gd_minhtri', 'Hà Nội và Đà Nẵng') + option('one', 'gv_thilan', 'Chỉ Hà Nội'),
        `Đang xem ví dụ của ${role}. Trên ứng dụng, hãy chọn lại nguồn nếu đổi vai trò.`),
      step('table', 'Xem kết quả', ['Công cụ', 'Máy chủ', 'Chat'], mixed ? 'Doanh thu theo quyền và hạn đổi trả 7 ngày' : 'Doanh thu theo quyền của tài khoản',
        'Hà Nội có hai đơn, 150.000 đ và 250.000 đ.' + (restricted ? ' Tài khoản này chỉ thấy Hà Nội.' : ' Đà Nẵng có hai đơn, 320.000 đ và 180.000 đ.') + (mixed ? ` Theo <code>doi-tra.md</code>, thời hạn đổi trả là 7 ngày kể từ ngày nhận hàng.` : ''),
        `Kết quả mẫu · ${role}`, table(['Chi nhánh', 'Doanh thu (đ)'], totals),
        mixed ? 'Tài liệu cho biết thời hạn. Số tiền được tính bằng query_data trên các đơn hàng trong phạm vi.' : `Thử hỏi “Có bao nhiêu đơn hàng?” với cùng vai trò. Kết quả mẫu là ${restricted ? 2 : 4} đơn.`),
    ];
  }
  const sales = {
    label: 'Bán hàng · Chỉ số liệu', run: 'Bán hàng · SQLite', live: '/#schema',
    question: 'Tổng doanh thu theo chi nhánh?',
    reference: 'Dữ liệu giả lập từ examples/mcp_schema · Đơn vị tính là đồng',
    steps: state => salesSteps(state, false),
  };
  const mixed = {
    ...sales, label: 'Bán hàng · Số liệu và tài liệu',
    question: 'Tổng doanh thu theo chi nhánh và thời hạn đổi trả là bao lâu?',
    reference: 'examples/mcp_schema và data/company_docs/retail/doi-tra.md · Dữ liệu mẫu',
    steps: state => salesSteps(state, true),
  };
  const offline = {
    label: 'DDL ClickHouse · Chưa kết nối', live: '/#schema', run: 'Chỉ có cấu trúc bảng',
    question: 'Bảng kho_sach có những cột nào?',
    reference: 'Ví dụ tự tạo · Nguồn chưa đăng ký với máy chủ',
    steps: () => [
      step('file', 'Đọc DDL', ['Tệp SQL', 'Máy chủ', 'Danh mục'], 'Đưa cấu trúc bảng cho MCP',
        'Mở <b>Chọn schema → Nhập DDL (.sql)</b>, dán ví dụ ClickHouse rồi bấm <b>Đọc DDL</b> và <b>Hỏi MCP về schema này</b>.',
        'DDL ví dụ', code('CREATE TABLE kho_sach (\n  ma UInt32,\n  tua_sach String\n) ENGINE = MergeTree ORDER BY ma'),
        'Chỉ gửi định nghĩa bảng. Máy chủ phân tích cấu trúc và không thực thi SQL trong tệp.'),
      step('plan', 'Tra cấu trúc', ['Chat', 'MCP', 'Danh mục'], 'describe_data tìm tên và kiểu cột',
        'Chưa có nguồn dữ liệu khớp với tệp này. Phiên chỉ cung cấp <code>describe_data</code>. Có thể hỏi cấu trúc mà không cần API key.',
        'Hai cột của kho_sach', table(['Cột', 'Kiểu'], [['ma', 'UInt32'], ['tua_sach', 'String']]),
        '<code>ORDER BY ma</code> là khóa sắp xếp. Giá trị của <code>ma</code> có thể lặp lại.'),
      step('shield', 'Kiểm tra giới hạn', ['Câu hỏi', 'MCP', 'Chat'], 'Có bao nhiêu sách trong kho?',
        'Phiên chỉ có cấu trúc nên chưa đếm được sách. Phiên này cũng không có kho tài liệu riêng. Máy chủ không tự chuyển sang tài liệu học vụ.',
        'Giới hạn của phiên', code({ kind: 'metadata', connected: false }),
        'Chọn <b>Về học vụ</b> để thử hỏi sĩ số và hạn phúc khảo. Muốn đọc số liệu từ kho sách, hãy kết nối trực tiếp bằng tài khoản ClickHouse chỉ đọc.'),
    ],
  };
  // Chỉ bản SDK độc lập phục vụ bài bán hàng và các liên kết #mixed tại /docs/.
  if (location.pathname.startsWith('/docs/')) return { chat: school, documents, schema: sales, mixed, offline };
  return { chat: school, documents, offline };
})();
