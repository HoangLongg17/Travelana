"""Exact URL registry for the selected offline enrichment; not a permission grant."""
from collections import defaultdict
from functools import lru_cache
from urllib.parse import urlsplit
import re
from .enrichment import read_changes

NAMES = {'www.vietnambooking.com': 'Vietnam Booking', 'www.everlandhotel.com.vn': 'Everland Hotel',
         'hotelmix.vn': 'Hotelmix', 'staynow.vn': 'StayNow', 'www.ivivu.com': 'iVIVU',
         'dalat.vn': 'Cổng du lịch Đà Lạt', 'github.com': 'Vietnamese Provinces Database (Thang Le Quoc)',
         'www.wikidata.org': 'Wikidata'}


def _host(url):
    host = urlsplit(url).hostname
    if not host:
        raise ValueError('Missing enrichment source host')
    return 'hotelmix.vn' if host.endswith('.hotelmix.vn') else host


def _id(host):
    return 'enrich_' + re.sub(r'[^a-z0-9]+', '_', host).strip('_')


@lru_cache(maxsize=1)
def registry():
    """Registry derived only from exact URLs in the input snapshot, never wildcard URL approval."""
    grouped = defaultdict(lambda: {'urls': set(), 'fields': set()})
    for change in read_changes().values():
        for field, url in change['sources'].items():
            item = grouped[_host(url)]
            item['urls'].add(url)
            item['fields'].add(field)
    result = {}
    for host, item in sorted(grouped.items()):
        sid = _id(host)
        if sid in result:
            raise ValueError('Source ID collision')
        urls = sorted(item['urls'])
        result[sid] = {'source_id': sid, 'name': NAMES.get(host, host),
                       'url': urls[0] if len(urls) == 1 else 'https://' + host + '/',
                       'license': 'review_required', 'scope': 'Bổ sung: ' + ', '.join(sorted(item['fields'])),
                       'collected_at': '2026-12-03T00:00:00+00:00',
                       'notes': 'Ngày quan sát 03/12/2026; giờ không xác định. URL theo từng trường trong bo_sung.json; chưa duyệt quyền tái sử dụng hoặc công bố.'}
    return result


@lru_cache(maxsize=1)
def _changes():
    return read_changes()


def field_source(place_id, field, url):
    """Require the exact selected field/ID/URL association, not just a known domain."""
    if not isinstance(url, str) or _changes().get(place_id, {}).get('sources', {}).get(field) != url:
        raise PermissionError('Nguồn bổ sung chưa khớp mã, trường và URL đã lưu.')
    sid = _id(_host(url))
    if sid not in registry():
        raise PermissionError('Nguồn bổ sung chưa có hồ sơ.')
    return sid


def source_metadata():
    return [dict(row) for row in registry().values()]
