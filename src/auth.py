import re
from time import time

import requests
import streamlit as st
from firebase_admin import auth, exceptions
from google.auth.exceptions import GoogleAuthError

from .errors import AccessDenied, BackendPermissionDenied, QuotaExceeded, StorageUnavailable, TravelanaError, log_event
from .firestore_client import emulator_hosts, get_app, setting


class InvalidLoginInput(AccessDenied):
    def __init__(self, fields):
        super().__init__("Nhập địa chỉ email hợp lệ và mật khẩu.")
        self.fields = fields


class InvalidCredentials(AccessDenied):
    pass


class AdminRequired(AccessDenied):
    pass


class SessionExpired(AccessDenied):
    pass


# Preserve the operational error type for service callers. The UI also knows to end
# the session when it was verification (rather than a Firestore operation) that failed.
class AuthUnavailable(AccessDenied, StorageUnavailable):
    pass


class AuthPermissionDenied(AccessDenied, BackendPermissionDenied):
    pass


class AuthQuotaExceeded(AccessDenied, QuotaExceeded):
    pass


def verify_admin_claims(id_token):
    if not isinstance(id_token, str) or not id_token:
        raise AccessDenied("Vui lòng đăng nhập bằng tài khoản quản trị.")
    try:
        app = get_app()
        claims = auth.verify_id_token(id_token, app=app, check_revoked=True)
        # The emulator SDK does not enforce exp. Apply the same cutoff in both environments.
        expires_at = claims.get("exp")
        if type(expires_at) is not int or expires_at <= time():
            log_event("INVALID_SESSION", "verify_admin")
            raise SessionExpired("Phiên quản trị đã hết hiệu lực. Vui lòng đăng nhập lại.")
        if claims.get("admin") is not True or not claims.get("uid"):
            raise AdminRequired("Tài khoản này chưa được cấp quyền quản trị.")
        # A signed token can retain an old admin claim until its expiry.
        account = auth.get_user(claims["uid"], app=app)
        if account.disabled:
            raise SessionExpired("Phiên quản trị đã hết hiệu lực. Vui lòng đăng nhập lại.")
        if (account.custom_claims or {}).get("admin") is not True:
            raise AdminRequired("Tài khoản này không còn quyền quản trị.")
    except (auth.InvalidIdTokenError, auth.UserDisabledError, auth.UserNotFoundError, ValueError):
        log_event("INVALID_SESSION", "verify_admin")
        raise SessionExpired("Phiên quản trị đã hết hiệu lực. Vui lòng đăng nhập lại.") from None
    except AdminRequired:
        log_event("ADMIN_REQUIRED", "verify_admin")
        raise
    except exceptions.PermissionDeniedError:
        log_event("AUTH_PERMISSION", "verify_admin")
        raise AuthPermissionDenied("Máy chủ chưa có quyền kiểm tra trạng thái tài khoản Firebase.") from None
    except exceptions.ResourceExhaustedError:
        log_event("AUTH_QUOTA", "verify_admin")
        raise AuthQuotaExceeded("Firebase Authentication đã hết hạn mức. Vui lòng đăng nhập lại sau.") from None
    except (exceptions.FirebaseError, GoogleAuthError, requests.RequestException, OSError):
        log_event("AUTH_UNAVAILABLE", "verify_admin")
        raise AuthUnavailable("Tạm thời chưa xác minh được quyền quản trị. Vui lòng đăng nhập lại sau.") from None
    return claims


def require_admin(id_token):
    return verify_admin_claims(id_token)["uid"]


def login(email, password):
    email = email.strip() if isinstance(email, str) else ""
    invalid = []
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", email):
        invalid.append("email")
    if not isinstance(password, str) or not password:
        invalid.append("password")
    if invalid:
        raise InvalidLoginInput(invalid)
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
            json={"email": email, "password": password, "returnSecureToken": True}, allow_redirects=False,
        )
        reason = response.json().get("error", {}).get("message", "").split(" : ")[0] if response.status_code == 400 else None
        if response.status_code == 429 or reason == "TOO_MANY_ATTEMPTS_TRY_LATER":
            log_event("AUTH_QUOTA", "login")
            raise QuotaExceeded("Firebase đang giới hạn số lần đăng nhập. Vui lòng thử lại sau.")
        if reason in ("OPERATION_NOT_ALLOWED", "PASSWORD_LOGIN_DISABLED", "API_KEY_INVALID"):
            raise TravelanaError("Hãy kiểm tra cấu hình Email/Password và Web API key của dự án Firebase.")
        if response.status_code in (400, 401, 403):
            log_event("LOGIN_DENIED", "login")
            raise InvalidCredentials("Thông tin đăng nhập chưa đúng.")
        if response.status_code != 200:
            raise StorageUnavailable("Dịch vụ đăng nhập hiện không khả dụng. Vui lòng thử lại.")
        token = response.json()["idToken"]
        if not isinstance(token, str) or not token:
            raise ValueError
    except (requests.RequestException, KeyError, ValueError, AttributeError, TypeError):
        log_event("AUTH_UNAVAILABLE", "login")
        raise StorageUnavailable("Dịch vụ đăng nhập hiện không khả dụng. Vui lòng thử lại.") from None
    require_admin(token)
    return token


def logout():
    """End this Streamlit session's access and discard its private drafts and widget state."""
    st.session_state.clear()
