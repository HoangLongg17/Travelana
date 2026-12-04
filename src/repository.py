from contextlib import contextmanager
from uuid import uuid4

from google.api_core import exceptions as api
from google.api_core.retry import Retry, if_exception_type
from google.auth.exceptions import GoogleAuthError, TransportError
from google.cloud.firestore import SERVER_TIMESTAMP
from google.cloud.firestore_v1.base_query import FieldFilter

from data_pipeline.src.analytics import normalize_text
from .errors import (BackendPermissionDenied, Conflict, PlaceNotFound, QuotaExceeded, SimilarNames,
                     StorageUnavailable, TravelanaError, WriteUncertain, log_event)


MAX_SCOPE = 2000
TIMEOUT = 10
READ_RETRY = Retry(predicate=if_exception_type(api.ServiceUnavailable, api.DeadlineExceeded),
                   initial=0.2, maximum=1, timeout=3)
PUBLIC_FIELDS = (
    "name", "kind", "province", "area", "category", "address", "description",
    "latitude", "longitude", "source_name", "source_url", "collected_at",
    "fee_status", "fee_status_source", "price", "rating",
)
UNCERTAIN = (api.DeadlineExceeded, api.ServiceUnavailable, api.InternalServerError,
             api.Unknown, api.Cancelled, TimeoutError, ConnectionError)


@contextmanager
def database_errors(operation="read", reference=None):
    try:
        yield
    except TransportError as exc:
        log_event("AUTH_TRANSPORT", operation, reference)
        raise StorageUnavailable("Tạm thời không kết nối được với dịch vụ xác thực Firestore.") from exc
    except (api.PermissionDenied, api.Unauthorized, GoogleAuthError) as exc:
        log_event("FIRESTORE_PERMISSION", operation, reference)
        raise BackendPermissionDenied("Máy chủ chưa được cấp quyền truy cập Firestore hoặc cần xác thực lại.") from exc
    except api.ResourceExhausted as exc:
        log_event("FIRESTORE_QUOTA", operation, reference)
        raise QuotaExceeded("Firestore đã hết hạn mức. Vui lòng thử lại sau.") from exc
    except (api.GoogleAPICallError, api.RetryError, TimeoutError, ConnectionError) as exc:
        log_event("FIRESTORE_UNAVAILABLE", operation, reference)
        raise StorageUnavailable("Không thể truy cập Firestore. Kiểm tra kết nối rồi thử lại.") from exc


