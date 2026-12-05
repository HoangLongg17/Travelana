import json
from collections import OrderedDict
from math import isfinite
from threading import RLock
from time import monotonic
from uuid import NAMESPACE_URL, UUID, uuid5

import streamlit as st

from data_pipeline.src.analytics import to_dataframe
from data_pipeline.src.export import export_filtered_csv
from data_pipeline.src.import_adapter import firestore_payload
from data_pipeline.src.permissions import load_permissions
from data_pipeline.src.refresh import SCOPES, RefreshBusy, SourceError, SourceRateLimited, fetch_osm_scope, request_refresh
from data_pipeline.src.validation import validate_fee_status, validate_place, validate_price, validate_rating
from .auth import require_admin
from .errors import (
    AccessDenied, ActionForbidden, Conflict, InvalidPlace, InvalidStoredData, PlaceNotFound, QuotaExceeded,
    TravelanaError, WriteUncertain, log_event,
)
from .firestore_client import get_db, setting
from .imports import HANDOFF, import_handoff, load_handoff, preview_counts
from .refresh_log import FirestoreRefreshLog
from .repository import PlaceRepository
from .runs import read_run, recent_runs, run_info, run_reference
from .search import check_display_fields, public_records, search_frame, search_places
from .source_updates import confirm_refresh, stage_preview


FIELD_LABELS = {
    "name": "tên địa điểm", "kind": "loại địa điểm", "province": "tỉnh/thành",
    "source_id": "mã nguồn dữ liệu", "source_name": "tên nguồn", "source_url": "URL nguồn địa điểm",
    "collected_at": "thời điểm thu thập có múi giờ", "latitude": "vĩ độ", "longitude": "kinh độ",
    "price.conditions": "điều kiện áp dụng giá", "price.source_url": "URL nguồn giá",
    "price.amount_vnd": "số tiền VND", "price.observed_at": "ngày ghi nhận giá",
    "rating.source_name": "nền tảng đánh giá", "rating.source_url": "URL nguồn đánh giá",
    "score": "điểm trong thang của nguồn", "scale_min": "đáy thang điểm", "scale_max": "đỉnh thang điểm",
    "review_count": "số lượt đánh giá", "fee_status_source": "URL nguồn tình trạng phí",
}
VALIDATION_MESSAGES = {
    "Invalid price amount or unit": "Giá phải không âm và đúng đơn vị của loại địa điểm.",
    "Missing reviewed free-entry evidence": "Giá 0 cần bằng chứng miễn phí đã duyệt cho đúng địa điểm và điều kiện.",
    "Incomplete coordinates": "Hãy nhập đủ vĩ độ và kinh độ hoặc để trống cả hai.",
    "Coordinates outside the survey envelope": "Tọa độ nằm ngoài phạm vi khảo sát.",
    "Unknown province": "Hãy chọn tỉnh/thành hợp lệ.",
}


def validation_message(error):
    reason = str(error)
    if reason in VALIDATION_MESSAGES:
        return VALIDATION_MESSAGES[reason]
    _, _, field = reason.partition(" ")
    if field in FIELD_LABELS:
        return f"Hãy kiểm tra {FIELD_LABELS[field]}."
    return "Dữ liệu địa điểm chưa đúng định dạng. Hãy kiểm tra lại các trường đã nhập."


def manual_place_id(draft_id, source_id, external_id):
    if external_id and isinstance(source_id, str) and isinstance(external_id, str):
        # All concurrent creates for one external identity target the same create-only document.
        identity = json.dumps(["travelana", source_id.strip(), external_id.strip()], ensure_ascii=False)
        return str(uuid5(NAMESPACE_URL, identity))
    try:
        return str(UUID(str(draft_id)))
    except ValueError as exc:
        raise TravelanaError("Mã bản nháp không hợp lệ. Hãy mở lại biểu mẫu thêm.") from exc


