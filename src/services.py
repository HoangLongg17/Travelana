import json
from functools import lru_cache
from threading import RLock
from time import monotonic
from uuid import NAMESPACE_URL, UUID, uuid5

import streamlit as st

from data_pipeline.src.import_adapter import firestore_payload
from data_pipeline.src.validation import validate_place
from .auth import require_admin
from .errors import InvalidPlace, TravelanaError, WriteUncertain
from .firestore_client import get_db, setting
from .repository import PlaceRepository
from .search import search_frame, search_places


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
    def __init__(self, repo, *, verify_admin=require_admin, reviewed_free=frozenset()):
        self.repo = repo
        self.verify_admin = verify_admin
        self.reviewed_free = reviewed_free
        self._lock = RLock()
        self._cached_scope = lru_cache(maxsize=64)(self._read_scope)

    def _read_scope(self, kind, province, ttl_window):
        return search_frame(self.repo.list_places(kind, province), self.reviewed_free)

    def scope_frame(self, kind=None, province=None):
        with self._lock:
            return self._cached_scope(kind, province, int(monotonic() // 60)).copy()

    def list_public_places(self, filters=None, sort="name_asc"):
        filters = filters or {}
        frame = self.scope_frame(filters.get("kind"), filters.get("province"))
        return search_places(frame, filters, sort)

    def refresh(self):
        with self._lock:
            self._cached_scope.cache_clear()

    def get_place(self, id_token, place_id):
        self.verify_admin(id_token)
        return self.repo.get_place(place_id)

    def public_detail(self, place_id):
        record = self.repo.get_public_place(place_id)
        row = search_frame([record], self.reviewed_free).iloc[0].to_dict()
        row["description"] = record.get("description")
        row["collected_at"] = record.get("collected_at")
        return row

    def _place(self, place_id, data):
        try:
            validated = validate_place(dict(data, place_id=place_id), reviewed_free=self.reviewed_free)
            return firestore_payload(validated)
        except (ValueError, TypeError, OverflowError) as exc:
            field = str(exc).partition(" ")[2]
            raise InvalidPlace(validation_message(exc), field if field in FIELD_LABELS else None) from exc

    def _write(self, operation, *args):
        try:
            result = operation(*args)
        except WriteUncertain:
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


@st.cache_resource(show_spinner=False)
def get_service():
    entries = setting("reviewed_free", [])
    evidence = frozenset((v["place_id"], v["source_url"], v["conditions"]) for v in entries)
    return PlaceService(PlaceRepository(get_db()), reviewed_free=evidence)
