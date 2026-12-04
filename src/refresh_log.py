"""Source-wide cooldown and lease shared by every server process."""
from datetime import datetime

from google.cloud.firestore import SERVER_TIMESTAMP

from data_pipeline.src.refresh import COOLDOWN_SECONDS, LEASE_SECONDS, SCOPES, RefreshBusy
from .errors import ActionForbidden, Conflict, InvalidStoredData, TravelanaError, WriteUncertain, log_event
from .repository import READ_RETRY, TIMEOUT, database_errors
from .runs import read_run, run_reference, run_transaction


def age_seconds(snapshot, reserved_at):
    if not isinstance(reserved_at, datetime) or reserved_at.tzinfo is None:
        raise InvalidStoredData("Mốc giữ chỗ của nguồn trên Firestore không hợp lệ.")
    # read_time and the committed SERVER_TIMESTAMP come from the same Firestore clock.
    return (snapshot.read_time - reserved_at).total_seconds()


class FirestoreRefreshLog:
    def __init__(self, db, authorize):
        self.db = db
        self.authorize = authorize

    def start(self, source, province):
        actor = self.authorize(source)
        if source != "osm" or province not in SCOPES:
            raise ActionForbidden("Nguồn hoặc tỉnh/thành chưa được phép cập nhật.")
        lock = self.db.collection("refresh_state").document(source)
        run = self.db.collection("import_runs").document()

        # Both callers can inspect the source without holding a shared lock. Compare the
        # observed Firestore version atomically at commit to decide the sole winner.
        with database_errors("read_refresh_state", source):
            snapshot = lock.get(retry=READ_RETRY, timeout=TIMEOUT)
        prior_id = None
        if snapshot.exists:
            state = snapshot.to_dict()
            age = age_seconds(snapshot, state.get("reserved_at"))
            prior_id = state.get("active_run_id")
            if age < COOLDOWN_SECONDS or (prior_id and age < LEASE_SECONDS):
                raise RefreshBusy("Nguồn đang được cập nhật hoặc chưa hết thời gian chờ.")

        def reserve(tx):
            reservation = {"active_run_id": run.id, "reserved_at": SERVER_TIMESTAMP}
            if snapshot.exists:
                tx.update(lock, reservation, option=self.db.write_option(last_update_time=snapshot.update_time))
            else:
                tx.create(lock, reservation)
            if prior_id:
                tx.update(run_reference(self.db, prior_id), {"status": "expired", "finished_at": SERVER_TIMESTAMP})
            tx.create(run, {"type": "api_refresh", "source_id": source, "province": province, "actor_uid": actor,
                            "started_at": SERVER_TIMESTAMP, "finished_at": None, "status": "running",
                            "import_status": "not_started"})

        try:
            run_transaction(self.db, run, "reserve_refresh", reserve)
        except Conflict as exc:
            raise RefreshBusy("Nguồn đang được phiên khác cập nhật.") from exc
        except WriteUncertain:
            # Even a visible run is not a grant to start an API call after an uncertain reservation.
            self._check_uncertain(run)
            raise
        return run.id

    def _check_uncertain(self, run):
        try:
            snap = read_run(run)
        except TravelanaError:
            log_event("RUN_UNCONFIRMED", "check_refresh", run.id)
        else:
            log_event("RUN_PRESENT", "check_refresh", snap.id)

    def finish(self, run_id, status):
        actor = self.authorize("osm")
        if status not in ("failed", "preview_ready"):
            raise TravelanaError("Trạng thái kết thúc cập nhật nguồn không hợp lệ.")
        run = run_reference(self.db, run_id)
        lock = self.db.collection("refresh_state").document("osm")

        def release(tx):
            snapshot = lock.get(transaction=tx, retry=None, timeout=TIMEOUT)
            request = run.get(transaction=tx, retry=None, timeout=TIMEOUT)
            state, info = snapshot.to_dict() or {}, request.to_dict() or {}
            if (state.get("active_run_id") != run_id or info.get("status") != "running"
                    or age_seconds(snapshot, state.get("reserved_at")) >= LEASE_SECONDS):
                raise RefreshBusy("Lượt cập nhật đã hết hạn hoặc đã được thay thế.")
            if info.get("actor_uid") != actor or info.get("source_id") != "osm":
                raise ActionForbidden("Tài khoản này không sở hữu lượt cập nhật.")
            tx.update(run, {"status": status, "finished_at": SERVER_TIMESTAMP,
                            "error_summary": "Chưa lấy hoặc lưu được bản xem trước từ nguồn." if status == "failed" else None})
            tx.update(lock, {"active_run_id": None})

        try:
            run_transaction(self.db, run, "finish_refresh", release)
        except WriteUncertain:
            self._check_uncertain(run)
            raise
