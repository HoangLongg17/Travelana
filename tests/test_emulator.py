import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from firebase_admin import auth
from streamlit.testing.v1 import AppTest

from src.auth import login
from src.errors import AccessDenied, Conflict, PlaceNotFound, SimilarNames, TravelanaError
from src.firestore_client import emulator_hosts, get_app, get_db, project_id
from src.repository import PlaceRepository
from src.services import PlaceService, get_service, manual_place_id


def named(widgets, label):
    return next(w for w in widgets if w.label == label)


@unittest.skipUnless(os.getenv("FIRESTORE_EMULATOR_HOST") and os.getenv("FIREBASE_AUTH_EMULATOR_HOST"),
                     "Cần cả Firestore Emulator và Auth Emulator")
class EmulatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(emulator_hosts()) or not project_id().startswith("demo-"):
            raise RuntimeError("Các ca ghi chỉ chạy trên Emulator cục bộ.")
        cls.db = get_db()
        cls.service = PlaceService(PlaceRepository(cls.db))
        cls.email = f"qa-{uuid4().hex}@travelana.test"
        cls.password = secrets.token_urlsafe(24)
        cls.user = auth.create_user(email=cls.email, password=cls.password, app=get_app())
        cls.addClassCleanup(auth.delete_user, cls.user.uid, app=get_app())
        auth.set_custom_user_claims(cls.user.uid, {"admin": True}, app=get_app())
        cls.token = login(cls.email, cls.password)

    def setUp(self):
        self.draft = str(uuid4())
        self.data = {
            "name": "Địa điểm kiểm thử " + self.draft, "kind": "hotel", "province": "Đà Nẵng",
            "source_name": "QA Emulator", "source_id": "qa", "source_url": "https://example.org/place",
            "external_id": self.draft, "collected_at": "2026-12-01T00:00:00+00:00",
        }
        self.pid = manual_place_id(self.draft, "qa", self.draft)
        self.ref = self.db.collection("places").document(self.pid)
        self.addCleanup(self.ref.delete)

    def test_crud_refresh_stale_versions_and_persistence(self):
        filters = {"query": self.draft}
        self.assertTrue(self.service.list_public_places(filters).empty)
        self.assertEqual(self.service.create_place(self.token, self.draft, self.data), self.pid)
        first = self.service.get_place(self.token, self.pid)
        self.assertEqual(first["updated_by"], self.user.uid)
        self.assertTrue(first["manual_override"])
        self.assertEqual(self.service.list_public_places(filters).place_id.tolist(), [self.pid])
        data = dict(self.data, area="Sơn Trà", rating={"score": 8, "scale_min": 1, "scale_max": 10,
                    "source_name": "Nền tảng QA", "source_url": "https://example.org/rating"})
        self.service.update_place(self.token, self.pid, data, first["version"])
        independent = PlaceService(PlaceRepository(get_db()))
        latest = independent.get_place(self.token, self.pid)
        self.assertEqual(latest["area"], "Sơn Trà")
        self.assertEqual(latest["created_at"], first["created_at"])
        self.assertEqual(latest["rating"]["score"], 8)
        with self.assertRaises(Conflict):
            self.service.update_place(self.token, self.pid, self.data, first["version"])
        with self.assertRaises(Conflict):
            self.service.delete_place(self.token, self.pid, first["version"], confirmed_id=self.pid)
        with self.assertRaises(TravelanaError):
            self.service.delete_place(self.token, self.pid, latest["version"], confirmed_id="other")
        self.assertTrue(self.ref.get().exists)
        self.service.delete_place(self.token, self.pid, latest["version"], confirmed_id=self.pid)
        self.assertTrue(self.service.list_public_places(filters).empty)
        with self.assertRaises(PlaceNotFound):
            self.service.update_place(self.token, self.pid, data, latest["version"])
        self.assertFalse(self.ref.get().exists)

    def test_reject_guest_invalid_and_disabled_admin(self):
        with self.assertRaises(AccessDenied):
            self.service.create_place(None, self.draft, self.data)
        with self.assertRaises(TravelanaError):
            self.service.create_place(self.token, self.draft, dict(self.data, source_url="xxx"))
        user = auth.create_user(email=f"other-{self.draft}@travelana.test", password=self.password, app=get_app())
        self.addCleanup(auth.delete_user, user.uid, app=get_app())
        with self.assertRaises(AccessDenied):
            login(user.email, self.password)
        auth.set_custom_user_claims(user.uid, {"admin": True}, app=get_app())
        token = login(user.email, self.password)
        auth.update_user(user.uid, disabled=True, app=get_app())
        with self.assertRaises(AccessDenied):
            self.service.create_place(token, self.draft, self.data)
        self.assertFalse(self.ref.get().exists)

    def test_firestore_rejects_a_write_racing_after_the_version_read(self):
        self.service.create_place(self.token, self.draft, self.data)
        current = self.service.get_place(self.token, self.pid)
        repo = self.service.repo
        original = repo._current

        def competing_update(place_id, version):
            snapshot = original(place_id, version)
            self.ref.update({"area": "Hải Châu"})
            return snapshot

        with patch.object(repo, "_current", side_effect=competing_update), self.assertRaises(Conflict):
            self.service.update_place(self.token, self.pid, dict(self.data, area="Sơn Trà"), current["version"])
        self.assertEqual(self.ref.get().to_dict()["area"], "Hải Châu")

    def test_concurrent_creates_and_legacy_external_identity(self):
        def create(_):
            try:
                return self.service.create_place(self.token, str(uuid4()), self.data)
            except Conflict:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(create, range(2)), [self.pid, None])
        other = self.db.collection("places").document("legacy-" + self.draft)
        self.addCleanup(other.delete)
        self.ref.delete()
        other.create(self.data)
        with self.assertRaises(Conflict):
            self.service.create_place(self.token, self.draft, self.data)
        self.assertFalse(self.ref.get().exists)

    def test_namesakes_need_review_and_keep_separate_ids(self):
        self.service.create_place(self.token, self.draft, self.data)
        other = dict(self.data, external_id=None, address="Địa chỉ thứ hai")
        self.addCleanup(self.db.collection("places").document(self.draft).delete)
        with self.assertRaises(SimilarNames) as raised:
            self.service.create_place(self.token, self.draft, other)
        candidates = [c["place_id"] for c in raised.exception.candidates]
        self.assertEqual(candidates, [self.pid])
        self.assertEqual(self.service.create_place(self.token, self.draft, other, confirmed_candidates=candidates),
                         self.draft)

    def test_streamlit_login_create_search_edit_cancel_and_delete(self):
        get_service().refresh()
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=25).run()

        def click(label):
            named(app.button, label).click().run()
            self.assertFalse(app.exception)

        self.assertNotIn("Thêm địa điểm", [button.label for button in app.button])
        click("Quản trị")
        named(app.text_input, "Email").input(self.email)
        named(app.text_input, "Mật khẩu").input(self.password)
        click("Đăng nhập")
        click("Thêm địa điểm")
        click("Lưu bản ghi")
        self.assertIn("name", app.session_state["edit_invalid"]["fields"])
        self.assertFalse(self.ref.get().exists)
        named(app.text_input, "Tên địa điểm *").input(self.data["name"])
        named(app.selectbox, "Loại địa điểm *").set_value("hotel")
        named(app.selectbox, "Tỉnh / thành *").set_value("Đà Nẵng")
        for key, label in (("source_name", "Tên nguồn *"), ("source_id", "Mã nguồn dữ liệu *"),
                           ("external_id", "Mã ngoài của nguồn"), ("source_url", "URL nguồn *")):
            named(app.text_input, label).input(self.data[key])
        click("Lưu bản ghi")
        self.assertTrue(self.ref.get().exists)
        click("Thêm bản ghi khác")
        named(app.text_input, "Tên địa điểm *").input(self.data["name"])
        named(app.selectbox, "Loại địa điểm *").set_value("hotel")
        named(app.selectbox, "Tỉnh / thành *").set_value("Đà Nẵng")
        for key, label in (("source_name", "Tên nguồn *"), ("source_id", "Mã nguồn dữ liệu *"), ("source_url", "URL nguồn *")):
            named(app.text_input, label).input(self.data[key])
        click("Lưu bản ghi")
        self.assertEqual(app.session_state["screen"], "admin_duplicate")
        click("Mở bản ghi hiện có")
        click("Bỏ thay đổi")
        self.assertEqual(app.session_state["admin_place_id"], self.pid)
        self.assertEqual(app.session_state["screen"], "admin_detail")
        click("Tra cứu")
        click("Tìm tên hoặc khu vực")
        query = "DIA DIEM KIEM THU " + self.draft
        named(app.text_input, "Từ khóa").input(query)
        click("Tìm kiếm")
        app.button(key="place_" + self.pid).click().run()
        click("Về danh sách")
        click("Bộ lọc & sắp xếp")
        app.radio(key="facet_type").set_value("hotel").run()
        self.assertTrue(named(app.number_input, "Giá (VND) từ").disabled)
        named(app.selectbox, "Sắp xếp").set_value("name_desc")
        click("Áp dụng")
        self.assertEqual(app.session_state["catalog_sort"], "name_desc")
        click("Bộ lọc & sắp xếp")
        click("Xóa bộ lọc")
        self.assertEqual(app.session_state["catalog_filters"], {})
        click("Khu quản trị")
        click("Tìm bản ghi")
        named(app.text_input, "Tìm trong dữ liệu gốc").input(self.draft).run()
        app.button(key="manage_" + self.pid).click().run()
        click("Sửa bản ghi")
        named(app.text_input, "Khu vực").input("Bản nháp").run()
        click("Hủy")
        click("Tiếp tục chỉnh sửa")
        self.assertEqual(named(app.text_input, "Khu vực").value, "Bản nháp")
        self.ref.update({"area": "Hải Châu"})
        click("Lưu bản ghi")
        self.assertTrue(app.error)
        click("Tải lại bản ghi")
        self.assertEqual(named(app.text_input, "Khu vực").value, "Hải Châu")
        named(app.text_input, "Khu vực").input("Sơn Trà")
        named(app.checkbox, "Có giá đã xác minh").check().run()
        named(app.number_input, "Giá (VND/phòng/đêm)").set_value(600000.0)
        named(app.text_input, "Điều kiện áp dụng giá").input("Phòng tiêu chuẩn")
        named(app.text_input, "URL nguồn giá").input("https://example.org/price")
        click("Lưu bản ghi")
        edited = self.ref.get().to_dict()
        self.assertEqual(edited["area"], "Sơn Trà")
        self.assertEqual(edited["price"]["amount_vnd"], 600000)
        click("Xem bản ghi")
        click("Xóa bản ghi")
        self.assertTrue(self.ref.get().exists)
        click("Giữ bản ghi")
        self.assertTrue(self.ref.get().exists)
        click("Xóa bản ghi")
        click("Xác nhận xóa")
        self.assertFalse(self.ref.get().exists)
        app.button(key="rail_Đăng xuất").click().run()
        app.button(key="confirm_logout").click().run()
        self.assertFalse(app.exception)
        self.assertNotIn("id_token", app.session_state)
