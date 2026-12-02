# Giao tiếp dữ liệu giữa A, B và C

Các ví dụ được trình bày theo cấu trúc thư mục của gói bàn giao v3.2.2. Đây là hướng dẫn triển khai hợp đồng tích hợp, không phải kết quả xác nhận hệ thống đã chạy. Khi tích hợp, backend đọc bản ghi được phép từ Firestore; giao diện dùng cùng tập đã lọc cho bảng, thống kê, bản đồ và danh sách ID xuất. Backend làm mới cache sau khi dữ liệu thay đổi.

## Đọc dữ liệu và tính thống kê

```python
from src.analytics import to_dataframe, filter_places, calculate_statistics, compare_places, map_points

frame = to_dataframe(records)  # records do dịch vụ máy chủ cung cấp
selected = filter_places(frame, {"kind": "hotel", "rating_source": "ViHoRec / ivivu", "rating_min": 8})
stats = calculate_statistics(selected)
points = map_points(selected)
```

`stats['hotel_rating']['groups']` tách theo nguồn và thang. `hotel_distributions` trả năm khoảng điểm cho mỗi nhóm. Thang 1–10 dùng [1,6), [6,7), [7,8), [8,9), [9,10] (nhãn đầu “1–<6”); các thang khác chia đều năm khoảng. Hàm cũng trả số khách sạn theo số lượt đánh giá, tổng lượt được chọn và số mẫu thiếu. Các khoảng điểm đóng bên trái, riêng khoảng cuối gồm cả điểm tối đa. Số lượt có thể thiếu. Điểm trung bình dùng trọng số bằng nhau cho từng khách sạn. Các nhóm giá mang đơn vị, điều kiện, nguồn và khoảng ngày quan sát. Khi có nhiều nhóm, đọc chỉ số trong từng nhóm. Khi rỗng, `available=False`, `groups=[]`, `min/max/mean=None`. `by_area` giữ `area=None` riêng. `attraction_fee_by_source` đếm trạng thái do từng nguồn ghi nhận.

`compare_places(selected, ids)` giữ thứ tự 2–3 ID khác nhau cùng loại, trả bảng cùng cờ `rating_comparable` và `price_comparable`. C dùng cờ để bật biểu đồ. C chỉ chọn trường phù hợp để hiển thị cho khách. `map_points` giữ cặp tọa độ hợp lệ trong khoảng tọa độ dự án tại Việt Nam. Tỉnh của bản ghi OSM được xác định theo vùng truy vấn của nguồn.

## Xem trước nhập

```python
from src.import_adapter import read_import, preview_import

rows = read_import('handoff/places_import.csv')
plan = preview_import(rows, existing_records, mode='skip')
print(plan.counts, plan.coverage)
```

`existing_records` là các document liên quan do B đọc ở máy chủ, gồm `place_id`, dữ liệu nghiệp vụ, `manual_override` và phiên bản `updated_at`. B đối chiếu cả `place_id` lẫn cặp `source_id`/`external_id`. C hiển thị `counts`, `coverage`, `rejected` và lý do `skipped`. CSV nhập cần tiêu đề trường nghiệp vụ, `price` và `rating` là đối tượng JSON trong ô. Tệp JSON là mảng đối tượng. Giá trị thiếu có thể là ô trống hoặc JSON `null`. Tệp sai định dạng dừng trước khi tạo kế hoạch. Dòng lỗi có số thứ tự tính từ 1, không tính tiêu đề CSV.

| Thuộc tính | Nội dung |
|---|---|
| `plan.inserts` | Bản ghi mới có thời gian UTC, sẵn sàng để B dùng với điều kiện document chưa tồn tại |
| `plan.updates` | Khi `mode='update'`, chỉ chứa thay đổi đã nhận diện và `expected_updated_at` của bản cũ |
| `plan.skipped` | Bản ghi trùng, dữ liệu như cũ, chỉnh tay, thiếu trạng thái chỉnh tay hoặc thiếu phiên bản cập nhật |
| `plan.rejected` | Dòng sai cấu trúc hoặc mâu thuẫn định danh/nội dung, kèm lý do |
| `plan.coverage` | Số địa điểm nhận diện duy nhất hợp lệ, số có giá, điểm và tọa độ theo loại |

Tổng `would_insert + would_update + duplicate_count + rejected_count` bằng `input_count`. Nếu hai dòng cùng ID mang nội dung mâu thuẫn, cả hai được cách ly. Chế độ mặc định bỏ qua địa điểm đã có. Dấu thời gian thu thập mới đơn lẻ không làm thay đổi dữ liệu nghiệp vụ.

