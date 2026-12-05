# Travelana

Ứng dụng Streamlit cho FR03, FR04, FR10, FR11 và FR12 của Vietnam Travel Analytics. Khách mở **Tra cứu** để tìm khách sạn, điểm tham quan và xuất kết quả được phép. Admin đăng nhập để quản lý địa điểm, nhập bộ bàn giao và cập nhật nguồn đã duyệt trên Cloud Firestore.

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

## Đăng nhập, đăng xuất và quyền quản trị (FR12)

Khách có thể tra cứu ngay khi mở web. Nút **Quản trị** hoặc đường dẫn `/?page=admin` mở khu vực quản trị sau khi xác thực. Streamlit gửi email và mật khẩu đến Firebase Authentication, kiểm tra ID token bằng Admin SDK với `check_revoked=True` và đối chiếu claim `admin=true` của token với quyền hiện tại của tài khoản. Mỗi thao tác thêm, sửa, xóa, nhập và cập nhật nguồn đều kiểm tra quyền tại máy chủ. Chỉ ID token được giữ trong phiên Streamlit. Khi phiên hết hạn hoặc mất quyền, ứng dụng xóa token và bản nháp quản trị. **Đăng xuất → Đăng xuất** kết thúc phiên hiện tại và đưa người dùng về Tra cứu.

### Cấp quyền cho một tài khoản

1. Chủ dự án mở **Firebase Console → Authentication → Sign-in method** và bật **Email/Password**. Trong **Users**, chọn tài khoản có sẵn hoặc tạo tài khoản mới rồi sao chép UID.
2. Trên máy quản trị, cấu hình Google Application Default Credentials (ADC) của chủ dự án hoặc người được ủy quyền đọc và cập nhật người dùng Firebase Authentication. Chạy lệnh dưới đây từ thư mục dự án, thay `UID_TAI_KHOAN` bằng UID vừa sao chép.

```powershell
.\.venv\Scripts\python.exe -m scripts.admin_role grant UID_TAI_KHOAN --project travelana-21226
```

3. Người dùng mở **Quản trị** và đăng nhập bằng email/mật khẩu để nhận phiên có quyền mới.

### Thu hồi quyền

