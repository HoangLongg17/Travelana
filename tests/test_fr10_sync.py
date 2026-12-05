import unittest
from pathlib import Path
from time import time
from unittest.mock import Mock, patch

from firebase_admin import auth, exceptions
from google.api_core import exceptions as api
from streamlit.testing.v1 import AppTest

from src.auth import require_admin
from src.errors import AccessDenied, BackendPermissionDenied, InvalidStoredData, QuotaExceeded, StorageUnavailable
from src.repository import database_errors
from src.services import PlaceService


APP = str(Path(__file__).resolve().parents[1] / "app.py")
PLACE = dict(place_id="qa-place", name="Bảo tàng", kind="attraction", province="Đà Nẵng")


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.repo = Mock()
        self.repo.list_places.return_value = [PLACE]
        self.service = PlaceService(self.repo, verify_admin=lambda _: "admin")

    def test_ttl_is_per_scope_and_callers_receive_independent_frames(self):
        with patch("src.services.monotonic", return_value=20) as clock:
            first = self.service.scope_frame()
            first.loc[0, "name"] = "Changed locally"
            self.assertEqual(self.service.scope_frame().name.tolist(), [PLACE["name"]])
            clock.return_value = 75
            self.service.scope_frame("hotel", "Huế")
            self.repo.list_places.return_value = []
            clock.return_value = 80
            self.assertTrue(self.service.scope_frame().empty)
            self.assertFalse(self.service.scope_frame("hotel", "Huế").empty)
            self.service.refresh()
            self.assertTrue(self.service.scope_frame("hotel", "Huế").empty)
            self.assertEqual(self.repo.list_places.call_count, 4)

    def test_disabled_cache_and_failed_reads(self):
        service = PlaceService(self.repo, cache_ttl=0)
        self.assertFalse(service.scope_frame().empty)
        self.repo.list_places.side_effect = StorageUnavailable("Mất kết nối")
        with self.assertRaises(StorageUnavailable):
            service.scope_frame()
        self.repo.list_places.side_effect = None
        self.repo.list_places.return_value = []
        self.assertTrue(service.scope_frame().empty)
        self.assertEqual(self.repo.list_places.call_count, 3)

    def test_malformed_data_can_be_corrected_without_waiting_for_ttl(self):
        self.repo.list_places.return_value = [dict(PLACE, name=["secret@invalid.test"])]
        with self.assertLogs("travelana") as events, self.assertRaises(InvalidStoredData):
            self.service.scope_frame()
        self.assertNotIn("secret", " ".join(events.output))
        self.repo.list_places.return_value = [PLACE]
        self.assertEqual(self.service.scope_frame().place_id.tolist(), [PLACE["place_id"]])

    def test_error_codes_are_distinct_and_logs_redacted(self):
        raw = "qa-secret-token @private.example"
        for error, domain, code in ((api.ResourceExhausted, QuotaExceeded, "FIRESTORE_QUOTA"),
                                    (api.PermissionDenied, BackendPermissionDenied, "FIRESTORE_PERMISSION"),
                                    (api.DeadlineExceeded, StorageUnavailable, "FIRESTORE_UNAVAILABLE")):
            with self.subTest(code), self.assertLogs("travelana") as logs, self.assertRaises(domain) as caught:
                with database_errors("read_run", raw):
                    raise error(raw)
            event = " ".join(logs.output)
            self.assertIn(code, event)
            self.assertIn("operation=read_run", event)
            self.assertNotIn(raw, event + str(caught.exception))

    @patch("src.auth.get_app")
    @patch("src.auth.auth.get_user")
    @patch("src.auth.auth.verify_id_token")
    def test_auth_failure_types_and_revocation_check(self, verify, get_user, _get_app):
        verify.return_value = {"admin": True, "uid": "qa", "exp": int(time()) + 3600}
        get_user.return_value.custom_claims = {"admin": True}
        get_user.return_value.disabled = False
        self.assertEqual(require_admin("opaque"), "qa")
        self.assertTrue(verify.call_args.kwargs["check_revoked"])
        for error, expected in ((auth.RevokedIdTokenError("revoked"), AccessDenied),
                                (exceptions.UnavailableError("offline"), StorageUnavailable),
                                (exceptions.PermissionDeniedError("IAM"), BackendPermissionDenied),
                                (exceptions.ResourceExhaustedError("quota"), QuotaExceeded)):
            verify.side_effect = error
            with self.subTest(error=type(error)), self.assertRaises(expected):
                require_admin("opaque")

    def test_offline_catalog_and_empty_catalog_are_different_screens(self):
        self.repo.list_places.side_effect = StorageUnavailable("Kiểm tra kết nối Firestore.")
        with patch("src.services.get_service", return_value=self.service):
            app = AppTest.from_file(APP).run()
            self.assertTrue(app.error)
            self.assertFalse(app.exception)
            self.repo.list_places.side_effect = None
            self.repo.list_places.return_value = []
            next(b for b in app.button if b.label == "Làm mới").click().run()
            self.assertFalse(app.error)
            self.assertIn("Danh mục chưa có địa điểm", " ".join(e.value for e in app.get("html")))
