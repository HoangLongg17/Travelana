"""Read business JSON/CSV and plan a Firestore import without performing any writes."""
import csv
import json
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from src.validation import BASE_FIELDS, FEE_FIELDS, REQUIRED, timestamp, validate_place

CSV_FIELDS = (*BASE_FIELDS, *FEE_FIELDS)


def write_import_csv(path, rows):
    """Lossless technical transport; structured fields retain JSON types."""
    with Path(path).open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in rows:
            item = {k: row.get(k) for k in CSV_FIELDS}
            for key in ('price', 'rating', 'manual_override'):
                item[key] = json.dumps(item[key], ensure_ascii=False, allow_nan=False)
            writer.writerow(item)


def read_import(path):
    """Read the whole file before preparing a plan. Row-level type errors go to preview."""
    path = Path(path)
    with path.open(encoding='utf-8-sig', newline='') as f:
        if path.suffix.lower() == '.json':
            rows = json.load(f)
            if not isinstance(rows, list):
                raise ValueError('Expected a JSON array of places')
            return rows
        if path.suffix.lower() != '.csv':
            raise ValueError('Expected .csv or .json')
        reader = csv.DictReader(f, strict=True)
        headers = reader.fieldnames or []
        if not set(REQUIRED).issubset(headers) or len(set(headers)) != len(headers):
            raise ValueError('Missing or duplicate import CSV headers')
        if any(key.startswith(('rating_', 'price_')) for key in headers):
            raise ValueError('Use places_import.csv for nested price and rating')
        return list(reader)


def _record(row):
    if not isinstance(row, dict) or None in row:
        raise ValueError('Invalid row shape')
    p = {key: (None if value == '' else value) for key, value in row.items()}
    for key in ('rating', 'price', 'manual_override'):
        if isinstance(p.get(key), str):
            try:
                p[key] = json.loads(p[key])
            except ValueError:
                raise ValueError(f'Invalid JSON in {key}') from None
    for key in ('latitude', 'longitude'):
        if isinstance(p.get(key), str):
            try:
                p[key] = float(p[key])
            except ValueError:
                raise ValueError(f'Invalid {key}') from None
    return p


def firestore_payload(place):
    """Return Python UTC datetimes accepted by Firestore. B assigns server audit fields."""
    p = deepcopy(place)
    p['collected_at'] = timestamp(p['collected_at'], 'collected_at')
    if p.get('price') and p['price'].get('observed_at') is not None:
        p['price']['observed_at'] = timestamp(p['price']['observed_at'], 'price.observed_at', allow_date=True)
    return p


def _identity(p):
    return (p['source_id'], p['external_id']) if p.get('external_id') else None


def _content(p):
    # A newer collection time alone does not change the business record.
    return {k: p.get(k) for k in CSV_FIELDS if k not in ('collected_at', 'manual_override')}


@dataclass
class ImportPreview:
    counts: dict
    inserts: list
    updates: list
    skipped: list
    rejected: list
    coverage: dict


def preview_import(rows, existing=(), *, mode='skip', reviewed_free=frozenset()):
    """existing must contain complete server documents, including manual_override/updated_at."""
    if mode not in ('skip', 'update'):
        raise ValueError('Invalid import mode')
    existing = list(existing)
    current = {p['place_id']: p for p in existing}
    if len(current) != len(existing):
        raise ValueError('Duplicate IDs in existing snapshot')
    by_external = defaultdict(set)
    for p in existing:
        if _identity(p):
            by_external[_identity(p)].add(p['place_id'])
    valid, rejected, variants = [], [], defaultdict(list)
    count = 0
    for count, row in enumerate(rows, start=1):
        try:
            p = firestore_payload(validate_place(_record(row), reviewed_free=reviewed_free))
        except (ValueError, TypeError, OverflowError) as exc:
            rejected.append({'row': count, 'reason': str(exc)})
            continue
        valid.append((count, p))
        variants[p['place_id']].append(p)
        if _identity(p):
            by_external[_identity(p)].add(p['place_id'])
    conflicting = {pid for pid, group in variants.items() if any(p != group[0] for p in group[1:])}
    inserts, updates, skipped, seen = [], [], [], set()
    coverage = {k: dict(records=0, rated=0, priced=0, coordinates=0) for k in ('hotel', 'attraction')}
    for idx, p in valid:
        pid = p['place_id']
        note = {'row': idx, 'place_id': pid}
        previous = current.get(pid)
        if (pid in conflicting or (_identity(p) and len(by_external[_identity(p)]) != 1)
                or (previous is not None and (_identity(previous) != _identity(p)
                    or previous.get('source_id') != p['source_id'] or previous.get('kind') != p['kind']))):
            rejected.append({**note, 'reason': 'identity_or_content_conflict'})
            continue
        if pid in seen:
            skipped.append({**note, 'reason': 'repeated_input'})
            continue
        seen.add(pid)
        c = coverage[p['kind']]
        c['records'] += 1
        for metric, field in [('rated', 'rating'), ('priced', 'price'), ('coordinates', 'latitude')]:
            c[metric] += int(p[field] is not None)
        if previous is None:
            inserts.append(p)
            continue
        if previous.get('manual_override') is not False:
            reason = 'manual_or_unknown_override'
        elif mode == 'skip':
            reason = 'existing'
        elif _content(firestore_payload(previous)) == _content(p):
            reason = 'unchanged'
        elif previous.get('updated_at') is None:
            reason = 'missing_version'
        else:
            updates.append({'place': p, 'expected_updated_at': previous['updated_at']})
            continue
        skipped.append({**note, 'reason': reason})
    counts = {'input_count': count, 'valid_count': count - len(rejected), 'would_insert': len(inserts),
              'would_update': len(updates), 'duplicate_count': len(skipped), 'rejected_count': len(rejected)}
    return ImportPreview(counts, inserts, updates, skipped, rejected, coverage)
