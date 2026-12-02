"""Pandas analysis of one filtered dataset. Functions do not mutate the caller's data."""
import math
import unicodedata

import pandas as pd

COLUMNS = ['place_id', 'name', 'kind', 'province', 'area', 'category', 'address', 'latitude', 'longitude',
           'fee_status', 'rating_score', 'rating_source', 'scale_min', 'scale_max', 'review_count',
           'rating_period', 'price_amount_vnd', 'price_unit', 'price_conditions', 'price_source_url']
PROVENANCE = ['source_name', 'source_url', 'fee_status_source', 'rating_source_url', 'price_observed_at']
RATING_GROUP = ['rating_source', 'scale_min', 'scale_max']
PRICE_GROUP = ['price_unit', 'price_conditions']
COUNT_BANDS = ['0', '1–9', '10–49', '50–99', '100+']


def normalize_text(value):
    if pd.isna(value):
        return ''
    chars = unicodedata.normalize('NFD', str(value).strip().casefold().replace('đ', 'd'))
    return ''.join(c for c in chars if unicodedata.category(c) != 'Mn')


def to_dataframe(records):
    rows = []
    for p in records:
        r, q = p.get('rating') or {}, p.get('price') or {}
        row = {k: p.get(k) for k in COLUMNS[:10]}
        row.update(rating_score=r.get('score'), rating_source=r.get('source_name'),
                   scale_min=r.get('scale_min'), scale_max=r.get('scale_max'),
                   review_count=r.get('review_count'), rating_period=r.get('period'),
                   price_amount_vnd=q.get('amount_vnd'), price_unit=q.get('unit'),
                   price_conditions=q.get('conditions'), price_source_url=q.get('source_url'),
                   source_name=p.get('source_name'), source_url=p.get('source_url'),
                   fee_status_source=p.get('fee_status_source'), rating_source_url=r.get('source_url'),
                   price_observed_at=q.get('observed_at'))
        rows.append(row)
    df = pd.DataFrame(rows, columns=[*COLUMNS, *PROVENANCE])
    for c in ['latitude', 'longitude', 'rating_score', 'scale_min', 'scale_max', 'review_count', 'price_amount_vnd']:
        df[c] = pd.to_numeric(df[c], errors='coerce')
    return df


def filter_places(df, filters):
    out = df.copy()
    for key in ('kind', 'province', 'area', 'category', 'fee_status', 'rating_source', 'price_unit', 'price_conditions'):
        value = filters.get(key)
        if value is not None and value != '':
            out = out.loc[out[key].eq(value)]
    if filters.get('query'):
        term = normalize_text(filters['query'])
        out = out.loc[out['name'].map(lambda name: term in normalize_text(name)).astype(bool)]
    for prefix, col, keys in [('rating', 'rating_score', RATING_GROUP), ('price', 'price_amount_vnd', ['kind', *PRICE_GROUP])]:
        low, high = filters.get(prefix + '_min'), filters.get(prefix + '_max')
        if low is None and high is None:
            continue
        bounds = [v for v in (low, high) if v is not None]
        if any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in bounds):
            raise ValueError('Invalid numeric bound')
        if low is not None and high is not None and low > high:
            raise ValueError('Invalid bounds')
        if out.empty:
            continue
        valid = out.dropna(subset=[col, *keys])
        if len(valid[keys].drop_duplicates()) != 1:
            raise ValueError('Choose one compatible ' + prefix + ' group with data')
        out = valid
        if low is not None:
            out = out.loc[out[col].ge(low)]
        if high is not None:
            out = out.loc[out[col].le(high)]
    return out.reset_index(drop=True)


def _summarize(df, col, keys):
    valid = df.dropna(subset=[col, *keys])
    groups = []
    for labels, part in valid.groupby(keys, sort=True):
        is_rating = col == 'rating_score'
        source_col = 'rating_source_url' if is_rating else 'price_source_url'
        sources = sorted(part[source_col].dropna().unique()) if source_col in part else []
        if is_rating:
            periods = part['rating_period'].dropna().astype(str).str.extract(
                r'^(\d{4}-\d{2}-\d{2})\s+[–-]\s+(\d{4}-\d{2}-\d{2})$').dropna()
            start = periods[0].min() if len(periods) else None
            end = periods[1].max() if len(periods) else None
        else:
            observed = pd.to_datetime(part.get('price_observed_at', pd.Series(dtype='object')),
                                      errors='coerce', utc=True)
            start = observed.min().date().isoformat() if observed.notna().any() else None
            end = observed.max().date().isoformat() if observed.notna().any() else None
        groups.append(dict(zip(keys, labels)) | {'n': len(part), 'min': float(part[col].min()),
                      'max': float(part[col].max()), 'mean': float(part[col].mean()),
                      'source_urls': sources, 'period_start': start, 'period_end': end})
    overall = {metric: groups[0][metric] if len(groups) == 1 else None for metric in ('min', 'max', 'mean')}
    return {'valid': len(valid), 'missing': len(df) - len(valid), 'groups': groups,
            'available': not valid.empty, **overall}


