"""Validation shared by offline ETL and the import preview; no database calls."""
from datetime import date, datetime, time, timezone
from math import isfinite
from numbers import Real
from urllib.parse import urlsplit

if __package__ == 'data_pipeline.src':
    from ..collector_v2_1 import PROVINCES, coord_valid
else:  # Standalone pipeline entry points in data_pipeline/.
    from collector_v2_1 import PROVINCES, coord_valid

REQUIRED = ('place_id', 'name', 'kind', 'province', 'source_id', 'source_name', 'source_url', 'collected_at')
TEXT_FIELDS = ('area', 'category', 'address', 'description', 'external_id')
BASE_FIELDS = (*REQUIRED, *TEXT_FIELDS, 'latitude', 'longitude', 'manual_override', 'price', 'rating')
FEE_FIELDS = ('fee_status', 'fee_status_source')
PRICE_FIELDS = ('amount_vnd', 'unit', 'conditions', 'observed_at', 'source_url')
RATING_FIELDS = ('score', 'scale_min', 'scale_max', 'review_count', 'period', 'source_name', 'source_url')


def timestamp(value, field, *, allow_date=False):
    if isinstance(value, str):
        try:
            if allow_date and len(value) == 10:
                value = datetime.combine(date.fromisoformat(value), time.min, timezone.utc)
            else:
                value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            raise ValueError(f'Invalid {field}') from None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f'Invalid {field}')
    return value.astimezone(timezone.utc)


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'Missing {field}')
    return value.strip()


def _url(value, field):
    value = _text(value, field)
    parsed = urlsplit(value)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None or any(c.isspace() for c in value):
        raise ValueError(f'Invalid {field}')
    return value


def _number(value, field):
    if isinstance(value, bool) or not isinstance(value, Real) or not isfinite(value):
        raise ValueError(f'Invalid {field}')
    return value


def validate_rating(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Invalid rating')
    r = {key: value.get(key) for key in RATING_FIELDS}
    for key in ('score', 'scale_min', 'scale_max'):
        _number(r[key], key)
    if not (r['scale_min'] < r['scale_max'] and r['scale_min'] <= r['score'] <= r['scale_max']):
        raise ValueError('Invalid score')
    n = r['review_count']
    if n is not None and (type(n) is not int or n < 0):
        raise ValueError('Invalid review_count')
    if r['period'] is not None:
        r['period'] = _text(r['period'], 'rating.period')
    r['source_name'] = _text(r['source_name'], 'rating.source_name')
    r['source_url'] = _url(r['source_url'], 'rating.source_url')
    return r


def validate_price(value, place_id, kind, reviewed_free):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Invalid price')
    q = {key: value.get(key) for key in PRICE_FIELDS}
    amount = _number(q['amount_vnd'], 'price.amount_vnd')
    unit = 'room/night' if kind == 'hotel' else 'person/visit'
    if amount < 0 or q['unit'] != unit:
        raise ValueError('Invalid price amount or unit')
    q['conditions'] = _text(q['conditions'], 'price.conditions')
    q['source_url'] = _url(q['source_url'], 'price.source_url')
    if amount == 0 and (place_id, q['source_url'], q['conditions']) not in reviewed_free:
        raise ValueError('Missing reviewed free-entry evidence')
    if q['observed_at'] is not None:
        timestamp(q['observed_at'], 'price.observed_at', allow_date=True)
    return q


def validate_fee_status(status, source):
    status = status or 'unknown'
    if status not in ('unknown', 'osm_marked_paid', 'osm_marked_free'):
        raise ValueError('Invalid fee_status')
    if source is not None or status != 'unknown':
        source = _url(source, 'fee_status_source')
    return status, source


def validate_place(data, *, reviewed_free=frozenset()):
    """Return a separate business document. reviewed_free is supplied by the server."""
    if not isinstance(data, dict):
        raise ValueError('Expected a place object')
    p = {key: data.get(key) for key in BASE_FIELDS}
    for key in REQUIRED:
        if key != 'collected_at':
            p[key] = _text(p[key], key)
    timestamp(p['collected_at'], 'collected_at')
    if p['kind'] not in ('hotel', 'attraction'):
        raise ValueError('Invalid kind')
    if p['province'] not in PROVINCES:
        raise ValueError('Unknown province')
    pid = p['place_id']
    if '/' in pid or pid in ('.', '..') or (pid.startswith('__') and pid.endswith('__')) or len(pid.encode()) > 1500:
        raise ValueError('Invalid place_id')
    p['source_url'] = _url(p['source_url'], 'source_url')
    for key in TEXT_FIELDS:
        if p[key] is not None:
            p[key] = _text(p[key], key)
    lat, lon = p['latitude'], p['longitude']
    if (lat is None) != (lon is None):
        raise ValueError('Incomplete coordinates')
    if lat is not None:
        _number(lat, 'latitude')
        _number(lon, 'longitude')
        if not coord_valid(lat, lon):
            raise ValueError('Coordinates outside the survey envelope')
    p['manual_override'] = data.get('manual_override', False)
    if type(p['manual_override']) is not bool:
        raise ValueError('Invalid manual_override')
    p['rating'] = validate_rating(p['rating'])
    p['price'] = validate_price(p['price'], pid, p['kind'], reviewed_free)
    if p['kind'] == 'attraction':
        p['fee_status'], p['fee_status_source'] = validate_fee_status(data.get('fee_status'), data.get('fee_status_source'))
    return p
