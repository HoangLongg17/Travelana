"""Admin-requested refresh of the project's known OSM places. Produces an import preview."""
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from typing import Protocol

if __package__ == 'data_pipeline.src':
    from ..collector_v2_1 import OSM, osm_element, province_name
else:  # Standalone pipeline commands.
    from collector_v2_1 import OSM, osm_element, province_name
from .import_adapter import ImportPreview, preview_import
from .sources import FEES
from .validation import timestamp

SCOPES = ('Hà Nội', 'Huế', 'Hải Phòng', 'Đà Nẵng', 'Thành phố Hồ Chí Minh')
EXTERNAL_ID = re.compile(r'(node|way|relation)/([1-9][0-9]*)')
MAX_RESPONSE = 8 * 1024 * 1024
API_TIMEOUT = 45


class SourceError(RuntimeError):
    pass


class SourceRateLimited(SourceError):
    pass


class RefreshBusy(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _query(ql):
    req = Request(OSM, data=urlencode({'data': ql}).encode('ascii'),
                  headers={'User-Agent': 'VietnamTravelAnalytics/3.2 (academic; manual refresh)',
                           'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
    try:
        with build_opener(_NoRedirect).open(req, timeout=API_TIMEOUT) as response:
            payload = response.read(MAX_RESPONSE + 1)
        if len(payload) > MAX_RESPONSE:
            raise SourceError('Phản hồi vượt giới hạn kích thước.')
        result = json.loads(payload)
    except HTTPError as exc:
        exc.close()
        if exc.code == 429:
            raise SourceRateLimited('Overpass đang giới hạn số yêu cầu. Hãy thử lại sau.') from exc
        raise SourceError('Không tải được phản hồi Overpass hợp lệ.') from exc
    except (ValueError, OSError) as exc:
        raise SourceError('Không tải được phản hồi Overpass hợp lệ.') from exc
    if not isinstance(result, dict) or result.get('remark') or not isinstance(result.get('elements'), list):
        raise SourceError('Overpass trả kết quả thiếu hoặc sai định dạng.')
    return result


def fetch_osm_scope(province, external_ids, *, query=_query):
    """Two sequential bounded requests: identify the current boundary, then fetch known IDs inside it."""
    if province not in SCOPES or not external_ids:
        raise ValueError('Phạm vi hoặc danh sách ID OSM không hợp lệ.')
    by_type = {'node': [], 'way': [], 'relation': []}
    for value in sorted(external_ids):
        match = EXTERNAL_ID.fullmatch(value)
        if not match:
            raise ValueError('Mã ngoài OSM không hợp lệ.')
        by_type[match[1]].append(match[2])
    discovery = query('[out:json][timeout:25];area["ISO3166-1"="VN"]["admin_level"="2"]->.vn;'
                      'rel["boundary"="administrative"]["admin_level"="4"](area.vn);out tags;')
    if not isinstance(discovery, dict) or discovery.get('remark') or not isinstance(discovery.get('elements'), list):
        raise SourceError('Overpass trả danh sách ranh giới không hợp lệ.')
    boundaries = set()
    for e in discovery['elements']:
        if not isinstance(e, dict) or not isinstance(e.get('tags', {}), dict):
            raise SourceError('Thông tin ranh giới từ Overpass sai định dạng.')
        tags = e.get('tags') or {}
        if (e.get('type') == 'relation' and type(e.get('id')) is int and e['id'] > 0
                and province_name(tags.get('name:vi') or tags.get('name')) == province):
            boundaries.add(e['id'])
    if len(boundaries) != 1:
        raise SourceError('Không xác định duy nhất ranh giới tỉnh từ Overpass.')
    area_id = 3600000000 + boundaries.pop()
    selectors = ''.join(f"{kind}(id:{','.join(ids)})(area.p);" for kind, ids in by_type.items() if ids)
    return query(f'[out:json][timeout:25];area({area_id})->.p;({selectors});out center;')


COOLDOWN_SECONDS = 60
LEASE_SECONDS = 300


class RefreshLog(Protocol):
    """Backend-owned shared request ledger. A provides no database implementation.

    start: atomically reserve a source-wide slot, persist a run, and return its ID.
    Raise RefreshBusy if cooldown or an active lease blocks the request. Propagate
    storage errors (fail closed); never return an uncommitted reservation.
    finish: atomically transition only the matching running run; never release
    another run's lease. Reject an expired/superseded run (RefreshBusy), so
    a stale preview is not returned. See docs/tich_hop.md for the contract.
    """

    def start(self, source: str, province: str) -> str: ...

    def finish(self, run_id: str, status: str) -> None: ...


@dataclass
class RefreshPreview:
    run_id: str
    source_id: str
    province: str
    fetched_at: str
    source_timestamp: str | None
    requested: int
    missing: list
    invalid: list
    plan: ImportPreview
    status: str = 'preview_ready'
    import_status: str = 'not_started'


def _merge_osm(old, new):
    # OSM refresh owns only the OSM attributes; retain verified prices and addresses.
    merged = dict(old)
    for key in ('name', 'category', 'latitude', 'longitude', 'collected_at'):
        merged[key] = new[key]
    if not old.get('address') and new['external_id'] not in FEES:
        merged['address'] = new.get('address')
    fee = new.get('osm_fee')
    conditional = new.get('osm_charge_conditional') or new.get('osm_fee_conditional')
    status = 'unknown'
    if not conditional and fee == 'no' and not new.get('osm_charge'):
        status = 'osm_marked_free'
    elif not conditional and fee == 'yes':
        status = 'osm_marked_paid'
    merged.update(fee_status=status, fee_status_source=new['source_url'] if status != 'unknown' else None)
    return merged


def request_refresh(token, source_id, province, existing, *, verify_admin, approved_sources, log,
                    fetch=fetch_osm_scope, prepare_preview=None, reviewed_free=frozenset()):
    """B injects its trusted, revocation-aware verifier; it returns verified claims or raises."""
    try:
        claims = verify_admin(token) if token else None
    except Exception:
        raise PermissionError('Phiên Admin không hợp lệ.') from None
    if not isinstance(claims, dict) or claims.get('admin') is not True or not claims.get('uid'):
        raise PermissionError('Yêu cầu quyền Admin đã xác minh.')
    if source_id != 'osm' or source_id not in approved_sources or province not in SCOPES:
        raise PermissionError('Nguồn hoặc phạm vi chưa được phép cập nhật.')
    scoped = [p for p in existing if p.get('kind') == 'attraction' and p.get('source_id') == source_id
              and p.get('province') == province]
    known = {}
    for p in scoped:
        ext = p.get('external_id')
        if (not isinstance(ext, str) or not EXTERNAL_ID.fullmatch(ext) or ext in known
                or p.get('source_url') != 'https://www.openstreetmap.org/' + ext):
            raise ValueError('Danh tính bản ghi OSM chưa nhất quán.')
        known[ext] = p
    if not known:
        raise ValueError('Phạm vi chưa có bản ghi OSM.')
    # No local or implicit fallback: B must supply a durable shared ledger.
    if not callable(getattr(log, "start", None)) or not callable(getattr(log, "finish", None)):
        raise TypeError("Cần backend refresh log theo hợp đồng Firestore.")
    run_id = log.start(source_id, province)
    if not isinstance(run_id, str) or not run_id.strip():
        raise RuntimeError("Backend chưa xác nhận mã yêu cầu cập nhật.")
    try:
        response = fetch(province, set(known))
        if not isinstance(response, dict) or response.get('remark') or not isinstance(response.get('elements'), list):
            raise SourceError('Phản hồi nguồn chưa đầy đủ.')
        metadata = response.get('osm3s') or {}
        if not isinstance(metadata, dict):
            raise SourceError('Mốc dữ liệu Overpass sai định dạng.')
        source_timestamp = metadata.get('timestamp_osm_base')
        if source_timestamp is not None:
            try:
                timestamp(source_timestamp, 'timestamp_osm_base')
            except ValueError as exc:
                raise SourceError('Mốc dữ liệu Overpass sai định dạng.') from exc
        fetched_at = datetime.now(timezone.utc).isoformat()
        old_ids = {key: p['place_id'] for key, p in known.items()}
        seen, invalid, rows = set(), [], []
        for element in response['elements']:
            if not isinstance(element, dict):
                raise SourceError('Phần tử OSM sai định dạng.')
            ext = f"{element.get('type')}/{element.get('id')}"
            if ext not in known or ext in seen:
                raise SourceError('Phản hồi chứa ID ngoài yêu cầu hoặc bị lặp.')
            seen.add(ext)
            try:
                new = osm_element(element, province, fetched_at, old_ids)
            except (AttributeError, TypeError, ValueError):
                new = None
            if not new:
                invalid.append(ext)
                continue
            rows.append(_merge_osm(known[ext], new))
        plan = preview_import(rows, scoped, mode='update', reviewed_free=reviewed_free)
        result = RefreshPreview(run_id, source_id, province, fetched_at, source_timestamp,
                                len(known), sorted(set(known) - seen), invalid, plan)
        if prepare_preview is not None:
            # Keep the lease until the server has stored the exact candidates for confirmation.
            prepare_preview(result)
    except Exception:
        try:
            log.finish(run_id, 'failed')
        except Exception as ledger_error:
            # Do not imply that failure was recorded when storage is unavailable.
            raise RuntimeError('Không xác nhận được nhật ký cập nhật; không tự retry.') from ledger_error
        raise
    log.finish(run_id, result.status)
    return result
