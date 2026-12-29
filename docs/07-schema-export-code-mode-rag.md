# Hỏi số liệu và tra tài liệu trong Chat MCP

## Dùng ClickHouse trong bản demo

Chạy `python run_demo.py` rồi mở **Chat**. Demo chỉ kết nối ClickHouse. Chọn vai trò và kiểm tra tên nguồn trên ô chat trước khi gửi câu hỏi.

| Bạn muốn làm gì? | Thao tác | Có thể hỏi gì? |
|---|---|---|
| Thử dữ liệu học vụ | Giữ nguồn mặc định **Học vụ · ClickHouse** hoặc mở **Chọn schema → Mẫu học vụ → Hỏi MCP về schema này**. | Hỏi số liệu theo quyền và tra tài liệu học vụ. [Tệp DDL mẫu](../clickhouse/school_sample.sql) mô tả các bảng. Số liệu đến từ dịch vụ ClickHouse đang chạy. |
| Xem cấu trúc riêng | Mở **Chọn schema → Nhập DDL (.sql)**, dán DDL ClickHouse rồi bấm **Đọc DDL → Hỏi MCP về schema này**. | Chỉ tra bảng và cột bằng `describe_data`. Tệp riêng không cấp quyền đọc bản ghi hoặc tài liệu. |
| Hỏi trực tiếp dữ liệu riêng | Mở **Chọn schema → Kết nối ClickHouse**, chọn **Vai trò chat** rồi điền thông tin kết nối và bấm **Kết nối**. | Hỏi về cấu trúc và tính số liệu trong từng bảng mà tài khoản ClickHouse được đọc. Phiên này không có tài liệu học vụ. |

**Thử với học vụ.** Hỏi “Thời hạn nộp đơn phúc khảo là bao lâu?”. `search_documents` tìm [hướng dẫn mẫu](../examples/mcp_schema/company_docs/school/huong-dan.md) và trả **5 ngày làm việc kể từ ngày công bố điểm**. Khi dịch vụ ClickHouse hoạt động, hỏi “Có bao nhiêu học sinh và thời hạn nộp đơn phúc khảo là bao lâu?”. `query_data` cộng sĩ số các lớp được phép xem trong năm học hiện tại. Cả hai ví dụ đều có thể thử không cần API key.

**Thử với DDL riêng.** Dán `CREATE TABLE kho_sach (ma UInt32, tua_sach String) ENGINE = MergeTree ORDER BY ma` rồi hỏi “Bảng kho_sach có những cột nào?”. Máy chủ chỉ phân tích cấu trúc. Hãy bỏ dữ liệu bản ghi và bí mật trước khi gửi. Bấm **Về học vụ** để quay lại nguồn mặc định.

**Kết nối trực tiếp.** Trên máy chạy demo, nhập địa chỉ máy chủ, cổng, tên cơ sở dữ liệu, tài khoản **chỉ đọc** và mật khẩu. Máy chủ ClickHouse phải ở địa chỉ loopback hoặc thuộc `MCP_DB_ALLOWED_HOSTS`. Kiểm tra tùy chọn TLS theo cấu hình máy chủ. Cổng mặc định là `8443` khi bật TLS và `8123` khi tắt. Giới hạn dữ liệu ngay trên tài khoản ClickHouse vì vai trò chat chỉ gắn với phiên, không tự lọc dòng theo trường hoặc khách hàng trong cơ sở dữ liệu riêng.

Khi Chat hiện tên nguồn, chọn câu hỏi gợi ý hoặc hỏi “Có bao nhiêu dòng trong kho_sach?” nếu bảng đó tồn tại và được cấp quyền. Bấm **Xem schema** để tra cột, **Làm mới** để kiểm tra ngay. Máy chủ kiểm tra danh mục khi kết nối và khi hỏi. Giao diện kiểm tra mỗi 10 giây khi Chat hoặc Schema đang hiển thị. Nếu cấu trúc hoặc quyền vừa thay đổi, gửi lại câu hỏi. Khi xong, bấm **Ngắt kết nối** rồi chọn **Về học vụ**.

**Cách chọn công cụ.** Khi có API key và đã bấm **Dùng khóa**, mô hình tự chọn công cụ theo câu hỏi và quyền của nguồn. Một câu hỏi có thể cần cả `search_documents` và `query_data`. Mô hình cũng có thể tra cấu trúc bằng `describe_data` hoặc hỏi lại nếu thiếu thông tin. Nhà cung cấp có thể nhận câu hỏi, phần danh mục liên quan, đoạn trích và kết quả công cụ, đồng thời có thể tính phí. Khi không dùng khóa, [bộ xử lý cục bộ](../backend/local_chat.py) nhận diện các mẫu câu đơn giản trên máy chủ ứng dụng. Với điều kiện lọc hay phép tính chưa hỗ trợ, ứng dụng có thể đề nghị dùng mô hình.