class PlaceService:
    def __init__(self, repo, *, verify_admin=require_admin, reviewed_free=frozenset(), cache_ttl=60):
        self.repo = repo
        self.verify_admin = verify_admin
        self.reviewed_free = reviewed_free
        self._lock = RLock()
        self._cache_ttl = cache_ttl
        self._cache = OrderedDict()

    def _snapshot(self, kind=None, province=None):
        with self._lock:
            key = (kind, province)
            cached = self._cache.get(key)
            if cached is not None and monotonic() < cached[0]:
                self._cache.move_to_end(key)
                return cached[1]
            rows = public_records(self.repo.list_places(kind, province), self.reviewed_free)
            snapshot = (to_dataframe(rows), rows)
            if self._cache_ttl > 0:
                self._cache[key] = (monotonic() + self._cache_ttl, snapshot)
                self._cache.move_to_end(key)
                if len(self._cache) > 64:
                    self._cache.popitem(last=False)
            return snapshot

    def scope_frame(self, kind=None, province=None):
        frame, _ = self._snapshot(kind, province)
        return frame.copy()

    def list_public_places(self, filters=None, sort="name_asc"):
        filters = filters or {}
        frame = self.scope_frame(filters.get("kind"), filters.get("province"))
        return search_places(frame, filters, sort)

    def catalog_with_csv(self, filters=None, sort="name_asc"):
        """Return the displayed selection and its authorized CSV from the same Firestore read."""
        filters = filters or {}
        frame, rows = self._snapshot(filters.get("kind"), filters.get("province"))
        selected = search_places(frame, filters, sort)
        if selected.empty:
            return selected, None, "Chưa có địa điểm phù hợp để xuất."
        try:
            approved = self.source_permissions()["public_csv"]
            data = export_filtered_csv(selected, rows, approved_sources=approved)
        except (PermissionError, TravelanaError) as exc:
            return selected, None, str(exc)
        except (ValueError, TypeError):
            log_event("INVALID_EXPORT", "export_csv")
            return selected, None, "Dữ liệu nguồn chưa hợp lệ để xuất CSV."
        return selected, data, None

    def refresh(self):
        with self._lock:
            self._cache.clear()

    def get_place(self, id_token, place_id):
        self.verify_admin(id_token)
        try:
            record = self.repo.get_place(place_id)
        except PlaceNotFound:
            self.refresh()
            raise
        check_display_fields(record)
        try:
            validate_price(record.get("price"), place_id, record["kind"], self.reviewed_free)
            validate_rating(record.get("rating"))
            if record["kind"] == "attraction":
                validate_fee_status(record.get("fee_status"), record.get("fee_status_source"))
            for field in ("latitude", "longitude"):
                value = record.get(field)
                if value is not None and (type(value) not in (int, float) or not isfinite(value)):
                    raise ValueError
        except (ValueError, TypeError, OverflowError) as exc:
            log_event("INVALID_RECORD", "read_admin_place", place_id)
            raise InvalidStoredData("Thông tin giá, phí, đánh giá hoặc tọa độ của bản ghi trên Firestore sai định dạng.") from exc
        return record

    def public_detail(self, place_id):
        try:
            record = self.repo.get_public_place(place_id)
        except PlaceNotFound:
            self.refresh()
            raise
        row = search_frame([record], self.reviewed_free).iloc[0].to_dict()
        row["description"] = record.get("description")
        row["collected_at"] = record.get("collected_at")
        return row

    def _place(self, place_id, data):
        try:
            validated = validate_place(dict(data, place_id=place_id), reviewed_free=self.reviewed_free)
            return firestore_payload(validated)
        except (ValueError, TypeError, OverflowError) as exc:
            log_event("VALIDATION", "validate_place", place_id)
            field = str(exc).partition(" ")[2]
            raise InvalidPlace(validation_message(exc), field if field in FIELD_LABELS else None) from exc

    def _write(self, operation, *args):
        try:
            result = operation(*args)
        except (WriteUncertain, Conflict, PlaceNotFound):
            self.refresh()
            raise
        self.refresh()
        return result

    def create_place(self, id_token, draft_id, data, *, confirmed_candidates=()):
        actor = self.verify_admin(id_token)
        if not isinstance(data, dict):
            raise TravelanaError("Dữ liệu địa điểm chưa đúng định dạng.")
        place_id = manual_place_id(draft_id, data.get("source_id"), data.get("external_id"))
        place = self._place(place_id, data)
        return self._write(self.repo.create_place, place, actor, confirmed_candidates)

    def update_place(self, id_token, place_id, data, expected_version):
        actor = self.verify_admin(id_token)
        place = self._place(place_id, data)
        return self._write(self.repo.update_place, place_id, place, expected_version, actor)

    def delete_place(self, id_token, place_id, expected_version, *, confirmed_id):
        self.verify_admin(id_token)
        if not confirmed_id or confirmed_id != place_id:
            raise TravelanaError("Cần xác nhận đúng địa điểm trước khi xóa.")
        self._write(self.repo.delete_place, place_id, expected_version)

    def list_import_runs(self, id_token):
        self.verify_admin(id_token)
        return recent_runs(self.repo.db)

    def get_import_run(self, id_token, run_id):
        self.verify_admin(id_token)
        snap = read_run(run_reference(self.repo.db, run_id))
        return run_info(snap)

    def preview_handoff(self, id_token, source):
        self.verify_admin(id_token)
        handoff = load_handoff(source)
        return handoff.digest, preview_counts(self.repo.db, handoff)

    def import_handoff(self, id_token, source, run_id, expected_digest):
        self.verify_admin(id_token)
        handoff = load_handoff(source)
        if handoff.digest != expected_digest:
            raise Conflict("Bộ bàn giao đã thay đổi. Hãy mở lại bản xem trước.")
        return import_handoff(self.repo.db, handoff, run_id, lambda: self.verify_admin(id_token), self.refresh)

    def source_permissions(self):
        try:
            return load_permissions(HANDOFF.parent / "config" / "source_permissions.json")
        except (OSError, TypeError, ValueError) as exc:
            log_event("SOURCE_CONFIG", "read_source_permissions")
            raise TravelanaError("Không đọc được cấu hình quyền sử dụng nguồn.") from exc

    def _authorize_refresh(self, id_token, source):
        actor = self.verify_admin(id_token)
        if source not in self.source_permissions()["api_refresh"]:
            log_event("SOURCE_FORBIDDEN", "authorize_refresh", source)
            raise ActionForbidden("Nguồn chưa được duyệt để cập nhật trực tuyến.")
        return actor

    def refresh_log(self, id_token):
        self.verify_admin(id_token)
        return FirestoreRefreshLog(self.repo.db, lambda source: self._authorize_refresh(id_token, source))

    def preview_api_update(self, id_token, province):
        def authorize():
            return self._authorize_refresh(id_token, "osm")

        actor = authorize()
        if province not in SCOPES:
            raise ActionForbidden("Tỉnh/thành nằm ngoài phạm vi OpenStreetMap đã cấu hình.")
        records = self.repo.refresh_records(province)
        if not records:
            raise TravelanaError("Tỉnh/thành đã chọn chưa có địa điểm OpenStreetMap để cập nhật.")
        originals = {p["place_id"]: p for p in records}
        try:
            preview = request_refresh(
                id_token, "osm", province, records, verify_admin=lambda _: {"uid": actor, "admin": True},
                approved_sources={"osm"}, log=self.refresh_log(id_token), fetch=fetch_osm_scope,
                reviewed_free=self.reviewed_free,
                prepare_preview=lambda p: stage_preview(self.repo.db, p, originals, authorize),
            )
        except TravelanaError:
            raise
        except RefreshBusy as exc:
            raise Conflict(str(exc)) from exc
        except SourceRateLimited as exc:
            log_event("OSM_QUOTA", "preview_api_update")
            raise QuotaExceeded("Overpass đang giới hạn số yêu cầu. Hãy thử lại sau.") from exc
        except SourceError as exc:
            log_event("OSM_UNAVAILABLE", "preview_api_update")
            raise TravelanaError("Không đọc được phản hồi hợp lệ từ OpenStreetMap. Hãy xem lịch sử cập nhật.") from exc
        except (ValueError, TypeError, KeyError) as exc:
            log_event("INVALID_REFRESH_DATA", "preview_api_update")
            raise InvalidStoredData("Định danh hoặc dữ liệu của địa điểm OSM chưa hợp lệ.") from exc
        except RuntimeError as exc:
            if isinstance(exc.__cause__, AccessDenied):
                raise exc.__cause__ from None
            log_event("JOURNAL_UNCONFIRMED", "preview_api_update")
            raise TravelanaError("Chưa xác nhận được nhật ký cập nhật. Hãy đối chiếu lịch sử trước khi thử lại.") from exc
        return preview.run_id

    def confirm_api_update(self, id_token, run_id):
        return confirm_refresh(self.repo.db, run_id, lambda: self._authorize_refresh(id_token, "osm"), self.refresh)


@st.cache_resource(show_spinner=False)
def get_service():
    entries = setting("reviewed_free", [])
    evidence = frozenset((v["place_id"], v["source_url"], v["conditions"]) for v in entries)
    try:
        ttl = int(setting("CACHE_TTL_SECONDS", 60))
        if ttl < 0:
            raise ValueError
    except (ValueError, TypeError) as exc:
        log_event("INVALID_CONFIG", "cache_ttl")
        raise TravelanaError("CACHE_TTL_SECONDS phải là một số nguyên không âm.") from exc
    return PlaceService(PlaceRepository(get_db()), reviewed_free=evidence, cache_ttl=ttl)
