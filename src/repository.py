from contextlib import contextmanager
from uuid import uuid4

from google.api_core import exceptions as api
from google.auth.exceptions import GoogleAuthError
from google.cloud.firestore import SERVER_TIMESTAMP
from google.cloud.firestore_v1.base_query import FieldFilter

from data_pipeline.src.analytics import normalize_text
from .errors import Conflict, PlaceNotFound, SimilarNames, TravelanaError, WriteUncertain


MAX_SCOPE = 2000
TIMEOUT = 10
PUBLIC_FIELDS = (
    "name", "kind", "province", "area", "category", "address", "description",
    "latitude", "longitude", "source_name", "source_url", "collected_at",
    "fee_status", "fee_status_source", "price", "rating",
)
UNCERTAIN = (api.DeadlineExceeded, api.ServiceUnavailable, api.InternalServerError,
             api.Unknown, api.Cancelled, TimeoutError, ConnectionError)


@contextmanager
def database_errors():
    try:
        yield
    except (api.PermissionDenied, api.Unauthorized, GoogleAuthError) as exc:
        raise TravelanaError("Máy chủ chưa được cấp quyền truy cập Firestore hoặc cần xác thực lại.") from exc
    except api.ResourceExhausted as exc:
        raise TravelanaError("Firestore đã hết hạn mức. Vui lòng thử lại sau.") from exc
    except (api.GoogleAPICallError, TimeoutError, ConnectionError) as exc:
        raise TravelanaError("Không thể truy cập Firestore. Kiểm tra kết nối và cấu hình dự án.") from exc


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
            snapshots = query.limit(MAX_SCOPE + 1).get(retry=None, timeout=TIMEOUT)
        if len(snapshots) > MAX_SCOPE:
            raise TravelanaError(f"Phạm vi vượt {MAX_SCOPE} địa điểm. Hãy chọn loại hoặc tỉnh/thành để thu hẹp.")
        return [dict(s.to_dict(), place_id=s.id) for s in snapshots]

    def list_places(self, kind=None, province=None):
        return self._scope(kind, province, PUBLIC_FIELDS)

    def get_public_place(self, place_id):
        with database_errors():
            snapshot = self._ref(place_id).get(field_paths=PUBLIC_FIELDS, retry=None, timeout=TIMEOUT)
        if not snapshot.exists:
            raise PlaceNotFound("Địa điểm không còn trong danh mục.")
        return dict(snapshot.to_dict(), place_id=snapshot.id)

    def get_place(self, place_id):
        with database_errors():
            snap = self._ref(place_id).get(retry=None, timeout=TIMEOUT)
        if not snap.exists:
            raise PlaceNotFound("Địa điểm không còn tồn tại. Hãy làm mới danh sách.")
        return dict(snap.to_dict(), place_id=snap.id, version=snap.update_time)

    def _check_duplicates(self, place, confirmed_candidates):
        if place.get("external_id"):
            query = self.places.where(filter=FieldFilter("source_id", "==", place["source_id"]))
            query = query.where(filter=FieldFilter("external_id", "==", place["external_id"]))
            with database_errors():
                if query.select([]).limit(1).get(retry=None, timeout=TIMEOUT):
                    raise Conflict("Mã ngoài của nguồn này đã thuộc về một địa điểm.")
        nearby = self._scope(place["kind"], place["province"], ["name", "area", "address", "source_name", "source_url"])
        name = normalize_text(place["name"])
        matches = [p for p in nearby if normalize_text(p.get("name")) == name]
        if any(p["place_id"] not in confirmed_candidates for p in matches):
            raise SimilarNames(matches)

    def _commit(self, ref, operation, write_id=None):
        with database_errors():
            try:
                operation()
                return
            except api.AlreadyExists as exc:
                raise Conflict("Địa điểm đã tồn tại. Hãy làm mới danh sách.") from exc
            except api.NotFound as exc:
                raise PlaceNotFound("Địa điểm không còn tồn tại.") from exc
            except (api.FailedPrecondition, api.Aborted) as exc:
                raise Conflict("Địa điểm đã thay đổi. Hãy tải lại bản ghi và kiểm tra trước khi lưu hoặc xóa.") from exc
            except UNCERTAIN:
                # The server may have committed. Issue a single strong read, never replay the write.
                try:
                    snap = ref.get(retry=None, timeout=TIMEOUT)
                except (api.GoogleAPICallError, GoogleAuthError, TimeoutError, ConnectionError):
                    snap = None
                if snap is not None:
                    if write_id is None and not snap.exists:
                        return
                    if write_id and snap.exists and snap.to_dict().get("last_write_id") == write_id:
                        return
                raise WriteUncertain("Chưa xác nhận được kết quả ghi sau khi đối chiếu Firestore. "
                                     "Hãy làm mới và kiểm tra đúng mã địa điểm trước khi thử lại.") from None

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
            raise WriteUncertain("Firestore đã xác nhận cập nhật. Hãy làm mới để xem phiên bản mới nhất.") from exc

    def delete_place(self, place_id, expected_version):
        current = self._current(place_id, expected_version)
        ref = self._ref(place_id)
        option = self.db.write_option(last_update_time=current["version"])
        self._commit(ref, lambda: ref.delete(option=option, retry=None, timeout=TIMEOUT))
