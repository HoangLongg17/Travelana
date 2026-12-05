"""Recompute AC-01 / AC-04 with csv, Decimal and counters, then compare to the delivered Pandas results."""
import argparse
import csv
import json
from hashlib import sha256
import math
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from src.sources import CONDITIONS
from src.price_cleaning import restore_original_prices
from src.analytics import calculate_statistics, filter_places, to_dataframe
from src.import_adapter import preview_import, read_import

ROOT = Path(__file__).resolve().parent


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def checks(folder):
    hotels = load_json(folder / 'hotels.json')
    attractions = load_json(folder / 'attractions.json')
    stats = load_json(folder / 'statistics.json')
    quality = load_json(folder / 'quality_report.json')
    raw = read_csv(ROOT / 'data/input/vihorec_interactions_anonymous.csv')
    catalog = read_csv(ROOT / 'data/input/vihorec_hotels.csv')
    records = hotels + attractions
    rows = []

    def check(metric, scope, expected, actual):
        if isinstance(expected, (int, float, Decimal)) and not isinstance(expected, bool) and actual is not None:
            ok = math.isclose(float(expected), float(actual), rel_tol=1e-12, abs_tol=1e-12)
        else:
            ok = expected == actual
        rows.append((metric, scope, expected, actual, 'Đạt' if ok else 'Sai'))

    manifest = load_json(folder / 'manifest.json')
    for label, root in [('inputs', ROOT / 'data'), ('outputs', folder)]:
        items = manifest[label]
        matched = sum((root / name).is_file() and sha256((root / name).read_bytes()).hexdigest() == digest
                      for name, digest in items.items())
        check('Tệp khớp SHA-256', label, len(items), matched)
    check('ID duy nhất', 'Toàn bộ', len({p['place_id'] for p in records}), stats['total'])
    check('Số khách sạn', 'Danh mục ViHoRec', len({p['hotel_id'] for p in catalog}), stats['by_kind']['hotel'])
    raw_attractions = load_json(ROOT / 'data/snapshot/attractions.json')
    decisions = load_json(ROOT / 'data/enrichment/duplicate_audit.json')
    suppressed = {p for g in decisions if g['decision'] == 'group_in_preview_only'
                  for p in g['place_ids'] if p != g['display_representative_id']}
    rejects = load_json(folder / 'rejects.json')
    check('Bản ghi gộp hiển thị', 'OSM', len(suppressed), quality['suppressed_display_records'])
    check('Bản ghi loại vì thiếu tỉnh', 'OSM', sum(not p.get('province') for p in raw_attractions
          if p['place_id'] not in suppressed), len(rejects))
    check('Điểm tham quan hợp lệ', 'OSM', len(raw_attractions) - len(suppressed) - len(rejects), stats['by_kind']['attraction'])
    for province, count in sorted(Counter(p['province'] for p in records).items()):
        check('Số địa điểm', province, count, stats['by_province'].get(province))
    for kind, part in [('hotel', hotels), ('attraction', attractions)]:
        coords = sum(p['latitude'] is not None and p['longitude'] is not None and
                     8 <= p['latitude'] <= 24 and 101 <= p['longitude'] <= 112 for p in part)
        check('Tọa độ hợp lệ', kind, coords, stats['coordinate_coverage'][kind]['valid'])
        check('Thiếu khu vực chi tiết', kind, sum(not p.get('area') for p in part),
              sum(x['n'] for x in stats['by_area'] if x['kind'] == kind and x['area'] is None))
    for category, count in sorted(Counter(p['category'] for p in attractions).items()):
        check('Loại hình tham quan', category, count, stats['attraction_categories'].get(category))
    for status, count in sorted(Counter(p['fee_status'] for p in attractions).items()):
        check('Trạng thái phí OSM', status, count, stats['attraction_fee_status'].get(status))

    detail = defaultdict(lambda: defaultdict(list))
    for event in raw:
        detail[event['hotel_id']][event['source']].append(Decimal(event['rating']))
    representatives = defaultdict(list)
    mismatches = 0
    for hotel in hotels:
        platforms = detail[hotel['external_id']]
        platform = min(platforms, key=lambda k: (-len(platforms[k]), k))
        values = platforms[platform]
        mean = sum(values) / len(values)
        r = hotel['rating']
        mismatches += int(r['source_name'] != 'ViHoRec / ' + platform or r['review_count'] != len(values)
                          or not math.isclose(float(mean), r['score'], abs_tol=1e-12))
        representatives[platform].append((mean, len(values)))
    check('Sai khác điểm/nguồn/số lượt đại diện', '560 khách sạn', 0, mismatches)
    check('Lượt đánh giá gốc', 'Tất cả nền tảng', len(raw), quality['reviews'])
    by_platform = read_csv(folder / 'hotel_ratings_by_platform.csv')
    for src, n in sorted(Counter(x['source'] for x in raw).items()):
        check('Lượt gốc đầy đủ', src, n, sum(int(x['review_count']) for x in by_platform if x['platform'] == src))
    for group in stats['hotel_rating']['groups']:
        platform = group['rating_source'].split(' / ')[-1]
        samples = representatives[platform]
        scores = [v for v, _ in samples]
        dist = next(x for x in stats['hotel_distributions'] if x['rating_source'] == group['rating_source'])
        for metric, expected, key in [('Số khách sạn đại diện', len(scores), 'n'), ('Điểm thấp nhất', min(scores), 'min'),
                                      ('Điểm cao nhất', max(scores), 'max'), ('Điểm TB khách sạn', sum(scores) / len(scores), 'mean')]:
            check(metric, platform, expected, group[key])
        check('Lượt thuộc nhóm đại diện', platform, sum(n for _, n in samples), dist['representative_reviews'])
        if group['scale_min'] == 1 and group['scale_max'] == 10:
            check('Khoảng điểm cố định', platform, [(1, 6), (6, 7), (7, 8), (8, 9), (9, 10)],
                  [(b['lower'], b['upper']) for b in dist['score_bins']])
        check('Tổng số khách sạn trong các khoảng', platform, len(scores), sum(b['hotels'] for b in dist['score_bins']))
        for bucket in dist['score_bins']:
            lo, hi = Decimal(str(bucket['lower'])), Decimal(str(bucket['upper']))
            n = sum(lo <= x and (x <= hi if bucket['upper_inclusive'] else x < hi) for x in scores)
            check('Phân bố điểm', f'{platform} [{lo}, {hi}' + (']' if bucket['upper_inclusive'] else ')'), n, bucket['hotels'])
        spans = [(0, 0), (1, 9), (10, 49), (50, 99), (100, float('inf'))]
        for label, (lo, hi) in zip(('0', '1–9', '10–49', '50–99', '100+'), spans):
            check('Phân bố số lượt', f'{platform}, {label}', sum(lo <= n <= hi for _, n in samples),
                  dist['review_count_bins'][label])

    # Four amounts transcribed independently from the already reviewed tariff table.
    tariffs = {'way/302872188': 60000, 'way/1368599361': 50000, 'way/1574932306': 40000, 'way/595471597': 20000}
    priced = {p['external_id']: p['price']['amount_vnd'] for p in attractions if p['price']}
    for ext, amount in tariffs.items():
        check('Giá vé phổ thông (VND)', ext, amount, priced.get(ext))
    additions = load_json(ROOT / 'data/enrichment/20261203/bo_sung.json')
    source_records = records
    if quality.get('package_version') == '3.3-rc5-price':
        source_records, audit = restore_original_prices(records)
        recorded = read_csv(folder / 'review_only/price_conditions_before_after.csv')
        if recorded != [{k:str(v) for k,v in row.items()} for row in audit]:
            raise ValueError('Price conditions audit differs from reversible source mapping')
    by_id = {r['place_id']: r for r in source_records}
    check('Mã bổ sung duy nhất', 'Phần A', len(additions), len({r['place_id'] for r in additions}))
    mismatch = sum(any(by_id.get(r['place_id'], {}).get(k) != v for k, v in r['fields'].items())
                   for r in additions)
    check('Bản ghi sai khác so với dữ liệu bổ sung', 'Các trường mới', 0, mismatch)
    for kind, part in [('hotel', hotels), ('attraction', attractions)]:
        expected = sum(r['kind'] == kind and 'price' in r['fields'] for r in additions)
        if kind == 'attraction':
            expected += len(tariffs)
        price = stats[kind + '_price']
        check('Số mã có giá', kind, expected, price['valid'])
        check('Số mã thiếu giá', kind, len(part) - expected, price['missing'])
        check('Có dữ liệu giá', kind, expected > 0, price['available'])
        amounts = defaultdict(list)
        for place in part:
            q = place.get('price')
            if q:
                amounts[q['unit'], q['conditions']].append(q['amount_vnd'])
        groups = {(g['price_unit'], g['price_conditions']): g for g in price['groups']}
        check('Nhóm giá theo điều kiện', kind, set(amounts) == set(groups), True)
        for key, values in sorted(amounts.items()):
            group = groups.get(key, {})
            for field, value in [('n', len(values)), ('min', min(values)), ('max', max(values)),
                                 ('mean', sum(values) / len(values))]:
                check('Đối chiếu giá ' + field, kind + ' / ' + key[1], value, group.get(field))
    legacy = [g for g in stats['attraction_price']['groups'] if g['price_conditions'] == CONDITIONS]
    check('Nhóm bốn vé gốc', 'Đà Nẵng', 1, len(legacy))
    for key, expected in [('min', min(tariffs.values())), ('max', max(tariffs.values())),
                          ('mean', sum(tariffs.values()) / len(tariffs))]:
        check('Giá vé ' + key, 'Bốn vé gốc, VND/người/lượt', expected, legacy[0][key] if legacy else None)
    selected = filter_places(to_dataframe(records), {'kind': 'attraction', 'province': 'Đà Nẵng',
                                                     'price_conditions': CONDITIONS,
                                                     'price_min': 20000, 'price_max': 50000})
    selected_stats = calculate_statistics(selected)
    expected_fees = [v for v in tariffs.values() if 20000 <= v <= 50000]
    check('Số vé sau lọc', 'Đà Nẵng, 20.000–50.000', len(expected_fees), selected_stats['total'])
    check('Giá vé TB sau lọc', 'Đà Nẵng, 20.000–50.000',
          sum(expected_fees) / len(expected_fees), selected_stats['attraction_price']['groups'][0]['mean'])
    batch = read_import(folder / 'places_import.csv')
    first = preview_import(batch)
    again = preview_import(batch, first.inserts)
    check('Dự kiến thêm lần đầu', 'CSV kỹ thuật', len(records), first.counts['would_insert'])
    check('Dự kiến thêm lần hai', 'Cùng tập đã nhập giả định', 0, again.counts['would_insert'])
    check('Bỏ qua trùng lần hai', 'Cùng tập đã nhập giả định', len(records), again.counts['duplicate_count'])
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--handoff', type=Path, default=ROOT / 'handoff')
    parser.add_argument('--output', type=Path, default=ROOT / 'evidence' / 'doi_chieu_AC01_AC04.csv')
    args = parser.parse_args()
    results = checks(args.handoff)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(('Chỉ số', 'Phạm vi', 'Tính độc lập', 'Kết quả phần A', 'Đối chiếu'))
        writer.writerows(results)
    failed = [r for r in results if r[-1] != 'Đạt']
    print(f'{len(results) - len(failed)}/{len(results)} phép đối chiếu đạt. {args.output.name}')
    for row in failed:
        print(row)
    return bool(failed)


if __name__ == '__main__':
    raise SystemExit(main())
