import os
import secrets
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch
from uuid import uuid4

from firebase_admin import auth
from google.api_core import exceptions as api
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client, SERVER_TIMESTAMP
from streamlit.testing.v1 import AppTest

from data_pipeline.src.analytics import calculate_statistics, compare_places, map_points
from data_pipeline.src.import_adapter import preview_import
from data_pipeline.src.refresh import RefreshBusy, request_refresh
from src.auth import login, verify_admin_claims
from src.errors import AccessDenied, ActionForbidden, Conflict, InvalidStoredData, QuotaExceeded, WriteUncertain
from src.firestore_client import emulator_hosts, get_app, project_id
from src.imports import Handoff, import_handoff, preview_counts
from src.refresh_log import FirestoreRefreshLog
from src.repository import PlaceRepository
from src.runs import run_transaction
from src.services import PlaceService


def row(key):
    return dict(place_id=key, external_id="ext-" + key, name="Khách sạn " + key, kind="hotel", province="Đà Nẵng",
                source_id="vihorec", source_name="QA", source_url="https://example.org/place", latitude=16.06,
                longitude=108.21, collected_at="2026-12-01T00:00:00Z")


@unittest.skipUnless(os.getenv("FIRESTORE_EMULATOR_HOST") and os.getenv("FIREBASE_AUTH_EMULATOR_HOST"),
                     "Cần cả Auth và Firestore Emulator")
class SyncEmulatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(emulator_hosts()) or not project_id().startswith("demo-"):
            raise RuntimeError("Chỉ chạy ca ghi trên Emulator.")
        cls.password = secrets.token_urlsafe(20)
        cls.user = auth.create_user(email=f"qa-{uuid4().hex}@travelana.test", password=cls.password, app=get_app())
        cls.addClassCleanup(auth.delete_user, cls.user.uid, app=get_app())
        auth.set_custom_user_claims(cls.user.uid, {"admin": True}, app=get_app())
        cls.token = login(cls.user.email, cls.password)

    def setUp(self):
        # Separate namespaces prevent tests or a local demo from sharing the fixed OSM lock.
        project = "demo-fr10-" + uuid4().hex[:10]
        self.db = Client(project=project, credentials=AnonymousCredentials())
        self.other_db = Client(project=project, credentials=AnonymousCredentials())
        self.addCleanup(self.db.close)
        self.addCleanup(self.other_db.close)
        self.service = PlaceService(PlaceRepository(self.db))
        self.reader = PlaceService(PlaceRepository(self.other_db))
        self.log = FirestoreRefreshLog(self.db, lambda _: self.user.uid)
        self.lock = self.db.collection("refresh_state").document("osm")

    def test_two_clients_and_derived_views_after_import_crud_and_reload(self):
        self.assertTrue(self.service.scope_frame().empty)
        self.assertTrue(self.reader.scope_frame().empty)
        handoff = Handoff("vihorec", "qa-digest", preview_import([row("a"), row("b")]))
        with patch("src.services.load_handoff", return_value=handoff):
            digest, counts = self.service.preview_handoff(self.token, "vihorec")
            self.assertEqual(counts["would_insert"], 2)
            self.service.import_handoff(self.token, "vihorec", "qa-import", digest)
        self.assertEqual(len(self.service.scope_frame()), 2)
        self.reader.refresh()
        selected = self.reader.list_public_places({"kind": "hotel", "province": "Đà Nẵng"})
        self.assertEqual(calculate_statistics(selected)["total"], 2)
        self.assertCountEqual(map_points(selected).place_id.tolist(), ["a", "b"])
        self.assertEqual(compare_places(selected, ["b", "a"])["rows"].place_id.tolist(), ["b", "a"])
        current = self.service.get_place(self.token, "a")
        self.service.update_place(self.token, "a", dict(row("a"), name="Tên mới"), current["version"])
        self.assertEqual(self.reader.public_detail("a")["name"], "Tên mới")
        new_server = PlaceService(PlaceRepository(self.other_db))
        self.assertIn("Tên mới", new_server.scope_frame().name.tolist())
        with self.assertRaises(Conflict):
            self.reader.delete_place(self.token, "a", current["version"], confirmed_id="a")
        self.assertIn("Tên mới", self.reader.list_public_places({"kind": "hotel"}).name.tolist())
        self.service.delete_place(self.token, "a", self.service.get_place(self.token, "a")["version"], confirmed_id="a")
        self.reader.refresh()
        self.assertEqual(map_points(self.reader.list_public_places()).place_id.tolist(), ["b"])

    def test_journal_counts_idempotence_protection_and_legacy_data(self):
        places = self.db.collection("places")
        places.document("manual").create(dict(row("manual"), name="Tên đã sửa", manual_override=True))
        places.document("old-id").create(dict(row("alias"), place_id="old-id"))
        inputs = [row("a"), row("b"), row("a"), row("manual"), row("alias"), dict(row("bad"), source_url="")]
        handoff = Handoff("vihorec", "digest", preview_import(inputs))
        self.assertEqual(preview_counts(self.db, handoff)["would_insert"], 2)
        with patch("src.imports.BATCH_SIZE", 1):
            result = import_handoff(self.db, handoff, "stable", lambda: self.user.uid, self.service.refresh)
            again = import_handoff(self.other_db, handoff, "stable", lambda: self.user.uid, self.reader.refresh)
        self.assertEqual(result["status"], "partial")
        self.assertIsInstance(result["finished_at"], datetime)
        for field, count in dict(input_count=6, valid_count=4, inserted_count=2, updated_count=0,
                                 duplicate_count=2, rejected_count=2, failed_count=0).items():
            self.assertEqual(result[field], count)
            self.assertEqual(again[field], count)
        self.assertEqual(places.document("manual").get().to_dict()["name"], "Tên đã sửa")
        self.assertFalse(places.document("alias").get().exists)
        run = self.reader.get_import_run(self.token, "stable")
        self.assertIsInstance(run["started_at"], datetime)
        self.assertGreaterEqual(run["finished_at"], run["started_at"])
        self.assertEqual(run["actor_uid"], self.user.uid)
        self.assertEqual(sorted(run["row_errors"], key=lambda e: e["row"]),
                         [{"row": 5, "code": "identity_conflict"}, {"row": 6, "code": "invalid_row"}])
        with self.assertRaises(Conflict):
            import_handoff(self.db, handoff, "stable", lambda: "other", self.service.refresh)
        self.db.collection("import_runs").document("legacy").create(dict(status="success", started_at=SERVER_TIMESTAMP,
                   source_ids=["vihorec", "osm"], input_count=1188, skipped_count=0))
        self.assertEqual([r["run_id"] for r in self.reader.list_import_runs(self.token)], ["legacy", "stable"])

    def test_malformed_existing_identity_keeps_place_and_records_failed_run(self):
        ref = self.db.collection("places").document("bad")
        ref.create(dict(row("bad"), external_id=["malformed"]))
        handoff = Handoff("vihorec", "digest", preview_import([row("bad")]))
        with self.assertRaises(InvalidStoredData):
            preview_counts(self.db, handoff)
        with self.assertRaises(InvalidStoredData):
            import_handoff(self.db, handoff, "check", lambda: self.user.uid, self.service.refresh)
        run = self.service.get_import_run(self.token, "check")
        self.assertEqual((run["status"], run["failed_count"], run["inserted_count"]), ("failed", 1, 0))
        self.assertEqual(ref.get().to_dict()["external_id"], ["malformed"])

    def test_interrupted_batch_resumes_from_confirmed_checkpoint(self):
        handoff = Handoff("vihorec", "digest", preview_import([row("a"), row("b")]))
        calls = []

        def intermittent(*args):
            calls.append(args[2])
            if len(calls) == 2:
                raise QuotaExceeded("Hết hạn mức")
            return run_transaction(*args)

        with patch("src.imports.BATCH_SIZE", 1), patch("src.imports.run_transaction", side_effect=intermittent):
            with self.assertRaises(QuotaExceeded):
                import_handoff(self.db, handoff, "resume", lambda: self.user.uid, self.service.refresh)
        prior = self.service.get_import_run(self.token, "resume")
        self.assertEqual((prior["status"], prior["next_index"], prior["failed_count"]), ("partial", 1, 1))
        self.assertEqual(len(self.service.scope_frame()), 1)
        result = import_handoff(self.other_db, handoff, "resume", lambda: self.user.uid, self.reader.refresh)
        self.assertEqual((result["status"], result["inserted_count"], result["failed_count"]), ("completed", 2, 0))

    def test_lost_commit_ack_is_read_back_without_replaying(self):
        rpc = self.db._firestore_api.commit

        def lose_response(*args, **kwargs):
            result = rpc(*args, **kwargs)
            if kwargs["request"].get("transaction"):
                self.assertIsNone(kwargs["retry"])
                raise api.DeadlineExceeded("simulated lost ack")
            return result

        handoff = Handoff("vihorec", "digest", preview_import([row("one")]))
        with patch.object(self.db._firestore_api, "commit", side_effect=lose_response) as commit:
            result = import_handoff(self.db, handoff, "lost", lambda: self.user.uid, self.service.refresh)
        self.assertEqual((result["status"], result["inserted_count"]), ("completed", 1))
        self.assertEqual(sum(bool(c.kwargs["request"].get("transaction")) for c in commit.call_args_list), 1)

    def test_source_wide_race_cooldown_lease_expiry_and_ownership(self):
        other = FirestoreRefreshLog(self.other_db, lambda _: self.user.uid)
        barrier = Barrier(2)

        def reserve(entry):
            ledger, province = entry
            barrier.wait(timeout=10)
            try:
                return ledger.start("osm", province)
            except RefreshBusy:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [key for key in pool.map(reserve, [(self.log, "Huế"), (other, "Đà Nẵng")]) if key]
        self.assertEqual(len(winners), 1)
        first = winners[0]
        with self.assertRaises(ActionForbidden):
            FirestoreRefreshLog(self.other_db, lambda _: "other-admin").finish(first, "preview_ready")
        reserved = self.lock.get().to_dict()["reserved_at"]
        self.lock.update({"reserved_at": reserved - timedelta(seconds=65)})
        with self.assertRaises(RefreshBusy):
            other.start("osm", "Hà Nội")
        self.lock.update({"reserved_at": reserved - timedelta(seconds=301)})
        replacement = other.start("osm", "Hà Nội")
        self.assertEqual(self.service.get_import_run(self.token, first)["status"], "expired")
        with self.assertRaises(RefreshBusy):
            self.log.finish(first, "preview_ready")
        self.assertEqual(self.lock.get().to_dict()["active_run_id"], replacement)
        other.finish(replacement, "failed")
        self.assertEqual(self.service.get_import_run(self.token, replacement)["status"], "failed")
        with self.assertRaises(RefreshBusy):
            self.log.start("osm", "Đà Nẵng")

    def test_source_configuration_and_uncertain_reservation_block_fetch(self):
        with self.assertRaises(ActionForbidden):
            self.service.refresh_log(self.token).start("osm", "Huế")
        with self.assertRaises(AccessDenied):
            self.service.list_import_runs(None)
        known = [dict(kind="attraction", province="Huế", source_id="osm", place_id="qa", external_id="node/1",
                      source_url="https://www.openstreetmap.org/node/1")]
        fetch = Mock(return_value={"elements": []})
        args = dict(log=self.log, verify_admin=verify_admin_claims, approved_sources={"osm"}, fetch=fetch)
        with patch.object(self.db._firestore_api, "commit", side_effect=api.ResourceExhausted("quota")):
            with self.assertRaises(QuotaExceeded):
                request_refresh(self.token, "osm", "Huế", known, **args)
        fetch.assert_not_called()
        with patch.object(self.db._firestore_api, "commit", side_effect=api.DeadlineExceeded("unknown")):
            with self.assertRaises(WriteUncertain):
                request_refresh(self.token, "osm", "Huế", known, **args)
        fetch.assert_not_called()
        result = request_refresh(self.token, "osm", "Huế", known, **args)
        self.assertEqual(self.service.get_import_run(self.token, result.run_id)["status"], "preview_ready")
        fetch.assert_called_once()

    def test_revoked_session_cannot_read_history_or_confirm_import(self):
        email = f"qa-revoke-{uuid4().hex}@travelana.test"
        user = auth.create_user(email=email, password=self.password, app=get_app())
        self.addCleanup(auth.delete_user, user.uid, app=get_app())
        auth.set_custom_user_claims(user.uid, {"admin": True}, app=get_app())
        token = login(email, self.password)
        self.assertEqual(self.service.list_import_runs(token), [])
        time.sleep(1.05)  # Firebase auth_time and revocation are recorded to whole seconds.
        auth.revoke_refresh_tokens(user.uid, app=get_app())
        with self.assertRaises(AccessDenied):
            self.service.list_import_runs(token)
        with self.assertRaises(AccessDenied):
            self.service.import_handoff(token, "osm", "blocked", "digest")
        self.assertFalse(self.db.collection("import_runs").document("blocked").get().exists)

    def test_failed_finish_never_releases_a_preview_or_calls_source_twice(self):
        known = [dict(kind="attraction", province="Huế", source_id="osm", place_id="qa", external_id="node/1",
                      source_url="https://www.openstreetmap.org/node/1")]
        rpc = self.db._firestore_api.commit
        commits = []

        def lose_second_ack(*args, **kwargs):
            response = rpc(*args, **kwargs)
            commits.append(response)
            if len(commits) == 2:
                raise api.DeadlineExceeded("lost finish ack")
            return response

        fetch = Mock(return_value={"elements": []})
        with patch.object(self.db._firestore_api, "commit", side_effect=lose_second_ack):
            with self.assertRaises(WriteUncertain) as raised:
                request_refresh(self.token, "osm", "Huế", known, log=self.log, verify_admin=verify_admin_claims,
                                approved_sources={"osm"}, fetch=fetch)
        fetch.assert_called_once()
        self.assertEqual(self.service.get_import_run(self.token, raised.exception.reference)["status"], "preview_ready")
        self.assertEqual(len(commits), 2)

    def test_streamlit_uncertain_update_requires_matching_marker(self):
        self.db.collection("places").document("ui").create(row("ui"))
        app_file = str(Path(__file__).resolve().parents[1] / "app.py")
        with patch("src.services.get_service", return_value=self.service):
            admin = AppTest.from_file(app_file)
            admin.session_state["id_token"] = self.token
            admin.session_state["admin_place_id"] = "ui"
            admin.session_state["screen"] = "admin_detail"
            admin.run()
            next(b for b in admin.button if b.label == "Sửa bản ghi").click().run()
            with patch.object(self.service, "update_place", side_effect=WriteUncertain("unknown", "ui", "ours")) as write:
                next(b for b in admin.button if b.label == "Lưu bản ghi").click().run()
                self.assertEqual(admin.session_state["screen"], "admin_check_write")
                self.db.collection("places").document("ui").update({"last_write_id": "another-write"})
                next(b for b in admin.button if b.label == "Đối chiếu bản ghi").click().run()
                self.assertEqual(admin.session_state["screen"], "admin_check_write")
                self.db.collection("places").document("ui").update({"last_write_id": "ours"})
                next(b for b in admin.button if b.label == "Đối chiếu bản ghi").click().run()
                self.assertEqual(admin.session_state["screen"], "admin_saved")
                write.assert_called_once()

    def test_streamlit_import_history_and_second_guest_session(self):
        app_file = str(Path(__file__).resolve().parents[1] / "app.py")
        handoff = Handoff("vihorec", "digest", preview_import([row("ui")]))
        with patch("src.services.get_service", return_value=self.service), patch("src.services.load_handoff", return_value=handoff):
            guest = AppTest.from_file(app_file).run()
            admin = AppTest.from_file(app_file)
            admin.session_state["id_token"] = self.token
            admin.session_state["screen"] = "admin_manage"
            admin.run()
            admin.button(key="rail_Lịch sử nhập").click().run()
            self.assertIn("Chưa có lần nhập", " ".join(el.value for el in admin.get("html")))
            admin.button(key="rail_Nhập dữ liệu").click().run()
            next(b for b in admin.button if b.label == "Khách sạn · ViHoRec").click().run()
            self.assertEqual(self.service.list_import_runs(self.token), [])
            next(b for b in admin.button if b.label == "Xác nhận nhập").click().run()
            self.assertFalse(admin.error or admin.exception)
            self.assertEqual(admin.session_state["screen"], "admin_run")
            self.assertIn("Lần nhập thành công", " ".join(el.value for el in admin.get("html")))
            run_id = admin.session_state["active_run_id"]
            next(b for b in admin.button if b.label == "Về lịch sử").click().run()
            admin.button(key="run_" + run_id).click().run()
            guest.run()
            guest.button(key="place_ui").click().run()
            self.assertFalse(guest.error or guest.exception)
            self.assertEqual(guest.session_state["public_place_id"], "ui")
