"""Checkpointed, create-only import of the team's reviewed place files."""
import json
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from pathlib import Path

from google.api_core import exceptions as api
from google.cloud.firestore import SERVER_TIMESTAMP
from google.cloud.firestore_v1.base_query import FieldFilter

from data_pipeline.src.import_adapter import ImportPreview, preview_import
from .errors import Conflict, InvalidStoredData, PlaceNotFound, TravelanaError, WriteUncertain, log_event
from .repository import MAX_SCOPE, READ_RETRY, TIMEOUT, UNCERTAIN, database_errors
from .runs import read_run, run_reference, run_transaction


HANDOFF = Path(__file__).resolve().parents[1] / "data_pipeline" / "handoff"
FILES = {"vihorec": "hotels.json", "osm": "attractions.json"}
BATCH_SIZE = 100
ERROR_SAMPLE_SIZE = 20
IDENTITY_FIELDS = ("kind", "source_id", "external_id", "manual_override")


@dataclass
class Handoff:
    source: str
    digest: str
    plan: ImportPreview

    @cached_property
    def input_rows(self):
        skipped = {item["row"] for group in (self.plan.skipped, self.plan.rejected) for item in group}
        return [n for n in range(1, self.plan.counts["input_count"] + 1) if n not in skipped]


def safe_row_error(number, reason):
    code = "identity_conflict" if reason == "identity_or_content_conflict" else "invalid_row"
    return {"row": number, "code": code}


def load_handoff(source):
    if source not in FILES:
        raise TravelanaError("Nguồn không thuộc bộ địa điểm đã duyệt.")
    try:
        name = FILES[source]
        raw = (HANDOFF / name).read_bytes()
        digest = json.loads((HANDOFF / "manifest.json").read_bytes())["outputs"][name]
        if digest not in (sha256(raw).hexdigest(), sha256(raw.replace(b"\r\n", b"\n")).hexdigest()):
            raise ValueError
        rows = json.loads(raw)
        if not isinstance(rows, list) or any(not isinstance(p, dict) or p.get("source_id") != source for p in rows):
            raise ValueError
        return Handoff(source, digest, preview_import(rows))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log_event("HANDOFF_INVALID", "read_handoff")
        raise InvalidStoredData("Tệp địa điểm sai định dạng hoặc không khớp manifest của bộ bàn giao.") from exc


def _existing_place(snapshot):
    record = snapshot.to_dict()
    if any(record.get(k) is not None and not isinstance(record[k], str) for k in ("source_id", "external_id", "kind")):
        log_event("INVALID_IDENTITY", "read_import_place", snapshot.id)
        raise InvalidStoredData("Định danh địa điểm trên Firestore sai định dạng. Hãy kiểm tra dữ liệu nguồn.")
    return dict(record, source_id=record.get("source_id"), place_id=snapshot.id)


def preview_counts(db, handoff):
    query = db.collection("places").where(filter=FieldFilter("source_id", "==", handoff.source))
    with database_errors("preview_import"):
        snaps = query.select(IDENTITY_FIELDS).limit(MAX_SCOPE + 1).get(
            retry=READ_RETRY, timeout=TIMEOUT)
    if len(snaps) > MAX_SCOPE:
        raise TravelanaError("Nguồn vượt giới hạn đọc của bản xem trước.")
    existing = [_existing_place(s) for s in snaps]
    known = {s.id for s in snaps}
    places = db.collection("places")
    missing = [places.document(p["place_id"]) for p in handoff.plan.inserts if p["place_id"] not in known]
    with database_errors("preview_import_ids"):
        for start in range(0, len(missing), BATCH_SIZE):
            docs = db.get_all(missing[start:start + BATCH_SIZE], field_paths=IDENTITY_FIELDS,
                              retry=READ_RETRY, timeout=TIMEOUT)
            existing.extend(_existing_place(s) for s in docs if s.exists)
    counts = preview_import(handoff.plan.inserts, existing).counts
    rejected = counts["rejected_count"] + len(handoff.plan.rejected)
    total = handoff.plan.counts["input_count"]
    return dict(counts, input_count=total, valid_count=total - rejected, rejected_count=rejected,
                duplicate_count=counts["duplicate_count"] + len(handoff.plan.skipped))


def _existing_identities(db, tx, places, rows):
    refs = [places.document(p["place_id"]) for p in rows]
    snaps = db.get_all(refs, field_paths=IDENTITY_FIELDS, transaction=tx, retry=None, timeout=TIMEOUT)
    docs = {s.id: _existing_place(s) for s in snaps if s.exists}
    ids = [p["external_id"] for p in rows if p.get("external_id")]
    for offset in range(0, len(ids), 30):
        query = places.where(filter=FieldFilter("external_id", "in", ids[offset:offset + 30]))
        for snap in query.select(IDENTITY_FIELDS).get(transaction=tx, retry=None, timeout=TIMEOUT):
            docs[snap.id] = _existing_place(snap)
    return list(docs.values())


def _owned_checkpoint(snapshot, handoff, actor):
    state = snapshot.to_dict()
    if (state.get("actor_uid"), state.get("input_digest"), state.get("source_id")) != (actor, handoff.digest, handoff.source):
        raise Conflict("Mã lần nhập đã gắn với tài khoản hoặc bộ dữ liệu khác.")
    counts = ("next_index", "inserted_count", "duplicate_count", "rejected_count", "valid_count", "failed_count")
    if (state.get("type") != "handoff" or "finished_at" not in state
            or any(type(state.get(k)) is not int or state[k] < 0 for k in counts)
            or state["next_index"] > len(handoff.plan.inserts)):
        log_event("INVALID_RUN", "read_checkpoint", snapshot.id)
        raise InvalidStoredData("Nhật ký có số liệu không hợp lệ. Hãy đối chiếu lần nhập trên Firestore.")
    return state


