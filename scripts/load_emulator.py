"""Load the team's approved handoff and record its results in the local Firebase emulators."""
import argparse
from getpass import getpass
from uuid import uuid4

from firebase_admin import auth
from src.firestore_client import emulator_hosts, get_app, get_db
from src.imports import FILES, import_handoff, load_handoff


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin-email", help="Tạo hoặc cấp quyền cho tài khoản trong Auth Emulator")
    parser.add_argument("--source", choices=list(FILES), help="Chỉ nhập một nguồn trong bộ bàn giao")
    parser.add_argument("--run-id", help="Tiếp tục nhật ký đã mở cho nguồn đã chọn")
    args = parser.parse_args()
    if not all(emulator_hosts()):
        parser.error("Chỉ dùng với project demo- và hai Firebase Emulator cục bộ.")
    if args.run_id and not args.source:
        parser.error("--run-id cần đi cùng --source.")
    handoffs = [load_handoff(source) for source in ([args.source] if args.source else FILES)]
    if any(h.plan.rejected or h.plan.skipped for h in handoffs):
        raise SystemExit("Dữ liệu bàn giao có bản ghi sai hoặc trùng. Chưa nạp dữ liệu.")
    db = get_db()
    for handoff in handoffs:
        run_id = args.run_id or uuid4().hex
        print(f"{handoff.source} · {run_id}", flush=True)
        result = import_handoff(db, handoff, run_id, lambda: "emulator-handoff", lambda: None)
        print(f"Emulator: thêm {result['inserted_count']}, trùng {result['duplicate_count']}, lỗi {result['rejected_count']}.")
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
