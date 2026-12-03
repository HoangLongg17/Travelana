# Travelana

Ứng dụng Streamlit cho FR03 và FR04 của Vietnam Travel Analytics. Khách mở **Tra cứu** để tìm khách sạn và điểm tham quan. Admin đăng nhập để thêm, mở, sửa hoặc xóa địa điểm trong Cloud Firestore.

## Chạy với Firebase của nhóm

Mở PowerShell trong thư mục dự án. Trên máy mới, tạo môi trường Python và cài thư viện.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .streamlit/secrets.toml)) {
    Copy-Item .streamlit/secrets.toml.example .streamlit/secrets.toml
}
```

Điền khóa Web API của Firebase vào `[firebase].web_api_key` trong bản cấu hình riêng. Máy chủ đọc Firestore bằng Google Application Default Credentials (ADC) hoặc tài khoản dịch vụ có quyền Firestore và đọc trạng thái người dùng Firebase Auth. Có thể đặt đường dẫn đến tệp tài khoản dịch vụ trong biến `GOOGLE_APPLICATION_CREDENTIALS`, hoặc dùng bảng `[firebase_service_account]` trong Streamlit secrets. Các biến môi trường `FIREBASE_PROJECT_ID` và `FIREBASE_WEB_API_KEY` cũng được hỗ trợ. Giữ tệp khóa ngoài Git.

Chạy lệnh sau trong terminal mới để mở ứng dụng với dự án mặc định `travelana-21226`.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Đăng nhập Admin dùng tài khoản Email/Password mà chủ dự án đã cấp custom claim `admin=true`. Mỗi lệnh ghi xác minh lại ID token với `check_revoked=True`. Quy tắc trong `firestore.rules` chặn truy cập từ SDK phía trình duyệt. Streamlit gọi Admin SDK từ máy chủ.

## Chạy thử cục bộ với dữ liệu phần A

Dùng Firebase CLI và JDK 21 trở lên. Mở terminal thứ nhất trong thư mục dự án và khởi động Emulator.

```powershell
firebase emulators:start --only "firestore,auth" --project demo-travelana
```

Trong terminal thứ hai, đặt cấu hình sau. Lệnh nạp đọc hai tệp JSON bàn giao, chạy validation của phần A rồi thêm các ID còn thiếu. Tham số email cho phép đặt mật khẩu cho tài khoản Admin thử trên máy.

```powershell
$env:FIREBASE_PROJECT_ID = "demo-travelana"
$env:FIRESTORE_EMULATOR_HOST = "127.0.0.1:8791"
$env:FIREBASE_AUTH_EMULATOR_HOST = "127.0.0.1:9197"
.\.venv\Scripts\python.exe -X utf8 -m scripts.load_emulator --admin-email admin@travelana.test
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

Bộ bàn giao có 560 khách sạn và 628 điểm tham quan. Trong **Tra cứu**, mở **Bộ lọc & sắp xếp**, chọn **Điểm tham quan** và tỉnh **Đà Nẵng**. Nhập khoảng giá **20.000 đến 50.000 VND**, chọn **Giá thấp đến cao** rồi **Áp dụng**. Kết quả gồm Bảo tàng Đà Nẵng (cơ sở 2), Bảo tàng Mỹ thuật Đà Nẵng và Bảo tàng Đà Nẵng. Chọn một thẻ để xem hồ sơ địa điểm.

Trong **Quản trị**, đăng nhập rồi chọn **Thêm địa điểm** hoặc **Tìm bản ghi**. Mở một bản ghi để xem thông tin và chọn **Sửa bản ghi** hoặc **Xóa bản ghi**. Dữ liệu thử tồn tại trong phiên Emulator. Gói phần A đang ghi `seed_ready=false` cho việc nhập vào dự án dùng chung.

## Tích hợp cho nhóm

- `src/services.py` cung cấp `get_service()`. Hàm `list_public_places(filters, sort)` trả DataFrame theo hợp đồng analytics của A. `scope_frame(kind, province)` trả dữ liệu để dựng các tùy chọn lọc. Khách chỉ thấy các cột được chọn ở giao diện. Collection `places` chứa các địa điểm đã cho phép hiển thị. Lưu trên màn hình quản lý sẽ đưa bản ghi vào danh mục này.
- `src/search.py` hỗ trợ từ khóa, loại địa điểm, tỉnh, khu vực, loại hình tham quan và tình trạng phí có nguồn. `rating_group` gồm nền tảng, đáy và đỉnh thang điểm. `price_group` gồm loại địa điểm, đơn vị và điều kiện giá VND. Các ngưỡng dùng `rating_min/max` hoặc `price_min/max`. Sắp xếp dùng `name_asc/desc`, `rating_asc/desc` hoặc `price_asc/desc`. Khi lọc hoặc sắp theo chỉ số, kết quả chỉ gồm mẫu hợp lệ trong một nhóm tương thích.
- `create_place(token, draft_id, data)` trả ID. Giữ UUID của bản nháp đến khi xác nhận kết quả. Với mã ngoài, dịch vụ tạo UUID ổn định từ cặp nguồn và mã ngoài, đồng thời đối chiếu ID cũ của phần A. Các bản cùng tên, loại và tỉnh được đưa cho Admin rà soát.
- `get_place(token, id)` trả bản ghi quản trị và `version` của Firestore. Truyền đúng phiên bản đã mở vào `update_place(token, id, data, version)` hoặc `delete_place(token, id, version, confirmed_id=id)`. Firestore kiểm tra phiên bản ngay lúc ghi. Các lần chỉnh tay đặt `manual_override=true`, lưu UID người sửa và thời gian máy chủ. `last_write_id` dùng để đối chiếu khi mất phản hồi.
- Danh sách truy vấn theo loại và tỉnh, cache tối đa 60 giây. Thao tác ghi hoặc nút **Làm mới** xóa cache. Phạm vi trên 2.000 bản ghi yêu cầu thu hẹp để số kết quả phản ánh toàn bộ tập đã chọn.

## Kiểm thử

Trong terminal đã đặt ba biến Emulator ở trên, chạy bộ kiểm thử FR03/FR04. Các ca tích hợp cần cả Auth và Firestore Emulator. Các ca này tạo và dọn tài khoản, địa điểm thử của chính chúng.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

Chạy lại bộ kiểm thử phần A trên Windows.

```powershell
Push-Location data_pipeline
..\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
Pop-Location
```