def _batch(db, tx, run, handoff, actor):
    snapshot = run.get(transaction=tx, retry=None, timeout=TIMEOUT)
    plan = handoff.plan
    if not snapshot.exists:
        raise PlaceNotFound("Nhật ký lần nhập không còn tồn tại.")
    state = _owned_checkpoint(snapshot, handoff, actor)
    if state["next_index"] == len(plan.inserts) and state["finished_at"] is not None:
        return state
    cursor = state["next_index"]
    rows = plan.inserts[cursor:cursor + BATCH_SIZE]
    places = db.collection("places")
    existing = _existing_identities(db, tx, places, rows) if rows else []
    batch = preview_import(rows, existing)
    for place in batch.inserts:
        tx.create(places.document(place["place_id"]), dict(place, created_at=SERVER_TIMESTAMP,
                  updated_at=SERVER_TIMESTAMP, updated_by=actor, import_run_id=run.id))
    state["next_index"] += len(rows)
    state["inserted_count"] += len(batch.inserts)
    state["duplicate_count"] += len(batch.skipped)
    state["rejected_count"] += len(batch.rejected)
    state["valid_count"] -= len(batch.rejected)
    errors = state.setdefault("row_errors", [])
    for item in batch.rejected[:max(0, ERROR_SAMPLE_SIZE - len(errors))]:
        errors.append(safe_row_error(handoff.input_rows[cursor + item["row"] - 1], item["reason"]))
    done = state["next_index"] == len(plan.inserts)
    status = "completed" if done else "running"
    if done and state["rejected_count"]:
        status = "partial" if state["valid_count"] else "failed"
    state.update(status=status, failed_count=0, finished_at=SERVER_TIMESTAMP if done else None,
                 error_summary="Có dòng không hợp lệ hoặc xung đột mã nguồn." if state["rejected_count"] else None)
    tx.set(run, state)
    return state


def _record_interruption(db, run, handoff, actor, error):
    # An uncertain commit may already have advanced the counters. Read before reporting or resuming.
    try:
        snapshot = read_run(run)
    except PlaceNotFound:
        raise error
    except TravelanaError:
        raise WriteUncertain(f"{error} Chưa đọc lại được nhật ký lần nhập.", run.id) from None
    state = _owned_checkpoint(snapshot, handoff, actor)
    if state["next_index"] == len(handoff.plan.inserts) and state["finished_at"] is not None:
        return state
    remaining = len(handoff.plan.inserts) - state["next_index"]
    with database_errors("pause_import", run.id):
        try:
            run.update({"status": "partial" if state["next_index"] else "failed", "finished_at": SERVER_TIMESTAMP,
                        "failed_count": remaining, "error_summary": "Lượt nhập bị gián đoạn. Có thể tiếp tục từ phần đã xác nhận."},
                       option=db.write_option(last_update_time=snapshot.update_time), retry=None, timeout=TIMEOUT)
        except api.FailedPrecondition:
            pass  # Another invocation advanced the same run.
        except UNCERTAIN:
            log_event("CHECK_WRITE", "pause_import", run.id)
            raise WriteUncertain("Chưa xác nhận trạng thái gián đoạn. Hãy đối chiếu nhật ký lần nhập.", run.id) from None
    raise error


def import_handoff(db, handoff, run_id, authorize, invalidate):
    run = run_reference(db, run_id)
    actor = authorize()
    # Reserve the journal before any place write, including failures in the first batch.
    initial = dict(type="handoff", source_id=handoff.source, actor_uid=actor, input_digest=handoff.digest,
                   input_count=handoff.plan.counts["input_count"], valid_count=handoff.plan.counts["valid_count"],
                   duplicate_count=len(handoff.plan.skipped), rejected_count=len(handoff.plan.rejected),
                   row_errors=[safe_row_error(e["row"], e["reason"]) for e in handoff.plan.rejected[:ERROR_SAMPLE_SIZE]],
                   updated_count=0, inserted_count=0, failed_count=0, next_index=0, started_at=SERVER_TIMESTAMP,
                   finished_at=None, status="running", error_summary=None)
    with database_errors("start_import", run.id):
        try:
            run.create(initial, retry=None, timeout=TIMEOUT)
        except api.AlreadyExists:
            pass  # The transaction checks the actor, source and digest before it can write.
        except UNCERTAIN:
            log_event("CHECK_WRITE", "start_import", run.id)
            try:
                read_run(run)
            except TravelanaError:
                raise WriteUncertain("Chưa xác nhận được việc tạo nhật ký. Hãy đối chiếu cùng mã lần nhập.", run.id) from None
    while True:
        if authorize() != actor:
            raise Conflict("Tài khoản thực hiện lần nhập đã thay đổi.")
        try:
            state = run_transaction(db, run, "import_batch", lambda tx: _batch(db, tx, run, handoff, actor))
        except TravelanaError as exc:
            if authorize() != actor:
                raise Conflict("Tài khoản thực hiện lần nhập đã thay đổi.")
            state = _record_interruption(db, run, handoff, actor, exc)
        finally:
            invalidate()
        if state["next_index"] == len(handoff.plan.inserts):
            try:
                return dict(read_run(run).to_dict(), run_id=run.id)
            except TravelanaError as exc:
                raise WriteUncertain("Firestore đã xác nhận lượt nhập. Hãy đọc lại nhật ký để xem kết quả.", run.id) from exc
