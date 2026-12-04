import logging
from datetime import datetime, timezone
from hashlib import sha256


def log_event(code, operation, reference=None):
    # IDs can originate in an uploaded file. Log a correlation value, never the payload.
    ref = sha256(str(reference).encode("utf-8")).hexdigest()[:16] if reference else "-"
    logging.getLogger("travelana").warning("at=%s code=%s operation=%s ref=%s",
        datetime.now(timezone.utc).isoformat(timespec="seconds"), code, operation, ref)


class TravelanaError(Exception):
    """A message that can be shown in the Streamlit interface."""


class AccessDenied(TravelanaError):
    pass


class ActionForbidden(TravelanaError, PermissionError):
    """The session is valid, but this source or operation is not authorized."""


class StorageUnavailable(TravelanaError):
    pass


class QuotaExceeded(TravelanaError):
    pass


class BackendPermissionDenied(TravelanaError):
    pass


class InvalidStoredData(TravelanaError):
    pass


class PlaceNotFound(TravelanaError):
    pass


class InvalidPlace(TravelanaError):
    def __init__(self, message, field):
        self.field = field
        super().__init__(message)


class Conflict(TravelanaError):
    pass


class SimilarNames(Conflict):
    def __init__(self, candidates):
        self.candidates = candidates
        super().__init__("Đã có địa điểm cùng tên trong tỉnh. Hãy đối chiếu trước khi thêm.")


class WriteUncertain(TravelanaError):
    def __init__(self, message, reference=None, write_id=None):
        super().__init__(message)
        self.reference = reference
        self.write_id = write_id
