"""Reproduce the internal academic analysis from the local hash-checked handoff.
No network, Firestore, public CSV export or changes to handoff data.
"""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import statistics
from src.analytics import to_dataframe, calculate_statistics, filter_places, compare_places, map_points
from src.price_audit import price_observation_audit

ROOT = Path(__file__).resolve().parent


def build_report(root=ROOT):
    root = Path(root)
    manifest = json.loads((root/'handoff/manifest.json').read_text(encoding='utf-8'))
    quality = json.loads((root/'handoff/quality_report.json').read_text(encoding='utf-8'))
    records = []
    hashes = {}
    for name in ('hotels.json','attractions.json'):
        raw = (root/'handoff'/name).read_bytes()
        hashes[name] = sha256(raw).hexdigest()
        if hashes[name] != manifest['outputs'][name]:
            raise ValueError(f'Manifest dataset hash mismatch: {name}')
        records.extend(json.loads(raw))
    if len(records) != len({r['place_id'] for r in records}):
        raise ValueError('Duplicate place IDs')
    frame = to_dataframe(records)
    s = calculate_statistics(frame)
    if s != json.loads((root/'handoff/statistics.json').read_text(encoding='utf-8')):
        raise ValueError('Statistics differ from generated handoff')
    audit = price_observation_audit(records)
    hotels = frame[frame.kind.eq('hotel')]
    attractions = frame[frame.kind.eq('attraction')]
    vnb = next(g for g in s['hotel_price']['groups'] if g['price_conditions'].startswith('Vietnam Booking'))
    fee = next(g for g in s['attraction_price']['groups'] if g['price_conditions'].startswith('NQ 47/2026'))
    prices = hotels.loc[hotels.price_conditions.eq(vnb['price_conditions']), 'price_amount_vnd'].tolist()
    bands = [('Dưới 1 triệu',0,1000000),('1 đến dưới 2 triệu',1000000,2000000),('2 đến dưới 3 triệu',2000000,3000000),('3 đến dưới 5 triệu',3000000,5000000),('Từ 5 triệu',5000000,float('inf'))]
    nband = [(label,sum(lo<=p<hi for p in prices)) for label,lo,hi in bands]
    assert sum(n for _,n in nband)==len(prices)==vnb['n']
    vnb_sens = next(g for g in audit['hotel_price']['groups'] if g['price_conditions']==vnb['price_conditions'])
    selected = filter_places(frame, {'kind':'hotel','price_unit':'room/night','price_conditions':vnb['price_conditions'],'price_min':500000,'price_max':1000000})
    fee_selected = filter_places(frame,{'kind':'attraction','price_unit':'person/visit','price_conditions':fee['price_conditions'],'price_min':20000,'price_max':50000})
    pair = hotels[hotels.price_conditions.eq(vnb['price_conditions'])].groupby(['rating_source','scale_min','scale_max']).filter(lambda d: len(d)>=2)
    first = pair.iloc[0]
    ids = pair.loc[pair.rating_source.eq(first.rating_source)&pair.scale_min.eq(first.scale_min)&pair.scale_max.eq(first.scale_max),'place_id'].iloc[:2].tolist()
    comp = compare_places(frame, ids)
    assert comp['price_comparable'] and comp['rating_comparable']
    def num(n): return f'{n:,.0f}'.replace(',','.')
    def pct(n,d): return f'{100*n/d:.1f}%'.replace('.',',') if d else '—'
    lines = ['# Báo cáo phân tích dữ liệu — Phần A (FR-06)', '',
        'Vietnam Travel Analytics | COMP1804 | v3.3-RC5 Price Local Review | Phân tích nội bộ', '',
        '## 1. Phạm vi, phương pháp và chất lượng', '',
        f"Phân tích {s['total']} mã địa điểm từ snapshot RC5 đã kiểm tra SHA-256. Đơn vị phân tích là mã địa điểm, không phải số cơ sở duy nhất đã xác minh. Dùng Pandas và hàm `calculate_statistics`, không dùng dữ liệu giả hoặc Firestore làm nguồn cho báo cáo này.", '',
        f"Có {len(hotels)} khách sạn, {len(attractions)} điểm tham quan tại {len(s['by_province'])} tỉnh/thành. Dữ liệu gốc gồm {num(quality['reviews'])} lượt tương tác đánh giá lịch sử; tổng lượt thuộc điểm đại diện được chọn là {num(sum(x['representative_reviews'] for x in s['hotel_distributions']))}, không đồng nhất với tổng tương tác gốc.", '',
        '| Độ phủ | Khách sạn | Điểm tham quan |','|---|---:|---:|',
        f"| Giá hợp lệ theo hợp đồng dữ liệu | {s['hotel_price']['valid']}/{len(hotels)} ({pct(s['hotel_price']['valid'],len(hotels))}) | {s['attraction_price']['valid']}/{len(attractions)} ({pct(s['attraction_price']['valid'],len(attractions))}) |",
        f"| Tọa độ trong phạm vi hợp lệ | {s['coordinate_coverage']['hotel']['valid']}/{len(hotels)} | {s['coordinate_coverage']['attraction']['valid']}/{len(attractions)} |",
        f"| Điểm đánh giá đại diện | {s['hotel_rating']['valid']}/{len(hotels)} | Không áp dụng |", '',
        f"Có {s['hotel_price']['missing']+s['attraction_price']['missing']} mã thiếu giá. Không thay null bằng 0. Giá ứng viên chưa duyệt nằm ngoài thống kê chính thức. Có {int(attractions.area.isna().sum())} điểm tham quan chưa có khu vực. Tọa độ hợp lệ về phạm vi không đồng nghĩa đã kiểm chứng vị trí ngoài thực địa.", '',
        '## 2. Phân bố theo địa phương', '', '| Tỉnh/thành | Khách sạn | Có giá phòng | Điểm tham quan | Có giá vé | Tổng |','|---|---:|---:|---:|---:|---:|']
    for prov, total in s['by_province'].items():
        h = hotels[hotels.province.eq(prov)]; a = attractions[attractions.province.eq(prov)]
        lines.append(f'| {prov} | {len(h)} | {h.price_amount_vnd.notna().sum()} | {len(a)} | {a.price_amount_vnd.notna().sum()} | {total} |')
    lines += ['', 'Chênh lệch phản ánh phạm vi thu thập, không suy luận về nhu cầu du lịch, thị phần hay nguồn cung toàn tỉnh. Địa phương không có bản ghi một loại không có nghĩa ngoài thực tế không có loại đó.', '', '## 3. Giá phòng', '', f"Nhóm Vietnam Booking (giá từ, VND/phòng/đêm, ngày {vnb['period_start']}) có n={vnb['n']}, thấp nhất {num(vnb['min'])}, cao nhất {num(vnb['max'])}, trung bình {num(vnb['mean'])}, trung vị {num(statistics.median(prices))}.", '', '| Khoảng giá (VND) | Số mã | Tỷ lệ |','|---|---:|---:|']
    lines += [f'| {label} | {n} | {pct(n,len(prices))} |' for label,n in nband]
    lines += ['', 'Nhóm 1 đến dưới 2 triệu có nhiều mẫu nhất. Trung bình lớn hơn trung vị; nhóm giá cao ảnh hưởng đến trung bình. Mẫu không ngẫu nhiên, chưa xác nhận ngày ở/số khách/thuế/phòng trống. Không dùng kết quả làm dự báo giá.', '', 'Everland là một nhóm điều kiện riêng (n=1, 800.000 VND/phòng/đêm, hạng Superior No View Double); không gộp hoặc vẽ phân bố cho một mẫu.', '', '## 4. Điểm đánh giá khách sạn', '', '| Nguồn | Số mã | Thấp nhất | Cao nhất | Trung bình | Kỳ quan sát |','|---|---:|---:|---:|---:|---|']
    for g in s['hotel_rating']['groups']:
        lines.append(f"| {g['rating_source']} | {g['n']} | {g['min']:.2f} | {g['max']:.2f} | {g['mean']:.2f} | {g['period_start']} – {g['period_end']} |")
    lines += ['', 'Từng nguồn dùng thang 1–10, trọng số bằng nhau cho mỗi mã khách sạn. Không gộp các nền tảng, không xếp hạng nền tảng theo trung bình; mẫu và kỳ khác nhau.', '', '| Nguồn | 1–<6 | 6–<7 | 7–<8 | 8–<9 | 9–10 |','|---|---:|---:|---:|---:|---:|']
    for g in s['hotel_distributions']:
        lines.append('| '+g['rating_source']+' | '+' | '.join(str(x['hotels']) for x in g['score_bins'])+' |')
    lines += ['', '## 5. Điểm tham quan, loại hình và phí', '', '| Loại hình OSM | Số mã |','|---|---:|']+[f'| {k} | {v} |' for k,v in s['attraction_categories'].items()]
    lines += ['', '| Trạng thái phí do nguồn ghi nhận | Số mã |','|---|---:|']+[f'| {k} | {v} |' for k,v in s['attraction_fee_status'].items()]
    lines += ['', 'Các tag OSM không xác nhận giá hiện hành hoặc miễn phí; trường trạng thái phí độc lập với giá có nguồn riêng. Không suy ra “unknown” là miễn phí.', '', f"Nhóm phí phổ thông Đà Nẵng theo NQ 47/2026/NQ-HĐND có n={fee['n']}, min={num(fee['min'])}, max={num(fee['max'])}, mean={num(fee['mean'])} VND/người/lượt. Các {len(s['attraction_price']['groups'])} nhóm vé phân theo đơn vị và điều kiện; không tính một trung bình chung. Những vé gộp không cộng hai lần khi lập ngân sách.", '', '## 6. Phân tích độ nhạy và bản đồ', '', f"Theo báo cáo nghi trùng quan sát giá, loại riêng 8 quan sát khách sạn khỏi phép thử độ nhạy (không xóa ID). Nhóm Vietnam Booking thay từ n={vnb['n']}, mean={num(vnb['mean'])} sang n={vnb_sens['n']}, mean={num(vnb_sens['mean'])} VND/phòng/đêm. Chênh lệch {100*(vnb_sens['mean']/vnb['mean']-1):.2f}%. Có 2 quan sát vé chung lặp; chỉ loại trong báo cáo độ nhạy. Chưa xác nhận đồng nhất thực thể, vì vậy thống kê chuẩn vẫn theo mã.", '', f"Bản đồ có {len(map_points(frame))} mã có cặp tọa độ trong phạm vi. Các bản ghi thiếu tọa độ vẫn có trong danh sách. Không tạo tọa độ giả.", '', '## 7. Ví dụ sử dụng hàm cho B/C', '', f"- Lọc giá phòng Vietnam Booking từ 500.000 đến 1.000.000 VND (bao gồm hai đầu): {len(selected)} bản ghi. Không lấy nhóm Everland.", f"- Lọc nhóm phí phổ thông Đà Nẵng từ 20.000 đến 50.000 VND: {len(fee_selected)} bản ghi.", f"- So sánh hai ID cùng nhóm giá và cùng nền tảng/thang điểm: {len(comp['rows'])} bản ghi, `rating_comparable=True`, `price_comparable=True`.", '- Dùng cùng tập đã lọc của B cho Dashboard, bảng so sánh và bản đồ. `calculate_statistics` và `compare_places` chỉ nhận tập bản ghi; không đọc trực tiếp Firestore trong UI. Không vẽ phân bố giá cho nhóm một mẫu.', '', '## 8. Hạn chế và trạng thái triển khai', '', '- Đây là phân tích snapshot RC5 nội bộ, không phải kết quả Dashboard production. 49 tên chuẩn hóa; 360 điều kiện giá rút gọn, không gộp nhóm; 292 mã còn cờ xác minh; không xóa/gộp.', '- Giá quan sát và đánh giá lịch sử không phản ánh chắc chắn thị trường hiện tại. Còn thiếu dữ liệu và nghi alias; không kết luận quan hệ nhân quả, không ngoại suy toàn quốc.', ('- RC5 đã được thành viên A xác nhận nhóm phê duyệt cho Firebase thử nghiệm nội bộ theo đúng SHA-256; không mở thêm quyền xuất CSV công khai hoặc refresh API. Việc đối chiếu toàn bộ dữ liệu Firestore và quyền công bố nguồn vẫn riêng biệt.' if quality.get('seed_ready') and quality.get('cloud_write_authorized') else '- Phê duyệt seed RC4 không áp dụng RC5; quyền ghi cloud, xuất CSV công khai, refresh API vẫn riêng biệt. Không công bố file dữ liệu mới vào repo public khi chưa có quyền.'), '- B/C còn kiểm thử tích hợp trên Emulator và dữ liệu được phép; giữ schema 3.2 và API cũ.', '', '## 9. Tái lập và nguồn dữ liệu', '', '`python -X utf8 analysis_report.py` từ thư mục data_pipeline; đọc `handoff/hotels.json`, `attractions.json`, `statistics.json`, `quality_report.json` và `handoff/manifest.json`. Nguồn chi tiết và ngày quan sát nằm trong `handoff/data_sources.json` và từng bản ghi; nguồn giá theo nhóm trong `statistics.json`.', '', 'SHA-256 đối chiếu:', '']+[f'- `{name}`: `{h}`' for name,h in hashes.items()]
    return '\n'.join(lines)+'\n'

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, default=ROOT/'docs/phan_tich_RC5.md')
    args=p.parse_args()
    args.output.write_text(build_report(), encoding='utf-8')
    print(f'Internal analysis written: {args.output}')