class PlaceRepository:
    def __init__(self, db):
        self.db = db
        self.places = db.collection("places")

    def _ref(self, place_id):
        if not isinstance(place_id, str) or not place_id or "/" in place_id:
            raise TravelanaError("Mã địa điểm không hợp lệ.")
        return self.places.document(place_id)

    def _scope(self, kind, province, fields):
        query = self.places.select(fields)
        for key, value in (("kind", kind), ("province", province)):
            if value:
                query = query.where(filter=FieldFilter(key, "==", value))
        with database_errors():
            snapshots = query.limit(MAX_SCOPE + 1).get(retry=READ_RETRY, timeout=TIMEOUT)
        if len(snapshots) > MAX_SCOPE:
            raise TravelanaError(f"Phạm vi vượt {MAX_SCOPE} địa điểm. Hãy chọn loại hoặc tỉnh/thành để thu hẹp.")
        return [dict(s.to_dict(), place_id=s.id) for s in snapshots]

    def list_places(self, kind=None, province=None):
        # These two identifiers are required on the server to check CSV attribution.
        return self._scope(kind, province, (*PUBLIC_FIELDS, "source_id", "external_id"))

    def refresh_records(self, province):
        query = self.places.where(filter=FieldFilter("source_id", "==", "osm"))
        query = query.where(filter=FieldFilter("province", "==", province)).where(filter=FieldFilter("kind", "==", "attraction"))
        with database_errors("read_refresh_scope"):
            docs = query.limit(MAX_SCOPE + 1).get(retry=READ_RETRY, timeout=TIMEOUT)
        if len(docs) > MAX_SCOPE:
            raise TravelanaError("Phạm vi cập nhật vượt giới hạn số địa điểm cho một lượt.")
        return [dict(s.to_dict(), place_id=s.id, version=s.update_time) for s in docs]

    def get_public_place(self, place_id):
        with database_errors("read_public_place", place_id):
            snapshot = self._ref(place_id).get(field_paths=PUBLIC_FIELDS, retry=READ_RETRY, timeout=TIMEOUT)
        if not snapshot.exists:
            raise PlaceNotFound("Địa điểm không còn trong danh mục.")
        return dict(snapshot.to_dict(), place_id=snapshot.id)

    def get_place(self, place_id):
        with database_errors("read_place", place_id):
            snap = self._ref(place_id).get(retry=READ_RETRY, timeout=TIMEOUT)
        if not snap.exists:
            raise PlaceNotFound("Địa điểm không còn tồn tại. Hãy làm mới danh sách.")
        return dict(snap.to_dict(), place_id=snap.id, version=snap.update_time)

    def _check_duplicates(self, place, confirmed_candidates):
        if place.get("external_id"):
            query = self.places.where(filter=FieldFilter("source_id", "==", place["source_id"]))
            query = query.where(filter=FieldFilter("external_id", "==", place["external_id"]))
            with database_errors():
                if query.select([]).limit(1).get(retry=READ_RETRY, timeout=TIMEOUT):
                    raise Conflict("Mã ngoài của nguồn này đã thuộc về một địa điểm.")
        nearby = self._scope(place["kind"], place["province"], ["name", "area", "address", "source_name", "source_url"])
        name = normalize_text(place["name"])
        matches = [p for p in nearby if normalize_text(p.get("name")) == name]
        if any(p["place_id"] not in confirmed_candidates for p in matches):
            raise SimilarNames(matches)

    def _commit(self, ref, operation, write_id=None):
        with database_errors("write_place", ref.id):
            try:
                operation()
                return
            except api.AlreadyExists as exc:
                raise Conflict("Địa điểm đã tồn tại. Hãy làm mới danh sách.") from exc
            except api.NotFound as exc:
                raise PlaceNotFound("Địa điểm không còn tồn tại.") from exc
            except (api.FailedPrecondition, api.Aborted) as exc:
                log_event("WRITE_CONFLICT", "write_place", ref.id)
                raise Conflict("Địa điểm đã thay đổi. Hãy tải lại bản ghi và kiểm tra trước khi lưu hoặc xóa.") from exc
            except UNCERTAIN:
                log_event("CHECK_WRITE", "write_place", ref.id)
                # The server may have committed. Issue a single strong read, never replay the write.
                try:
                    snap = ref.get(retry=READ_RETRY, timeout=TIMEOUT)
                except (api.GoogleAPICallError, api.RetryError, GoogleAuthError, TimeoutError, ConnectionError):
                    snap = None
                if snap is not None:
                    if write_id is None and not snap.exists:
                        return
                    if write_id and snap.exists and snap.to_dict().get("last_write_id") == write_id:
                        return
                raise WriteUncertain("Chưa xác nhận được kết quả ghi sau khi đối chiếu Firestore. "
                                     "Hãy đối chiếu bản ghi trước khi thử lại.", ref.id, write_id) from None

    def create_place(self, place, actor, confirmed_candidates=()):
        ref = self._ref(place["place_id"])
        self._check_duplicates(place, confirmed_candidates)
        write_id = uuid4().hex
        payload = dict(place, created_at=SERVER_TIMESTAMP, updated_at=SERVER_TIMESTAMP,
                       manual_override=True, updated_by=actor, last_write_id=write_id)
        self._commit(ref, lambda: ref.create(payload, retry=None, timeout=TIMEOUT), write_id)
        return ref.id

    def _current(self, place_id, expected_version):
        current = self.get_place(place_id)
        if current["version"] != expected_version:
            log_event("WRITE_CONFLICT", "compare_version", place_id)
            raise Conflict("Phiên bản đã thay đổi. Hãy tải lại địa điểm và kiểm tra các thay đổi.")
        return current

    def update_place(self, place_id, place, expected_version, actor):
        current = self._current(place_id, expected_version)
        if any(current.get(key) != place.get(key) for key in ("kind", "source_id", "external_id")):
            raise Conflict("Loại địa điểm, mã nguồn và mã ngoài phải khớp với bản ghi đã mở.")
        ref = self._ref(place_id)
        write_id = uuid4().hex
        payload = dict(place, updated_at=SERVER_TIMESTAMP, manual_override=True,
                       updated_by=actor, last_write_id=write_id)
        option = self.db.write_option(last_update_time=current["version"])
        self._commit(ref, lambda: ref.update(payload, option=option, retry=None, timeout=TIMEOUT), write_id)
        try:
            return self.get_place(place_id)
        except TravelanaError as exc:
            raise WriteUncertain("Firestore đã xác nhận cập nhật. Hãy làm mới để xem phiên bản mới nhất.",
                                 place_id, write_id) from exc

    def delete_place(self, place_id, expected_version):
        current = self._current(place_id, expected_version)
        ref = self._ref(place_id)
        option = self.db.write_option(last_update_time=current["version"])
        self._commit(ref, lambda: ref.delete(option=option, retry=None, timeout=TIMEOUT))
