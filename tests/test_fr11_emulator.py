import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import uuid4

from firebase_admin import auth
from google.api_core import exceptions as api
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client, SERVER_TIMESTAMP
from streamlit.testing.v1 import AppTest

from data_pipeline.src.import_adapter import firestore_payload
from data_pipeline.src.refresh import SourceError
from data_pipeline.src.sources import OFFICIAL
from data_pipeline.src.validation import validate_place
from src.auth import login
from src.errors import AccessDenied, ActionForbidden, Conflict, QuotaExceeded, TravelanaError
from src.firestore_client import emulator_hosts, get_app, project_id
from src.repository import PlaceRepository
from src.runs import run_transaction
from src.services import PlaceService
from src.source_updates import _still_current


def element(n, name=None):
    return {"type": "node", "id": n, "lat": 16.43, "lon": 107.59,
            "tags": {"name": name or f"Tên mới {n}", "tourism": "museum", "fee": "yes", "addr:street": "Đường khác"}}


@unittest.skipUnless(os.getenv("FIRESTORE_EMULATOR_HOST") and os.getenv("FIREBASE_AUTH_EMULATOR_HOST"),
                     "Cần Auth và Firestore Emulator")
class FR11EmulatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(emulator_hosts()) or not project_id().startswith("demo-"):
            raise RuntimeError("Chỉ chạy ca ghi trên hai Emulator cục bộ.")
        password = secrets.token_urlsafe(22)
        cls.user = auth.create_user(email=f"fr11-{uuid4().hex}@travelana.test", password=password, app=get_app())
        cls.addClassCleanup(auth.delete_user, cls.user.uid, app=get_app())
        auth.set_custom_user_claims(cls.user.uid, {"admin": True}, app=get_app())
        cls.token = login(cls.user.email, password)

    def setUp(self):
        project = "demo-fr11-" + uuid4().hex[:10]
        self.db = Client(project=project, credentials=AnonymousCredentials())
        self.other_db = Client(project=project, credentials=AnonymousCredentials())
        self.addCleanup(self.db.close)
        self.addCleanup(self.other_db.close)
        self.service = PlaceService(PlaceRepository(self.db))
        self.other = PlaceService(PlaceRepository(self.other_db))
        self.places = self.db.collection("places")
        self.runs = self.db.collection("import_runs")
        self.policy = {"public_csv": {"osm", "dn_47_2026"}, "api_refresh": {"osm"}}
        policy_patch = patch("src.services.load_permissions", return_value=self.policy)
        policy_patch.start()
        self.addCleanup(policy_patch.stop)

    def place(self, n, **changes):
        row = {"place_id": f"p{n}", "name": f"Tên gốc {n}", "province": "Huế", "source_name": "OSM",
               "source_id": "osm", "external_id": f"node/{n}", "source_url": f"https://www.openstreetmap.org/node/{n}",
               "category": "museum", "kind": "attraction", "collected_at": "2026-12-01T10:00:00Z",
               "latitude": 16.41, "longitude": 107.6, **changes}
        ref = self.places.document(row["place_id"])
        ref.create(dict(firestore_payload(validate_place(row)), updated_at=SERVER_TIMESTAMP, created_at=SERVER_TIMESTAMP))
        return ref

    def preview(self, *elements):
        with patch("src.services.fetch_osm_scope", return_value={"elements": list(elements),
                   "osm3s": {"timestamp_osm_base": "2026-12-01T14:00:00Z"}}) as fetch:
            run_id = self.service.preview_api_update(self.token, "Huế")
        fetch.assert_called_once()
        return run_id

    def test_preview_confirm_and_repeat_with_real_versions_and_provenance(self):
        price = {"amount_vnd": 50000, "unit": "person/visit", "conditions": "Vé phổ thông",
                 "observed_at": "2026-12-01", "source_url": OFFICIAL}
        first = self.place(1, address="Địa chỉ đã rà soát", price=price)
        before = first.get().to_dict()
        manual = self.place(2, manual_override=True)
        missing = self.place(3)
        invalid = self.place(4)
        changed = self.place(5)
        deleted = self.place(6)
        different_province = self.place(7, province="Hà Nội")
        self.assertNotIn("Tên mới 1", self.other.scope_frame().name.tolist())
        run_id = self.preview(element(1), element(2), dict(element(4), lat=95), element(5), element(6))
        request = self.service.get_import_run(self.token, run_id)
        self.assertEqual((request["status"], request["import_status"], request["would_update"]), ("preview_ready", "not_started", 3))
        self.assertEqual((request["missing_count"], request["invalid_count"], request["duplicate_count"]), (1, 1, 1))
        self.assertIsInstance(request["fetched_at"], datetime)
        self.assertIsInstance(request["source_timestamp"], datetime)
        self.assertEqual(first.get().to_dict(), before)
        changed.update({"name": "Đã sửa ở phiên khác"})
        deleted.delete()
        receipt = self.other.confirm_api_update(self.token, run_id)
        self.assertEqual((receipt["status"], receipt["updated_count"], receipt["conflict_count"]), ("partial", 1, 2))
        self.assertEqual((receipt["input_count"], receipt["rejected_count"], receipt["duplicate_count"]), (6, 4, 1))
        self.assertEqual(self.other.confirm_api_update(self.token, run_id)["run_id"], receipt["run_id"])
        self.assertEqual(len(self.runs.get()), 2)
        saved = first.get().to_dict()
        self.assertEqual(saved["name"], "Tên mới 1")
        for field in ("created_at", "price", "address", "manual_override"):
            self.assertEqual(saved[field], before[field])
        self.assertEqual(saved["updated_by"], self.user.uid)
        self.assertEqual(saved["import_run_id"], receipt["run_id"])
        self.assertIn("Tên mới 1", self.other.scope_frame().name.tolist())
        self.assertEqual(manual.get().to_dict()["name"], "Tên gốc 2")
        self.assertTrue(missing.get().exists and invalid.get().exists)
        self.assertEqual(changed.get().to_dict()["name"], "Đã sửa ở phiên khác")
        self.assertFalse(deleted.get().exists)
        self.assertEqual(different_province.get().to_dict()["name"], "Tên gốc 7")

    def test_default_denial_revalidation_and_owner_protection(self):
        ref = self.place(1)
        with patch("src.services.fetch_osm_scope") as fetch:
            with self.assertRaises(AccessDenied):
                self.service.preview_api_update(None, "Huế")
            with self.assertRaises(ActionForbidden):
                self.service.preview_api_update(self.token, "Quảng Trị")
            self.policy["api_refresh"].clear()
            with self.assertRaises(ActionForbidden):
                self.service.preview_api_update(self.token, "Huế")
            fetch.assert_not_called()
        self.assertEqual(self.runs.get(), [])
        self.policy["api_refresh"].add("osm")
        run_id = self.preview(element(1))
        self.policy["api_refresh"].clear()
        with self.assertRaises(ActionForbidden):
            self.service.confirm_api_update(self.token, run_id)
        self.policy["api_refresh"].add("osm")
        with patch.object(self.other, "verify_admin", return_value="another-admin"), self.assertRaises(ActionForbidden):
            self.other.confirm_api_update(self.token, run_id)
        with self.assertRaises(AccessDenied):
            self.service.confirm_api_update(None, run_id)
        self.assertEqual(ref.get().to_dict()["name"], "Tên gốc 1")
        self.assertFalse(self.runs.document("apply-" + run_id).get().exists)

    def test_source_failure_reports_status_and_cooldown_without_repeating_network(self):
        ref = self.place(1)
        with patch("src.services.fetch_osm_scope", side_effect=SourceError("unavailable")) as fetch:
            with self.assertRaises(TravelanaError):
                self.service.preview_api_update(self.token, "Huế")
            with self.assertRaises(Conflict):
                self.service.preview_api_update(self.token, "Huế")
            fetch.assert_called_once()
        runs = self.service.list_import_runs(self.token)
        self.assertEqual([(r["status"], r["import_status"]) for r in runs], [("failed", "not_started")])
        self.assertEqual(ref.get().to_dict()["name"], "Tên gốc 1")

    def test_overpass_quota_is_reported_without_retry_or_place_write(self):
        ref = self.place(1)
        before = ref.get().update_time
        with patch("data_pipeline.src.refresh.build_opener") as opener:
            open_url = opener.return_value.open
            open_url.side_effect = HTTPError("https://overpass.invalid", 429, "Too Many Requests", {}, None)
            with self.assertRaisesRegex(QuotaExceeded, "Overpass"):
                self.service.preview_api_update(self.token, "Huế")
            open_url.assert_called_once()
        self.assertEqual(ref.get().update_time, before)
        self.assertEqual([r["status"] for r in self.service.list_import_runs(self.token)], ["failed"])

    def test_manual_edit_between_version_read_and_commit_is_preserved(self):
        ref = self.place(1)
        run_id = self.preview(element(1))
        checks = []

        def racing_edit(snapshot, proposal, province):
            eligible = _still_current(snapshot, proposal, province)
            if not checks:
                self.other_db.collection("places").document("p1").update({"name": "Sửa tay", "manual_override": True})
            checks.append(eligible)
            return eligible

        with patch("src.source_updates._still_current", side_effect=racing_edit):
            receipt = self.service.confirm_api_update(self.token, run_id)
        self.assertEqual(checks, [True, False])
        self.assertEqual((receipt["updated_count"], receipt["conflict_count"], receipt["status"]), (0, 1, "failed"))
        self.assertEqual(ref.get().to_dict()["name"], "Sửa tay")

    def test_disabled_admin_and_old_preview_without_staged_rows_cannot_write(self):
        ref = self.place(1)
        password = secrets.token_urlsafe(20)
        user = auth.create_user(email=f"fr11-disabled-{uuid4().hex}@travelana.test", password=password, app=get_app())
        self.addCleanup(auth.delete_user, user.uid, app=get_app())
        auth.set_custom_user_claims(user.uid, {"admin": True}, app=get_app())
        token = login(user.email, password)
        with patch("src.services.fetch_osm_scope", return_value={"elements": [element(1)]}):
            new_id = self.service.preview_api_update(token, "Huế")
        auth.update_user(user.uid, disabled=True, app=get_app())
        with self.assertRaises(AccessDenied):
            self.service.confirm_api_update(token, new_id)
        self.runs.document("legacy").create({"type": "api_refresh", "source_id": "osm",
                  "actor_uid": self.user.uid, "status": "preview_ready", "started_at": SERVER_TIMESTAMP})
        with self.assertRaises(Conflict):
            self.other.confirm_api_update(self.token, "legacy")
        self.assertFalse(self.runs.document("apply-" + new_id).get().exists)
        self.assertFalse(self.runs.document("apply-legacy").get().exists)
        self.assertEqual(ref.get().to_dict()["name"], "Tên gốc 1")

    def test_batched_import_resumes_with_the_same_journal_after_quota(self):
        self.place(1)
        self.place(2)
        with patch("src.source_updates.BATCH_SIZE", 1):
            run_id = self.preview(element(1), element(2))
        calls = []

        def intermittent(db, ref, op, fn):
            if op == "apply_api_import":
                calls.append(op)
                if len(calls) == 2:
                    raise QuotaExceeded("Hết hạn mức")
            return run_transaction(db, ref, op, fn)

        with patch("src.source_updates.run_transaction", side_effect=intermittent), self.assertRaises(QuotaExceeded):
            self.service.confirm_api_update(self.token, run_id)
        partial = self.service.get_import_run(self.token, "apply-" + run_id)
        self.assertEqual((partial["status"], partial["updated_count"], partial["failed_count"]), ("partial", 1, 1))
        with patch("src.services.fetch_osm_scope") as fetch:
            receipt = self.other.confirm_api_update(self.token, run_id)
            fetch.assert_not_called()
        self.assertEqual((receipt["status"], receipt["updated_count"], receipt["failed_count"]), ("completed", 2, 0))
        self.assertEqual(self.service.get_import_run(self.token, run_id)["import_status"], "completed")

    def test_lost_commit_response_reconciles_without_second_write(self):
        self.place(1)
        run_id = self.preview(element(1))
        rpc = self.db._firestore_api.commit
        place_commits = []

        def lost_ack(*args, **kwargs):
            result = rpc(*args, **kwargs)
            if any("/places/p1" in w.update.name for w in kwargs["request"]["writes"]):
                place_commits.append(result)
                raise api.DeadlineExceeded("lost ack")
            return result

        with patch.object(self.db._firestore_api, "commit", side_effect=lost_ack):
            receipt = self.service.confirm_api_update(self.token, run_id)
        self.assertEqual((receipt["status"], receipt["updated_count"]), ("completed", 1))
        self.assertEqual(len(place_commits), 1)

    def test_two_confirmations_do_not_apply_a_change_twice(self):
        self.place(1)
        run_id = self.preview(element(1))
        barrier = Barrier(2)

        def confirm(service):
            barrier.wait(timeout=10)
            try:
                return service.confirm_api_update(self.token, run_id)["updated_count"]
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(confirm, [self.service, self.other]))
        self.assertIn(1, results)
        self.assertEqual(len(self.runs.get()), 2)
        self.assertEqual(self.service.get_import_run(self.token, "apply-" + run_id)["updated_count"], 1)

    def test_streamlit_guest_export_and_admin_preview_confirm_history(self):
        ref = self.place(1)
        app_file = str(Path(__file__).resolve().parents[1] / "app.py")
        with patch("src.services.get_service", return_value=self.service), patch(
                "src.services.fetch_osm_scope", return_value={"elements": [element(1)]}) as fetch:
            guest = AppTest.from_file(app_file).run()
            self.assertTrue(guest.get("download_button"))
            self.assertFalse(guest.error or guest.exception)
            admin = AppTest.from_file(app_file, default_timeout=15)
            admin.session_state["id_token"] = self.token
            admin.session_state["screen"] = "admin_import"
            admin.run()

            def click(label):
                next(b for b in admin.button if b.label == label).click().run()
                self.assertFalse(admin.error or admin.exception)

            click("API được phép")
            self.policy["api_refresh"].clear()
            admin.run()
            self.assertTrue(next(b for b in admin.button if b.label == "Kiểm tra dữ liệu").disabled)
            self.policy["api_refresh"].add("osm")
            admin.selectbox(key="api_province").set_value("Huế").run()
            fetch.assert_not_called()
            click("Kiểm tra dữ liệu")
            self.assertEqual(admin.session_state["screen"], "admin_api_preview")
            admin.run()
            click("Tiếp tục")
            self.assertEqual(ref.get().to_dict()["name"], "Tên gốc 1")
            click("Về xem trước")
            click("Tiếp tục")
            click("Xác nhận nhập")
            self.assertEqual(admin.session_state["screen"], "admin_run")
            self.assertEqual(ref.get().to_dict()["name"], "Tên mới 1")
            click("Xem yêu cầu nguồn")
            click("Xem kết quả nhập")
            fetch.assert_called_once()
