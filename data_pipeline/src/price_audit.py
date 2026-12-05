"""Separate price-observation sensitivity analysis; never merge place IDs or ratings."""
import json
from collections import defaultdict
from .analytics import calculate_statistics, to_dataframe

SHARED_TICKETS = (frozenset(('way/37933256', 'way/37933258')),
                  frozenset(('node/4171971289', 'node/10709738006')))


def price_observation_audit(records):
    records = list(records)
    groups = defaultdict(list)
    for p in records:
        q = p.get('price')
        if not q:
            continue
        key = json.dumps(q, sort_keys=True, ensure_ascii=False, default=str)
        if p['kind'] == 'hotel' and p.get('address'):
            groups[('suspected_hotel_alias', p['province'], p['address'], key)].append(p)
        elif p['kind'] == 'attraction':
            for i, ids in enumerate(SHARED_TICKETS):
                if p['external_id'] in ids:
                    groups[('shared_ticket', i, key)].append(p)
    excluded, audit = set(), []
    for key, items in groups.items():
        if len(items) < 2:
            continue
        items = sorted(items, key=lambda p: p['external_id'])
        excluded.update(p['place_id'] for p in items[1:])
        audit.append({'reason': key[0], 'source_url': items[0]['price']['source_url'],
                      'records': [{k:p[k] for k in ('place_id','external_id','name')} for p in items],
                      'representative_for_price_only': items[0]['place_id'],
                      'excluded_from_sensitivity_price_only': [p['place_id'] for p in items[1:]]})
    # Mask repeated observations only for this alternate report. Neither input nor standard stats are modified.
    frame = to_dataframe([dict(p, price=None) if p['place_id'] in excluded else p for p in records])
    alt = calculate_statistics(frame)
    for kind in ('hotel','attraction'):
        metric = alt[kind+'_price']
        suppressed = sum(p['place_id'] in excluded and p['kind']==kind for p in records)
        metric['repeated_observations_excluded'] = suppressed
        metric['missing'] -= suppressed  # suppressed observations are NOT genuinely missing data
    return {'status':'sensitivity_only_pending_identity_review',
            'policy':'Same complete price observation and address/province for suspected hotel aliases; explicit shared tickets only. Not a confirmed unique-property count. Standard statistics are record-based.',
            'groups':audit, 'hotel_price':alt['hotel_price'], 'attraction_price':alt['attraction_price']}
