# Hệ thống điểm danh QR có xác thực HMAC

Website Flask dành cho bài tập Mật mã học: giảng viên quản lý lớp và mở phiên điểm danh; sinh viên đăng nhập để quét QR. Dữ liệu phiên QR được ký bằng **HMAC-SHA256** trước khi hiển thị.

## Chức năng

- Hai vai trò: giảng viên và sinh viên, phân quyền ở máy chủ; mỗi tài khoản tự đổi mật khẩu sau khi đăng nhập.
- Mật khẩu mặc định: sinh viên `sv123456`, giảng viên `gv123456`. Đây chỉ là mật khẩu khởi tạo, cần đổi ngay sau lần đăng nhập đầu tiên.
- Quản lý lớp, thêm sinh viên, tạo phiên QR có thời hạn 1–180 phút và đóng phiên.
- Mỗi phiên phải chốt danh sách bằng danh sách lớp có sẵn hoặc tải tệp Excel `.xlsx`/CSV `.csv`; sinh viên trong danh sách được xác nhận tự động khi quét QR. Khi thêm sinh viên vào lớp, hệ thống đồng bộ sinh viên đó vào các phiên còn đang mở. Sinh viên quét hợp lệ nhưng ngoài danh sách tạo cảnh báo; giảng viên có thể duyệt từng cảnh báo để ghi nhận có mặt.
- QR chứa `session_id`, `class_id`, `expires_at` cùng thẻ HMAC-SHA256.
- Khi tạo phiên, giảng viên chọn **QR chia sẻ** (ảnh QR giữ nguyên) hoặc **QR động** (đổi mỗi 15 giây để hạn chế việc gửi ảnh chụp QR).
- Sinh viên quét bằng camera/ảnh trên trình duyệt hỗ trợ `BarcodeDetector`, hoặc dán dữ liệu QR khi cần.
- Máy chủ từ chối QR sai HMAC, sai phiên, hết hạn, đã đóng, sai lớp và điểm danh lặp.
- Danh sách sinh viên được chốt lúc mở phiên để kết quả cũ không bị thay đổi khi lớp có thành viên mới.
- Theo dõi kết quả, lịch sử sinh viên và xuất Excel.
- Có kiểm thử tự động: QR hợp lệ, QR bị sửa, trùng lặp, hết hạn, phiên đóng, người ngoài danh sách phiên và xuất Excel.

## Chạy cục bộ trên Windows

Yêu cầu Python 3.11 trở lên. Mở PowerShell tại thư mục dự án và chạy:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

Mở `http://127.0.0.1:5050`. Có thể đặt biến môi trường `PORT` nếu cần dùng cổng khác.

Ở lần chạy đầu tiên, ứng dụng tạo `.env`, `instance/attendance.db` và ba tài khoản mẫu `gv01`, `sv01`, `sv02`. Đăng nhập `gv01` bằng `gv123456`; `sv01` và `sv02` dùng `sv123456`. Sau đó mỗi người chọn **Đổi mật khẩu** để đặt mật khẩu riêng. Không đưa `.env`, cơ sở dữ liệu hoặc mật khẩu thực tế vào bài nộp.

Nếu cần làm lại dữ liệu demo, hãy đổi tên hoặc xóa riêng tệp `instance/attendance.db` khi ứng dụng đã dừng. Lần chạy kế tiếp sẽ tạo dữ liệu mới và in mật khẩu mới.

## Kiểm thử

Sau khi cài các gói phụ thuộc:

```powershell
python -m unittest discover -s tests -v
```

Các kiểm thử sử dụng cơ sở dữ liệu SQLite trong bộ nhớ và không thay đổi dữ liệu demo.

## Dùng MySQL Workbench (lưu dữ liệu local)

MySQL Workbench là công cụ quản lý; dữ liệu nằm trong MySQL Server. MySQL80 cần đang chạy trên máy.

1. Mở MySQL Workbench, kết nối tới MySQL Server rồi mở và chạy [mysql_setup.sql](mysql_setup.sql) để tạo database `qr_attendance`.
2. Chép các dòng trong `.env.mysql.example` vào `.env` và thay `MYSQL_PASSWORD` bằng mật khẩu MySQL của bạn. Không đưa `.env` lên Git.
3. Dừng rồi chạy lại ứng dụng. SQLAlchemy sẽ tự tạo các bảng trong schema `qr_attendance`.
4. Với database trống, chạy `python init_db.py --seed-demo` một lần để tạo `gv01`, `sv01`, `sv02`.

Sau đó nhấn Refresh trong Workbench, schema `qr_attendance` sẽ có các bảng như `users`, `classes`, `attendance_sessions` và `attendance_records`. Dữ liệu SQLite cũ không được sao chép tự động sang MySQL.

## Bảo mật và giới hạn

- `SECRET_KEY` cho phiên Flask và `HMAC_SECRET_KEY` 32 byte là hai khóa độc lập trong `.env`.
- JSON ký được chuẩn hóa trước khi tạo HMAC; so sánh tag dùng `hmac.compare_digest`.
- Ràng buộc duy nhất `(session_id, student_id)` trong cơ sở dữ liệu chặn điểm danh lặp; SQLite được khóa ghi khi xác nhận điểm danh để tránh tranh chấp cơ bản.
- Khi đưa ứng dụng qua HTTPS, đặt `SESSION_COOKIE_SECURE=true` trong môi trường.
- Đây là ứng dụng minh họa cục bộ. HMAC đảm bảo tính toàn vẹn/xác thực dữ liệu QR nhưng **không ngăn một QR hợp lệ còn hạn bị chuyển tiếp**. Không công khai dịch vụ trên Internet khi chưa bổ sung HTTPS, quản trị tài khoản, giới hạn truy cập và cơ chế chống gian lận phù hợp.
- Website không thể cấm chụp màn hình, quay màn hình hoặc chụp bằng thiết bị khác. QR động chỉ làm ảnh chụp cũ hết hiệu lực nhanh; không thể ngăn một người có mặt phát trực tiếp QR cho người vắng.

## Triển khai Vercel + Neon PostgreSQL

Không triển khai SQLite lên Vercel: dữ liệu tệp cục bộ của serverless function không bền vững. Dùng Neon PostgreSQL (hoặc Supabase PostgreSQL) và thực hiện như sau:

1. Trên Vercel Marketplace, tạo Neon Postgres và liên kết nó với project Vercel.
2. Trong **Project Settings → Environment Variables**, thêm cho Production và Preview:
   - `DATABASE_URL`: chuỗi kết nối Neon do integration tạo.
   - `SECRET_KEY`: chuỗi ngẫu nhiên riêng.
   - `HMAC_SECRET_KEY`: 64 ký tự hex (32 byte) riêng.
   - `SESSION_COOKIE_SECURE=true`.
3. Import GitHub repository vào Vercel. Vercel tự nhận `app.py` là Flask entrypoint và cài dependencies từ `requirements.txt`; không cần chạy `python app.py` trên Vercel.
4. Schema được tự tạo ở request đầu tiên. Nếu muốn khởi tạo chủ động, chạy `python init_db.py` trong môi trường đã có ba biến ở trên. Với database trống, chạy `python init_db.py --seed-demo` một lần từ máy cục bộ để tạo `gv01` (mật khẩu `gv123456`) và `sv01`, `sv02` (mật khẩu `sv123456`).

Vercel dùng Python 3.12 theo tệp `.python-version`. Không đưa `.env`, `.env.local` hay URL database vào Git.
