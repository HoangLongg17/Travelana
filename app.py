import streamlit as st

from src.auth import require_admin
from src.errors import AccessDenied, TravelanaError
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
        if token:
            st.session_state.clear()
            st.session_state["auth_notice"] = str(exc)
            show("login")
        st.error(str(exc))
    except TravelanaError as exc:
        st.error(str(exc))
    footer()


if __name__ == "__main__":
    main()
