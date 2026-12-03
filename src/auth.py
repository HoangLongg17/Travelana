import requests
from firebase_admin import auth, exceptions
from google.auth.exceptions import GoogleAuthError

from .errors import AccessDenied, TravelanaError
from .firestore_client import emulator_hosts, get_app, setting


def require_admin(id_token):
    if not isinstance(id_token, str) or not id_token:
        raise AccessDenied("Vui lòng đăng nhập bằng tài khoản quản trị.")
    try:
        claims = auth.verify_id_token(id_token, app=get_app(), check_revoked=True)
    except (exceptions.FirebaseError, GoogleAuthError, ValueError, requests.RequestException) as exc:
        raise AccessDenied("Không xác minh được phiên quản trị. Vui lòng đăng nhập lại.") from exc
    if claims.get("admin") is not True or not claims.get("uid"):
        raise AccessDenied("Tài khoản này chưa được cấp quyền quản trị.")
    return claims["uid"]


def login(email, password):
    _, auth_host = emulator_hosts()
    key = "demo-key" if auth_host else setting("FIREBASE_WEB_API_KEY")
    if not key:
        raise TravelanaError("Chưa cấu hình FIREBASE_WEB_API_KEY cho đăng nhập Admin.")
    base = "https://identitytoolkit.googleapis.com"
    if auth_host:
        base = f"http://{auth_host}/identitytoolkit.googleapis.com"
    try:
        response = requests.post(
            f"{base}/v1/accounts:signInWithPassword", params={"key": key}, timeout=10,
            json={"email": email.strip(), "password": password, "returnSecureToken": True},
        )
        if response.status_code in (400, 401, 403):
            raise AccessDenied("Đăng nhập thất bại. Kiểm tra tài khoản và cấu hình Email/Password.")
        response.raise_for_status()
        token = response.json()["idToken"]
    except (requests.RequestException, KeyError, ValueError) as exc:
        raise TravelanaError("Dịch vụ đăng nhập hiện không khả dụng.") from exc
    require_admin(token)
    return token
