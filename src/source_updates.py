"""Persist an OSM preview, then apply only its explicitly confirmed, still-current changes."""
import json

from google.api_core import exceptions as api
from google.cloud.firestore import SERVER_TIMESTAMP

from data_pipeline.src.validation import timestamp
from .errors import ActionForbidden, Conflict, InvalidStoredData, PlaceNotFound, TravelanaError, WriteUncertain
from .repository import READ_RETRY, TIMEOUT, UNCERTAIN, database_errors
from .runs import read_run, run_info, run_reference, run_transaction


OSM_FIELDS = ("name", "category", "latitude", "longitude", "address", "fee_status", "fee_status_source", "collected_at")
BATCH_SIZE = 50
MAX_BATCH_BYTES = 500_000


def _proposal_pages(preview, originals):
    page, size = [], 0
    for update in preview.plan.updates:
        new = update["place"]
        old = originals[new["place_id"]]
        changes = {k: new.get(k) for k in OSM_FIELDS if old.get(k) != new.get(k)}
        if not changes.keys() - {"collected_at"}:
            continue
        proposal = {"place_id": new["place_id"], "external_id": new["external_id"],
                    "version": old["version"], "changes": changes}
        # Bound both writes per transaction and document size for variable-length OSM text.
        length = len(json.dumps(proposal, default=str, ensure_ascii=False).encode("utf-8"))
        if length > MAX_BATCH_BYTES:
            raise InvalidStoredData("Một địa điểm vượt giới hạn kích thước của bản xem trước.")
        if page and (len(page) >= BATCH_SIZE or size + length > MAX_BATCH_BYTES):
            yield page
            page, size = [], 0
        page.append(proposal)
        size += length
    if page:
        yield page


def _page_ref(request, index):
    return request.collection("preview_batches").document(str(index))


def _owned_request(snapshot, actor, status):
    info = snapshot.to_dict() or {}
    if info.get("type") != "api_refresh" or info.get("source_id") != "osm" or info.get("actor_uid") != actor:
        raise ActionForbidden("Chỉ quản trị viên đã yêu cầu bản cập nhật này mới có thể xác nhận.")
    if info.get("status") != status:
        raise Conflict("Lượt cập nhật chưa sẵn sàng hoặc đã hết hạn. Hãy xem lại nhật ký.")
    return info


def stage_preview(db, preview, originals, authorize):
    request = run_reference(db, preview.run_id)
    before = read_run(request)
    actor = authorize()
    _owned_request(before, actor, "running")
    counts = preview.plan.counts
    rejected = counts["rejected_count"] + len(preview.missing) + len(preview.invalid)
    if counts["would_insert"] or counts["would_update"] + counts["duplicate_count"] + rejected != preview.requested:
        raise InvalidStoredData("Các dòng trong bản xem trước không khớp phạm vi đã yêu cầu.")
    page_count = staged = 0
    samples = []
    with database_errors("stage_refresh", request.id):
        try:
            for index, page in enumerate(_proposal_pages(preview, originals)):
                if authorize() != actor:
                    raise ActionForbidden("Tài khoản lập bản xem trước đã thay đổi.")
                _page_ref(request, index).create({"changes": page}, retry=None, timeout=TIMEOUT)
                page_count += 1
                staged += len(page)
                for item in page[:3 - len(samples)]:
                    name = item["changes"].get("name", originals[item["place_id"]]["name"])
                    samples.append({"name": name[:160], "fields": [k for k in item["changes"] if k != "collected_at"]})
            if authorize() != actor:
                raise ActionForbidden("Tài khoản lập bản xem trước đã thay đổi.")
            request.update({
                "fetched_at": timestamp(preview.fetched_at, "fetched_at"),
                "source_timestamp": timestamp(preview.source_timestamp, "source_timestamp") if preview.source_timestamp else None,
                "input_count": preview.requested, "valid_count": preview.requested - rejected,
                "would_update": staged, "duplicate_count": counts["duplicate_count"] + counts["would_update"] - staged,
                "rejected_count": rejected, "missing_count": len(preview.missing), "invalid_count": len(preview.invalid),
                "missing_sample": preview.missing[:20], "invalid_sample": preview.invalid[:20], "samples": samples,
                "batch_count": page_count, "import_status": "not_started",
            }, option=db.write_option(last_update_time=before.update_time), retry=None, timeout=TIMEOUT)
        except (api.AlreadyExists, api.FailedPrecondition) as exc:
            raise Conflict("Bản xem trước đã thay đổi hoặc lượt cập nhật đã được thay thế.") from exc
        except UNCERTAIN as exc:
            raise WriteUncertain("Chưa xác nhận lưu bản xem trước. Hãy đối chiếu lịch sử cập nhật.", request.id) from exc


def _check_receipt(snapshot, request, actor):
    state = snapshot.to_dict()
    if state.get("refresh_run_id") != request.id or state.get("actor_uid") != actor or state.get("type") != "api_import":
        raise Conflict("Mã lần nhập đã thuộc một lượt khác.")


def _begin_import(db, tx, request, journal, actor):
    # Check observed versions at commit. Two confirming clients must not hold shared locks
    # on the same journal while both wait to upgrade to a write lock.
    snapshot = read_run(request)
    info = _owned_request(snapshot, actor, "preview_ready")
    if "batch_count" not in info:
        raise Conflict("Nhật ký cũ chưa lưu các dòng xem trước. Hãy tạo một yêu cầu cập nhật mới.")
    existing = journal.get(retry=READ_RETRY, timeout=TIMEOUT)
    if existing.exists:
        _check_receipt(existing, request, actor)
        return
    tx.create(journal, {
        "type": "api_import", "source_id": "osm", "province": info["province"], "actor_uid": actor,
        "refresh_run_id": request.id, "status": "running", "started_at": SERVER_TIMESTAMP, "finished_at": None,
        "input_count": info["input_count"], "valid_count": info["valid_count"], "rejected_count": info["rejected_count"],
        "duplicate_count": info["duplicate_count"], "would_update": info["would_update"],
        "batch_count": info["batch_count"], "next_batch": 0, "inserted_count": 0, "updated_count": 0,
        "conflict_count": 0, "failed_count": 0, "error_summary": None,
    })
    tx.update(request, {"import_status": "running", "import_run_id": journal.id},
              option=db.write_option(last_update_time=snapshot.update_time))


