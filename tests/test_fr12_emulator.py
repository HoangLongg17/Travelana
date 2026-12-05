import os
import secrets
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import requests
from firebase_admin import auth, exceptions
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client, SERVER_TIMESTAMP
from streamlit.testing.v1 import AppTest

from scripts.admin_role import set_admin_role
from src.auth import AdminRequired, SessionExpired, login, require_admin, verify_admin_claims
from src.errors import AccessDenied, QuotaExceeded
from src.firestore_client import emulator_hosts, get_app, get_db, project_id
from src.imports import load_handoff
from src.repository import PlaceRepository
from src.services import PlaceService


APP = str(Path(__file__).resolve().parents[1] / "app.py")


@unittest.skipUnless(os.getenv("FIRESTORE_EMULATOR_HOST") and os.getenv("FIREBASE_AUTH_EMULATOR_HOST"),
                     "Cần Auth và Firestore Emulator")
class AdminAccessTests(unittest.TestCase):
    def setUp(self):
        if not all(emulator_hosts()) or not project_id().startswith("demo-"):
            raise RuntimeError("Các ca FR12 chỉ dùng dự án demo trên Emulator cục bộ.")
        self.app = get_app()
        self.password = secrets.token_urlsafe(24)
        self.user = auth.create_user(email=f"fr12-{uuid4().hex}@travelana.test", password=self.password, app=self.app)
        self.addCleanup(auth.delete_user, self.user.uid, app=self.app)
        self.db = Client(project="demo-fr12-" + uuid4().hex[:10], credentials=AnonymousCredentials())
        self.addCleanup(self.db.close)
        self.service = PlaceService(PlaceRepository(self.db))
        self.fixture = load_handoff("osm").plan.inserts[0]
        self.ref = self.db.collection("places").document(self.fixture["place_id"])
        self.ref.create(dict(self.fixture, updated_at=SERVER_TIMESTAMP))

    def admin_login(self):
        set_admin_role(self.user.uid, grant=True, app=self.app)
        return login(self.user.email, self.password)

    def assert_private_actions_denied(self, token):
        before = self.ref.get().update_time
        pid = self.ref.id
        operations = [
            (self.service.create_place, (str(uuid4()), self.fixture), {}),
            (self.service.update_place, (pid, self.fixture, before), {}),
            (self.service.delete_place, (pid, before), {"confirmed_id": pid}),
            (self.service.get_place, (pid,), {}),
            (self.service.list_import_runs, (), {}),
            (self.service.preview_handoff, ("osm",), {}),
            (self.service.import_handoff, ("osm", "test-run", "digest"), {}),
            (self.service.preview_api_update, (self.fixture["province"],), {}),
            (self.service.confirm_api_update, ("test-run",), {}),
        ]
        with patch("src.services.fetch_osm_scope") as fetch:
            for operation, args, kwargs in operations:
                with self.subTest(action=operation.__name__), self.assertRaises(AccessDenied):
                    operation(token, *args, **kwargs)
            fetch.assert_not_called()
        self.assertEqual([(d.id, d.update_time) for d in self.db.collection("places").get()], [(pid, before)])
        self.assertEqual(self.db.collection("import_runs").get(), [])
        self.assertEqual(self.db.collection("refresh_state").get(), [])

    def test_guest_reads_and_current_role_is_required_for_every_private_action(self):
        self.assertEqual(self.service.list_public_places().place_id.tolist(), [self.ref.id])
        self.assert_private_actions_denied(None)
        auth.set_custom_user_claims(self.user.uid, {"editor": True}, app=self.app)
        with self.assertRaises(AdminRequired):
            login(self.user.email, self.password)
        token = self.admin_login()
        self.assertEqual(require_admin(token), self.user.uid)
        self.assertEqual(auth.get_user(self.user.uid, app=self.app).custom_claims, {"editor": True, "admin": True})
        # An owner may change claims before revoking the user's sessions.
        auth.set_custom_user_claims(self.user.uid, {"editor": True}, app=self.app)
        self.assert_private_actions_denied(token)
        set_admin_role(self.user.uid, grant=False, app=self.app)
        self.assertEqual(auth.get_user(self.user.uid, app=self.app).custom_claims, {"editor": True})

    def test_expiry_and_disabled_account_leave_documents_untouched(self):
        token = self.admin_login()
        expires_at = verify_admin_claims(token)["exp"]
        with patch("src.auth.time", return_value=expires_at):
            with self.assertRaises(SessionExpired):
                require_admin(token)
            self.assert_private_actions_denied(token)
        auth.update_user(self.user.uid, disabled=True, app=self.app)
        self.assert_private_actions_denied(token)

    def test_verification_failure_blocks_writes_even_with_a_valid_token(self):
        token = self.admin_login()
        with patch("src.auth.auth.get_user", side_effect=exceptions.UnavailableError("offline")):
            self.assert_private_actions_denied(token)

    def test_role_loss_during_handoff_does_not_write_an_error_checkpoint(self):
        token = self.admin_login()
        handoff = load_handoff("osm")

        def interrupt(*_):
            set_admin_role(self.user.uid, grant=False, app=self.app)
            raise QuotaExceeded("Hết hạn mức")

        with patch("src.imports.run_transaction", side_effect=interrupt), self.assertRaises(AccessDenied):
            self.service.import_handoff(token, "osm", "run", handoff.digest)
        journal = self.db.collection("import_runs").document("run").get().to_dict()
        self.assertEqual((journal["status"], journal["next_index"], journal["finished_at"]), ("running", 0, None))
        self.assertEqual(len(self.db.collection("places").get()), 1)

    def test_role_loss_during_fetch_cannot_publish_or_apply_a_preview(self):
        token = self.admin_login()
        version = self.ref.get().update_time

        def finish_fetch(*_):
            set_admin_role(self.user.uid, grant=False, app=self.app)
            return {"elements": []}

        with patch.object(self.service, "source_permissions", return_value={"api_refresh": {"osm"}}), patch(
                "src.services.fetch_osm_scope", side_effect=finish_fetch), self.assertRaises(AccessDenied):
            self.service.preview_api_update(token, self.fixture["province"])
        runs = self.db.collection("import_runs").get()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].get("import_status"), "not_started")
        self.assertNotEqual(runs[0].get("status"), "preview_ready")
        self.assertEqual(runs[0].reference.collection("preview_batches").get(), [])
        self.assertEqual(self.ref.get().update_time, version)

    def test_direct_admin_entry_invalid_form_denied_and_logout(self):
        with patch("src.services.get_service", return_value=self.service):
            app = AppTest.from_file(APP, default_timeout=12)
            app.query_params["page"] = "admin"
            app.run()

            def click(label):
                next(b for b in app.button if b.label == label).click().run()
                self.assertFalse(app.exception)

            def submit(email, password, label="Đăng nhập"):
                app.text_input(key="login_email").input(email)
                app.text_input(key="login_password").input(password)
                click(label)

            self.assertEqual(app.session_state["screen"], "login")
            submit("", self.password)
            self.assertEqual(app.session_state["screen"], "login_invalid")
            self.assertEqual(app.session_state["login_password"], "")
            submit(self.user.email, secrets.token_urlsafe(16), "Sửa thông tin")
            self.assertEqual(app.session_state["screen"], "login_wrong")
            self.assertNotIn("id_token", app.session_state)
            click("Nhập lại")
            submit(self.user.email, self.password)
            self.assertEqual(app.session_state["screen"], "login_denied")
            click("Đổi tài khoản")
            set_admin_role(self.user.uid, grant=True, app=self.app)
            submit(self.user.email, self.password)
            self.assertEqual(app.session_state["screen"], "admin_manage")
            self.assertNotIn("login_password", app.session_state)
            app.session_state["edit_record"] = {"draft": True}
            click("Đăng xuất")
            click("Ở lại quản trị")
            self.assertIn("id_token", app.session_state)
            click("Đăng xuất")
            with patch("src.auth.auth.verify_id_token", side_effect=exceptions.UnavailableError("offline")) as verify:
                click("Đăng xuất")
                verify.assert_not_called()
            self.assertEqual(app.session_state["screen"], "catalog")
            self.assertNotIn("page", app.query_params)
            self.assertNotIn("id_token", app.session_state)
            self.assertNotIn("edit_record", app.session_state)
            session_token = app.session_state["id_token"] if "id_token" in app.session_state else None
            self.assert_private_actions_denied(session_token)

    def test_expired_or_unverifiable_admin_session_returns_to_public_auth_ui(self):
        token = self.admin_login()
        expires_at = verify_admin_claims(token)["exp"]
        for failure, destination in [(patch("src.auth.time", return_value=expires_at), "login_expired"),
                                     (patch("src.auth.auth.get_user", side_effect=exceptions.UnavailableError("offline")), "login")]:
            with self.subTest(screen=destination), failure:
                app = AppTest.from_file(APP, default_timeout=12)
                app.session_state["screen"] = "admin_delete"
                app.session_state["id_token"] = token
                app.session_state["edit_record"] = {"draft": True}
                app.run()
                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["screen"], destination)
                self.assertNotIn("id_token", app.session_state)
                self.assertNotIn("edit_record", app.session_state)

    def test_rules_reject_direct_client_write(self):
        db_host, _ = emulator_hosts()
        db = get_db()
        self.addCleanup(db.close)
        ref = db.collection("places").document("fr12-rules-" + uuid4().hex)
        self.addCleanup(ref.delete)
        self.assertFalse(ref.get().exists)
        endpoint = f"http://{db_host}/v1/projects/{project_id()}/databases/(default)/documents/{ref.path}"
        response = requests.patch(endpoint, json={"fields": {"name": {"stringValue": "FR12 Emulator"}}}, timeout=5)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ref.get().exists)
