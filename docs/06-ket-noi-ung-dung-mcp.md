# Dùng một lõi AI cho nhiều ứng dụng

Backend xác thực người dùng rồi mở phiên MCP thuộc đúng doanh nghiệp. Chat Host đọc danh sách công cụ và schema từ phiên đó. AI chọn thao tác, đối số và các bảng cần hiển thị. Mỗi lần gọi, máy chủ ứng dụng kiểm tra quyền trên bản ghi và điều kiện nghiệp vụ hiện tại.

## Cách tích hợp

Với ứng dụng đã có MCP, dùng trực tiếp trong backend hiện tại. Tham số client là ClientSession đã initialize hoặc máy chủ MCP chạy cùng tiến trình. Model là cấu hình do backend giữ, gồm provider, model và khi cần có api_key, base_url. Context là mô tả ngắn do ứng dụng cung cấp, ví dụ đơn vị tính, múi giờ và giới hạn của phiên.

```python
from backend.chat_host.application import ask_application

result = await ask_application(client, question, model=model, context=scope_summary)
```

Để dùng hai đường dẫn /api/chat và /api/chat/stream của demo, đăng ký hàm sau lúc khởi tạo FastAPI. Thay open_session và model bằng phiên đã xác thực và cấu hình của ứng dụng.

```python
from contextlib import asynccontextmanager

@asynccontextmanager
async def session(request):
    async with open_session(request) as client:
        yield dict(client=client, model=model)

app.state.mcp_session = session
```

Khi có hàm này, hai API dùng cấu hình và quyền của máy chủ. Nếu không đăng ký, demo vẫn dùng dữ liệu giáo dục. Với backend độc lập, chỉ cần gọi ask_application. Không cần chạy ứng dụng mẫu hoặc ClickHouse.

## Khi đổi ứng dụng

- Đổi database phía sau cùng API thì chỉ sửa nơi ứng dụng đọc và ghi dữ liệu. Khi chưa có MCP, bọc các thao tác sẵn có thành công cụ với mô tả, tham số và kiểm tra quyền. Có thể dùng công cụ truy vấn có giới hạn cho các báo cáo phát sinh.
- Với thao tác ghi, ứng dụng xử lý xác nhận, chống thực hiện trùng và kiểm tra lại quyền. Tham số authorize là hàm async nhận tên công cụ và đối số, trả về True hoặc False. Lịch sử do backend truyền qua history phải cùng người dùng, doanh nghiệp và quyền hiện tại.
- Để hiện bảng, trả danh sách các bản ghi hoặc trường rows. Mặc định AI nhận đủ các dòng nếu phần dữ liệu gọn trong 640 ký tự, nếu dài hơn thì xem trước tối đa 3 dòng. Có thể chỉ định preview_rows. Giá trị 0 chỉ ẩn dòng trong phần gửi mô hình. Bảng gốc đã qua kiểm quyền vẫn chọn được qua result_id. Khi danh mục lớn hơn catalog_chars, mặc định 4000 ký tự, AI tra schema theo nhu cầu. Từng schema lớn vẫn có thể vượt ngân sách. history_chars mặc định 900.

Kiểm thử bằng python -m unittest backend.test_application backend.test_catalog backend.test_report. Các bài thử dùng MCP với SQLite và DuckDB trong bộ nhớ, mô phỏng lựa chọn công cụ của AI.
