# Báo cáo phân tích dữ liệu — Phần A (FR-06)

Vietnam Travel Analytics | COMP1804 | v3.3-RC5 Price Local Review | Phân tích nội bộ

## 1. Phạm vi, phương pháp và chất lượng

Phân tích 1188 mã địa điểm từ snapshot RC5 đã kiểm tra SHA-256. Đơn vị phân tích là mã địa điểm, không phải số cơ sở duy nhất đã xác minh. Dùng Pandas và hàm `calculate_statistics`, không dùng dữ liệu giả hoặc Firestore làm nguồn cho báo cáo này.

Có 560 khách sạn, 628 điểm tham quan tại 9 tỉnh/thành. Dữ liệu gốc gồm 18.267 lượt tương tác đánh giá lịch sử; tổng lượt thuộc điểm đại diện được chọn là 16.192, không đồng nhất với tổng tương tác gốc.

| Độ phủ | Khách sạn | Điểm tham quan |
|---|---:|---:|
| Giá hợp lệ theo hợp đồng dữ liệu | 327/560 (58,4%) | 37/628 (5,9%) |
| Tọa độ trong phạm vi hợp lệ | 416/560 | 628/628 |
| Điểm đánh giá đại diện | 560/560 | Không áp dụng |

Có 824 mã thiếu giá. Không thay null bằng 0. Giá ứng viên chưa duyệt nằm ngoài thống kê chính thức. Có 39 điểm tham quan chưa có khu vực. Tọa độ hợp lệ về phạm vi không đồng nghĩa đã kiểm chứng vị trí ngoài thực địa.

## 2. Phân bố theo địa phương

| Tỉnh/thành | Khách sạn | Có giá phòng | Điểm tham quan | Có giá vé | Tổng |
|---|---:|---:|---:|---:|---:|
| Đà Nẵng | 119 | 73 | 128 | 14 | 247 |
| Thành phố Hồ Chí Minh | 68 | 43 | 176 | 10 | 244 |
| Hà Nội | 0 | 0 | 189 | 9 | 189 |
| Lâm Đồng | 156 | 78 | 0 | 0 | 156 |
| Huế | 45 | 23 | 86 | 4 | 131 |
| Khánh Hòa | 78 | 53 | 0 | 0 | 78 |
| An Giang | 55 | 32 | 0 | 0 | 55 |
| Hải Phòng | 0 | 0 | 49 | 0 | 49 |
| Gia Lai | 39 | 25 | 0 | 0 | 39 |

Chênh lệch phản ánh phạm vi thu thập, không suy luận về nhu cầu du lịch, thị phần hay nguồn cung toàn tỉnh. Địa phương không có bản ghi một loại không có nghĩa ngoài thực tế không có loại đó.

## 3. Giá phòng

Nhóm Vietnam Booking (giá từ, VND/phòng/đêm, ngày 2026-12-03) có n=326, thấp nhất 345.000, cao nhất 22.770.000, trung bình 2.674.653, trung vị 1.983.750.

| Khoảng giá (VND) | Số mã | Tỷ lệ |
|---|---:|---:|
| Dưới 1 triệu | 55 | 16,9% |
| 1 đến dưới 2 triệu | 112 | 34,4% |
| 2 đến dưới 3 triệu | 74 | 22,7% |
| 3 đến dưới 5 triệu | 53 | 16,3% |
| Từ 5 triệu | 32 | 9,8% |

Nhóm 1 đến dưới 2 triệu có nhiều mẫu nhất. Trung bình lớn hơn trung vị; nhóm giá cao ảnh hưởng đến trung bình. Mẫu không ngẫu nhiên, chưa xác nhận ngày ở/số khách/thuế/phòng trống. Không dùng kết quả làm dự báo giá.

Everland là một nhóm điều kiện riêng (n=1, 800.000 VND/phòng/đêm, hạng Superior No View Double); không gộp hoặc vẽ phân bố cho một mẫu.

## 4. Điểm đánh giá khách sạn

| Nguồn | Số mã | Thấp nhất | Cao nhất | Trung bình | Kỳ quan sát |
|---|---:|---:|---:|---:|---|
| ViHoRec / booking | 164 | 5.17 | 10.00 | 7.57 | 2020-01-10 – 2023-12-09 |
| ViHoRec / ivivu | 260 | 4.00 | 10.00 | 7.73 | 2011-10-15 – 2023-12-09 |
| ViHoRec / traveloka | 136 | 6.08 | 9.46 | 7.65 | 2015-01-02 – 2023-09-30 |

Từng nguồn dùng thang 1–10, trọng số bằng nhau cho mỗi mã khách sạn. Không gộp các nền tảng, không xếp hạng nền tảng theo trung bình; mẫu và kỳ khác nhau.

