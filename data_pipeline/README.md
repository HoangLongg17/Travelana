# Vietnam Travel Analytics — Phần A v3.2.2

Nguyễn Văn Đoàn Bảo Huy · COMP1804 · 01/12/2026. Tài liệu hướng dẫn sử dụng và bàn giao phần dữ liệu, phân tích của đồ án theo Mini-SRS v1.4 và KTHT v1.3. Gói gồm mã nguồn Python, dữ liệu, bộ kiểm thử, báo cáo và tài liệu hướng dẫn tích hợp. Dữ liệu nghiệp vụ kế thừa Data Pipeline v3.1, phục vụ làm việc nội bộ; chưa xác nhận quyền công bố hoặc nhập vào hệ thống chung.

## Quy tắc phân tích điểm đánh giá

Với thang 1–10, `hotel_distributions()` chia thành 5 khoảng: [1, 6), [6, 7), [7, 8), [8, 9), [9, 10], tương ứng nhãn biểu đồ 1–<6, 6–<7, 7–<8, 8–<9 và 9–10. Khoảng đầu bao phủ toàn bộ điểm dưới 6; khoảng cuối bao gồm điểm 10. Các thang khác chia đều 5 khoảng. Chỉ thống kê trong cùng nhóm nguồn và thang điểm.

## Kiến trúc lưu trữ và cập nhật dữ liệu

Cloud Firestore là cơ sở dữ liệu chính của hệ thống. Module `src/refresh.py` xử lý yêu cầu cập nhật OpenStreetMap (OSM) đến bước xem trước. Giao diện lập trình `RefreshLog` (`start`, `finish`) quy định cách backend quản lý trạng thái yêu cầu bằng giao dịch Firestore. Phần này cần được thành viên B triển khai và kiểm thử khi tích hợp; đối tượng bộ nhớ chỉ phục vụ kiểm thử cục bộ. Chức năng cập nhật trực tuyến chưa được bật nếu thiếu bộ kết nối trạng thái hoặc quyền nguồn. `version: 3.2` trong manifest/quality_report là phiên bản hợp đồng dữ liệu; phiên bản gói mã nguồn là v3.2.2.

## Chạy trên Windows hoặc Linux

Giải nén toàn bộ gói bàn giao, mở thư mục có `pipeline.py` trong VS Code rồi chạy ở Terminal. Môi trường đã kiểm tra gồm Linux và Windows (Python 3.15.2 trên máy thành viên A). Sau khi cài thư viện, các lệnh dưới đây chạy ngoại tuyến.

```console
python -m pip install -r requirements.txt
python -X utf8 pipeline.py
python -X utf8 -m unittest discover -s tests -v
python -X utf8 verify_part_a.py
```

`pipeline.py` tái tạo `handoff/` từ bản nguồn đã chốt. `verify_part_a.py` kiểm tra SHA-256, tính lại các chỉ số rồi ghi `evidence/doi_chieu_AC01_AC04.csv`. Bản v3.2.2 đạt **69/69 kiểm thử và 101/101 phép đối chiếu** trên Linux và Windows (kết quả Terminal thành viên A cung cấp ngày 01/12/2026, 69 test trong 1,428 giây). Các log và minh chứng kiểm thử được lưu riêng để đối chiếu kết quả qua từng phiên bản.

## Chạy thử bằng dữ liệu có sẵn

```console
python -X utf8 part_a.py preview handoff/places_import.csv
python -X utf8 part_a.py preview handoff/places_import.csv --existing handoff/hotels.json handoff/attractions.json
python -X utf8 part_a.py stats --kind attraction --province "Đà Nẵng" --price-min 20000 --price-max 50000
```

Lần xem trước thứ nhất dự kiến thêm 1.188 bản ghi vào một tập rỗng. Lần thứ hai dự kiến thêm 0 và bỏ qua 1.188 bản ghi đã có. Ví dụ lọc giá trả 3 bảo tàng với phí trung bình 36.666,67 đồng/người/lượt. Hai lần xem trước chỉ tính phương án nhập.

## Bàn giao theo chức năng