Khi Admin xác nhận trên UI, B xác minh lại ID token và claim `admin`, kiểm tra quyền nhập nguồn, truyền `run_id` vào dịch vụ nhập. Trong transaction, B đọc lại phiên bản và `manual_override`, đặt `created_at/updated_at/updated_by` theo máy chủ rồi ghi số liệu thực vào `import_runs`. `would_insert` và `would_update` chỉ là dự kiến. Nếu phản hồi ghi chưa rõ, B đọc lại theo ID/run trước khi gửi lại. C làm mới giao diện sau khi B xác nhận kết quả.

## Xuất CSV của kết quả đã lọc

```python
from src.export import export_filtered_csv
from src.permissions import load_permissions

policy = load_permissions('config/source_permissions.json')
csv_bytes = export_filtered_csv(selected, records, approved_sources=policy['public_csv'])
```

Dịch vụ cung cấp `selected` và `records` từ cùng một lần đọc được phép. CSV giữ thứ tự dòng, giá trị Unicode và ô trống. Các trường được phép gồm tên, loại, tỉnh, khu vực, địa chỉ, tiêu chí du lịch phù hợp, điều kiện giá, kỳ điểm và ghi công. ID nội bộ, tọa độ số, người sửa, cờ chỉnh tay, giá ứng viên và nhật ký nằm ngoài danh sách xuất. Các trường văn bản có tiền tố công thức hoặc ký tự điều khiển đầu ô được thêm `[Text] ` trước khi ghi CSV. `csv.DictWriter` đặt trường trong dấu nháy và mã hóa UTF-8 BOM cho Excel.

Quyền xuất lấy từ cấu hình của máy chủ. Danh mục ba nguồn gồm `vihorec`, `osm`, `dn_47_2026`. Kiểm tra áp dụng cả cho nguồn rating, giá, trạng thái phí và địa chỉ bốn bảo tàng có nguồn bổ sung. Chỉ một nguồn thiếu quyền cũng làm toàn bộ yêu cầu trả `PermissionError`. Danh sách quyền trong gói là rỗng. Guest chỉ được tải tập đã công bố khi tất cả nguồn liên quan được duyệt. Để thử hành vi mặc định từ dòng lệnh, chạy `python -X utf8 part_a.py export --kind attraction --province "Đà Nẵng" --output ket_qua.csv`. Kiểm thử `test_cli_denial_preserves_file_approved_policy_writes_filtered_csv` chạy cả nhánh cho phép và từ chối trong cấu hình tạm.

## Yêu cầu cập nhật nguồn

```python
from src.refresh import RefreshLog, request_refresh

# B phải cung cấp adapter thực hiện hợp đồng RefreshLog bằng Firestore.
# firestore_refresh_log là đối tượng do dịch vụ backend B cung cấp, không có sẵn trong A.
log: RefreshLog = firestore_refresh_log
result = request_refresh(id_token, 'osm', 'Đà Nẵng', existing_records,
                         verify_admin=verify_firebase_admin, approved_sources=policy['api_refresh'], log=log)
```

B cung cấp `verify_firebase_admin(token)` để xác minh token với kiểm tra thu hồi theo FR-12 và trả về claims tin cậy có `uid`, `admin is True`. A kiểm tra quyền trước khi gọi mạng. Chỉ bật khi quyền `api_refresh` cho `osm` đã được duyệt và adapter B đã được nghiệm thu. Mỗi yêu cầu tra ranh giới hành chính rồi lấy lại đúng các ID OSM hiện có của một trong năm địa phương. Mỗi truy vấn có timeout, giới hạn kích thước phản hồi và không tự lặp.

### Hợp đồng `RefreshLog` cho B (không phải code Firestore đã triển khai)

