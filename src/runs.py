"""Firestore operations shared by the import history and the source refresh ledger."""
from google.api_core import exceptions as api
from google.auth.exceptions import GoogleAuthError
from google.cloud import firestore

from .errors import Conflict, InvalidStoredData, PlaceNotFound, TravelanaError, WriteUncertain, log_event
from .repository import READ_RETRY, TIMEOUT, UNCERTAIN, database_errors


def run_reference(db, run_id):
    if not isinstance(run_id, str) or not run_id or "/" in run_id:
        raise TravelanaError("Mã lần nhập không hợp lệ.")
    return db.collection("import_runs").document(run_id)


def read_run(ref):
    with database_errors("read_run", ref.id):
        snapshot = ref.get(retry=READ_RETRY, timeout=TIMEOUT)
    if not snapshot.exists:
        raise PlaceNotFound("Không tìm thấy lần nhập trong Firestore.")
    return snapshot


def run_info(snapshot):
    info = snapshot.to_dict()
    counts = ("input_count", "valid_count", "inserted_count", "updated_count", "duplicate_count",
              "skipped_count", "rejected_count", "failed_count")
    if (not isinstance(info.get("status"), str)
            or (info.get("source_id") is not None and not isinstance(info["source_id"], str))
            or any(info.get(key) is not None and (type(info[key]) is not int or info[key] < 0) for key in counts)):
        log_event("INVALID_RUN", "read_run", snapshot.id)
        raise InvalidStoredData("Thông tin lần nhập trên Firestore sai định dạng.")
    return dict(info, run_id=snapshot.id)


def recent_runs(db):
    query = db.collection("import_runs").order_by("started_at", direction=firestore.Query.DESCENDING)
    with database_errors("list_runs"):
        return [run_info(snap) for snap in query.limit(30).get(retry=READ_RETRY, timeout=TIMEOUT)]


class _JournalTransaction(firestore.Transaction):
    # The SDK transaction decorator retries definite ABORTED conflicts, but its internal
    # commit RPC also retries unavailable/quota by default and exposes no retry argument.
    # Keep the decorator's transaction ID and write buffer, and set RPC policy per call.
    def _rpc(self, method, **fields):
        return method(request={"database": self._client._database_string, **fields},
                      metadata=self._client._rpc_metadata, retry=None, timeout=TIMEOUT)

    def _begin(self, retry_id=None):
        response = self._rpc(self._client._firestore_api.begin_transaction, options=self._options_protobuf(retry_id))
        self._id = response.transaction

    def _commit(self):
        response = self._rpc(self._client._firestore_api.commit, transaction=self.id, writes=self._write_pbs)
        self._clean_up()
        self.commit_time = response.commit_time
        self.write_results = list(response.write_results)
        return self.write_results

    def _rollback(self):
        # A failed begin has no transaction. A lost commit response can also leave nothing to roll back.
        if self.in_progress:
            try:
                self._rpc(self._client._firestore_api.rollback, transaction=self.id)
            except (api.GoogleAPIError, GoogleAuthError, OSError):
                log_event("ROLLBACK_UNCONFIRMED", "rollback_journal")
            finally:
                self._clean_up()


def run_transaction(db, ref, operation, body):
    with database_errors(operation, ref.id):
        try:
            # The SDK's transactional wrapper holds attempt state. Each call gets its own wrapper.
            return firestore.transactional(body)(_JournalTransaction(db, max_attempts=3))
        except ValueError as exc:
            if not isinstance(exc.__cause__, api.Aborted):
                raise
            raise Conflict("Dữ liệu đang được phiên khác xử lý. Hãy tải lại trạng thái.") from exc
        except (api.Aborted, api.AlreadyExists, api.FailedPrecondition) as exc:
            raise Conflict("Dữ liệu đang được phiên khác xử lý. Hãy tải lại trạng thái.") from exc
        except UNCERTAIN as exc:
            log_event("TRANSACTION_UNCERTAIN", operation, ref.id)
            raise WriteUncertain("Chưa xác nhận được giao dịch. Hãy đối chiếu nhật ký trước khi tiếp tục.", ref.id) from exc
