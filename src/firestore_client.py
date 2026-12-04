import os
from urllib.parse import urlsplit

import firebase_admin
import streamlit as st
from firebase_admin import credentials, firestore
from google.auth.credentials import AnonymousCredentials
from google.auth.exceptions import GoogleAuthError
from google.cloud.firestore import Client

from .errors import TravelanaError, log_event


def setting(key, default=None):
    if key in os.environ:
        return os.environ[key]
    try:
        if key.startswith("FIREBASE_"):
            field = key.removeprefix("FIREBASE_").lower()
            return st.secrets.get("firebase", {}).get(field, default)
        return st.secrets.get(key, default)
    except FileNotFoundError:
        return default


def project_id():
    return setting("FIREBASE_PROJECT_ID", "travelana-21226")


def emulator_hosts():
    db_host = os.getenv("FIRESTORE_EMULATOR_HOST")
    auth_host = os.getenv("FIREBASE_AUTH_EMULATOR_HOST")
    if db_host is not None or auth_host is not None:
        hosts = [urlsplit("//" + (host or "")).hostname for host in (db_host, auth_host)]
        if not project_id().startswith("demo-") or any(h not in ("localhost", "127.0.0.1", "::1") for h in hosts):
            raise TravelanaError("Chế độ thử cần cả hai Emulator trên máy cục bộ và mã dự án bắt đầu bằng demo-.")
    return db_host, auth_host


@st.cache_resource(show_spinner=False)
def get_app():
    emulator_hosts()
    try:
        return firebase_admin.get_app("travelana")
    except ValueError:
        pass
    try:
        account = setting("firebase_service_account")
        credential = credentials.Certificate(dict(account)) if account else None
        return firebase_admin.initialize_app(
            credential, {"projectId": project_id(), "httpTimeout": 10}, name="travelana"
        )
    except (ValueError, GoogleAuthError, OSError) as exc:
        log_event("INVALID_CONFIG", "initialize_firebase")
        raise TravelanaError("Cấu hình tài khoản dịch vụ Firebase chưa hợp lệ.") from exc


def get_db():
    db_host, _ = emulator_hosts()
    if db_host:
        return Client(project=project_id(), credentials=AnonymousCredentials())
    try:
        return firestore.client(app=get_app())
    except (GoogleAuthError, ValueError, OSError) as exc:
        log_event("INVALID_CONFIG", "connect_firestore")
        raise TravelanaError("Chưa kết nối được Firestore. Kiểm tra Google ADC hoặc cấu hình tài khoản dịch vụ.") from exc