- `start(source: str, province: str) -> str`: trong một transaction Firestore, kiểm tra quyền tại dịch vụ máy chủ, đọc document khóa theo nguồn (không theo tỉnh), và ghi đặt chỗ cùng nhật ký lần yêu cầu. Không gọi API bên trong transaction. Đề xuất `refresh_state/{source_id}` làm khóa điều phối riêng, `import_runs/{run_id}` lưu nhật ký với loại `api_refresh`, `source_id`, tỉnh, thời điểm bắt đầu/kết thúc và trạng thái refresh riêng; B thống nhất trường bổ sung trong KTHT/data dictionary trước khi triển khai. Có thể dùng document điều phối chuyên biệt khác nhưng phải giữ tính nguyên tử. Không dùng khóa toàn cục trong Python hoặc cache làm khóa production.
- Giới hạn mặc định `COOLDOWN_SECONDS=60` từ lúc đặt chỗ, áp dụng chung mọi tỉnh và phiên cho một nguồn; `LEASE_SECONDS=300` bảo vệ yêu cầu đang chạy. Nếu chưa hết cooldown hoặc lease đang hoạt động, raise `RefreshBusy`. Nếu lease hết hạn, đánh dấu lần cũ `expired` và tạo lần mới trong cùng transaction. Dùng thời gian UTC đáng tin cậy phía backend, server timestamps cho nhật ký; kiểm tra sai lệch đồng hồ. Trả mã run duy nhất chỉ sau khi transaction được xác nhận; nếu lỗi/quota/kết quả commit không rõ thì từ chối gọi API và đối chiếu trạng thái, không retry mù.
- `finish(run_id: str, status: str) -> None`: transaction xác nhận run còn là chủ khóa của nguồn, đang chạy và chưa hết lease; lưu `failed` hoặc `preview_ready` và thời điểm kết thúc. Giải phóng quyền chạy của chính run, vẫn giữ mốc cooldown. Nếu run đã hết hạn hoặc bị thay thế, raise `RefreshBusy`, không đổi khóa của run mới. Nếu không xác nhận được ghi trạng thái, báo lỗi, không trả preview thành công và không tự gọi lại nguồn.
- Không lưu ID token/mật khẩu vào nhật ký. Quyền Admin và quyền nguồn phải kiểm tra lại trước thao tác ghi dữ liệu địa điểm sau preview. `preview_ready` không đồng nghĩa đã nhập thành công; nhật ký import thật dùng trạng thái/đếm riêng của B.
- Phần A cung cấp hợp đồng hàm, logic nghiệp vụ và đối tượng mô phỏng trong `tests/test_part_a.py`. Thành viên B triển khai bộ kết nối Firestore và kiểm thử tranh chấp giao dịch giữa nhiều phiên/tiến trình, quota, timeout, lease hết hạn, trạng thái thất bại, lỗi commit và quyền. Thành viên C hiển thị trạng thái chờ/bận/lỗi/xem trước. Không sử dụng cơ sở dữ liệu cục bộ thay thế Firestore.


`result` ghi mã lần yêu cầu, ngày tải, mốc dữ liệu của nguồn nếu có, số ID yêu cầu, ID thiếu/lỗi và phương án nhập. Nguồn mất kết nối hoặc phản hồi một phần báo lỗi. ID không còn trong kết quả được liệt kê để rà soát. Chỉ các thuộc tính OSM đã đối chiếu được đề xuất cập nhật. Giá, địa chỉ đã kiểm chứng, chỉnh sửa thủ công và phiên bản B đang quản lý được bảo vệ. Trạng thái `preview_ready` và `import_status='not_started'` cho C biết lúc nào có thể hiển thị bước xác nhận.

## Hồ sơ nguồn

| Nguồn | Nội dung dùng trong đồ án | Tài liệu đối chiếu |
|---|---|---|
| ViHoRec | Bản tương tác lịch sử từ 2011 đến 2023. Nhóm bỏ cột định danh người đánh giá, tính điểm theo từng nền tảng. Nhà công bố ghi CC BY-NC 4.0 | [Dataset card](https://huggingface.co/datasets/MinhDS/ViHoRec), [bài báo ViHoRec](https://arxiv.org/abs/2607.12946) |
| OpenStreetMap contributors | Tên, tỉnh theo truy vấn ranh giới, loại hình, tọa độ, địa chỉ nếu có, tag phí của nguồn. Ghi công OSM và thể hiện giấy phép ODbL khi sử dụng | [Giấy phép và cách ghi công](https://www.openstreetmap.org/copyright), [mức sử dụng Overpass](https://dev.overpass-api.de/overpass-doc/en/preface/commons.html) |
| HĐND TP. Đà Nẵng | Bốn mức vé phổ thông cùng điều kiện theo Nghị quyết 47/2026/NQ-HĐND. Mốc hiệu lực 10/06/2026. Các đối tượng có chính sách riêng nằm ngoài nhóm giá so sánh | [Hồ sơ văn bản và bản ký](https://1022.vn/van-ban-phap-quy/quy-dinh-muc-thu-doi-tuong-che-do-thu-nop-quan-ly-va-su-dung-phi-tham-quan-cac-cong-trinh-van-hoa-thuoc-bao-tang-da-nang-va-bao-tang-dieu-khac-cham-da-nang/) |

`handoff/data_sources.json` giữ metadata nguồn đã bàn giao. Việc xuất bản bộ dữ liệu kết hợp và nhập vào dự án chung chờ nhóm chốt quyền. Quy tắc xử lý ô CSV có tham khảo [OWASP CSV Injection](https://owasp.org/www-community/attacks/CSV_Injection).
