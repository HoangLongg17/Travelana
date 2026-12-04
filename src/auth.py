import requests
from firebase_admin import auth, exceptions
from google.auth.exceptions import GoogleAuthError

from .errors import AccessDenied, BackendPermissionDenied, QuotaExceeded, StorageUnavailable, TravelanaError, log_event
from .firestore_client import emulator_hosts, get_app, setting


def verify_admin_claims(id_token):
    if not isinstance(id_token, str) or not id_token:
        raise AccessDenied("Vui lòng đăng nhập bằng tài khoản quản trị.")
    try:
        claims = auth.verify_id_token(id_token, app=get_app(), check_revoked=True)
    except (auth.InvalidIdTokenError, auth.UserDisabledError, auth.UserNotFoundError, ValueError) as exc:
        log_event("INVALID_SESSION", "verify_admin")
        raise AccessDenied("Phiên quản trị đã hết hiệu lực. Vui lòng đăng nhập lại.") from exc
    except exceptions.PermissionDeniedError as exc:
        log_event("AUTH_PERMISSION", "verify_admin")
        raise BackendPermissionDenied("Máy chủ chưa có quyền kiểm tra trạng thái tài khoản Firebase.") from exc
    except exceptions.ResourceExhaustedError as exc:
        log_event("AUTH_QUOTA", "verify_admin")
        raise QuotaExceeded("Firebase Authentication đã hết hạn mức. Vui lòng thử lại sau.") from exc
    except (exceptions.FirebaseError, GoogleAuthError, requests.RequestException, OSError) as exc:
        log_event("AUTH_UNAVAILABLE", "verify_admin")
        raise StorageUnavailable("Tạm thời chưa xác minh được quyền quản trị. Vui lòng thử lại.") from exc
    if claims.get("admin") is not True or not claims.get("uid"):
        log_event("ADMIN_REQUIRED", "verify_admin")
        raise AccessDenied("Tài khoản này chưa được cấp quyền quản trị.")
    return claims


def require_admin(id_token):
    return verify_admin_claims(id_token)["uid"]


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
        reason = response.json().get("error", {}).get("message") if response.status_code == 400 else None
        if response.status_code == 429 or reason == "TOO_MANY_ATTEMPTS_TRY_LATER":
            log_event("AUTH_QUOTA", "login")
            raise QuotaExceeded("Firebase đang giới hạn số lần đăng nhập. Vui lòng thử lại sau.")
        if response.status_code in (400, 401, 403):
            log_event("LOGIN_DENIED", "login")
            raise AccessDenied("Đăng nhập thất bại. Kiểm tra tài khoản và cấu hình Email/Password.")
        response.raise_for_status()
        token = response.json()["idToken"]
    except (requests.RequestException, KeyError, ValueError) as exc:
        log_event("AUTH_UNAVAILABLE", "login")
        raise StorageUnavailable("Dịch vụ đăng nhập hiện không khả dụng. Vui lòng thử lại.") from exc
    require_admin(token)
    return token
