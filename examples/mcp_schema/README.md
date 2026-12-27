# Chọn nguồn dữ liệu cho Chat MCP

## Kết nối trực tiếp trên máy cục bộ

Mở **Chat → Chọn schema → Kết nối DB**. Chọn vai trò đang hoạt động rồi bấm **Thử DB mẫu**. Lần đầu, máy chủ tạo `live_demo.sqlite` từ [dữ liệu giả lập](live_demo/seed.sql). Các lần sau dùng lại tệp. Hỏi “Có bao nhiêu dòng trong orders?” để kiểm tra. Tệp ban đầu có 4 đơn hàng. **Xem schema** hiển thị các bảng và khóa mà Chat dùng được.

Để đọc nguồn riêng, cài trình điều khiển từ thư mục gốc bằng `python -m pip install -r requirements.txt` trong môi trường của máy chủ. Chọn hệ quản trị, điền các trường tương ứng rồi bấm **Kết nối**. Không phải xuất DDL. Với máy chủ mạng, nhập riêng tên máy, cổng, tên cơ sở dữ liệu, tài khoản và mật khẩu. Chỉ điền mật khẩu trong biểu mẫu kết nối, tránh dán vào câu hỏi, URL hoặc tệp SQL.

| Hệ quản trị | Cách chọn nguồn | Danh mục được đọc |
|---|---|---|
| PostgreSQL | Cổng mặc định `5432`, tài khoản có `USAGE` trên schema và `SELECT` theo nhu cầu | `pg_catalog`, có phân biệt schema. Dùng `public.orders` nếu cần chỉ rõ bảng. |
| MySQL | Cổng mặc định `3306`, tài khoản có `SELECT` trên phần được phép | `information_schema` của cơ sở dữ liệu đã chọn. |
| ClickHouse | Cổng HTTP `8123` hoặc HTTPS `8443`. Cho phép đọc `system.columns` và kiểm tra quyền `SELECT` | Khóa sắp xếp và khóa chính ClickHouse không bảo đảm duy nhất. Không tự tạo khóa ngoại từ các tên cột giống nhau. |
| SQLite | Chỉ nhập tên tệp có sẵn như `sales.sqlite`, `sales.sqlite3` hoặc `sales.db` | Các bảng thông thường trong `main`. Máy chủ mở tệp chỉ đọc, cần SQLite 3.37 trở lên. |

### Phân quyền và cấu hình máy chủ

- Mở trang trực tiếp qua `localhost`, `127.0.0.1` hoặc `[::1]` trên máy chạy ứng dụng. API yêu cầu địa chỉ cục bộ, đúng nguồn gốc trang và không qua proxy. Phiên MCP ngoài, phiên đã gắn danh tính doanh nghiệp và máy chủ có `MCP_SCHEMA_CONFIG` không dùng được biểu mẫu kết nối trực tiếp.
- Cơ sở dữ liệu có thể ở máy khác. Mặc định chỉ cho phép đích cục bộ. Ví dụ, đặt `$env:MCP_DB_ALLOWED_HOSTS = 'pg.example.org:5432,ch.example.org:8443'` trong PowerShell trước khi chạy máy chủ. Thay các giá trị mẫu bằng máy và cổng được duyệt, phân cách bằng dấu phẩy. Bật **TLS** cho cơ sở dữ liệu từ xa và dùng tên máy khớp chứng chỉ.
- Với SQLite, đặt tệp trong `data/mcp_sources/` trên máy chủ hoặc đặt `$env:MCP_SQLITE_DIR = 'D:\Private\ChatSources'` để dùng thư mục riêng. Chỉ để ở đây các tệp mà người vận hành được phép đọc. Dùng tệp thường, không dùng liên kết hay đường dẫn từ trình duyệt. Tài khoản chạy ứng dụng cần quyền đọc tệp. **Thử DB mẫu** cần quyền tạo tệp lần đầu.
- Vai trò chat gắn với phiên. Tài khoản cơ sở dữ liệu quyết định dữ liệu có thể đọc. Chỉ cấp quyền cần thiết và áp dụng giới hạn dòng tại nguồn nếu cần. Không dùng tài khoản quản trị, chủ bảng bỏ qua RLS hay tệp SQLite chứa dữ liệu vượt phạm vi. Các quy tắc chi nhánh của mẫu bên dưới chỉ áp dụng cho mẫu đó.
- Máy chủ giữ thông tin kết nối trong bộ nhớ phiên. Khi bật mô hình bên ngoài, câu hỏi, phần danh mục liên quan và kết quả công cụ có thể được gửi tới nhà cung cấp. Chỉ dùng dữ liệu được phép chia sẻ. Bấm **Ngắt kết nối** khi xong. Xem thêm [cách Chat làm mới schema và tra quan hệ](../../docs/07-schema-export-code-mode-rag.md).

## Mẫu bán hàng có phân quyền theo vai trò

Khi máy chủ chưa đặt `MCP_SCHEMA_CONFIG`, chọn `gd_minhtri`, bấm **Chọn schema → Mẫu bán hàng → Hỏi MCP về schema này** hoặc nạp `retail.sql` qua **Nhập DDL (.sql)**. Không cần khóa API cho hai câu sau.

