"""FR-11 public CSV from the order and membership of the server's filtered result."""
import csv
import io
import re
import unicodedata
from datetime import date, datetime

if __package__ == 'data_pipeline.src':
    from ..collector_v2_1 import VIHOREC
else:  # Standalone pipeline entry points.
    from collector_v2_1 import VIHOREC
from .sources import FEES, LEGAL, OFFICIAL
from .enrichment import read_changes
from .enrichment_sources import registry, field_source
from functools import lru_cache

CREDITS = {
    'osm': '© OpenStreetMap contributors (ODbL 1.0) — https://www.openstreetmap.org/copyright',
    'vihorec': 'MinhDS / ViHoRec (CC BY-NC 4.0) — https://huggingface.co/datasets/MinhDS/ViHoRec',
    'dn_47_2026': 'HĐND thành phố Đà Nẵng, NQ 47/2026/NQ-HĐND',
}
CREDITS.update({sid: row['name'] + ' — ' + row['url'] for sid, row in registry().items()})


@lru_cache(maxsize=1)
def _enrichment_changes():
    return read_changes()


PUBLIC_FIELDS = ('name', 'kind', 'province', 'area', 'category', 'address', 'fee_status', 'fee_status_source',
                 'rating_score', 'rating_source', 'scale_min', 'scale_max', 'review_count', 'rating_period',
                 'rating_source_url', 'price_amount_vnd', 'price_unit', 'price_conditions', 'price_observed_at',
                 'price_source_url', 'source_name', 'source_url', 'attribution')


def _source_for_url(value):
    if value == VIHOREC:
        return 'vihorec'
    if value in (LEGAL, OFFICIAL):
        return 'dn_47_2026'
    if isinstance(value, str) and re.fullmatch(r'https://www\.openstreetmap\.org/(?:node|way|relation)/[1-9][0-9]*', value):
        return 'osm'
    raise PermissionError('Nguồn của thuộc tính chưa có trong danh mục xuất.')


def _public_row(p, approved):
    base = _source_for_url(p.get('source_url'))
    if p.get('source_id') != base:
        raise PermissionError('Nguồn địa điểm không khớp hồ sơ nguồn.')
    if base == 'osm' and p.get('source_url') != 'https://www.openstreetmap.org/' + str(p.get('external_id')):
        raise PermissionError('Mã ngoài OSM không khớp nguồn địa điểm.')
    dependencies = {base}
    r, q = p.get('rating') or {}, p.get('price') or {}
    if r:
        dependencies.add(_source_for_url(r.get('source_url')))
    if q:
        try:
            sid = _source_for_url(q.get('source_url'))
        except PermissionError:
            sid = field_source(p['place_id'], 'price', q.get('source_url'))
        dependencies.add(sid)
    fee_url = p.get('fee_status_source')
    if fee_url or p.get('fee_status') in ('osm_marked_paid', 'osm_marked_free'):
        dependencies.add(_source_for_url(fee_url))
    if base == 'osm' and p.get('external_id') in FEES and p.get('address'):
        dependencies.add('dn_47_2026')  # Four addresses came from the tariff document as well.
    if not dependencies.issubset(approved):
        raise PermissionError('Tập đã lọc có nguồn chưa được phép xuất.')
    row = {key: p.get(key) for key in ('name', 'kind', 'province', 'area', 'address', 'source_name', 'source_url')}
    # Do not attribute privately sourced locations to the original OSM or ViHoRec feed.
    change = _enrichment_changes().get(p['place_id'], {})
    for key in ('area', 'address'):
        if key not in change.get('sources', {}):
            continue
        sid = field_source(p['place_id'], key, change['sources'][key])
        if sid in approved and p.get(key) == change['fields'][key]:
            dependencies.add(sid)
        else:
            row[key] = None
    row.update(category=p.get('category') if p['kind'] == 'attraction' else None,
               fee_status=p.get('fee_status') if p['kind'] == 'attraction' else None, fee_status_source=fee_url,
               rating_score=r.get('score'), rating_source=r.get('source_name'), scale_min=r.get('scale_min'),
               scale_max=r.get('scale_max'), review_count=r.get('review_count'), rating_period=r.get('period'),
               rating_source_url=r.get('source_url'), price_amount_vnd=q.get('amount_vnd'), price_unit=q.get('unit'),
               price_conditions=q.get('conditions'), price_observed_at=q.get('observed_at'),
               price_source_url=q.get('source_url'), attribution=' | '.join(CREDITS[s] for s in sorted(dependencies)))
    return row


def _cell(value):
    if value is None:
        return ''
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        raise ValueError('Invalid public scalar')
    probe = unicodedata.normalize('NFKC', value)
    prefix = 0
    while prefix < len(probe) and (probe[prefix].isspace() or unicodedata.category(probe[prefix]) in ('Cc', 'Cf')):
        prefix += 1
    if (probe[prefix:prefix+1] in ('=', '+', '-', '@')
            or any(unicodedata.category(c) in ('Cc', 'Cf') for c in probe[:prefix])):
        # A visible text label survives a spreadsheet save/reopen. Leave the source untouched.
        return '[Text] ' + value
    return value


def export_filtered_csv(filtered, public_records, *, approved_sources=frozenset()):
    """Return UTF-8 BOM bytes. Both inputs and permitted source IDs come from B's service."""
    if not approved_sources or not set(approved_sources).issubset(CREDITS):
        raise PermissionError('Chưa có cấu hình nguồn được phép xuất.')
    ids = filtered['place_id'].tolist()
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate IDs in filtered result')
    records = list(public_records)
    current = {p['place_id']: p for p in records}
    if len(current) != len(records) or not set(ids).issubset(current):
        raise ValueError('Refresh the filtered result and its source snapshot')
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=PUBLIC_FIELDS, quoting=csv.QUOTE_ALL)
    writer.writeheader()
    for pid in ids:
        row = _public_row(current[pid], approved_sources)
        writer.writerow({key: _cell(row[key]) for key in PUBLIC_FIELDS})
    return buffer.getvalue().encode('utf-8-sig')
