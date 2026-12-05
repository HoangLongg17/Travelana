import streamlit as st

from src.auth import require_admin
from src.errors import AccessDenied, StorageUnavailable, TravelanaError, log_event
from src.services import get_service
from views.admin import admin_page
from views.auth import auth_page, end_session
from views.browse import catalog, filter_screen, public_place, search_screen
from views.layout import footer, styles, topbar


def main():
    st.set_page_config(page_title="Travelana · Tra cứu địa điểm", layout="wide")
    styles()
    token = st.session_state.get("id_token")
    start_screen = "admin_manage" if st.query_params.get("page") == "admin" else "catalog"
    screen = st.session_state.get("screen", start_screen)
    topbar(screen, bool(token))
    try:
        if screen.startswith("login") or screen == "admin_logout":
            auth_page(screen)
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
        end_session(exc)
        st.rerun()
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