- **Tổng doanh thu theo chi nhánh?** trả về Hà Nội 400.000 VND và Đà Nẵng 500.000 VND. Doanh thu mẫu tính toàn bộ giá trị đơn, bao gồm cả đơn đang giao.
- **Có bao nhiêu đơn hàng?** trả về 4. Đổi sang `gv_thilan` và kết nối lại sẽ thấy 2 đơn ở Hà Nội. `gv_quochung` thuộc đơn vị khác, chỉ thấy Cần Thơ dù mã chi nhánh trùng với Hà Nội.

Chế độ mẫu tạo SQLite trong bộ nhớ từ `retail.sql` và `seed.sql` đóng gói trên máy chủ. Khi nạp mẫu, trình duyệt chỉ nhận DDL. Máy chủ đọc cấu trúc để đối chiếu và không chạy câu lệnh trong tệp tải lên. Có thể kiểm tra từ thư mục gốc bằng `python -m unittest backend.test_schema_reader -v`.

## Đăng ký hồ sơ SQLite cho triển khai có xác thực

1. Đặt bản sao `profile.json`, tệp DDL chuẩn UTF-8 và cơ sở dữ liệu SQLite có sẵn trong thư mục riêng, bên ngoài thư mục phục vụ web. Chỉ quản trị viên được chỉnh sửa. Dùng đường dẫn tương đối trong `schema_file` và `database`.
2. Sửa `profiles` theo tên thật của bảng và cột. Thay toàn bộ `grants` mẫu bằng các mã chủ thể đã xác thực của hệ thống. Ví dụ dưới đây cấp quyền cho một chủ thể đọc hai bảng, chỉ ở chi nhánh 1 của đơn vị 1.

```json
"grants": {
  "employee-42": {"tenant": 1, "scopes": {"orders": [1], "branches": [1]}}
}
```

3. Tích hợp xác thực phía máy chủ trước khi xử lý yêu cầu. Middleware phải xác minh phiên hoặc chữ ký, tổ chức phát hành, đối tượng nhận và hạn dùng của token, rồi gán mã chủ thể đã xác minh cho `request.state.mcp_schema_subject` trên mỗi yêu cầu. Không lấy giá trị này từ tên demo, JWT demo, nội dung JSON hay header do trình duyệt tự khai. Ứng dụng mẫu không tự xác thực tài khoản doanh nghiệp.
4. Đặt `$env:MCP_SCHEMA_CONFIG = 'D:\Private\Retail\profile.json'` trong PowerShell của tiến trình máy chủ. Khi biến này tồn tại, cả kết nối trực tiếp và mẫu bán hàng đều bị tắt. Trong **Nhập DDL (.sql)**, chọn SQLite, nạp tệp DDL khớp hồ sơ rồi bấm **Đọc DDL → Hỏi MCP về schema này**. Thiếu danh tính hoặc không khớp đúng một hồ sơ được cấp quyền sẽ chỉ cho phép hỏi về DDL. Khi quyền hoặc cấu trúc thay đổi, kết nối lại để nhận phạm vi mới.

### Chính sách và giới hạn của bộ đọc theo hồ sơ

- `tables` chỉ chứa các bảng cho phép. Mỗi bảng khai báo `label`, `tenant_column`, `scope_column` và `columns` ánh xạ tên cột được phép sang nhãn hiển thị. Chọn cột phù hợp để gửi cho mô hình. Cột dùng cho phạm vi có thể để ẩn, cột tenant luôn ẩn. Cả hai cột này phải là kiểu chuỗi hoặc số nguyên và các giá trị trong `grants` cần cùng kiểu.
- Những cột số được công khai sẽ tự động trở thành chỉ tiêu, trừ khóa, mã định danh, cột phạm vi và cờ logic được nhận diện. Thêm `"metrics": ["amount"]` để giới hạn chỉ tiêu hoặc `"metrics": []` để chỉ cho phép đếm. Có thể thêm `note` ngắn để giải thích cách hiểu số liệu. `lookups` như `["branches.name"]` cần một đường khóa ngoại trực tiếp đến khóa duy nhất. Cả hai phía phải được cấp quyền và chịu ràng buộc tenant, phạm vi riêng.
- Danh mục DDL phải khớp các khai báo bảng SQLite của nguồn. Chỉ đọc dữ liệu qua `mode=ro` và `query_only`. Không chạy `seed.sql` trong chế độ cấu hình riêng. Nguồn không hỗ trợ, cấu hình mơ hồ hoặc sai kiểu sẽ không cấp công cụ truy vấn.
- `query_data` nhận `table`, `metric` và tùy chọn `column`, `group_by`, `filters`, `limit`. `count` đếm dòng, không có `column`. Các phép `sum`, `avg`, `min`, `max` cần cột thuộc `metrics`. Cho phép một chiều nhóm, một bảng tra cứu, tối đa tám điều kiện bằng kết hợp AND và từ 1 đến 50 dòng kết quả (mặc định 20). Ví dụ về phép tổng chỉ tính đơn đã giao như sau.

```json
{"table":"orders","metric":"sum","column":"amount","group_by":"branches.name","filters":[{"column":"status","value":"Đã giao"}]}
```

Trên dữ liệu mẫu với `gd_minhtri`, phép tính này trả 400.000 VND ở Hà Nội và 320.000 VND ở Đà Nẵng. Câu hỏi cục bộ không cần khóa API chỉ hỗ trợ mẫu đếm, tổng và trung bình theo tên cột hoặc nhãn, có thể kèm nhóm. Nếu cần lọc, hãy gọi công cụ với tham số tường minh hoặc dùng mô hình đã cấu hình.
