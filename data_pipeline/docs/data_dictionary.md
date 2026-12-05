# Hợp đồng dữ liệu v3.2 (Mini-SRS v1.4 / KTHT v1.3)

| Trường | Kiểu trong JSON bàn giao | Quy tắc |
|---|---|---|
| place_id | string | ID ổn định, dùng làm document ID; không đổi khi import lại |
| name | string | bắt buộc, không rỗng |
| kind | string | hotel hoặc attraction |
| province | string | bắt buộc; chưa rõ tỉnh → rejects |
| area, category, address, description | string/null | không đoán |
| latitude, longitude | number/null | cùng cặp, không giả lập; OSM theo snapshot |
| source_id, source_name, source_url | string | bắt buộc, nguồn nhận diện |
| external_id | string/null | mã ngoài |
| collected_at | ISO-8601 string | B dùng datetime UTC do adapter A chuyển đổi |
| manual_override | boolean | mặc định false, không ghi đè chỉnh tay |
| price | map/null | amount_vnd, unit, conditions, observed_at, source_url; observed_at chuyển Timestamp; chỉ mức hợp lệ; không gộp loại giá |
| rating | map/null | score, scale_min, scale_max, review_count, period, source_name, source_url; khách sạn lịch sử cùng nguồn; tham quan null |
| fee_status, fee_status_source | string/null | chỉ điểm tham quan; unknown/osm_marked_free/osm_marked_paid; không suy ra giá 0; nguồn tag |
| created_at, updated_at, updated_by | không xuất trong snapshot | B gán theo server và người thực hiện import, không giả lập |

Data_sources gồm source_id (document ID), name, url, license, scope, collected_at (ISO, chuyển Timestamp), notes. JSON không có user_id, token hoặc credential. Bảng nhiều nền tảng, metadata audit, giá ứng viên chỉ dùng local; không import cùng places. `source_name` của rating là khóa nhóm nền tảng; price group dùng kind + unit + conditions, VND. Đợt bổ sung 03/12/2026 lưu nguồn theo trường tại `data/enrichment/20261203/bo_sung.json`. Các mức mới là giá tham khảo có điều kiện. Xem [ghi chú bổ sung](bo_sung_20261203.md). Nguồn pháp định của 4 mức phí gốc ở https://1022.vn/van-ban-phap-quy/quy-dinh-muc-thu-doi-tuong-che-do-thu-nop-quan-ly-va-su-dung-phi-tham-quan-cac-cong-trinh-van-hoa-thuoc-bao-tang-da-nang-va-bao-tang-dieu-khac-cham-da-nang/ .

## Quy ước analytics
`filter_places(df, filters)` hỗ trợ query, kind, province, area, category, fee_status, rating_source, price_unit, price_conditions, rating_min/max, price_min/max. Chọn nhóm tương thích trước khi lọc số; ValueError nếu thiếu hoặc nhiều nhóm. `compare_places(df, ids)` trả rows và rating_comparable/price_comparable. `calculate_statistics(df)` trả counts, breakdown, nhóm tương thích, valid/missing; không có mẫu thì groups=[] và available=false, không tạo trung bình 0. `map_points(df)` chỉ trả tọa độ hợp lệ. API dành cho phần A và bàn giao B/C.

`places_import.csv` chứa cùng các bản ghi như `hotels.json` và `attractions.json`. Hai cột `price` và `rating` giữ nguyên JSON lồng. `places.csv` tiếp tục dùng 20 cột phân tích của v3.1. API DataFrame bổ sung các cột ghi nguồn và ngày quan sát để thống kê theo kỳ. `map_points.csv` dùng cùng 20 cột phân tích. Bảng `hotel_ratings_by_platform.csv` giữ tất cả cặp khách sạn và nền tảng.

`reviewed_free` là tập bằng chứng do máy chủ cung cấp, mỗi phần tử gồm `(place_id, source_url, conditions)`. Chỉ chấp nhận giá 0 cho đúng bản ghi, nguồn và điều kiện đã xác nhận. Tag miễn phí của OSM không làm phát sinh một giá vé bằng 0.