Chủ dự án dùng lệnh sau để gỡ claim Admin và thu hồi các phiên Firebase của tài khoản. Các custom claim khác được giữ lại. Nếu Firebase báo gián đoạn ở bước thu hồi phiên, chạy lại cùng lệnh. [Quyền tùy chỉnh trong Firebase](https://firebase.google.com/docs/auth/admin/custom-claims) · [Quản lý phiên Firebase](https://firebase.google.com/docs/auth/admin/manage-sessions)

```powershell
.\.venv\Scripts\python.exe -m scripts.admin_role revoke UID_TAI_KHOAN --project travelana-21226
```

Tài khoản chạy web chỉ cần quyền đọc trạng thái người dùng Firebase Auth và quyền truy cập dữ liệu Firestore phục vụ nghiệp vụ. Lệnh cấp, thu hồi claim chạy riêng bằng danh tính quản trị có quyền `firebaseauth.users.get` và `firebaseauth.users.update`. Quy tắc trong `firestore.rules` chặn truy cập trực tiếp từ client. Danh tính và quyền của người dùng nằm trong Firebase Authentication.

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

Trong **Quản trị**, đăng nhập rồi chọn **Thêm địa điểm** hoặc **Tìm bản ghi**. Mở một bản ghi để xem thông tin và chọn **Sửa bản ghi** hoặc **Xóa bản ghi**. Dữ liệu thử tồn tại trong phiên Emulator.

## Đồng bộ và lịch sử nhập (FR10)

- Trong **Quản trị → Nhập dữ liệu**, chọn tệp khách sạn ViHoRec hoặc điểm tham quan OpenStreetMap. Bản xem trước đối chiếu tệp với manifest và các địa điểm hiện có. **Xác nhận nhập** thêm các địa điểm còn thiếu, giữ bản đã sửa thủ công và ghi số thực tế theo từng lô vào `import_runs/{run_id}`.
- **Quản trị → Lịch sử nhập** hiển thị 30 lần gần nhất. Chọn một lượt để xem nguồn, mã lần nhập, thời điểm theo giờ Việt Nam và số dòng đã xử lý. Với lượt bị gián đoạn, quản trị viên đã bắt đầu lượt đó có thể **Tiếp tục lần nhập** từ lô đã xác nhận. Cùng một mã lần nhập chỉ áp dụng cho cùng tài khoản và cùng nội dung tệp.
- Danh mục và tổng quan dùng cache đọc tối đa 60 giây theo từng phạm vi truy vấn. Đặt `CACHE_TTL_SECONDS=0` để đọc Firestore mỗi lần. Sau khi thêm, sửa, xóa hoặc ghi một lô nhập, ứng dụng xóa cache của tiến trình đó. Các phiên cùng tiến trình thấy thay đổi ở lần tương tác tiếp theo. Ở tiến trình khác, **Làm mới** đọc ngay hoặc lần tải sau khi hết TTL sẽ đọc dữ liệu mới. Hồ sơ và lịch sử nhập đọc trực tiếp.
- Dashboard, bản đồ và so sánh có thể dùng cùng DataFrame trả về từ `get_service().list_public_places(filters, sort)` cho `calculate_statistics`, `map_points` và `compare_places` của phần A. Các màn hình này do thành viên C tích hợp.
- Khi mất phản hồi ghi, **Đối chiếu bản ghi** kiểm tra mã lần ghi hoặc xác nhận địa điểm đã được xóa. Với lượt nhập, **Đối chiếu nhật ký** đọc lại kết quả bằng mã lần nhập. Giao diện có thông báo riêng cho lỗi kết nối, hạn mức, quyền, dữ liệu sai và phiên bản đã thay đổi. Nhật ký kỹ thuật chứa thời điểm, mã lỗi, thao tác và mã tham chiếu đã băm.
- Adapter `get_service().refresh_log(token)` dùng `refresh_state/{source_id}` và `import_runs/{run_id}`. Hạn chờ giữa hai lượt cùng nguồn là 60 giây. Quyền giữ chỗ của lượt đang chạy dài 300 giây. Quyền gọi API trực tuyến lấy từ `data_pipeline/config/source_permissions.json`.

## Xuất CSV và cập nhật trực tuyến (FR11)

Trong `data_pipeline/config/source_permissions.json`, danh sách `public_csv` cho phép xuất điểm tham quan OpenStreetMap (`osm`), khách sạn ViHoRec (`vihorec`) và dữ liệu giá vé Đà Nẵng (`dn_47_2026`). Danh sách `api_refresh` đang rỗng. Khi nhóm duyệt gọi Overpass, thêm `osm` vào danh sách này.

- **Tra cứu → Xuất CSV** tải toàn bộ kết quả theo bộ lọc và thứ tự đang xem, kể cả các trang tiếp theo. CSV dùng UTF-8 BOM, ghi công nguồn, xử lý ô có tiền tố công thức và chỉ xuất các cột công khai. Nếu một địa điểm, giá, điểm hoặc địa chỉ đã đối chiếu phụ thuộc vào nguồn chưa được duyệt, giao diện nêu lý do và cho phép người dùng thu hẹp bộ lọc.
- **Quản trị → Nhập dữ liệu → API được phép** cho phép chọn một trong năm tỉnh/thành có dữ liệu OSM. **Kiểm tra dữ liệu** gọi Overpass cho các ID đã có trong tỉnh. **Xem trước kết quả** hiển thị số dòng dự kiến thay đổi, các ID thiếu hoặc lỗi, thời điểm lấy dữ liệu và mốc của nguồn nếu có. ViHoRec là bộ đánh giá lịch sử.
- **Tiếp tục → Xác nhận nhập** ghi các thay đổi đã xem trước. Dịch vụ kiểm tra lại quyền của người lập yêu cầu, quyền nguồn và phiên bản Firestore. Các địa điểm đã chỉnh tay hoặc thay đổi trong lúc xem trước được giữ nguyên. Dữ liệu giá đã xác minh và địa chỉ hiện có được bảo toàn.
- **Lịch sử nhập** liên kết lượt lấy API với lần ghi thực tế. Có thể mở lại bản xem trước và tiếp tục từ lô đã xác nhận qua phiên đăng nhập mới của cùng quản trị viên. Thao tác tiếp tục sử dụng bản đã lưu trên Firestore.

Các điểm tích hợp trên `PlaceService` là `catalog_with_csv(filters, sort)`, `preview_api_update(token, province)` và `confirm_api_update(token, run_id)`. Hàm danh mục trả bảng, nội dung CSV hoặc lý do tắt tải xuống. Hàm xem trước trả mã yêu cầu, hàm xác nhận trả nhật ký kết quả. Mọi quyền nguồn được lấy từ máy chủ.

## Tích hợp cho nhóm

- `src/services.py` cung cấp `get_service()`. Hàm `list_public_places(filters, sort)` trả DataFrame theo hợp đồng analytics của A. `scope_frame(kind, province)` trả dữ liệu để dựng các tùy chọn lọc. Khách chỉ thấy các cột được chọn ở giao diện. Collection `places` chứa các địa điểm đã cho phép hiển thị. Lưu trên màn hình quản lý sẽ đưa bản ghi vào danh mục này.
- `src/search.py` hỗ trợ từ khóa, loại địa điểm, tỉnh, khu vực, loại hình tham quan và tình trạng phí có nguồn. `rating_group` gồm nền tảng, đáy và đỉnh thang điểm. `price_group` gồm loại địa điểm, đơn vị và điều kiện giá VND. Các ngưỡng dùng `rating_min/max` hoặc `price_min/max`. Sắp xếp dùng `name_asc/desc`, `rating_asc/desc` hoặc `price_asc/desc`. Khi lọc hoặc sắp theo chỉ số, kết quả chỉ gồm mẫu hợp lệ trong một nhóm tương thích.
- `create_place(token, draft_id, data)` trả ID. Giữ UUID của bản nháp đến khi xác nhận kết quả. Với mã ngoài, dịch vụ tạo UUID ổn định từ cặp nguồn và mã ngoài, đồng thời đối chiếu ID cũ của phần A. Các bản cùng tên, loại và tỉnh được đưa cho Admin rà soát.
- `get_place(token, id)` trả bản ghi quản trị và `version` của Firestore. Truyền đúng phiên bản đã mở vào `update_place(token, id, data, version)` hoặc `delete_place(token, id, version, confirmed_id=id)`. Firestore kiểm tra phiên bản ngay lúc ghi. Các lần chỉnh tay đặt `manual_override=true`, lưu UID người sửa và thời gian máy chủ. `last_write_id` dùng để đối chiếu khi mất phản hồi.
- Danh sách truy vấn theo loại và tỉnh. Phạm vi trên 2.000 bản ghi yêu cầu thu hẹp để số kết quả phản ánh toàn bộ tập đã chọn.

## Kiểm thử

Trong terminal đã đặt ba biến Emulator ở trên, chạy bộ kiểm thử FR03, FR04, FR10, FR11 và FR12. Các ca tích hợp dùng Auth và Firestore Emulator. Các ca FR11 bật quyền thử trong tiến trình kiểm thử và mô phỏng phản hồi Overpass để kiểm tra luồng từ xem trước tới xác nhận, tranh chấp phiên bản, mất phản hồi ghi và nhập tiếp sau lỗi. Các ca FR12 kiểm tra quyền trên các đường ghi, đăng nhập, hết hạn, mất quyền và đăng xuất. Tài khoản cho các ca này được tạo tạm trong Auth Emulator.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

Chạy lại bộ kiểm thử phần A trên Windows.

```powershell
Push-Location data_pipeline
..\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
Pop-Location
```
