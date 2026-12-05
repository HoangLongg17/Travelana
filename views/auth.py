import streamlit as st

from src.auth import AdminRequired, InvalidCredentials, InvalidLoginInput, SessionExpired, login, logout
from src.errors import TravelanaError
from .layout import go, heading, notice


def end_session(error=None):
    logout()
    if error is None:
        if st.query_params.get("page") == "admin":
            del st.query_params["page"]
        go("catalog")
    elif isinstance(error, InvalidCredentials):
        go("login_wrong")
    elif isinstance(error, AdminRequired):
        go("login_denied")
    elif isinstance(error, SessionExpired):
        go("login_expired")
    else:
        st.session_state.update(screen="login", auth_notice=str(error))


def submit_login():
    # Form callbacks run before the next render. Never carry the submitted password into it.
    email = st.session_state["login_email"]
    password = st.session_state["login_password"]
    st.session_state["login_password"] = ""
    try:
        token = login(email, password)
    except InvalidLoginInput as exc:
        logout()
        st.session_state.update(screen="login_invalid", login_email=email, login_invalid_fields=exc.fields)
    except TravelanaError as exc:
        end_session(exc)
    else:
        st.session_state.clear()
        st.session_state.update(id_token=token, screen="admin_manage")


def login_form(invalid):
    if invalid:
        heading("KHÔNG GIAN QUẢN TRỊ", "Kiểm tra thông tin đăng nhập", "Email hợp lệ và mật khẩu là hai trường bắt buộc.")
    else:
        heading("KHÔNG GIAN QUẢN TRỊ", "Đăng nhập quản trị", "Dành cho thành viên được cấp quyền quản lý dữ liệu.")
    if message := st.session_state.pop("auth_notice", None):
        st.warning(message)
    fields = st.session_state.get("login_invalid_fields", []) if invalid else []
    with st.form("login"):
        with st.container(key="ta_invalid_email" if "email" in fields else "ta_email"):
            st.text_input("Email", key="login_email", placeholder="Nhập email hợp lệ" if "email" in fields else "Nhập địa chỉ email",
                          autocomplete="username")
        with st.container(key="ta_invalid_password" if "password" in fields else "ta_password"):
            st.text_input("Mật khẩu", key="login_password", placeholder="Nhập mật khẩu",
                          type="password", autocomplete="current-password")
        if invalid:
            notice("Thiếu thông tin đăng nhập", "Kiểm tra email và nhập mật khẩu để thử lại.", "danger")
        st.form_submit_button("Sửa thông tin" if invalid else "Đăng nhập", type="primary", on_click=submit_login)
    if not invalid:
        st.button("Tiếp tục xem với vai trò khách", key="ta_guest_link", on_click=end_session)


def auth_page(screen):
    with st.container(key="ta_login"):
        cover, form = st.columns([524, 568])
        with cover:
            st.html('<div class="ta-login-card"><img src="app/static/hoi-an.png" alt="Phố cổ Hội An bên sông">'
                    '<div><small>KHÔNG GIAN QUẢN TRỊ</small><h2>Vietnam Travel Analytics</h2>'
                    '<p>Danh mục và nguồn dữ liệu du lịch Việt Nam.</p></div></div>')
        with form, st.container(key="ta_login_form"):
            if screen == "admin_logout":
                heading("KHÔNG GIAN QUẢN TRỊ", "Đăng xuất khỏi quản trị?", "Sau khi đăng xuất, bạn có thể tiếp tục tra cứu với vai trò khách.")
                with st.container(horizontal=True):
                    st.button("Đăng xuất", type="primary", key="confirm_logout", on_click=end_session)
                    st.button("Ở lại quản trị", on_click=go, args=("admin_manage",))
            elif screen == "login_wrong":
                heading("KHÔNG GIAN QUẢN TRỊ", "Chưa đăng nhập được", "Kiểm tra lại email và mật khẩu.")
                notice("Thông tin đăng nhập chưa đúng", "Nhập lại thông tin để thử lại.", "danger")
                st.button("Nhập lại", type="primary", on_click=go, args=("login",))
            elif screen == "login_denied":
                heading("KHÔNG GIAN QUẢN TRỊ", "Quyền truy cập bị giới hạn", "Tài khoản hiện tại chỉ có quyền xem.")
                notice("Cần quyền quản trị", "Dùng tài khoản đã được cấp quyền để cập nhật dữ liệu.")
                with st.container(horizontal=True):
                    st.button("Về tra cứu", type="primary", on_click=end_session)
                    st.button("Đổi tài khoản", on_click=go, args=("login",))
            elif screen == "login_expired":
                heading("KHÔNG GIAN QUẢN TRỊ", "Phiên đăng nhập đã hết hạn", "Vui lòng đăng nhập lại trước khi thực hiện thao tác ghi.")
                notice("Phiên làm việc đã kết thúc", "Dữ liệu đã lưu vẫn có trong hệ thống.")
                with st.container(horizontal=True):
                    st.button("Đăng nhập lại", type="primary", on_click=go, args=("login",))
                    st.button("Về tra cứu", on_click=end_session)
            else:
                login_form(screen == "login_invalid")
