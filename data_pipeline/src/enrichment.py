"""Apply the 2026-12-03 Part A observations to empty fields of existing records."""
import csv
import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from .validation import validate_place

DIRECTORY = Path(__file__).resolve().parents[1] / 'data' / 'enrichment' / '20261203'
IDENTITY = ('place_id', 'external_id', 'name', 'kind', 'province')
FIELDS = ('area', 'address', 'category', 'description', 'latitude', 'longitude', 'price')


def read_changes(directory=DIRECTORY):
    changes = json.loads((directory / 'bo_sung.json').read_text(encoding='utf-8-sig'))
    indexed = {item['place_id']: item for item in changes}
    if len(indexed) != len(changes):
        raise ValueError('Trùng place_id trong dữ liệu bổ sung.')
    return indexed


def fill_empty(place, change):
    """Return a copy. A recorded coordinate pair is always applied together."""
    result = dict(place)
    if any(change[key] != place[key] for key in IDENTITY):
        raise ValueError('Sai thông tin nhận diện ở ' + place['place_id'])
    fields, sources = change['fields'], change['sources']
    if not fields or not set(fields).issubset(FIELDS) or set(fields) != set(sources):
        raise ValueError('Trường bổ sung hoặc nguồn không hợp lệ.')
    if any(not url.startswith('https://') or not urlsplit(url).hostname for url in sources.values()):
        raise ValueError('Thiếu đường dẫn nguồn.')
    if 'price' in fields and fields['price']['source_url'] != sources['price']:
        raise ValueError('Nguồn giá không khớp.')
    if ('latitude' in fields) != ('longitude' in fields):
        raise ValueError('Thiếu một thành phần tọa độ.')
    if place.get('manual_override') is not False:
        return result
    for key, value in fields.items():
        if key in ('latitude', 'longitude') and any(place.get(k) is not None for k in ('latitude', 'longitude')):
            continue
        if place[key] is None and value is not None:
            result[key] = value
    validate_place(result)
    return result


def enrich(records, review_dir, directory=DIRECTORY):
    changes = read_changes(directory)
    with (directory / 'doi_chieu_bo_sung.csv').open(encoding='utf-8-sig', newline='') as stream:
        notes = list(csv.DictReader(stream))
    audit = {r['place_id']: r for r in notes}
    ids = {p['place_id'] for p in records}
    if len(ids) != len(records) or len(audit) != len(notes) or ids != set(audit) or not set(changes) <= ids:
        raise ValueError('Danh mục mã không khớp đợt bổ sung. Hãy kiểm tra lại nguồn.')
    output, report = [], []
    for place in records:
        pid = place['place_id']
        row = dict(audit[pid])
        if any(row[k] != place[k] for k in IDENTITY):
            raise ValueError('Mã và thông tin đối chiếu không khớp ở ' + pid)
        new = fill_empty(place, changes[pid]) if pid in changes else dict(place)
        added = [key for key in FIELDS if new[key] != place[key]]
        missing = [key for key in FIELDS if new[key] is None]
        row['da_bo_sung'] = ' | '.join(added)
        row['con_trong'] = ' | '.join(missing)
        if new['price'] is not None:
            row.update(tinh_trang_gia='Đã bổ sung' if 'price' in added else 'Có sẵn',
                       ly_do_thieu_gia='', nguon_gia=new['price']['source_url'])
        elif place.get('manual_override'):
            row.update(tinh_trang_gia='Chờ kiểm tra', ly_do_thieu_gia='Giữ bản chỉnh tay.')
        output.append(new)
        report.append(row)
    review_dir.mkdir(parents=True, exist_ok=True)
    gaps = [r for r in report if r['con_trong']]
    prices = [r for r in gaps if 'price' in r['con_trong'].split(' | ')]
    for name, rows in [('doi_chieu_bo_sung', report), ('con_thieu', gaps), ('con_thieu_gia', prices)]:
        with (review_dir / (name + '.csv')).open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(report[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
    return output, {
        'observed_date': '2026-12-03',
        'changed_records': sum(bool(r['da_bo_sung']) for r in report),
        'missing_price': len(prices),
        'pending_price_review': sum(r['tinh_trang_gia'] == 'Chờ kiểm tra' for r in prices),
        'field_sources': 'data/enrichment/20261203/bo_sung.json',
        'missing_report': 'review_only/con_thieu.csv',
    }


@lru_cache(maxsize=1)
def internal_public_columns():
    """Columns populated by private review data lack approval for public CSV."""
    return {pid: set(item['fields']) & {'area', 'address'}
            for pid, item in read_changes().items()}
