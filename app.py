import streamlit as st

from src.auth import require_admin
from src.errors import AccessDenied, StorageUnavailable, TravelanaError, log_event
from src.services import get_service
from views.admin import admin_page, login_page
from views.browse import catalog, filter_screen, public_place, search_screen
from views.layout import footer, show, styles, topbar


def main():
    st.set_page_config(page_title="Travelana · Tra cứu địa điểm", layout="wide")
    styles()
    token = st.session_state.get("id_token")
    screen = st.session_state.get("screen", "catalog")
    topbar(screen, bool(token))
    if notice := st.session_state.pop("auth_notice", None):
        st.warning(notice)
    try:
        if screen == "login":
            login_page()
        elif screen.startswith("admin_"):
            require_admin(token)
            admin_page(get_service(), token, screen)
        elif screen == "search":
            search_screen()
        elif screen == "filter":
            filter_screen(get_service())
        elif screen == "place":
            public_place(get_service())
        else:
            catalog(get_service())
    except AccessDenied as exc:
        if token or screen.startswith("admin_"):
            st.session_state.clear()
            st.session_state["auth_notice"] = str(exc)
            show("login")
        st.error(str(exc))
    except StorageUnavailable as exc:
        st.error(str(exc))
        st.button("Thử lại", key="retry_read")
    except TravelanaError as exc:
        st.error(str(exc))
    except Exception:
        # SDK errors and corrupt payloads can contain credentials or raw user input.
        log_event("UNEXPECTED", "render_page")
        st.error("Ứng dụng gặp lỗi khi xử lý yêu cầu. Hãy mở lại trang hoặc đối chiếu thao tác vừa thực hiện.")
    footer()


if __name__ == "__main__":
    main()