| Yêu cầu | Chức năng có thể dùng | Tệp chính |
|---|---|---|
| FR-01 | Tái lập xử lý từ dữ liệu nguồn đã lưu, đọc CSV/JSON nghiệp vụ, xem trước nhập và độ phủ; mã thu thập trực tuyến được lưu riêng | `collector_v2_1.py`, `pipeline.py`, `src/import_adapter.py`, `handoff/places_import.csv` |
| FR-02 | Chuẩn hóa, kiểm tra kiểu, mã nguồn, điểm, giá, tọa độ và thời gian. Cách ly lỗi, phát hiện trùng và bảo vệ chỉnh tay | `src/validation.py`, `handoff/rejects.json`, `handoff/quality_report.json` |
| FR-06 | Lọc, thống kê từng nguồn/thang đo, phân bố điểm và số lượt, khu vực, phí, so sánh và điểm bản đồ | `src/analytics.py`, `handoff/statistics.json`, `verify_part_a.py` |
| FR-11 | Xuất theo đúng các dòng đã lọc, kiểm tra từng nguồn và định dạng ô CSV. Cập nhật OSM theo yêu cầu Admin đến bước xem trước | `src/export.py`, `src/refresh.py`, `config/source_permissions.json` |

## Dữ liệu và minh chứng

- `handoff/hotels.json`, `attractions.json` và `data_sources.json` là dữ liệu nghiệp vụ và hồ sơ nguồn. `places_import.csv` giữ cấu trúc lồng của giá và đánh giá, có thể dùng thay hai JSON địa điểm khi xem trước nhập.
- `places.csv`, `map_points.csv`, bảng tổng hợp tỉnh, loại hình và nền tảng phục vụ phân tích nội bộ. `review_only/` chứa giá phòng, phí và tọa độ ứng viên cùng kết quả rà soát trùng. Các bảng này có cấu trúc riêng, ngoài tập nhập địa điểm.
- `docs/Bao_cao_Phan_A_Vietnam_Travel_Analytics.docx` trình bày dữ liệu, phương pháp, kết quả và kiểm thử để ghép vào báo cáo nhóm. Minh chứng gồm log kiểm thử, bảng đối chiếu, hình phân bố và kết quả xem trước từ dữ liệu thật được lưu riêng, không kèm trong gói bàn giao.
- `docs/data_dictionary.md` mô tả trường nghiệp vụ. `docs/tich_hop.md` mô tả hợp đồng hàm và hướng dẫn tích hợp giữa các thành viên, cấu hình quyền nguồn, xử lý tập rỗng và chuyển giao kết quả cho backend.

## Phạm vi đã kiểm tra

Bộ dữ liệu có 560 khách sạn, 628 điểm tham quan tại tổng cộng 9 tỉnh/thành và 18.267 lượt đánh giá khách sạn lịch sử. Điểm tham quan có tọa độ và tỉnh/thành tại 5 địa phương có phản hồi OSM. Trường `area` chi tiết thiếu ở cả 628 điểm. Có 4 phí tham quan đủ căn cứ trong bản lưu. Giá phòng và tọa độ khách sạn chưa có mẫu xác minh. Sáu bản ghi OSM được gộp ở lớp hiển thị, một bản ghi Hải Vân Quan được cách ly do chưa xác định tỉnh.

Ứng dụng hiện cho phép xuất CSV từ ba nguồn trong [cấu hình quyền nguồn](config/source_permissions.json).

Tại thời điểm A bàn giao, danh sách quyền xuất công khai và cập nhật trực tuyến đều rỗng. Kiểm thử FR-11 của gói bàn giao dùng cấu hình riêng trong thư mục tạm, bộ ghi trạng thái thử nghiệm trong bộ nhớ, trình xác minh Admin và phản hồi Overpass thay thế. Chưa kiểm thử adapter Firestore của B hoặc gọi Overpass trực tuyến với bản này. `technical_ready=true` là kết quả cục bộ. `seed_ready=false` phản ánh mốc nhóm cần duyệt nguồn. Nhóm cần xác nhận quyền nguồn trước khi thành viên B nhập dữ liệu vào Firestore; thành viên C sử dụng cùng tập đã lọc để kiểm thử giao diện Streamlit. Gói hiện tại sẵn sàng bàn giao kỹ thuật; chưa xác nhận ghép mã nguồn chung hoặc nghiệm thu hệ thống.

Tài liệu căn cứ của nhóm gồm [bảng phân công](https://docs.google.com/document/d/1QSYZlApXxwbXZYpxuek1s-roba14pjwwZGSw91w4tXQ/edit), [Mini-SRS v1.4](https://docs.google.com/document/d/1VYqtSgAWDEcGT89S66eu2RkMt4Lko561OvwXhMyvXXE/edit) và [KTHT v1.3](https://docs.google.com/document/d/1SCgwgCVo-YRFfPr2B5vbuDMX5JFhKvE1gc1nucR-KsU/edit).
