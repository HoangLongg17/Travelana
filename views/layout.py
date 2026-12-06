import base64
import os
import re
from functools import lru_cache
from html import escape
from pathlib import Path

import streamlit as st


ROOT = Path(__file__).resolve().parents[1]
ADMIN_LABEL = "QUẢN TRỊ  /  DỮ LIỆU KHẢO SÁT"
KINDS = {"hotel": "Khách sạn", "attraction": "Điểm tham quan"}
CATEGORIES = {"attraction": "Điểm tham quan", "museum": "Bảo tàng", "viewpoint": "Điểm ngắm cảnh",
              "gallery": "Phòng trưng bày", "theme_park": "Công viên chủ đề", "zoo": "Vườn thú", "aquarium": "Thủy cung"}
FEES = {"unknown": "Chưa rõ", "osm_marked_paid": "OSM ghi nhận có phí", "osm_marked_free": "OSM ghi nhận miễn phí"}
UNITS = {"room/night": "phòng/đêm", "person/visit": "người/lượt"}


@lru_cache(maxsize=4)
def icon(name):
    contents = (ROOT / "static" / (name + ".svg")).read_bytes()
    return "data:image/svg+xml;base64," + base64.b64encode(contents).decode("ascii")


def go(screen):
    state = st.session_state
    if state.get("screen") == "admin_edit" and screen != "admin_edit":
        # Commit inputs from this browser event before deciding whether the draft changed.
        state["edit_leave_requested"] = screen
        return
    if state.get("screen") == "admin_duplicate" and state.get("edit_dirty") and screen != "admin_edit":
        state["leave_target"] = screen
        screen = "admin_discard"
    state["screen"] = screen


def show(screen):
    st.session_state["screen"] = screen
    st.rerun()


def styles():
    icons = "".join(f'--ta-{name}:url("{icon(name)}");' for name in ("pin", "arrow", "search"))
    css = (ROOT / "views" / "travelana.css").read_text(encoding="utf-8")
    st.html("<style>:root{" + icons + "}" + css + "</style>")


def topbar(screen, logged_in):
    with st.container(key="ta_topbar"):
        brand, links, account = st.columns([324, 460, 384], gap=None, vertical_alignment="center")
        with brand:
            st.html(f'<div class="ta-brand"><img alt="" src="{icon("brand-mark")}">'
                    '<div><b>Vietnam Travel</b><small>A N A L Y T I C S</small></div></div>')
        with links, st.container(horizontal=True, gap="small", key="ta_nav_links"):
            nav_items = (
                ("Tổng quan", "overview", ("overview",)),
                ("Tra cứu", "catalog", ("catalog", "search", "filter", "place")),
                ("Bản đồ", "map", ("map",)),
                ("So sánh", "compare", ("compare",)),
            )
            for title, target, group in nav_items:
                active = screen in group
                st.button(
                    title,
                    key="nav_" + target + ("_active" if active else ""),
                    width=96,
                    on_click=go,
                    args=(target,),
                )
        with account, st.container(horizontal=True, horizontal_alignment="right", key="ta_account"):
            st.button("Khu quản trị" if logged_in else "Quản trị", key="nav_admin", width=125,
                      type="primary" if logged_in or screen.startswith("login") else "secondary",
                      on_click=go, args=("admin_manage" if logged_in else "login",))


def heading(eyebrow, title, description=""):
    text = f'<p>{escape(description)}</p>' if description else ""
    st.html(f'<div class="ta-heading"><span>{escape(eyebrow)}</span><h1>{escape(title)}</h1>{text}</div>')


def notice(title, message, tone="warning"):
    st.html(f'<div class="ta-notice ta-{tone}" role="status"><strong>{escape(title)}</strong>'
            f'<p>{escape(message)}</p></div>')


def details(rows):
    content = "".join(f"<div><dt>{escape(label)}</dt><dd>{escape(str(value))}</dd></div>" for label, value in rows)
    st.html('<dl class="ta-details">' + content + "</dl>")


def markdown_text(value):
    return re.sub(r"([\\`*_{}\[\]()<>#!|~$])", r"\\\1", str(value).replace("\n", " "))


def pager(total, size, key):
    pages = max(1, (total + size - 1) // size)
    page = min(st.session_state.get(key, 0), pages - 1)
    if pages > 1:
        with st.container(horizontal=True, vertical_alignment="center", key=key + "_controls"):
            st.button("Trước", key=key + "_prev", disabled=page == 0,
                      on_click=st.session_state.update, args=({key: page - 1},))
            st.caption(f"Trang {page + 1} / {pages}")
            st.button("Sau", key=key + "_next", disabled=page + 1 == pages,
                      on_click=st.session_state.update, args=({key: page + 1},))
    return page


def footer():
    database = "Firebase Emulator" if os.getenv("FIRESTORE_EMULATOR_HOST") else "Cloud Firestore"
    st.html(f'<footer class="ta-footer">Vietnam Travel Analytics &nbsp;/&nbsp; {database}</footer>')