| Nguồn | 1–<6 | 6–<7 | 7–<8 | 8–<9 | 9–10 |
|---|---:|---:|---:|---:|---:|
| ViHoRec / booking | 4 | 19 | 114 | 19 | 8 |
| ViHoRec / ivivu | 7 | 51 | 83 | 89 | 30 |
| ViHoRec / traveloka | 0 | 5 | 110 | 17 | 4 |

## 5. Điểm tham quan, loại hình và phí

| Loại hình OSM | Số mã |
|---|---:|
| attraction | 381 |
| museum | 141 |
| viewpoint | 52 |
| gallery | 27 |
| theme_park | 18 |
| zoo | 5 |
| aquarium | 4 |

| Trạng thái phí do nguồn ghi nhận | Số mã |
|---|---:|
| unknown | 591 |
| osm_marked_paid | 23 |
| osm_marked_free | 14 |

Các tag OSM không xác nhận giá hiện hành hoặc miễn phí; trường trạng thái phí độc lập với giá có nguồn riêng. Không suy ra “unknown” là miễn phí.

Nhóm phí phổ thông Đà Nẵng theo NQ 47/2026/NQ-HĐND có n=4, min=20.000, max=60.000, mean=42.500 VND/người/lượt. Các 28 nhóm vé phân theo đơn vị và điều kiện; không tính một trung bình chung. Những vé gộp không cộng hai lần khi lập ngân sách.

## 6. Phân tích độ nhạy và bản đồ

Theo báo cáo nghi trùng quan sát giá, loại riêng 8 quan sát khách sạn khỏi phép thử độ nhạy (không xóa ID). Nhóm Vietnam Booking thay từ n=326, mean=2.674.653 sang n=318, mean=2.689.566 VND/phòng/đêm. Chênh lệch 0.56%. Có 2 quan sát vé chung lặp; chỉ loại trong báo cáo độ nhạy. Chưa xác nhận đồng nhất thực thể, vì vậy thống kê chuẩn vẫn theo mã.

Bản đồ có 1044 mã có cặp tọa độ trong phạm vi. Các bản ghi thiếu tọa độ vẫn có trong danh sách. Không tạo tọa độ giả.

## 7. Ví dụ sử dụng hàm cho B/C

- Lọc giá phòng Vietnam Booking từ 500.000 đến 1.000.000 VND (bao gồm hai đầu): 50 bản ghi. Không lấy nhóm Everland.
- Lọc nhóm phí phổ thông Đà Nẵng từ 20.000 đến 50.000 VND: 3 bản ghi.
- So sánh hai ID cùng nhóm giá và cùng nền tảng/thang điểm: 2 bản ghi, `rating_comparable=True`, `price_comparable=True`.
- Dùng cùng tập đã lọc của B cho Dashboard, bảng so sánh và bản đồ. `calculate_statistics` và `compare_places` chỉ nhận tập bản ghi; không đọc trực tiếp Firestore trong UI. Không vẽ phân bố giá cho nhóm một mẫu.

## 8. Hạn chế và trạng thái triển khai

- Đây là phân tích snapshot RC5 nội bộ, không phải kết quả Dashboard production. 49 tên chuẩn hóa; 360 điều kiện giá rút gọn, không gộp nhóm; 292 mã còn cờ xác minh; không xóa/gộp.
- Giá quan sát và đánh giá lịch sử không phản ánh chắc chắn thị trường hiện tại. Còn thiếu dữ liệu và nghi alias; không kết luận quan hệ nhân quả, không ngoại suy toàn quốc.
- RC5 đã được thành viên A xác nhận nhóm phê duyệt cho Firebase thử nghiệm nội bộ theo đúng SHA-256; không mở thêm quyền xuất CSV công khai hoặc refresh API. Việc đối chiếu toàn bộ dữ liệu Firestore và quyền công bố nguồn vẫn riêng biệt.
- B/C còn kiểm thử tích hợp trên Emulator và dữ liệu được phép; giữ schema 3.2 và API cũ.

## 9. Tái lập và nguồn dữ liệu

`python -X utf8 analysis_report.py` từ thư mục data_pipeline; đọc `handoff/hotels.json`, `attractions.json`, `statistics.json`, `quality_report.json` và `handoff/manifest.json`. Nguồn chi tiết và ngày quan sát nằm trong `handoff/data_sources.json` và từng bản ghi; nguồn giá theo nhóm trong `statistics.json`.

SHA-256 đối chiếu:

- `hotels.json`: `c5e742324e1f840d6dd2d874f7400fc49b709a4687eb923f7a4eaff391872149`
- `attractions.json`: `c0b3d0ddbb6aab4a9bcbc9653b8ef917d07ac826ca634b86f9f2d9adb18f518d`