Thử [luồng học vụ](luong-truy-van.html#chat), [thay đổi tài liệu](luong-truy-van.html#documents) hoặc [đọc DDL ClickHouse](luong-truy-van.html#offline) ngoại tuyến. Số học sinh trong mô phỏng là giả định để minh họa phép cộng.

## Thêm và cập nhật tài liệu

1. Trên bản demo cục bộ, chọn `gd_minhtri` và kiểm tra đúng nguồn. Mở **Tài liệu → Tạo tệp** hoặc **Chọn tệp từ máy**. Chỉ dùng nội dung mẫu vì tệp này được chia sẻ trong cùng nguồn.
2. Ví dụ, tạo `thu-vien.md` trong nguồn học vụ và nhập “Thời hạn giữ sách tại thư viện là 48 giờ kể từ lúc gửi thông báo.” Bấm **Lưu tài liệu**. Máy chủ tự lập chỉ mục, không cần chạy lệnh nhập dữ liệu.
3. Trở về **Chat** và hỏi “Thời hạn giữ sách tại thư viện là bao lâu?”. Kiểm tra câu trả lời và nguồn `thu-vien.md`. Sửa 48 giờ thành 24 giờ, lưu lại và hỏi cùng câu. Đối chiếu phiên bản tệp khi kiểm tra kết quả mới.
4. Nếu có người đã lưu thay đổi khác, mở lại bản mới nhất và đối chiếu trước khi lưu. Vai trò khác như `gv_thilan` có thể tra cứu tài liệu dùng chung trong phạm vi của mình.

[Bộ lập chỉ mục](../backend/company_docs.py) quét nền theo chu kỳ mặc định 2 giây và kiểm tra lại khi tìm kiếm hoặc đọc trạng thái. Tệp ở thư mục `data/company_docs/school/` dùng chung cho nguồn học vụ. Thư mục con mang tên tài khoản chỉ phục vụ tài khoản đó. [Bộ tìm kiếm](../backend/company_index.py) xếp hạng các đoạn theo cụm từ và từ khóa, hỗ trợ tiếng Việt không dấu. Không cần dịch vụ tạo vector. Một vài đoạn khớp không đủ để tính tổng sĩ số.

| Cách đưa tệp vào | Giới hạn hiện tại |
|---|---|
| Chọn tệp hoặc soạn trong giao diện demo | `.md`, `.txt` UTF-8, tối đa 256 KiB mỗi tệp. Chỉ `gd_minhtri` trên máy cục bộ được ghi tệp dùng chung. |
| Đặt trực tiếp trong thư mục được phép | Ngoài văn bản, có thể dùng `.docx` hoặc PDF có lớp chữ, tối đa 2 MiB mỗi tệp, tối đa 40 trang PDF và 256 KiB văn bản trích xuất. Chưa có OCR cho bản quét ảnh. |
| Mỗi thư mục | Tối đa 64 tệp và 8 MiB. Kiểm tra `skipped` và `issues` trong trạng thái nếu tệp lỗi hoặc vượt hạn mức. |

## Phiên và công cụ đang dùng

1. [Máy chủ](../backend/live_schema.py) dùng `dialect: "clickhouse"` trong bản demo. `GET /api/live-schema/sample` trả DDL mẫu. `POST /api/live-schema/inspect` nhận `sql` và `dialect` để tra cấu trúc. `POST /api/live-schema/connect` nhận thêm `persona`. Tệp mẫu học vụ nguyên bản cho phiên `school`, DDL riêng cho phiên `metadata`. Để kết nối trực tiếp, `POST /api/live-schema/database` nhận `persona`, `dialect`, `host`, `database`, `user` và thông tin `password`, `port`, `tls` theo cấu hình. Phản hồi `kind=live` có `schema_id`, `source_label`, danh mục đã lọc và `revision`.
2. [Chat](../backend/schema_chat.py) nhận `persona`, `message` và `schema_id` qua `POST /api/chat` hoặc `POST /api/chat/stream`. Giữ cookie phiên và cùng nguồn gốc với trang khi gọi API. Dùng `GET /api/live-schema/connection` để xem trạng thái. `POST /api/live-schema/disconnect` nhận `schema_id` và `persona` để ngắt. Mỗi phiên trình duyệt giữ một nguồn tối đa 30 phút. Đổi vai trò, thay kết nối hoặc hết phiên thì kết nối lại. Chỉ bỏ `schema_id` để hỏi học vụ mặc định khi đã thoát kết nối trực tiếp.
3. [SchemaSession](../backend/mcp_middleware/schema_session.py) tìm tên bảng, cột và nhãn liên quan trong danh mục đã lọc. Khi dùng mô hình, ngữ cảnh ban đầu lấy tối đa 4 bảng phù hợp và giới hạn phần JSON này ở 1.200 ký tự. `describe_data` có thể tra thêm kiểu, khóa và đường nối. Phiên `metadata` chỉ có công cụ này. Phiên `live` có thêm `query_data` để tính số liệu. `search_documents` chỉ có khi nguồn gắn với kho tài liệu được phép. Nguồn học vụ truy vấn ClickHouse qua MCP.
4. [API tài liệu](../backend/document_routes.py) trả danh sách qua `GET /api/documents?persona=...` và nhận thêm `schema_id` khi có kết nối. `GET /api/documents/read` thêm `name` để mở tệp văn bản dùng chung trong demo. `POST /api/documents/save` nhận `persona`, `name`, `text`, `schema_id` nếu có và `version` khi sửa. Ghi yêu cầu cùng nguồn gốc với trang demo. Mã 409 báo xung đột phiên bản.

**Kết nối trực tiếp (`live`).** [Bộ đọc](../backend/mcp_middleware/live_query.py) nhận tên từ `describe_data` và tham số có kiểu, không nhận SQL tùy ý. `count` đếm dòng, `count_distinct` đếm giá trị khác nhau bỏ qua `NULL`. `sum`, `avg`, `min`, `max` dùng cột số thuộc `metrics`. Có thể nhóm tối đa 3 cột, kết hợp tối đa 8 phép so sánh bằng với `AND`, nhận mặc định 20 dòng và tối đa 50 dòng. Nếu `more=true`, kết quả còn nhóm khác. Ví dụ `{"table":"kho_sach","metric":"count"}` đếm dòng trong bảng `kho_sach` đã kết nối. Kết nối trực tiếp chỉ tổng hợp trong từng bảng vì khóa chính và khóa sắp xếp ClickHouse không đảm bảo giá trị duy nhất.

**Tìm kiếm học vụ.** [Host](../backend/chat_host/llm_agent.py) và [`describe_data`](../backend/mcp_middleware/registry.py) dùng chung [bộ tìm kiếm](../backend/mcp_middleware/discovery.py) theo bảng và cột trong phạm vi quyền. [Danh mục ngữ cảnh](../backend/chat_host/context_budget.py) ưu tiên cột khớp, mặc định tối đa 1.200 ký tự. Ví dụ “Thống kê HS cần follow-up tuần 20 có điểm kỹ năng dưới 5” khớp `weekly_remarks.week_no`, `weekly_remarks.need_attention` và `program_rubrics.skill_score` khi được cấp cả hai bảng. Đây là [ca kiểm thử tìm cột](../backend/test_schema_retrieval.py). Trước khi thống kê cần xác định năm, kỳ và quy tắc chọn chương trình. Tên và kiểu trùng nhau chỉ gợi ý khóa nối. [MCP học vụ](../backend/mcp_middleware/server.py) vẫn kiểm tra SQL rồi chuyển sang view theo quyền.

---

## Đề xuất mở rộng cho nhiều loại nguồn

Các phần dưới mô tả hướng mở rộng và thí nghiệm riêng. Số lượt gọi, kế hoạch JSON nhiều nguồn, con trỏ phân trang và cache là mục tiêu thiết kế, chưa phải hợp đồng của chat ở trên.

**Đề xuất cho host tích hợp** — Tra cứu metadata trong máy chủ, chọn đúng trường và khóa trước khi gọi mô hình. Dùng mẫu đã duyệt nếu khớp chắc. Với câu hỏi mới, cho mô hình lập một kế hoạch có kiểu rồi để bộ kết nối của mỗi nguồn biên dịch và thực thi. Dùng tên gốc tiếng Việt, tiếng Anh hoặc trộn cả hai. Không cần bảng ảo, view hay công cụ riêng cho từng bảng.

**Đúng nghĩa, đúng kết quả và đúng quyền** là điều kiện bắt buộc. Giữa các phương án đạt yêu cầu, ưu tiên giảm chi phí truy vấn tại nguồn, rồi giảm token và lượt gọi. Đây là thiết kế đề xuất, chưa triển khai hoặc đo trên dữ liệu thật.

## Một câu hỏi đi qua hệ thống thế nào?

1. Host xác thực phiên, lấy phạm vi quyền hiện hành. Một thư viện dùng chung với máy chủ MCP tra danh mục đã lọc quyền, tìm cột và đường nối, kiểm tra các điều kiện còn thiếu. Các bước này chạy trong mã, có cache, không cần agent lần lượt gọi `search`, `inspect` và `paths`.
2. Nếu khớp duy nhất một mẫu đã duyệt cả về ý định, phép đo, phạm vi, thời gian và tham số hợp lệ, host điền mẫu. Nếu không, host gửi câu hỏi và **một gói ngữ cảnh ngắn** cho mô hình. Mô hình trả kế hoạch hoặc yêu cầu làm rõ. Không đoán khi thiếu định nghĩa nghiệp vụ.
3. Host gửi kế hoạch hợp lệ qua `query_data`. Máy chủ kiểm tra độc lập, chọn cách thực thi rồi trả cột có kiểu, đơn vị, kết quả, thời điểm dữ liệu và cờ phân trang. Host dùng mã để dựng bảng và câu trả lời theo mẫu. Chỉ gửi phần tóm tắt qua mô hình nếu cần diễn giải thêm, tính riêng lượt đó.

| Nhánh | Lượt mô hình | Lượt gọi công cụ MCP | Lệnh đọc tại nguồn |
|---|---:|---:|---:|
| Mẫu đã duyệt khớp chắc | 0 | 1 `query_data` | Mục tiêu 1, có thể 0 nếu kết quả còn hợp lệ |
| Câu mới, một nguồn, đủ bằng chứng | 1 | 1 `query_data` | Mục tiêu 1 |
| Kế hoạch sai kiểu trước thực thi | Tối đa 2, sửa một lần theo lỗi cụ thể | 0–1 khi lỗi được phát hiện tại host | 0 đến khi hợp lệ |
| Mơ hồ về nghiệp vụ | 0–1 rồi hỏi một câu phân biệt | 0 nếu đã biết chỗ thiếu | 0 |
| Chỉ có schema hoặc người dùng muốn khám phá | 0 nếu trả mô tả trực tiếp | 1 `describe_data` | 0 |

Đây là **mục tiêu theo từng câu hỏi** cho host có danh mục cục bộ. `describe_data` cũng có thể trả trọn gói metadata khi thiếu ngữ cảnh. Client MCP bên ngoài có thể phải gọi nó trước `query_data` và tự điều phối thêm lượt mô hình. Một lần gọi MCP có thể gồm nhiều lệnh do kiểm tra chi phí, truy vấn nhiều nguồn hoặc đọc nhiều trang. Ghi nhận mọi lần thử, kể cả lỗi. Công cụ không âm thầm gọi mô hình hay agent con.

## Chuẩn bị danh mục và gói ngữ cảnh

**Khi nhập nguồn.** Ưu tiên bản xuất catalog có phiên bản. Với PostgreSQL có thể phân tích [`pg_dump --schema-only --no-owner --no-privileges`](https://www.postgresql.org/docs/current/app-pgdump.html) theo phương ngữ, thu thập đối tượng trước rồi giải các ràng buộc trong `CREATE TABLE` và `ALTER TABLE`. Không chạy tệp SQL. Bỏ bí mật và dữ liệu mẫu, chỉ lập chỉ mục chú thích đã duyệt. Kiểm tra lại tại đích nếu dữ liệu đã qua đồng bộ.

- Giữ riêng nguồn, schema, bảng và cột hoặc đường dẫn trường gốc. Lưu kiểu, khả năng thiếu hoặc `NULL`, đơn vị, múi giờ, ý nghĩa một bản ghi, khóa chính, khóa duy nhất và từng cặp cột của khóa ngoại theo đúng thứ tự. Lưu nguồn bằng chứng, trạng thái duyệt và phiên bản schema. Bản xuất không cấp quyền hay chứng minh dữ liệu còn đầy đủ.
- Mỗi quan hệ cần có chiều, số dòng có thể khớp mỗi phía, điều kiện phạm vi và mục đích được duyệt. Nếu thiếu khóa ngoại, chỉ dùng ánh xạ do chủ dữ liệu xác nhận sau khi kiểm tra kiểu, tính duy nhất và độ phủ. Trùng hậu tố `_id` hoặc trùng tên không đủ để nối. Thiếu đường hợp lệ thì dừng phần cần nối.

**Xuất và làm mới.** Mỗi bản xuất có `source_id`, loại và phiên bản hệ quản trị, thời điểm thu thập, danh sách đối tượng, quan hệ và mã băm nội dung. Thu thập nhất quán bằng tài khoản chỉ đọc metadata. Với MySQL, ghép các bản ghi `information_schema` theo schema, bảng, ràng buộc và thứ tự cột. Với ClickHouse, lấy `system.tables` và `system.columns`, giữ khóa sắp xếp để tối ưu đọc. Khóa chính ClickHouse không chứng minh từng dòng là duy nhất. Với JSON hoặc API, đánh dấu trường chỉ suy ra từ mẫu, đừng coi chúng là hợp đồng đầy đủ.

Sau migration hoặc theo lịch, tạo bản mới riêng, so sánh theo nguồn và định danh gốc. Khi đổi tên, kiểu, khóa hoặc ý nghĩa, tạm khóa các quan hệ và mẫu bị ảnh hưởng đến khi kiểm tra lại. Chỉ chuyển `snapshot_id` cùng chỉ mục và quy tắc đã duyệt sau khi kiểm tra thành công. Bản xuất lỗi hoặc thiếu đối tượng chưa chứng minh bảng bị xóa. Nếu nguồn đã đổi mà chưa xác minh được, dừng truy vấn bị ảnh hưởng. Kế hoạch cũ nhận `STALE_SCHEMA`, host nạp lại và lập lại tối đa một lần trong ngân sách. Phiên bản schema và thời điểm dữ liệu là hai thông tin độc lập.

**Khi nhận câu hỏi.** Lọc theo quyền trước cả lúc tìm tên chính xác, xếp hạng từ khóa, tìm vector hay duyệt bảng trung gian. Không để lộ đối tượng bị ẩn qua gợi ý, điểm số hoặc lỗi. Ưu tiên định danh đầy đủ, tiếp đến tên trong nguồn đã xác nhận, từ điển nghiệp vụ Việt–Anh rồi tìm toàn văn bằng BM25. Dùng Unicode NFC, tách `snake_case`, `camelCase`, `PascalCase`, chữ số và viết tắt. Thêm khóa tìm kiếm bỏ dấu và đổi `đ` thành `d`. Giữ nguyên định danh khi biên dịch.

| Cách hỏi | Bằng chứng và quyết định |
|---|---|
| “ĐTB môn HK1”, “diem tb mon hoc ky 1”, “secondary subject term average” | Với bậc trung học đã xác nhận, chọn `acad_secondary_assessments.term_average` và lọc `term_id` theo mã học kỳ đã kiểm chứng. |
| “HS cần follow-up tuần 20” | Trong miền học sinh, chọn `acad_weekly_notes.requires_followup` và `week_no`. |
| “Điểm cuối kỳ” hoặc “TB” | Hỏi cấp học nếu cả hai bảng điểm đều phù hợp. Hỏi nghĩa của “TB” nếu cả “trung bình” và “thông báo” đều có căn cứ. |
| “student diem trung binh hoc ky” | Với ví dụ giả định `"public"."Student_Điểm"."diemTrungBinhHK"`, phân giải về tên gốc rồi [trích dẫn từng thành phần đúng phương ngữ](https://www.postgresql.org/docs/current/sql-syntax-lexical.html#SQL-SYNTAX-IDENTIFIERS). |

**Chọn theo từng điều kiện.** Tách yêu cầu thành đối tượng cần đếm, phép đo, bộ lọc, mốc thời gian và cách nhóm. Lập chỉ mục riêng cho từng cột, định nghĩa và quan hệ, kèm tên bảng cha và bí danh theo miền. Giữ các định danh khớp chính xác và bí danh đã duyệt. Gộp tiếp ứng viên BM25 theo từng cụm với kết quả xếp hạng bảng, loại trùng theo định danh đầy đủ. Tìm đường nối đã duyệt giữa các bảng, bổ sung mọi thành phần khóa và điều kiện phạm vi. Loại phương án thiếu điều kiện, sau đó ưu tiên gói ngắn trong số các phương án tương đương. Khi hai đường nối biểu thị hai nghĩa khác nhau, chẳng hạn lớp đang học và lớp tại thời điểm nhận xét, chỉ chọn khi câu hỏi hoặc quy tắc đã duyệt phân biệt được. Ghi lại điều kiện nào thiếu để mở rộng đúng phần đó hoặc hỏi một câu cụ thể.

Gói gửi cho mô hình chỉ giữ phiên bản danh mục, trường cần thiết, kiểu, nghĩa, đơn vị, khóa nối được duyệt, quy tắc đếm, điều kiện bắt buộc và phép toán nguồn hỗ trợ. Mục tiêu ban đầu là **tối đa 1.200 token metadata và 400 token kế hoạch** cho câu hỏi thông thường. Mở rộng nội bộ theo quan hệ nếu thiếu bảng trung gian. Nếu vẫn thiếu bằng chứng, hỏi lại hoặc trả lý do. Không cắt khóa hay điều kiện bắt buộc để vừa hạn mức.

## Một kế hoạch, nhiều cách thực thi

Đề xuất mở rộng `query_data` theo phiên bản. Client kiểm tra hợp đồng máy chủ công bố. Mỗi yêu cầu chỉ mang một trong ba dạng `sql` hiện tại, `plan` cho truy vấn mới hoặc `cursor` để tiếp tục. Không tự đổi sang SQL thô khi kế hoạch bị từ chối. Trong ví dụ một nguồn, `snapshot_id` xác định cả nguồn và phiên bản danh mục. Khi có nhiều nguồn, mỗi nhánh gắn với cặp `(source_id, snapshot_id)` riêng do máy chủ xác nhận.

Mỗi phép chọn trường, lọc, nối, nhóm, tổng hợp, sắp xếp hoặc giới hạn đều có kiểu đầu vào và đầu ra. Tên phải phân giải được trong danh mục. Giá trị lọc truyền bằng tham số. Chỉ dùng các phép toán, hàm và quan hệ được phép. Mỗi bộ kết nối khai báo khả năng theo phiên bản nguồn, biên dịch kế hoạch, ước tính chi phí và chuẩn hóa kết quả.

| Nguồn | Cách giảm dữ liệu phải đọc và chuyển |
|---|---|
| PostgreSQL, MySQL | Đẩy lọc, chọn cột và tổng hợp xuống nguồn. So kiểu tham số với cột để tận dụng chỉ mục. Ưu tiên `EXISTS` khi chỉ cần kiểm tra sự tồn tại. |
| ClickHouse, kho dữ liệu dạng cột | Lọc sớm theo khóa phân vùng và khóa sắp xếp hiện có. Đọc đúng cột, tổng hợp trước khi nối nếu giữ đúng mức chi tiết. |
| NoSQL, JSON lồng nhau | Dùng đường dẫn trường, chỉ mục và phép tổng hợp gốc. Phân biệt trường thiếu với `null`. Chỉ tách mảng khi cần đếm phần tử. Với kho khóa–giá trị, ưu tiên đọc theo khóa hoặc theo lô. |
| Parquet, CSV, API | Bỏ qua phân vùng và nhóm dòng Parquet khi có thống kê. Giới hạn dung lượng CSV phải quét. Với API, dùng bộ lọc phía máy chủ, con trỏ và hạn mức số trang. |
| Tài liệu văn bản | Truy xuất đoạn được phép kèm nguồn và vị trí. Chỉ trả số tổng khi có tập dữ liệu đầy đủ và phép trích xuất đã kiểm chứng. Không suy tổng từ vài đoạn khớp nhất. |
| Nhiều nguồn | Lọc và tổng hợp ở từng nguồn trước. Chỉ ghép kết quả có khóa chung đã duyệt, thời điểm tương thích và quyền trao đổi dữ liệu. Kiểm tra đơn vị, múi giờ và giới hạn dữ liệu trung gian. |

Nếu nguồn thiếu phép toán, thử cách viết tương đương đã kiểm chứng, sau đó mới tính cục bộ trên tập nhỏ được phép chuyển. Phải giữ đúng nghĩa của `NULL`, độ chính xác số và quy tắc so sánh. Vượt ngân sách hoặc thiếu năng lực thì trả phần chưa hỗ trợ và đề nghị thu hẹp. Không trả tổng từ trang đầu. **Thêm loại nguồn mới cần bộ kết nối và kiểm thử tương thích.** Không thể bảo đảm mọi truy vấn chạy đúng trên mọi hệ chỉ từ schema.

Dùng thống kê để chọn giữa các kế hoạch tương đương. Chỉ chạy `EXPLAIN` không thực thi khi có hỗ trợ và cần đánh giá một phép nối lớn hoặc chi phí bất định. Tính cả lệnh này vào chi phí. Giới hạn thời gian, byte quét, bộ nhớ, số dòng trung gian và dung lượng trả về. `LIMIT` ở cuối không bảo đảm giảm lượng đọc khi phải tổng hợp toàn bộ.

## Ví dụ từ câu hỏi đến kết quả

> Ở trường đang chọn, tuần 20 năm học 2025–2026 có bao nhiêu học sinh được đánh dấu cần lưu ý?

Theo [bảng năm học](../db/postgres_oltp_schema.sql#L91-L95) và [nhận xét tuần](../db/postgres_oltp_schema.sql#L352-L364), `academic_year_id` tham chiếu `org_academic_years.id` và `label` là duy nhất. Giả sử đã xác nhận schema `public`, quy tắc lưu lịch sử và trường đang chọn. Trong gói ngữ cảnh, `e7` định danh quan hệ nhiều nhận xét thuộc một năm theo khóa ngoại này. Kế hoạch minh họa cho `query_data` như sau.

```json
{
  "plan": {
    "version": 1,
    "snapshot_id": "example-01",
    "from": ["public", "acad_weekly_notes"],
    "joins": [{"edge": "e7", "kind": "inner"}],
    "where": [
      ["eq", ["public", "org_academic_years", "label"], "varchar", "2025-2026"],
      ["eq", ["public", "acad_weekly_notes", "week_no"], "int16", 20],
      ["eq", ["public", "acad_weekly_notes", "requires_followup"], "bool", true]
    ],
    "metrics": [["count_distinct", ["public", "acad_weekly_notes", "student_id"]]]
  }
}
```

Máy chủ lấy `school_id` từ phiên, bắt buộc áp phạm vi tại nguồn, kiểm tra cạnh `e7` rồi biên dịch thành một lệnh đọc. Với dữ liệu giả có hai mã học sinh khác nhau thỏa điều kiện, host nhận một số nguyên và hiển thị **“Có 2 học sinh cần lưu ý ở tuần 20, năm học 2025–2026.”** Nếu chưa xác minh lịch sử thì phải dừng vì khóa duy nhất `(student_id, week_no)` không chứa năm học.

**Nếu thêm điều kiện có ít nhất một môn trung bình dưới 5 ở học kỳ I**, [bảng điểm](../db/postgres_oltp_schema.sql#L304-L321) có thể có nhiều dòng cho một em. Hai bảng cùng tham chiếu [hồ sơ học sinh](../db/postgres_oltp_schema.sql#L261-L267), không có khóa ngoại trực tiếp với nhau. Sau khi duyệt quy tắc đối chiếu, lọc `term_id = 1`, `term_average < 5` và cùng phạm vi trường, năm. Bỏ qua điểm `NULL`. Cần bằng chứng riêng cho `HK1 = 1` vì `CHECK (term_id IN (1, 2))` chỉ giới hạn giá trị và không khai báo khóa ngoại đến [`org_terms`](../db/postgres_oltp_schema.sql#L98-L105). Dùng `EXISTS` trên bộ `(school_id, academic_year_id, student_id)` hoặc lấy giao hai tập khóa đã loại trùng. Hai môn dưới 5 vẫn tính một em. Khóa duy nhất của bảng điểm cũng thiếu năm, cần xác minh lịch sử ở cả hai phía.

**Đo gói ngữ cảnh.** Từ thư mục gốc, chạy `python -X utf8 examples/check_schema_context.py --show` để xem [hai gói minh họa](../examples/check_schema_context.py). Với `sqlglot` 30.40.0 và `tiktoken` 0.12.0 dùng `o200k_base` đã lưu cục bộ, DDL mẫu có 29 bảng, 220 cột. Mỗi hàng so sánh hai JSON viết gọn giữ nguyên quy tắc và điều kiện. Bản đầy đủ lấy các cột và ràng buộc trong `CREATE TABLE`, bỏ chú thích và chỉ mục riêng.

| Câu hỏi | Toàn bộ 29 bảng | Chỉ giữ phần liên quan | Token đã chọn |
|---|---:|---|---:|
| Cần lưu ý tuần 20 | 2.886 token | 2 bảng, 7 cột | 194 |
| Thêm ĐTB môn trung học HK1 dưới 5 | 2.942 token | 3 bảng, 12 cột | 330 |

Bảy ca dừng gồm thiếu khóa trường, bí danh mơ hồ và lần lượt bỏ từng bằng chứng về học kỳ, phép đối chiếu, lịch sử của từng bảng hoặc trường trong phiên. Khi thiếu bộ mã hóa cục bộ, script chỉ đo ký tự. Ý định, bí danh và bằng chứng đã đặt trước. Phép đo chỉ tính metadata. Chưa có so sánh với prompt demo hoặc phép đo khả năng tự chọn cột, chi phí mô hình hay độ chính xác đầu cuối.

Để thử chọn cột từ câu tự nhiên, chạy `python -B -X utf8 -m examples.check_schema_retrieval`. Ví dụ dùng `examples/schema_retrieval.py` cho các câu về nhận xét tuần, điểm kỹ năng và ĐTB môn. Trạng thái `ok` chỉ cho biết đã chọn đủ trường đưa vào ngữ cảnh trong phạm vi ví dụ. Vẫn cần xác minh quyền, quy tắc nghiệp vụ và dữ liệu trước khi truy vấn thật.

## Kiểm chứng ngoại tuyến với đơn hàng

Trên SQLite 3.40.1 và DuckDB 1.5.6 trong bộ nhớ, hai khách hàng (`tenant` 1 và 2) đều có mã đơn 1–100. Mỗi đơn có hai dòng hàng giá 100 và 200 cent trong `lines(tenant, oid, i, cents)` và hai sự kiện trong `payments(tenant, oid, i, ok)`. Cả hai sự kiện thành công cho đơn 1–60 của khách hàng 1 và mọi đơn của khách hàng 2. Các sự kiện còn lại đều thất bại.

Cần đếm đơn đã thanh toán và cộng tiền hàng của khách hàng 1. Mỗi cách dưới đây dùng một `SELECT`. Hai hệ cho cùng kết quả.

| Cách đối chiếu thanh toán | Số đơn khác nhau | Tiền hàng (cent) | Nguyên nhân |
|---|---:|---:|---|
| `JOIN` theo đủ `tenant, oid` | 60 | 36.000 | Hai sự kiện thành công làm mỗi dòng hàng xuất hiện hai lần. |
| `EXISTS` chỉ so `oid` | 100 | 30.000 | Đơn trùng mã của khách hàng 2 khiến cả 40 đơn chưa trả tiền cũng được tính. |
| `EXISTS` theo đủ `tenant, oid` | **60** | **18.000** | Mỗi dòng hàng hợp lệ chỉ được cộng một lần. |

```sql
SELECT COUNT(DISTINCT l.oid) AS orders, SUM(l.cents) AS cents
FROM lines AS l
WHERE l.tenant = ? AND EXISTS (
  SELECT 1 FROM payments AS p
  WHERE p.tenant = l.tenant AND p.oid = l.oid AND p.ok = 1
)
```

Với cùng bộ lọc đúng và tham số `1`, `tiktoken` dùng `o200k_base` đo được **1.562 token** cho mảng JSON viết gọn gồm 120 dòng `{oid, i, cents}` và **12 token** cho `[{"orders":60,"cents":18000}]` khi tổng hợp tại nguồn. Đây chỉ là kích thước phần kết quả nếu gửi toàn bộ. Phép đo chưa tính ngữ cảnh chat, chưa so với bản xem trước của demo và không đo tốc độ hay số lượt mô hình.

## Quyền, cache và điểm tích hợp

- Chỉ có bản xuất hoặc chưa bảo vệ được từng hàng và cột thì chỉ mở `describe_data` cho danh mục được phép, từ chối cả lời gọi trực tiếp `query_data`. Khi có kết nối thật, máy chủ giữ bí mật, dùng tài khoản chỉ đọc tối thiểu và chính sách tại nguồn như [PostgreSQL RLS](https://www.postgresql.org/docs/current/ddl-rowsecurity.html), tránh chủ bảng và vai trò bỏ qua RLS.
- Kiểm tra lại danh tính, quyền, phiên bản và toàn bộ tham chiếu ở mỗi nhánh trước thực thi. Sau thực thi, đối chiếu phạm vi hiện hành, cột, quy tắc che dữ liệu và hạn mức trước khi trả hoặc lưu kết quả. Ghi nhật ký đã lọc thông tin nhạy cảm.
- Tách cache metadata, mẫu kế hoạch và kết quả. Khóa chung gồm nguồn, khách hàng, phạm vi quyền thực tế, phiên bản chính sách và schema. Metadata thêm phiên bản từ điển và quan hệ. Kế hoạch kế thừa phiên bản từ điển và quan hệ, thêm hình dạng truy vấn và năng lực bộ kết nối. Kết quả và con trỏ gắn thêm mã kế hoạch đã chuẩn hóa, người dùng, giá trị tham số, múi giờ và phiên bản dữ liệu hoặc thời hạn làm mới được duyệt. Đổi quyền hay schema thì vô hiệu hóa ngay. Dữ liệu đổi thì làm mới kết quả. Khi không xác định được độ mới, bỏ qua cache kết quả.

## Cách kiểm chứng trước khi triển khai

So sánh cùng dữ liệu, câu hỏi, quyền, mô hình và cấu hình giữa gửi toàn bộ schema được phép khi vừa ngữ cảnh, gọi tra cứu từng bước và phương án trên. Đo riêng khi cache trống và khi đã có cache. Đối chiếu với đáp án chuẩn ở từng loại nguồn, gồm tên mất dấu, trùng tên, thiếu khóa, nhân dòng, dữ liệu thiếu, thu hồi quyền giữa phiên và lỗi phân trang.

1. Đo thời gian p50/p95, byte và dòng quét, dữ liệu chuyển, số lệnh nguồn và chi phí mỗi đáp án đúng.
2. Đo tỷ lệ chọn đủ cột và khóa, đúng kết quả, hỏi lại hoặc từ chối đúng lúc. Loại ngay phương án lộ dữ liệu hay tên ngoài quyền.
3. Đếm token vào và ra của mọi lượt, gồm mô tả công cụ, đối số và kết quả đưa lại vào mô hình. Tách số lượt mô hình, agent phụ, MCP, lần thử lại và tỷ lệ khớp mẫu. Mục tiêu ban đầu là **0 agent phụ** cho truy vấn thông thường.

Chỉ thêm vector đa ngôn ngữ khi tìm từ khóa bỏ sót cách diễn đạt và đo được cải thiện trên tập câu hỏi độc lập. Có thể tham khảo [OpenAI về metadata nghiệp vụ](https://openai.com/index/inside-our-in-house-data-agent/) và [SchemaGraphSQL về đường nối](https://aclanthology.org/2026.findings-eacl.134/).
