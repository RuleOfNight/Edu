# AI Giáo vụ xác định giáo viên được xem dữ liệu nào?

**Cô Lan hỏi “Cho tôi xem điểm học kỳ I của 10A1 và 10A2”.** Cô chủ nhiệm 10A1 và dạy Toán Song ngữ ở 10A2. Hệ thống có thể trả điểm nhiều môn của 10A1, nhưng ở 10A2 cô chỉ được xem điểm Toán Song ngữ. Điều gì quyết định sự khác biệt này?

Backend ký JWT để xác nhận danh tính. Mỗi lần gọi MCP, hệ thống đọc `ai_core.permission` trong ClickHouse. Chính sách theo dòng (RLS) và các view lọc dữ liệu trước khi tổng hợp.

## Mở lại demo trên Windows

Trên máy đã cài dự án, mở [trang chính ở cổng 8000](http://localhost:8000/). Nếu trang đã tải được, chọn tài khoản `gv_thilan` và thử truy vấn ở mục 3. Nếu chưa kết nối được sau khi khởi động lại máy, mở PowerShell và chạy từ thư mục dự án.

```powershell
Set-Location -LiteralPath 'D:\Code\mcpcheck'
docker desktop start
docker compose start clickhouse
Invoke-RestMethod -Uri 'http://127.0.0.1:8123/ping'
```

Khi ClickHouse trả `Ok.`, chạy `python -X utf8 run_demo.py` rồi mở lại [trang chính](http://localhost:8000/). Giữ cửa sổ PowerShell đó mở khi dùng demo. Lệnh `start` dùng lại container có sẵn. Nếu Docker báo chưa tìm thấy container, chạy `docker compose up -d clickhouse` rồi kiểm tra lại `/ping`.

- **Chat với AI** — Chọn nhà cung cấp và mô hình, nhập API key ở thanh trên cùng rồi bấm **OK**. Tải lại trang sẽ xóa khóa khỏi bộ nhớ của trang. Có thể thử công cụ MCP ở mục 3 mà không cần khóa AI.
- **Cổng 8001** — Chỉ cần khi muốn mở thêm [bản thứ hai](http://localhost:8001/). Từ cửa sổ PowerShell khác trong cùng thư mục, chạy `python -X utf8 -m uvicorn backend.app:app --host 127.0.0.1 --port 8001`. Hai bản dùng chung ClickHouse.
- **Cổng đã được sử dụng** — Thử mở trang tương ứng trước khi chạy thêm tiến trình. Để dừng bản vừa mở, nhấn `Ctrl+C` trong cửa sổ đang chạy bản đó.
- **Docker báo `unhealthy`** — Nếu kiểm tra nội bộ qua `localhost` bị từ chối tại `[::1]:8123`, thử lại `/ping` qua `127.0.0.1` như trên. Sau đó chạy truy vấn mẫu ở mục 3 để xác nhận ứng dụng đọc được dữ liệu. Nếu ClickHouse vừa khởi động, chờ vài giây rồi thử lại.

## 1. Nguồn quyền ở ClickHouse

Có hai luồng chạy độc lập. Chúng gặp nhau khi ClickHouse xử lý truy vấn.

```mermaid
flowchart LR
    A[PostgreSQL] --> B[Đồng bộ dữ liệu nghiệp vụ]
    B --> C[(ai_core)]
    D[Backend cấp vé JWT] --> E[MCP xác minh vé]
    F[Câu hỏi và truy vấn do AI đề xuất] --> E
    E -->|Tài khoản theo người và cơ sở| G[View trong ai_mcp]
    P[ai_core.permission] -->|ROW POLICY| G
    C --> G
    G --> H[Kết quả trong phạm vi được phép]
```

- **Dữ liệu nghiệp vụ** đi từ PostgreSQL qua [tác vụ đồng bộ](../backend/sync_worker.py) vào ClickHouse. Điểm, nhận xét, cơ cấu trường và tài liệu được chuẩn bị sẵn để tra cứu. Khi điểm thay đổi, dữ liệu phân tích cần được cập nhật qua luồng này.
- **Quyền truy cập** nằm trong `ai_core.permission`. Khi khởi tạo bảng lần đầu, [mã khởi tạo](../backend/rls.py) nhập quyền mẫu từ JSON. Khởi động lại với bảng rỗng vẫn giữ nguyên trạng thái đã thu hồi.

Chính sách `mcp_permissions` lọc theo `currentUser()`, năm phân quyền, cơ sở, tài khoản và trạng thái. `mcp_scores` lọc trực tiếp `fact_academic_scores`. Cả hai áp dụng cho `mcp_rls`, tài khoản định nghĩa view không được đăng nhập. Các view còn lại dùng tập quyền đã lọc. Quyền năm hiện hành vẫn cho phép truy vấn lịch sử trong cùng phạm vi theo thiết kế báo cáo nhiều năm của demo.

## 2. Đọc quyền của cô Lan

Tại cơ sở 101, cô Lan có mã 7102 và bảy dòng quyền trong năm 2026.

| Lớp | Môn | Nội dung được xem | Số quyền |
|---|---|---|---:|
| 10A1 · `10101` | Theo lớp chủ nhiệm | Kết quả học tập, nhận xét chủ nhiệm, nhận xét tuần, tiêu chí đánh giá | 4 |
| 10A1 · `10101` | Toán Trung học · `201` | Điểm môn | 1 |
| 10A2 · `10102` | Toán Song ngữ · `202` | Điểm môn | 1 |
| 10A2 · `10102` | Theo lớp | Tiêu chí đánh giá | 1 |

Quyền đọc tiêu chí đánh giá của 10A2 không cấp quyền xem điểm Ngữ văn. Để trả một dòng điểm, view phải tìm được **một quyền phù hợp với chính dòng đó**. Không thể ghép quyền chủ nhiệm ở 10A1 với mã lớp 10A2.

## 3. Từ câu hỏi đến kết quả

1. [Backend](../backend/config.py) ký danh tính, năm học và các cặp cơ sở, tài khoản. JWT không chứa danh sách quyền.
2. [MCP](../backend/mcp_middleware/auth_header.py) xác thực JWT, đối chiếu `x-strict-tenant` rồi đọc `v_auth_permission` bằng `mcp_auth_reader`. Không có quyền thì trả 403.
3. [Bộ viết lại SQL](../backend/mcp_middleware/view_rewriter.py) thay bảng ảo bằng view, truyền bộ lọc. Tài khoản `mcp_q_*` chỉ có quyền đọc các view nghiệp vụ.
4. **ClickHouse lọc từng dòng rồi mới đếm.** [View điểm môn](../clickhouse/init_clickhouse.sql) xét quyền theo trường, loại dữ liệu và phạm vi tương ứng. Với lớp học ghép, view xét mã nhóm `moving_group_id` thay vì chỉ xét lớp hành chính.

### Thử lại bằng tài khoản `gv_thilan`

Trong phần thử công cụ MCP của [demo cục bộ](http://127.0.0.1:8000), chọn `query_data`. Giữ cấu trúc JSON có sẵn, thay giá trị `sql` bằng câu dưới đây trên một dòng rồi bấm **Chạy MCP Tool**.

```sql
SELECT classroom_name, subject_name, count() AS so_dong
FROM subject_scores
WHERE school_year_id = 2026 AND term_id = 1
  AND classroom_name IN ('10A1', '10A2')
GROUP BY classroom_name, subject_name
ORDER BY classroom_name, subject_name
```

| Lớp | Kết quả trên dữ liệu mẫu | Tổng số dòng điểm |
|---|---|---:|
| 10A1 | 5 môn có 12 dòng mỗi môn, Tiếng Anh Học thuật IELTS có 9 dòng | 69 |
| 10A2 | Chỉ có Toán Song ngữ | 12 |

Một học sinh có thể có điểm ở nhiều môn. Muốn đếm học sinh theo lớp, dùng `uniqExact(student_id)` và chỉ nhóm theo `classroom_name`.

### Vì sao có lúc trả về ít dòng, có lúc báo lỗi?

- **Truy vấn hợp lệ, chỉ một phần dữ liệu khớp quyền.** Kết quả chỉ gồm những dòng được xem. Nếu chỉ hỏi điểm Ngữ văn 10A2, cô Lan không nhận được dòng điểm nào. Kết quả rỗng chưa đủ để kết luận lớp chưa nhập điểm.
- **Vé sai chữ ký, hết hạn, yêu cầu sai cơ sở hoặc không có quyền hợp lệ.** Middleware dừng yêu cầu trước khi truy vấn điểm.
- **SQL truy cập trực tiếp bảng nội bộ.** Middleware từ chối câu lệnh. AI chỉ được hỏi qua các bảng ảo và cột đã khai báo trong [danh mục dữ liệu](../backend/mcp_middleware/semantic_registry.yaml).

## 4. AI chọn công cụ và cách tính như thế nào?

Máy chủ chỉ lọc danh mục nguồn theo quyền của tài khoản. AI dựa vào câu hỏi, các lượt trao đổi còn hợp lệ và mô tả nguồn để tự chọn bảng. Máy chủ không xếp hạng hay chỉ định bảng theo câu hỏi. Khi AI gửi SQL, máy chủ kiểm tra câu lệnh, bảng và cột. ClickHouse áp dụng RLS trước khi tổng hợp. Khi quyền thay đổi, ứng dụng ngừng đưa lịch sử thuộc phạm vi cũ vào ngữ cảnh. Nếu đổi tài khoản, hãy mở phiên mới.

Với câu hỏi “Em nào lớp tôi có điểm thấp nhất?”, điểm một môn và trung bình các môn có thể cho hai kết quả khác nhau. Câu trả lời cần nêu rõ lớp, kỳ, cách tính và số môn có dữ liệu. Xếp loại `CĐ` thuộc thang đánh giá bằng chữ, không thể quy thành điểm số 0. Đây là ví dụ để kiểm tra câu trả lời, không phải công thức cố định cho mọi câu hỏi.

[Máy chủ MCP](../backend/mcp_middleware/server.py) cung cấp 5 công cụ khi người hỏi được đọc bảng học vụ.

| Công cụ | Khi nào dùng |
|---|---|
| `describe_data` | Xem tóm tắt các nguồn được phép đọc, tra cấu trúc bảng và gợi ý khóa nối hoặc tra quy ước theo tên. |
| `get_my_scope` | Kiểm tra cơ sở, lớp và môn được phân công. |
| `find_entities` | Tra tên và mã khi cần phân biệt các đối tượng trùng tên. |
| `query_data` | Truy vấn và tổng hợp dữ liệu. Dùng `show_table: false` để ẩn bảng thăm dò khỏi câu trả lời. |
| `search_knowledge_rag` | Tìm quy định và văn bản trong phạm vi được phép. |

### Thử `describe_data` trong mục Công cụ MCP

1. Chọn `describe_data`, giữ nguyên `{}` rồi chạy để xem tóm tắt tất cả nguồn tài khoản được đọc.
2. Nếu có quyền trên cả hai bảng, thử `{"tables":["org_hierarchy","subject_scores"]}` để xem mô tả cột, kiểu dữ liệu, đơn vị và gợi ý khóa nối khi có. AI có thể chọn một bảng duy nhất nếu đã đủ dữ liệu.
3. Thử `{"definitions":["distinct_students"]}` để xem quy ước đếm học sinh theo tên.

Trong chat Học vụ, thử hỏi “Lớp 10A2 có bao nhiêu học sinh đang theo học?” rồi hỏi “Có bao nhiêu em lớp đó đã có điểm Toán trong học kỳ 1?” Với cùng cơ sở và năm học, `org_hierarchy.active_student_count` cho biết sĩ số, kể cả học sinh chưa có điểm. Để kiểm tra câu thứ hai, lọc `subject_scores` theo lớp, môn và kỳ, rồi đếm các `student_id` khác nhau có `tx_count > 0` hoặc `gk IS NOT NULL` hoặc `ck IS NOT NULL`. Dòng tạo sẵn cho học sinh chưa có điểm không được tính. Hai kết quả có thể khác nhau.

### Thử `describe_data` bằng PowerShell

Khi máy chủ chạy ở cổng 8000, dùng ví dụ sau để xem mô tả cột của một bảng.

```powershell
$body = @{
    persona = 'gv_thilan'
    tool_name = 'describe_data'
    arguments = @{ tables = @('subject_scores') }
} | ConvertTo-Json -Depth 5
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/lab/mcp-call' -ContentType 'application/json' -Body $body
$result.structured.tables.subject_scores.columns.term_avg
```

Cột `term_avg` có kiểu `Nullable(Float32)` và chứa điểm trung bình môn học kỳ. Để xem công thức đếm học sinh, đổi `arguments` thành `@{ definitions = @('distinct_students') }` rồi đọc `$result.structured.definitions.distinct_students.sql_rule`. Khi chỉ hỏi mô tả cột, hệ thống không gửi kèm mọi công thức nghiệp vụ.

### Hệ thống tránh số liệu sai như thế nào?

- **Lọc kỳ, năm, cơ sở:** chỉ điều kiện nối bằng `AND` mới được dùng để giảm dữ liệu cần đọc. Câu `WHERE term_id = 1 OR ck < 5` vẫn đọc cả hai kỳ. Xem [pruning.py](../backend/mcp_middleware/pruning.py).
- **Phép nối:** trước khi tính tổng hoặc trung bình, hệ thống nối thử và từ chối nếu dòng được cộng bị lặp. Cách này áp dụng cho cả CTE, truy vấn con và nhiều bảng. Xem [join_checks.py](../backend/mcp_middleware/join_checks.py).
- **Hàm SQL:** chỉ nhận hàm có trong [sql_functions.py](../backend/mcp_middleware/sql_functions.py). Cần hàm mới thì thêm vào danh sách đó.
- **Đối chiếu số:** các con số trong câu trả lời được so với kết quả đã tra. Có số lạ thì AI phải sửa một lần, vẫn chưa khớp thì câu trả lời kèm lưu ý. Bước này không biết AI có hiểu đúng câu hỏi hay không. Xem [verify.py](../backend/chat_host/verify.py).

### Công thức dùng chung

Mỗi chỉ số có một công thức duy nhất trong mục `business_definitions` của [semantic_registry.yaml](../backend/mcp_middleware/semantic_registry.yaml). AI chỉ viết `quy_uoc('hoc_sinh_yeu_nguy_co')` trong SQL, máy chủ thay bằng công thức thật. Muốn đổi ngưỡng thì sửa đúng một chỗ đó.

Dòng có `provisional: true` là ngưỡng tạm, nhà trường chưa chốt. Chốt xong thì xóa dòng này, giao diện sẽ thôi ghi "ngưỡng tạm". Chuyên cần và học phí nằm trong `unavailable_measures` vì nguồn chưa có dữ liệu, AI phải nói là chưa có chứ không ước lượng.

### Hỏi lại, nguồn số liệu và báo sai

- **Hỏi lại:** câu hỏi có nhiều cách hiểu cho ra số khác nhau thì AI hỏi lại kèm 2 đến 4 nút chọn. Không hỏi hai lượt liền. Thiếu học kỳ thì dùng kỳ mặc định và nói rõ.
- **Nguồn số liệu:** dòng dưới câu trả lời do máy chủ đọc từ đúng các dòng mà truy vấn đã dùng, AI không viết dòng này. Mỗi truy vấn vì thế tốn thêm một lượt đếm cho mỗi bảng. Xem [source_note.py](../backend/mcp_middleware/source_note.py).
- **Báo sai:** người dùng bấm **Báo sai** trong vòng 2 giờ. Hiệu trưởng hoặc giám đốc mở tab **Câu báo sai**, nhập đáp án đúng rồi đưa vào bộ kiểm tra. Câu bị báo nằm trong `data/feedback.sqlite`, không lên Git. Bản demo cho tự chọn vai trò, nên quyền duyệt này chưa phải đăng nhập thật.

### Giao diện và nút Debug

- **Tắt Debug (mặc định):** chỉ còn chat, lịch sử, tài liệu và dòng nguồn số liệu. Hiệu trưởng và giám đốc có thêm tab **Câu báo sai**. Máy chủ không gửi nhật ký truy vấn xuống trình duyệt.
- **Bật Debug:** hiện nhật ký truy vấn, các bước xử lý, tên công cụ, token, mã trace và các trang Dữ liệu, Công cụ MCP, Schema, Mô phỏng. Nhật ký chỉ có từ câu hỏi sau khi bật. Mở thẳng `#schema` hoặc `#mo-phong` thì Debug tự bật cho lần đó.
- **Lịch sử chat** nằm trong trình duyệt (IndexedDB), tách theo vai trò. Xóa một cuộc trò chuyện thì xóa luôn bản trên máy chủ. Chat với DB hoặc schema ngoài không được lưu. API key không bao giờ được lưu.

### Bộ câu hỏi kiểm tra

Các câu hỏi nằm trong [cases.yaml](../backend/evaluation/cases.yaml). Đáp án được tính lại từ bảng gốc ở mỗi lần chạy, nên đổi dữ liệu không phải sửa đáp án. Chạy lại sau mỗi lần đổi view, mô tả hoặc mô hình.

Thử các câu SQL đáp án, không gọi AI:

```powershell
python -X utf8 -m backend.evaluation --check
```

Hỏi thật khi cổng 8000 đang chạy. Lệnh này gọi AI ít nhất 67 lượt và có tính phí:

```powershell
$env:EVAL_API_KEY = 'khóa của bạn'
python -X utf8 -m backend.evaluation --reports
```

Thêm `--provider` và `--model` để so sánh mô hình. `--reports` gộp cả các câu báo sai đã duyệt.

### Tên học sinh khi gửi cho AI

Trong khung chat, tên trong cột `student_name` được thay bằng mã `TEN1`, `TEN2` trước khi gửi cho AI, rồi đổi lại khi hiển thị. Mã giữ nguyên trong cả cuộc trò chuyện. Xem [privacy.py](../backend/chat_host/privacy.py).

Vẫn còn hai trường hợp tên có thể tới AI: người dùng tự gõ một tên chưa từng xuất hiện trong kết quả, và nhận xét của giáo viên chỉ ghi tên gọi, ví dụ “em An”. Ứng dụng ngoài kết nối thẳng vào `/mcp` vẫn nhận tên thật.

## 5. Khi nối với hệ thống thật của trường

Demo cho phép chọn vai trò và mở trình kiểm tra dữ liệu bằng quyền quản trị. Khi triển khai cần tách công cụ quản trị, dùng xác thực thật và cấp tài khoản truy vấn phù hợp. Tạo sẵn tài khoản theo tổ hợp cơ sở chỉ phù hợp với demo nhỏ.

Khi cô Lan thôi dạy 10A2, tắt `is_active` của dòng môn 202 lớp 10102 tại cơ sở 101 năm 2026 trong `ai_core.permission`. Chờ mutation hoàn tất. Lần gọi tiếp theo đọc lại quyền, kể cả khi JWT còn hạn.

**Giữ kín khóa ký và tài khoản ClickHouse.** Demo dùng HS256. Những tiến trình cấp và kiểm tra vé cần dùng chung khóa bí mật `JWT_SECRET`. ClickHouse nhận quyền do middleware truyền vào, nên chỉ dịch vụ tin cậy được kết nối để thực thi truy vấn này.

## 6. Khi thêm nguồn dữ liệu ngoài giáo dục

Ví dụ, bảng lương và bảng giờ công có thể cùng dùng cột `amount`. Trong [danh mục dữ liệu](../backend/mcp_middleware/semantic_registry.yaml), khai báo ý nghĩa và đơn vị cho từng bảng, như VND và giờ. Gắn mỗi định nghĩa nghiệp vụ với các bảng áp dụng. Mô hình có thể tra các thông tin này bằng `describe_data`.

Nguồn `context: tenant` nhận `p_tenant_ids`. View phải kiểm tra quyền với tài khoản truy vấn hiện tại.

Bảng lương và giờ công là ví dụ trong [kiểm thử danh mục](../backend/test_catalog.py). Muốn truy vấn dữ liệu thật, cần có nguồn dữ liệu, view và quyền tương ứng. Có thể chạy `python -m unittest backend.test_catalog` từ thư mục dự án để kiểm tra cách chọn công cụ, đơn vị và phạm vi truy vấn.
