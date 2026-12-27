# 04 · Popup trợ lý, Docker Core và SDK Lite

**[Chạy ngay với Docker và SDK Python](05-nhung-tro-ly.md)**. Hướng dẫn có hai host web mẫu, ví dụ đọc DDL logistics và [báo cáo doanh thu cùng phí vận chuyển từ hai nguồn](05-nhung-tro-ly.md#thử-một-câu-hỏi-trên-hai-cơ-sở-dữ-liệu). Cùng một image Core hỗ trợ SQLite, PostgreSQL, MySQL và ClickHouse. Core truy vấn trực tiếp nguồn đã cấu hình và hoạt động độc lập với demo MCP giáo dục.

**Core 1.4.1 dùng SDK Lite 1.1.0.** Sau khi [cấu hình mô hình](05-nhung-tro-ly.md#phân-tích-và-trả-lời-bằng-python), thay `FILE` bằng đường dẫn tới DDL của doanh nghiệp rồi chạy lệnh sau.

```powershell
python -m assistant_core.onboard analyze --schema FILE
```

Core đọc DDL trên máy. Nếu có [hồ sơ kết nối](05-nhung-tro-ly.md#thay-mẫu-bằng-dữ-liệu-của-doanh-nghiệp), thêm `--profile profile.json`. Khi các cách đọc cho cùng cấu trúc, Core có thể phân tích ngay. Khi chúng cho kết quả khác nhau, xác nhận hệ quản trị theo hướng dẫn của CLI. Mô hình nhận siêu dữ liệu để đề xuất chỉ tiêu. Dùng `answer` cho các lựa chọn nghiệp vụ còn mở và kiểm tra cả những đề xuất đã chọn sẵn. Lệnh `build` cần xác định được hệ quản trị đích để xuất `config.json`.

Dùng đúng đường dẫn `--state` mà CLI in ra để tiếp tục. Mỗi doanh nghiệp cần không gian lưu riêng, ngoài thư mục chia sẻ với Core. Chạy lại `analyze` trong cùng thư mục trạng thái với cùng danh mục sẽ dùng lại đề xuất và lựa chọn đã lưu. Hồ sơ quy định cột nhận diện doanh nghiệp và cột giới hạn phạm vi. Chỉ backend có quyền cấp cho từng người các giá trị cụ thể như mã nhà máy hoặc cửa hàng. Thay đổi quyền của nhân viên không cần phân tích lại DDL.

Cấu hình `source` giữ cách hỏi một chỉ tiêu. Với `sources`, mỗi chỉ tiêu có một nguồn và bảng gốc. Lệnh `federate` đọc DDL để tìm đường nối tới các chiều đã duyệt trong cùng nguồn. Người quản trị xác nhận cách tính, cột doanh nghiệp, phạm vi cho phép và ý nghĩa khóa nhóm chung. Backend cấp quyền riêng cho từng chỉ tiêu trên mỗi lượt hỏi.

## Quyết định

Dùng chung một image Core, chạy một bản riêng cho mỗi doanh nghiệp. Mỗi bản có cấu hình, khóa xác minh, các nguồn dữ liệu, phiên và lịch sử riêng. Mỗi [`tenant_id`](05-nhung-tro-ly.md#mã-doanh-nghiệp) xác định một đơn vị được tách dữ liệu, ví dụ một trường. Backend và vé luôn dùng chuỗi, kể cả khi cột tương ứng trong cơ sở dữ liệu là số nguyên. Nếu nhiều trường thuộc cùng một đơn vị, dùng quyền theo `school_id` để giới hạn các trường mà từng người được xem.

| Thành phần | Trách nhiệm |
|---|---|
| Backend doanh nghiệp | Giữ đăng nhập, trạng thái tài khoản và quy tắc phân quyền đang có. Viết hàm `resolve_access(user)` chuyển quyền hiệu lực thành danh sách cấp phép. |
| Bộ nhúng web và app | Hiển thị nút và popup, chuyển tin nhắn qua ứng dụng chủ. Web hỗ trợ SSE và JSON, WebView dùng JSON. |
| SDK Lite phía máy chủ | Nhận người dùng từ phiên đã xác thực, gọi hàm trên mỗi lượt hỏi, ký vé ngắn hạn và chuyển câu hỏi đến Core. Hỗ trợ trả kết quả một lần hoặc qua SSE. |
| Docker Core | Xác minh vé, giới hạn dữ liệu và công cụ, thực thi truy vấn chỉ đọc, ghi nhật ký. Kiểm tra quyền trước khi đọc lịch sử và dữ liệu. |
| Gói cấu hình doanh nghiệp | Chứa nguồn, chỉ tiêu, cột và chiều được phép. Quản trị viên kiểm tra kết quả của `onboard build` hoặc dùng cấu hình khai báo thủ công. |

## Một popup cho toàn ứng dụng

Khách hàng gắn bộ nhúng một lần ở bố cục gốc sau đăng nhập. Nút nổi mở cùng một cuộc trò chuyện khi chuyển màn hình. Có thể ẩn nút và gọi `open()` từ menu của ứng dụng. Thu nhỏ bằng `close()` giữ phiên. `destroy()` hủy luồng đang chạy, tháo giao diện và xóa dữ liệu tạm khi đăng xuất hoặc đổi tài khoản. Phản hồi muộn của phiên cũ phải bị bỏ qua.

Dùng chung một giao diện HTML/CSS/JS thích ứng với kích thước màn hình, phát hành kèm Core dưới dạng tài nguyên tĩnh có phiên bản. Gói nhúng chỉ tải giao diện đầy đủ khi mở lần đầu. Khách hàng có thể đổi tên, màu, biểu tượng và vị trí nút. Trên màn hình nhỏ, bảng kết quả cuộn ngang trong popup.

| Nền tảng | Cách tích hợp dự kiến |
|---|---|
| Web | Nạp một script ở trang gốc. `Assistant.mount()` tạo một nút và iframe tách CSS. Mở bảng chat bên phải trên desktop, toàn màn hình trên web di động. Hỗ trợ bàn phím, Esc và trả tiêu điểm khi đóng. |
| iOS và Android | Gắn một thành phần vào màn hình gốc. Mở cùng giao diện trong WKWebView hoặc Android WebView dạng cửa sổ toàn màn hình. Hỗ trợ nút quay lại, vùng an toàn và bàn phím ảo. Flutter và React Native có thể dùng cùng giao thức qua WebView. |

Ví dụ web sau khi nạp script, thêm thẻ `meta` tên `csrf` từ backend và đăng ký đường dẫn chat.

```js
const chat = Assistant.mount({ endpoint: '/api/assistant/chat', title: 'Trợ lý',
  csrf: () => document.querySelector('meta[name=csrf]').content })
// Khi đăng xuất hoặc đổi tài khoản
// chat.destroy()
```

Ứng dụng di động truyền cho bộ nhúng một hàm gửi tin qua HTTP client đang đăng nhập của app. Không yêu cầu chia sẻ cookie với WebView. Cả hai nền tảng dùng cùng đường dẫn backend. Người dùng không cần đăng nhập thêm.

## Tích hợp backend

Đăng ký một lần khi khởi tạo FastAPI. Xem [mẫu kết nối backend và widget](05-nhung-tro-ly.md#tích-hợp-backend-python) để khởi tạo `assistant`, nối các hàm xác thực và cấu hình khóa.

```python
assistant.mount(app, current_user=require_active_user, verify_request=verify_csrf,
                widget_dir="widget")
```

SDK gọi `resolve_access(user)` đã đăng ký lúc khởi tạo. Hàm trả quyền đọc thực tế sau khi backend xử lý vai trò và các ngoại lệ. Ví dụ quản lý được xem doanh thu Hà Nội và Hải Phòng, chỉ xem tồn kho Hà Nội.

```json
{
  "sub": "employee-27",
  "tenant_id": "retail-a",
  "grants": [
    {"resource": "revenue", "action": "read", "scope": {"branch_id": ["HN", "HP"]}},
    {"resource": "inventory", "action": "read", "scope": {"branch_id": ["HN"]}}
  ]
}
```

Trình duyệt chỉ gửi nội dung hỏi, mã phiên và tùy chọn hiển thị. SDK lấy danh tính từ backend. Khi tài khoản bị khóa, tra quyền lỗi hoặc quyền rỗng, dừng yêu cầu. Không dùng quyền cũ để tiếp tục.

## Vé quyền và giao tiếp với Core

SDK gửi `POST /v1/chat` qua HTTPS, kèm `Authorization: Bearer <JWT>` và nội dung `session_id`, `message`, `stream`. Core chỉ nhận từ backend tin cậy. API sản xuất loại bỏ chọn `persona`, cấp vé demo, xem bảng gốc và bật debug từ client.

SDK bổ sung `ver=1`, `iss`, `aud`, `iat`, `exp`, `jti` vào kết quả trên. Mặc định dùng RS256, khóa riêng nằm tại backend, Core chỉ giữ khóa công khai. `kid` chọn khóa trong danh sách tin cậy của doanh nghiệp. Hỗ trợ hai khóa khi chuyển đổi. Core đối chiếu phiên bản, chữ ký, bên cấp, bên nhận, doanh nghiệp và hạn tối đa 300 giây trước khi đọc lịch sử và trước mỗi lần gọi công cụ. Vé sai hoặc hết hạn trả 401. Thiếu quyền trả 403.

Mỗi lượt chat lấy quyền mới. Vé đã cấp có thể còn hiệu lực tối đa 5 phút. Nếu cần thu hồi ngay, phải thêm kiểm tra trực tuyến với backend trước khi đọc dữ liệu. Nhật ký lưu mã yêu cầu, định danh, phiên bản cấu hình và quyết định cấp quyền. Không ghi vé, khóa hay dữ liệu trả về vào nhật ký mặc định.

## Quy tắc thực thi

- Chỉ chấp nhận `read` trên tài nguyên đã khai báo. Từ chối phạm vi trống, chiều lạ, sai kiểu, thiếu ánh xạ hoặc thiếu bất kỳ cột bắt buộc nào trong `scope_columns` của tài nguyên. Không nhận SQL hay tên cột vật lý từ vé. Mỗi tài nguyên định nghĩa tập cột được phép đọc.
- Các giá trị trong cùng chiều kết hợp bằng OR. Các chiều trong một quyền kết hợp bằng AND. Nhiều quyền trên cùng tài nguyên kết hợp bằng OR giữa các nhóm nguyên vẹn. Ví dụ `(HN, bán hàng)` và `(HP, kho)` không cấp `(HN, kho)`.
- Core giới hạn danh mục và công cụ trước khi gửi cho AI. Truy vấn áp điều kiện doanh nghiệp và từng nhóm quyền trên bảng hoặc view trước khi tổng hợp. Áp quyền tương tự trước khi truy xuất tài liệu. Không lấy kết quả ngoài quyền rồi nhờ AI lọc.
- Trong cùng nguồn, mỗi đường nối đi từ khóa ngoại đến toàn bộ khóa chính hoặc khóa duy nhất của bảng tra cứu. Core giới hạn doanh nghiệp trên cả bảng gốc và từng bảng được nối. Nếu một bản ghi cần tra cứu thiếu hoặc trùng khóa đích, Core dừng báo cáo.
- Với nhiều chỉ tiêu, Core kiểm tra quyền và tổng hợp từng chỉ tiêu tại nguồn rồi ghép theo khóa nhóm chung đã duyệt. Truy vấn chạy riêng nên dữ liệu giữa các nguồn có thể lệch thời điểm. Khi một nguồn lỗi, Core dừng cả báo cáo. Dấu `—` biểu thị ô thiếu số liệu trong một báo cáo đã đọc đủ nguồn.
- Phiên gắn với `tenant_id`, `iss`, `sub` và `session_id`. Tách lịch sử theo quyền hiệu lực và phiên bản cấu hình. Khi thu hẹp quyền phải loại ngữ cảnh cũ khỏi lượt hỏi mới.

## Giao tiếp giữa popup và ứng dụng chủ

1. Popup gửi `send` hoặc `cancel` kèm `request_id` qua cầu nối. Ứng dụng chủ giữ `session_id` và gọi `POST /api/assistant/chat` trên backend của mình. Web dùng phiên đăng nhập hiện có và kiểm tra CSRF. App dùng HTTP client của app. Popup không giữ khóa, cookie đăng nhập hay vé quyền.
2. Bộ nhúng chuyển các sự kiện `start`, `delta`, `table`, `done`, `error` về popup theo `request_id`. Backend trả SSE qua luồng phản hồi POST hoặc một kết quả JSON nếu không hỗ trợ streaming. Chỉ hiển thị dữ liệu đã lọc. Mất kết nối thì đánh dấu câu trả lời chưa hoàn tất, cho phép thử lại.
3. Web kiểm tra `origin`, cửa sổ nguồn và cấu trúc thông điệp, gửi về đúng origin đã cấu hình. WebView chỉ dùng cầu nối trong khung chính tại địa chỉ HTTPS tin cậy. Ứng dụng chủ cố định đường dẫn backend. Popup không thể yêu cầu gọi URL tùy ý.

## Tiêu chí nghiệm thu v1

- Nhúng một lần, chuyển qua ba màn hình vẫn chỉ có một nút. Đóng rồi mở lại giữ cuộc trò chuyện. Mở lại trên trang web tải mới dùng phiên thuộc đúng người dùng đã đăng nhập.
- Thử trên desktop, web di động, iOS và Android. Bàn phím không che ô nhập. Thao tác quay lại đóng popup trước khi rời màn hình chính.
- Đổi tài khoản khi đang nhận câu trả lời không để lộ nội dung cũ. Thử thu hẹp quyền giữa hai lượt, vé sai doanh nghiệp và tài nguyên chưa ánh xạ.
- Dùng cùng image Core và giao diện cho bán lẻ và giáo dục. Chỉ thay cấu hình, kết nối dữ liệu và hàm lấy quyền. Xác nhận đúng kết quả và phạm vi với câu hỏi mẫu từng ngành.
- Thử [mẫu hai nguồn](../examples/federated/test_flow.py) với người có đủ quyền và người chỉ xem doanh thu. Đối chiếu số ở khu vực Bắc để phát hiện phép nối nhân đôi doanh thu hoặc phí. Kiểm tra trường hợp trùng mã giữa hai doanh nghiệp.
- Thử [mẫu nhà máy](../examples/automatic/test_flow.py) từ DDL đến báo cáo. Kiểm tra cách xác nhận chi phí gộp hoặc ròng và giới hạn theo nhà máy.