def hotel_distributions(df):
    """One representative observation per hotel. Fixed readable bands for the 1–10 scale; five equal bins for other scales."""
    hotels = df[df['kind'].eq('hotel')].drop_duplicates('place_id')
    valid = hotels.dropna(subset=['rating_score', *RATING_GROUP])
    result = []
    for labels, group in valid.groupby(RATING_GROUP, sort=True):
        source, low, high = labels
        if not low < high or not group.rating_score.between(low, high).all():
            raise ValueError('Rating outside its source scale')
        # [left, right), last bin includes the maximum exactly.
        edges = [1.0, 6.0, 7.0, 8.0, 9.0, 10.0] if (low, high) == (1, 10) else [float(low + (high - low) * i / 5) for i in range(5)] + [float(high)]
        scores = group['rating_score']
        score_bins = []
        for i, (left, right) in enumerate(zip(edges, edges[1:])):
            last = i == len(edges) - 2
            mask = scores.ge(left) & (scores.le(right) if last else scores.lt(right))
            score_bins.append({'lower': left, 'upper': right, 'upper_inclusive': last, 'hotels': int(mask.sum())})
        counts = group.review_count.dropna()
        bands = pd.cut(counts, [-1, 0, 9, 49, 99, float('inf')], labels=COUNT_BANDS)
        result.append({'rating_source': source, 'scale_min': float(low), 'scale_max': float(high),
                       'hotels': len(group), 'score_bins': score_bins,
                       'reviews_known': len(counts), 'reviews_missing': len(group) - len(counts),
                       'representative_reviews': int(counts.sum()) if len(counts) else None,
                       'review_count_bins': {band: int((bands == band).sum()) for band in COUNT_BANDS}})
    return result


def calculate_statistics(df):
    df = df.drop_duplicates('place_id')
    hotels, attractions = df[df.kind.eq('hotel')], df[df.kind.eq('attraction')]
    area_rows = []
    for (kind, province, area), part in df.groupby(['kind', 'province', 'area'], dropna=False):
        area_rows.append({'kind': kind, 'province': province, 'area': None if pd.isna(area) else area, 'n': len(part)})
    located = {kind: len(map_points(part)) for kind, part in [('hotel', hotels), ('attraction', attractions)]}
    fee_sources = []
    if 'source_name' in attractions:
        for (source, status), part in attractions.groupby(['source_name', 'fee_status'], dropna=False):
            fee_sources.append({'source_name': None if pd.isna(source) else source,
                                'status': 'unknown' if pd.isna(status) else status, 'n': len(part)})
    return {'total': len(df), 'by_kind': df.kind.value_counts().to_dict(),
            'by_province': df.province.value_counts().to_dict(), 'by_area': area_rows,
            'attraction_categories': attractions.category.fillna('Chưa có dữ liệu').value_counts().to_dict(),
            'attraction_fee_status': attractions.fee_status.fillna('unknown').value_counts().to_dict(),
            'attraction_fee_by_source': fee_sources,
            'coordinate_coverage': {kind: {'valid': located[kind], 'missing': len(part) - located[kind]}
                                    for kind, part in [('hotel', hotels), ('attraction', attractions)]},
            'hotel_rating': _summarize(hotels, 'rating_score', RATING_GROUP),
            'hotel_distributions': hotel_distributions(hotels),
            'hotel_price': _summarize(hotels, 'price_amount_vnd', PRICE_GROUP),
            'attraction_price': _summarize(attractions, 'price_amount_vnd', PRICE_GROUP)}


def compare_places(df, ids):
    if not 2 <= len(ids) <= 3 or len(set(ids)) != len(ids):
        raise ValueError('Select 2–3 distinct IDs')
    indexed = df.set_index('place_id')
    if not indexed.index.is_unique or not set(ids).issubset(indexed.index):
        raise ValueError('Unknown or duplicate place ID')
    chosen = indexed.loc[list(ids)].reset_index()
    if chosen.kind.nunique() != 1:
        raise ValueError('Mixed-kind selection')

    def compatible(col, keys):
        return bool(chosen[[col, *keys]].notna().all().all() and len(chosen[keys].drop_duplicates()) == 1)

    return {'rows': chosen,
            'rating_comparable': chosen.kind.iloc[0] == 'hotel' and compatible('rating_score', RATING_GROUP),
            'price_comparable': compatible('price_amount_vnd', PRICE_GROUP)}


def map_points(df):
    # Same plausibility envelope as the Vietnam collector.
    return df.loc[df.latitude.between(8, 24) & df.longitude.between(101, 112)].copy()
