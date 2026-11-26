# Photobooth Preview Server (bản thử nghiệm)

Đây là máy chủ độc lập để thử luồng Photobooth 4 ảnh. Nó **chưa phải bản tương thích trực tiếp với Locket** vì định dạng request/response thật của Locket chưa được xác định.

## Máy chủ làm được gì?

- Nhận từng ảnh riêng biệt qua `POST /generateFilteredImage`.
- Lưu ảnh tạm theo `session_id`.
- Giữ thứ tự theo `slot_index`: 0, 1, 2, 3.
- Trả về ảnh JPEG xem trước sau mỗi lần nhận ảnh.
- Ô chưa có ảnh sẽ để trống.
- Có thể gửi thêm một ảnh khung PNG nền trong suốt (kích thước khuyến nghị 1200x1200).
- Xóa phiên bằng `DELETE /sessions/{session_id}`.

## Lưu ý quan trọng

1. Bản mẫu ghép 4 ô theo lưới 2x2. Khung Photobooth thực tế có thể có bố cục khác; cần biết tọa độ từng ô để chỉnh chính xác.
2. Dữ liệu phiên đang lưu trong RAM. Nếu dịch vụ khởi động lại hoặc chuyển máy chủ, các phiên đang chụp sẽ mất. Không dùng bản này cho người dùng công khai hoặc dữ liệu quan trọng.
3. Trên Render Free, dịch vụ có thể ngủ khi không có truy cập và khởi động lại chậm. Không phù hợp để đảm bảo trải nghiệm chờ cố định khoảng 30 giây.
4. Không gửi mật khẩu, token đăng nhập hoặc thông tin tài khoản Locket vào máy chủ thử nghiệm.
5. Nếu triển khai công khai, hãy bật `API_KEY`, giới hạn lưu trữ và bổ sung kho dữ liệu phiên phù hợp.

## Chạy thử trên máy tính

Cần cài Python 3.11 trở lên.

```bash
python -m venv .venv
```

Windows:
```bash
.venv\Scripts\activate
```

macOS/Linux:
```bash
source .venv/bin/activate
```

Cài thư viện và chạy:
```bash
pip install -r requirements.txt
uvicorn app:app --reload
```

Mở `http://127.0.0.1:8000/docs` để thử API.

## Tạo phiên

```bash
curl -X POST http://127.0.0.1:8000/sessions
```

Lệnh trả về `session_id`. Dùng cùng ID cho cả 4 ảnh.

## Gửi một ảnh

```bash
curl -X POST http://127.0.0.1:8000/generateFilteredImage \
  -F "session_id=demo-001" \
  -F "slot_index=0" \
  -F "photo=@photo1.jpg" \
  --output preview1.jpg
```

Lần tiếp theo đổi `slot_index` thành `1`, `2`, rồi `3`, và đổi file ảnh tương ứng. Kết quả mỗi lần được lưu thành một file JPEG xem trước.

Có thể gửi `frame=@frame.png` ở request đầu tiên. Khung nên là PNG 1200x1200, vùng trong suốt tại vị trí ảnh và họa tiết khung ở các vị trí còn lại.

## Triển khai Render

1. Tạo tài khoản tại https://render.com/
2. Đưa các file trong thư mục này lên một GitHub repository riêng tư.
3. Trong Render chọn **New → Blueprint**, kết nối repository.
4. Render đọc `render.yaml` và tạo dịch vụ.
5. Sau khi deploy, mở URL Render và thêm `/docs` để thử API.

Không bật công khai cho người khác dùng trước khi bổ sung xác thực, lưu trữ phiên bền vững và giới hạn chống lạm dụng.
