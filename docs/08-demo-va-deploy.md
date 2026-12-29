# 08 · Chạy demo và deploy

Bản demo gồm trang chat, widget, ClickHouse và dữ liệu mẫu, chạy bằng một lệnh. Cần Docker Desktop.

## Chạy demo

1. Tạo tệp `.env` ở thư mục gốc, điền khóa AI. Bỏ trống thì demo chỉ trả lời được vài câu đơn giản như “Có bao nhiêu học sinh?”.

   ```
   LLM_PROVIDER=anthropic
   LLM_MODEL=claude-haiku-5-5
   WIDGET_API_KEY=
   ```

   `LLM_PROVIDER` nhận `anthropic`, `openai`, `gemini` hoặc `kingofapi`.

2. Chạy lệnh sau. Lần đầu mất vài phút để tải và build.

   ```powershell
   docker compose -f compose.demo.yaml up --build -d --wait
   ```

3. Mở `http://127.0.0.1:8010/` để chat nguyên trang với giao diện LMS (thanh bên, lịch sử, 4 giao diện), hoặc `http://127.0.0.1:8010/nhung-thu` để xem nút nổi trên một trang mẫu.

Người hỏi mặc định là lãnh đạo `gd_minhtri`. Đặt `WIDGET_PERSONA=gv_thilan` trong `.env` rồi chạy lại lệnh trên để xem dưới quyền một giáo viên.

```powershell
docker compose -f compose.demo.yaml stop
```

Lệnh trên dừng demo và giữ dữ liệu. Thay `stop` bằng `down -v` để xóa hết và làm lại từ đầu.

## Trong đó có gì

| Dịch vụ | Việc | Khi giao cho công ty |
|---|---|---|
| `chat` | Xử lý chat, gọi AI, phục vụ widget | **Giao image này** |
| `clickhouse` | Dữ liệu cho AI đọc | Dùng ClickHouse có sẵn của họ |
| `setup` | Nạp dữ liệu mẫu, tạo view và tài khoản, chạy xong thì thoát | Không dùng |
| `sample-postgres` | Giữ dữ liệu gốc mẫu lúc nạp | Không dùng |

AI chỉ đọc ClickHouse. `chat` không có mật khẩu quản trị ClickHouse và không có địa chỉ PostgreSQL. **Không chạy `setup` với cơ sở dữ liệu thật**, vì nó thay thế các bảng mà nó nạp.

## Deploy lên máy chủ

1. **Đưa image sang.** Đẩy `lms-chat:demo` lên kho image của công ty, hoặc xuất ra tệp bằng `docker save -o lms-chat.tar lms-chat:demo` rồi nạp bằng `docker load -i lms-chat.tar`.
2. **Điền cấu hình** qua biến môi trường, không ghi vào image.

   | Biến | Ý nghĩa |
   |---|---|
   | `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT` | Địa chỉ ClickHouse |
   | `CLICKHOUSE_AUTH_READER_PASSWORD` | Tài khoản đọc bảng quyền |
   | `CLICKHOUSE_SERVICE_PASSWORD` | Tài khoản đọc danh sách view và ghi nhật ký |
   | `CLICKHOUSE_RLS_SECRET` | Khóa sinh mật khẩu cho tài khoản của từng người |
   | `WIDGET_API_KEY`, `LLM_PROVIDER`, `LLM_MODEL` | Khóa và mô hình AI |
   | `WIDGET_PERSONA` | Vai trò cố định khi chưa nối đăng nhập |

   Có `WIDGET_API_KEY` thì trang chat đầy đủ gọi AI thêm một lượt sau mỗi câu trả lời để gợi ý câu tiếp theo theo giọng người dùng, bấm Tab để điền. Tên học sinh được che như khi hỏi. Không có khóa thì trang dùng các câu viết sẵn. Widget chưa có phần này.

3. **Chạy** container `chat`, mở cổng cho reverse proxy, không mở thẳng ra internet. Giữ `/app/data` trong một volume vì lịch sử chat nằm ở đó. Chạy một bản duy nhất.
4. **Nối vào LMS.** Reverse proxy của LMS chuyển `/widget/v1/` và `/api/assistant/chat` tới container, có HTTPS, giữ nguyên `Host`, gửi `X-Forwarded-Proto` và tắt buffering.
5. **Gắn widget** vào layout của LMS bằng hai thẻ script.

   ```html
   <script src="/widget/v1/assistant.js"></script>
   <script>Assistant.mount({ title: 'LMS AI' })</script>
   ```

6. **Kiểm tra** `GET /healthz` trong container, rồi hỏi một câu đã biết đáp án.

## Còn thiếu để dùng thật

- **Đăng nhập.** Ai mở trang cũng hỏi với `WIDGET_PERSONA` và dùng chung khóa AI. Backend của LMS cần gửi danh tính đã xác thực, và hàm `current_user` trong [widget_app.py](../backend/widget_app.py) kiểm tra nó.
- **Dữ liệu của công ty.** View, mô tả cột, công thức và quyền hiện viết cho dữ liệu mẫu, phải làm lại theo bảng của họ.
