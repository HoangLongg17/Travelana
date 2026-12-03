"""Load the team's handoff into local Firebase emulators for the FR03/04 demo."""
import argparse
from getpass import getpass
from pathlib import Path

from firebase_admin import auth
from google.cloud.firestore import SERVER_TIMESTAMP

from data_pipeline.src.import_adapter import preview_import, read_import
from src.firestore_client import emulator_hosts, get_app, get_db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin-email", help="Tạo hoặc cấp quyền cho tài khoản trong Auth Emulator")
    args = parser.parse_args()
    if not all(emulator_hosts()):
        parser.error("Chỉ dùng với project demo- và hai Firebase Emulator cục bộ.")
    folder = Path(__file__).resolve().parents[1] / "data_pipeline" / "handoff"
    rows = read_import(folder / "hotels.json") + read_import(folder / "attractions.json")
    plan = preview_import(rows)
    if plan.rejected or plan.skipped:
        raise SystemExit("Dữ liệu bàn giao có bản ghi sai hoặc trùng. Chưa nạp dữ liệu.")
    db = get_db()
    places = db.collection("places")
    inserted = 0
    for i in range(0, len(plan.inserts), 200):
        batch = db.batch()
        chunk = plan.inserts[i:i + 200]
        refs = [places.document(p["place_id"]) for p in chunk]
        existing = {s.id for s in db.get_all(refs, field_paths=[], timeout=15) if s.exists}
        for ref, place in zip(refs, chunk):
            if ref.id not in existing:
                batch.create(ref, dict(place, created_at=SERVER_TIMESTAMP, updated_at=SERVER_TIMESTAMP,
                                       updated_by="emulator-handoff"))
        if len(existing) < len(chunk):
            batch.commit(retry=None, timeout=20)
            inserted += len(chunk) - len(existing)
    print(f"Emulator: thêm {inserted}, đã có {len(rows) - inserted} địa điểm.")
    if args.admin_email:
        app = get_app()
        try:
            user = auth.get_user_by_email(args.admin_email, app=app)
        except auth.UserNotFoundError:
            password = getpass("Mật khẩu mới cho tài khoản thử cục bộ: ")
            user = auth.create_user(email=args.admin_email, password=password, app=app)
        auth.set_custom_user_claims(user.uid, {**(user.custom_claims or {}), "admin": True}, app=app)
        print("Đã cấp quyền Admin trong Auth Emulator. Hãy đăng nhập bằng tài khoản thử.")


if __name__ == "__main__":
    main()