def _still_current(snapshot, proposal, province):
    if snapshot is None or not snapshot.exists or snapshot.update_time != proposal["version"]:
        return False
    place = snapshot.to_dict()
    return (place.get("manual_override") is False and place.get("kind") == "attraction"
            and place.get("source_id") == "osm" and place.get("province") == province
            and place.get("external_id") == proposal["external_id"])


def _apply_page(db, tx, request, journal, state):
    batch = _page_ref(request, state["next_batch"]).get(retry=READ_RETRY, timeout=TIMEOUT)
    proposals = (batch.to_dict() or {}).get("changes")
    if not isinstance(proposals, list) or not 0 < len(proposals) <= BATCH_SIZE:
        raise InvalidStoredData("Không đọc được lô thay đổi đã xem trước.")
    refs = [db.collection("places").document(p["place_id"]) for p in proposals]
    docs = {s.id: s for s in db.get_all(refs, retry=READ_RETRY, timeout=TIMEOUT)}
    updated = 0
    for ref, proposal in zip(refs, proposals):
        if not _still_current(docs.get(ref.id), proposal, state["province"]):
            continue
        changes = proposal["changes"]
        if not isinstance(changes, dict) or not changes or not changes.keys() <= set(OSM_FIELDS):
            raise InvalidStoredData("Bản xem trước có trường nằm ngoài phạm vi cập nhật OSM.")
        tx.update(ref, dict(changes, updated_at=SERVER_TIMESTAMP, updated_by=state["actor_uid"], import_run_id=journal.id),
                  option=db.write_option(last_update_time=proposal["version"]))
        updated += 1
    conflicts = len(proposals) - updated
    state["updated_count"] += updated
    state["conflict_count"] += conflicts
    state["rejected_count"] += conflicts
    state["valid_count"] -= conflicts
    state["next_batch"] += 1


def _finished(state):
    return state["next_batch"] == state["batch_count"] and state["finished_at"] is not None


def _advance(db, tx, request, journal):
    snapshot = read_run(journal)
    state = snapshot.to_dict()
    if _finished(state):
        return True
    if state["next_batch"] < state["batch_count"]:
        _apply_page(db, tx, request, journal, state)
    done = state["next_batch"] == state["batch_count"]
    status = "running"
    if done:
        status = "completed" if not state["rejected_count"] else ("partial" if state["valid_count"] else "failed")
    state.update(status=status, finished_at=SERVER_TIMESTAMP if done else None, failed_count=0,
                 error_summary="Một số địa điểm thiếu, sai dữ liệu hoặc đã thay đổi phiên bản."
                               if done and state["rejected_count"] else None)
    tx.update(journal, state, option=db.write_option(last_update_time=snapshot.update_time))
    tx.update(request, {"import_status": status})
    return done


def _pause(db, tx, request, journal):
    snapshot = read_run(journal)
    state = snapshot.to_dict()
    if _finished(state):
        return True
    remaining = state["would_update"] - state["updated_count"] - state["conflict_count"]
    status = "partial" if state["next_batch"] else "failed"
    tx.update(journal, {"failed_count": remaining, "status": status, "finished_at": SERVER_TIMESTAMP,
                        "error_summary": "Lần nhập bị gián đoạn. Có thể tiếp tục từ lô đã xác nhận."},
              option=db.write_option(last_update_time=snapshot.update_time))
    tx.update(request, {"import_status": status})
    return False


def confirm_refresh(db, run_id, authorize, invalidate):
    request = run_reference(db, run_id)
    # All confirmations of the same preview share one journal and cursor, across browser sessions.
    journal = run_reference(db, "apply-" + run_id)
    actor = authorize()
    try:
        run_transaction(db, journal, "begin_api_import", lambda tx: _begin_import(db, tx, request, journal, actor))
    except (Conflict, WriteUncertain) as error:
        try:
            existing = read_run(journal)
        except PlaceNotFound:
            raise error
        _owned_request(read_run(request), actor, "preview_ready")
        _check_receipt(existing, request, actor)
    conflicts = 0
    while True:
        if authorize() != actor:
            raise ActionForbidden("Tài khoản xác nhận lần nhập đã thay đổi.")
        try:
            done = run_transaction(db, journal, "apply_api_import", lambda tx: _advance(db, tx, request, journal))
            conflicts = 0
        except Conflict:
            # A definite precondition failure committed no writes. Rebuild the page from fresh versions.
            conflicts += 1
            if conflicts >= 3:
                raise
            continue
        except WriteUncertain as error:
            # Reconcile a lost ACK before deciding whether the user needs to resume. Never call OSM again.
            try:
                state = read_run(journal).to_dict()
            except TravelanaError:
                raise error
            if not _finished(state):
                raise
            done = True
        except TravelanaError:
            if authorize() != actor:
                raise ActionForbidden("Tài khoản xác nhận lần nhập đã thay đổi.")
            done = run_transaction(db, journal, "pause_api_import", lambda tx: _pause(db, tx, request, journal))
            if not done:
                raise
        finally:
            invalidate()
        if done:
            return run_info(read_run(journal))
