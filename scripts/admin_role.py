"""Manage an existing Firebase user's admin claim from the project owner's terminal."""
import argparse

import firebase_admin
from firebase_admin import auth, exceptions
from google.auth.exceptions import GoogleAuthError

from src.errors import TravelanaError
from src.firestore_client import emulator_hosts, project_id


def set_admin_role(uid, *, grant, app):
    user = auth.get_user(uid, app=app)
    claims = dict(user.custom_claims or {})
    if grant:
        if claims.get("admin") is not True:
            claims["admin"] = True
            auth.set_custom_user_claims(uid, claims, app=app)
    else:
        if "admin" in claims:
            del claims["admin"]
            auth.set_custom_user_claims(uid, claims, app=app)
        # Also runs on a retry after the claim was removed but revocation failed.
        try:
            auth.revoke_refresh_tokens(uid, app=app)
        except (exceptions.FirebaseError, GoogleAuthError, OSError):
            raise TravelanaError("Đã gỡ quyền Admin. Chưa xác nhận thu hồi các phiên. Hãy chạy lại lệnh revoke.") from None


def main():
    parser = argparse.ArgumentParser(description="Cấp hoặc thu hồi quyền quản trị Travelana theo UID Firebase.")
    parser.add_argument("action", choices=("grant", "revoke"))
    parser.add_argument("uid", help="UID của tài khoản đã tạo trong Firebase Authentication")
    parser.add_argument("--project", required=True, help="Mã dự án Firebase đang cấu hình")
    args = parser.parse_args()
    if args.project != project_id():
        parser.error("Mã dự án phải khớp FIREBASE_PROJECT_ID hoặc cấu hình Firebase của ứng dụng.")
    try:
        emulator_hosts()
        # Use the operator's ADC, independently of the web server's Streamlit credentials.
        app = firebase_admin.initialize_app(options={"projectId": args.project, "httpTimeout": 10}, name="travelana-owner")
        set_admin_role(args.uid, grant=args.action == "grant", app=app)
    except auth.UserNotFoundError:
        parser.exit(1, "Không tìm thấy UID trong dự án đã chọn.\n")
    except TravelanaError as exc:
        parser.exit(1, f"{exc}\n")
    except (exceptions.FirebaseError, GoogleAuthError, ValueError, OSError):
        parser.exit(1, "Chưa xác nhận cập nhật quyền. Hãy kiểm tra UID, quyền IAM và kết nối Firebase.\n")
    if args.action == "grant":
        print("Đã cấp quyền Admin. Hãy đăng nhập lại để nhận quyền.")
    else:
        print("Đã gỡ quyền Admin và thu hồi các phiên của tài khoản.")


if __name__ == "__main__":
    main()
