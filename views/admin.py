from datetime import datetime, timezone
from uuid import uuid4

import streamlit as st

from data_pipeline.collector_v2_1 import PROVINCES
from data_pipeline.src.analytics import normalize_text
from src.auth import login
from src.errors import InvalidPlace, PlaceNotFound, SimilarNames, WriteUncertain
from .imports import api_review, api_source, history, import_page, run_detail
from .layout import ADMIN_LABEL, CATEGORIES, FEES, KINDS, UNITS, details, go, heading, markdown_text, notice, pager, show


def login_page():
    with st.container(key="ta_login"):
        cover, form = st.columns([524, 568])
        with cover:
            st.html('<div class="ta-login-card"><img src="app/static/hoi-an.png" alt="Phố cổ Hội An bên sông">'
                    '<div><small>KHÔNG GIAN QUẢN TRỊ</small><h2>Vietnam Travel Analytics</h2>'
                    '<p>Danh mục và nguồn dữ liệu du lịch Việt Nam.</p></div></div>')
        with form, st.container(key="ta_login_form"):
            heading("KHÔNG GIAN QUẢN TRỊ", "Đăng nhập quản trị", "Dành cho thành viên được cấp quyền quản lý dữ liệu.")
            with st.form("login", clear_on_submit=True):
                email = st.text_input("Email", placeholder="Nhập địa chỉ email", autocomplete="username")
                password = st.text_input("Mật khẩu", placeholder="Nhập mật khẩu", type="password", autocomplete="current-password")
                submitted = st.form_submit_button("Đăng nhập", type="primary")
            if submitted:
                st.session_state["id_token"] = login(email, password)
                show("admin_manage")
            st.button("Tiếp tục xem với vai trò khách", key="ta_guest_link", on_click=go, args=("catalog",))


def clear_editor():
    for key in list(st.session_state):
        if key.startswith("edit_"):
            del st.session_state[key]


def open_editor(record=None):
    clear_editor()
    st.session_state["edit_generation"] = uuid4().hex
    st.session_state["edit_record"] = record or {
        "place_id": str(uuid4()), "collected_at": datetime.now(timezone.utc),
    }
    st.session_state["screen"] = "admin_edit"


def input_key(field):
    return f"edit_{st.session_state['edit_generation']}_{field}"


def saved(action, place_id, name):
    clear_editor()
    st.session_state.pop("pending_write", None)
    st.session_state.update(admin_place_id=place_id, admin_result=(action, name))
    show("admin_saved")


def _text(label, key, value=None, *, disabled=False, placeholder=None):
    return st.text_input(label, value=str(value) if value is not None else "",
                         key=input_key(key), disabled=disabled, placeholder=placeholder).strip() or None


def _number(label, key, value=None, *, integer=False):
    initial = (int(value) if integer else float(value)) if value is not None else None
    if key in ("latitude", "longitude"):
        return st.number_input(label, value=initial, step=0.000001, format="%.6f", placeholder="Không có dữ liệu", key=input_key(key))
    return st.number_input(label, value=initial, step=1 if integer else 0.1, key=input_key(key))


def price_fields(record, kind):
    price = record.get("price") or {}
    if not st.checkbox("Có giá đã xác minh", value=bool(price), key=input_key("has_price")):
        return None
    unit = "room/night" if kind == "hotel" else "person/visit"
    return {
        "amount_vnd": _number(f"Giá (VND/{UNITS[unit]})", "amount", price.get("amount_vnd")),
        "unit": unit,
        "conditions": _text("Điều kiện áp dụng giá", "conditions", price.get("conditions")),
        "observed_at": _text("Ngày ghi nhận giá (YYYY-MM-DD hoặc ISO 8601)", "observed", price.get("observed_at")),
        "source_url": _text("URL nguồn giá", "price_url", price.get("source_url")),
    }


def rating_fields(record):
    rating = record.get("rating") or {}
    if not st.checkbox("Có đánh giá tổng hợp", value=bool(rating), key=input_key("has_rating")):
        return None
    score, minimum, maximum = st.columns(3)
    with score:
        value = _number("Điểm", "score", rating.get("score"))
    with minimum:
        low = _number("Đáy thang điểm", "scale_min", rating.get("scale_min"))
    with maximum:
        high = _number("Đỉnh thang điểm", "scale_max", rating.get("scale_max"))
    return {
        "score": value, "scale_min": low, "scale_max": high,
        "review_count": _number("Số lượt đánh giá", "reviews", rating.get("review_count"), integer=True),
        "period": _text("Thời kỳ đánh giá", "period", rating.get("period")),
        "source_name": _text("Nền tảng đánh giá", "platform", rating.get("source_name")),
        "source_url": _text("URL nguồn đánh giá", "rating_url", rating.get("source_url")),
    }


def place_fields(record, existing):
    provinces = sorted(PROVINCES, key=normalize_text)
    left, right = st.columns(2)
    with left:
        name = _text("Tên địa điểm *", "name", record.get("name"), placeholder="Nhập tên địa điểm")
    with right:
        province = st.selectbox("Tỉnh / thành *", provinces, index=provinces.index(record["province"])
                                if record.get("province") in provinces else None, placeholder="Chọn tỉnh / thành",
                                key=input_key("province"))
    left, right = st.columns(2)
    with left:
        kind = st.selectbox("Loại địa điểm *", list(KINDS), index=list(KINDS).index(record["kind"])
                            if record.get("kind") in KINDS else None, placeholder="Chọn loại hình",
                            format_func=KINDS.get, disabled=existing, key=input_key("kind"))
    with right:
        area = _text("Khu vực", "area", record.get("area"), placeholder="Nhập khu vực")
    left, right = st.columns(2)
    with left:
        source_name = _text("Tên nguồn *", "source_name", record.get("source_name"), placeholder="Nhập tên nguồn")
    with right:
        source_url = _text("URL nguồn *", "source_url", record.get("source_url"), placeholder="https://…")
    left, right = st.columns(2)
    with left:
        category = _text("Loại hình", "category", record.get("category"), disabled=kind != "attraction",
                         placeholder="Bảo tàng / khách sạn")
    with right:
        address = _text("Địa chỉ", "address", record.get("address"), placeholder="Chưa có dữ liệu")
    left, right = st.columns(2)
    with left:
        description = st.text_area("Mô tả", value=record.get("description") or "", height=68,
                                   placeholder="Chưa có dữ liệu", key=input_key("description")).strip() or None
    with right:
        latitude = _number("Vĩ độ", "latitude", record.get("latitude"))
    left, _ = st.columns(2)
    with left:
        longitude = _number("Kinh độ", "longitude", record.get("longitude"))
    data = dict(name=name, kind=kind, province=province, area=area, source_name=source_name, source_url=source_url,
                address=address, category=category, description=description, latitude=latitude, longitude=longitude)
    if kind == "attraction":
        left, right = st.columns(2)
        status = record.get("fee_status")
        data["fee_status"] = left.selectbox("Tình trạng phí", list(FEES), index=list(FEES).index(status) if status in FEES else 0,
                                            format_func=FEES.get, key=input_key("fee"))
        with right:
            data["fee_status_source"] = _text("URL nguồn tình trạng phí", "fee_url", record.get("fee_status_source"))
    with st.expander("Giá VND / đơn vị", expanded=bool(record.get("price"))):
        data["price"] = price_fields(record, kind)
    if kind == "hotel":
        with st.expander("Đánh giá, thang điểm và nguồn", expanded=bool(record.get("rating"))):
            data["rating"] = rating_fields(record)
    else:
        data["rating"] = record.get("rating")
    with st.expander("Định danh và thời điểm thu thập", expanded=not existing):
        left, right = st.columns(2)
        with left:
            data["source_id"] = _text("Mã nguồn dữ liệu *", "source_id", record.get("source_id"), disabled=existing)
        with right:
            data["external_id"] = _text("Mã ngoài của nguồn", "external_id", record.get("external_id"), disabled=existing)
        data["collected_at"] = _text("Thời điểm thu thập (ISO 8601 có múi giờ)", "collected", record.get("collected_at"))
    return data


def edit_place(service, token):
    record = st.session_state["edit_record"]
    existing = "version" in record
    invalid = st.session_state.get("edit_invalid")
    if invalid:
        heading(ADMIN_LABEL, "Kiểm tra biểu mẫu", "Kiểm tra thông tin đã nhập trước khi lưu lại.")
        invalid_fields = (f".st-key-{input_key(field)}" for field in invalid["fields"])
        selectors = ", ".join(f'{field} :is([data-testid="stTextInputRootElement"], .react-aria-ComboBox > div, '
                              '[data-testid="stNumberInputContainer"])' for field in invalid_fields)
        if selectors:
            st.html("<style>" + selectors + "{border:1px solid #a43c2b;}</style>")
    else:
        heading(ADMIN_LABEL, "Chỉnh sửa địa điểm" if existing else "Thêm địa điểm",
                "Cập nhật thông tin có nguồn cho bản ghi đã chọn." if existing else "Các trường có dấu * cần được điền trước khi lưu.")
    defaults = {**record, **st.session_state.get("edit_draft", {})}
    data = place_fields(defaults, existing)
    st.session_state.setdefault("edit_baseline", data)
    st.session_state["edit_dirty"] = st.session_state["edit_baseline"] != data
    st.session_state["edit_draft"] = data
    if target := st.session_state.pop("edit_leave_requested", None):
        if st.session_state["edit_dirty"]:
            st.session_state["leave_target"] = target
            show("admin_discard")
        clear_editor()
        show(target)
    if invalid:
        notice("Thông tin chưa hợp lệ", invalid["message"], "danger")
    with st.container(horizontal=True):
        save = st.button("Lưu bản ghi", type="primary")
        st.button("Hủy", on_click=go, args=("admin_detail" if existing else "admin_manage",))
        if existing and st.button("Tải lại bản ghi"):
            open_editor(service.get_place(token, record["place_id"]))
            st.rerun()
    if save:
        write_editor(service, token, record, data)


def write_editor(service, token, record, data, confirmed=()):
    pid = record["place_id"]
    st.session_state.pop("edit_invalid", None)
    try:
        if "version" in record:
            service.update_place(token, pid, data, record["version"])
            action = "updated"
        else:
            pid = service.create_place(token, pid, data, confirmed_candidates=confirmed)
            action = "created"
    except SimilarNames as exc:
        st.session_state["edit_candidates"] = exc.candidates
        show("admin_duplicate")
    except WriteUncertain as exc:
        pending_write("updated" if "version" in record else "created", data["name"], exc)
    except InvalidPlace as exc:
        fields = {k for k in ("name", "kind", "province", "source_name", "source_url", "source_id") if not data.get(k)}
        if exc.field:
            fields.add({"collected_at": "collected", "price.source_url": "price_url", "rating.source_url": "rating_url",
                        "price.amount_vnd": "amount", "price.conditions": "conditions", "rating.source_name": "platform",
                        "price.observed_at": "observed", "review_count": "reviews", "fee_status_source": "fee_url"}.get(exc.field, exc.field))
        st.session_state["edit_invalid"] = {"fields": sorted(fields), "message": str(exc)}
        show("admin_edit")
    saved(action, pid, data["name"])


def pending_write(action, name, error):
    st.session_state["pending_write"] = dict(action=action, name=name, place_id=error.reference, write_id=error.write_id)
    show("admin_check_write")


def check_write(service, token):
    pending = st.session_state["pending_write"]
    action, pid = pending["action"], pending["place_id"]
    heading(ADMIN_LABEL, "Đối chiếu kết quả ghi", pending["name"])
    notice("Chưa xác nhận được kết quả", "Hãy đọc lại bản ghi từ Firestore để kiểm tra thao tác vừa thực hiện.")
    if st.button("Đối chiếu bản ghi", type="primary"):
        try:
            record = service.get_place(token, pid)
        except PlaceNotFound:
            record = None
        if ((record is None and action == "deleted")
                or (record and pending["write_id"] and record.get("last_write_id") == pending["write_id"])):
            service.refresh()
            saved(action, pid, pending["name"])
        st.session_state["pending_write"]["checked"] = True
        if record:
            st.session_state["admin_place_id"] = pid
            st.session_state["pending_write"]["found"] = True
        else:
            st.session_state["pending_write"]["found"] = False
    if pending.get("checked"):
        if pending["found"]:
            st.info("Bản ghi đang tồn tại. Hãy mở phiên bản hiện tại để kiểm tra nội dung trước khi thao tác tiếp.")
            st.button("Xem bản ghi hiện tại", on_click=go, args=("admin_detail",))
        else:
            st.info("Firestore chưa có bản ghi với mã này.")
            if action == "created":
                st.button("Về bản nháp", on_click=go, args=("admin_edit",))
    st.button("Về danh sách", on_click=go, args=("admin_manage",))


def duplicate_screen(service, token):
    heading(ADMIN_LABEL, "Bản ghi có thể bị trùng", "Một địa điểm cùng tên, loại và tỉnh/thành đã tồn tại.")
    candidates = st.session_state["edit_candidates"]
    records = {item["place_id"]: item for item in candidates}
    if len(records) > 1:
        current_id = st.selectbox("Chọn bản ghi để đối chiếu", list(records),
                                  format_func=lambda pid: f"{records[pid]['name']} · {pid}")
    else:
        current_id = candidates[0]["place_id"]
    item = records[current_id]
    details([("Địa điểm hiện có", item["name"]), ("Khu vực", item.get("area") or "Chưa có dữ liệu"),
             ("Địa chỉ", item.get("address") or "Chưa có dữ liệu"), ("Nguồn", item.get("source_url") or "Chưa có dữ liệu")])
    with st.container(horizontal=True):
        if st.button("Mở bản ghi hiện có", type="primary"):
            st.session_state["admin_place_id"] = current_id
            go("admin_detail")
            st.rerun()
        st.button("Sửa thông tin mới", on_click=go, args=("admin_edit",))
    with st.expander("Thêm một địa điểm khác cùng tên"):
        checked = st.checkbox("Tôi đã đối chiếu và đây là địa điểm khác.", key=input_key("distinct_" + ",".join(sorted(records))))
        if st.button("Tạo bản ghi riêng", disabled=not checked):
            write_editor(service, token, st.session_state["edit_record"], st.session_state["edit_draft"], tuple(records))


def select_record(place_id):
    st.session_state.update(admin_place_id=place_id, screen="admin_detail")


def refresh_admin_search():
    st.session_state["admin_page"] = 0


def manage(service, search=False):
    heading(ADMIN_LABEL, "Tìm bản ghi" if search else "Quản lý địa điểm",
            "Tìm theo tên hoặc khu vực trong danh mục." if search else "Chọn bản ghi để xem hoặc chỉnh sửa thông tin địa điểm.")
    if search:
        query = st.text_input("Tìm trong dữ liệu gốc", placeholder="Nhập tên địa điểm hoặc khu vực",
                              key="admin_search_term", on_change=refresh_admin_search)
        left, right = st.columns(2)
        kind = left.selectbox("Loại địa điểm", [None, *KINDS], format_func=lambda k: KINDS.get(k, "Tất cả"),
                              on_change=refresh_admin_search)
        province = right.selectbox("Tỉnh / thành", [None, *sorted(PROVINCES, key=normalize_text)],
                                   format_func=lambda p: p or "Tất cả", on_change=refresh_admin_search)
    else:
        with st.container(horizontal=True):
            st.button("Thêm địa điểm", type="primary", on_click=open_editor)
            st.button("Tìm bản ghi", on_click=go, args=("admin_search",))
        query, kind, province = "", None, None
    st.button("Làm mới", on_click=service.refresh)
    places = service.list_public_places({"kind": kind, "province": province, "query": query})
    st.html('<h2 class="ta-section-title">Bản ghi thao tác</h2>')
    if places.empty:
        notice("Không tìm thấy bản ghi" if search else "Danh mục chưa có bản ghi",
               "Hãy thử từ khóa hoặc phạm vi khác." if search else "Chọn Thêm địa điểm để tạo bản ghi đầu tiên.")
    else:
        size = 6
        if search:
            page = min(st.session_state.get("admin_page", 0), (len(places) - 1) // size)
            visible = places.iloc[page * size:(page + 1) * size]
        else:
            selected = places.loc[places.place_id.eq(st.session_state.get("admin_place_id"))]
            visible = selected if not selected.empty else places.head(1)
        with st.container(key="ta_rows"):
            for row in visible.itertuples():
                st.button(markdown_text(row.name), width="stretch", key="manage_" + row.place_id,
                          help=f"{row.province} · {KINDS.get(row.kind, row.kind)} · {row.place_id}",
                          on_click=select_record, args=(row.place_id,))
            if not search:
                st.button("Tìm trong dữ liệu gốc", width="stretch", on_click=go, args=("admin_search",))
        if search:
            pager(len(places), size, "admin_page")
    if search:
        st.button("Quay lại", on_click=go, args=("admin_manage",))
    else:
        st.button("Về tổng quan quản trị", key="ta_overview_link", on_click=go, args=("admin_overview",))


def start_delete(record):
    st.session_state.update(delete_target=record, screen="admin_delete")


def record_detail(service, token):
    try:
        record = service.get_place(token, st.session_state["admin_place_id"])
    except PlaceNotFound:
        heading(ADMIN_LABEL, "Địa điểm không còn khả dụng")
        st.button("Danh sách", on_click=go, args=("admin_manage",))
        return
    heading(ADMIN_LABEL, record["name"], "Bản ghi đang lưu trong bộ dữ liệu.")
    rows = [("Tỉnh / thành", record["province"]), ("Khu vực", record.get("area") or "Chưa có dữ liệu")]
    if record["kind"] == "attraction":
        rows.append(("Loại hình", CATEGORIES.get(record.get("category"), record.get("category")) or "Chưa có dữ liệu"))
    price = record.get("price")
    value = f"{price['amount_vnd']:,.0f}".replace(",", ".") + " ₫ / " + UNITS.get(price["unit"], price["unit"]) if price else "Chưa có dữ liệu"
    rows.append(("Giá phòng" if record["kind"] == "hotel" else "Giá tham quan", value))
    if record["kind"] == "hotel" and record.get("rating"):
        rating = record["rating"]
        rows.append(("Đánh giá", f"{rating['score']:g}/{rating['scale_max']:g} · {rating['source_name']}"))
    rows.append(("Nguồn", record.get("source_name") or "Chưa có dữ liệu"))
    details(rows)
    with st.container(horizontal=True):
        st.button("Sửa bản ghi", type="primary", on_click=open_editor, args=(record,))
        st.button("Xóa bản ghi", key="ta_danger_open", on_click=start_delete, args=(record,))
        st.button("Danh sách", on_click=go, args=("admin_manage",))


def delete_screen(service, token):
    record = st.session_state["delete_target"]
    heading(ADMIN_LABEL, "Xóa bản ghi này?", f"“{record['name']}” tại {record['province']} sẽ bị xóa khỏi danh mục.")
    notice("Thao tác xóa cần được xác nhận", f"Giá và đánh giá sẽ được xóa cùng địa điểm. Mã bản ghi · {record['place_id']}", "danger")
    with st.container(horizontal=True):
        st.button("Giữ bản ghi", type="primary", on_click=go, args=("admin_detail",))
        if st.button("Xác nhận xóa", key="ta_danger_confirm"):
            pid = record["place_id"]
            try:
                service.delete_place(token, pid, record["version"], confirmed_id=pid)
            except WriteUncertain as exc:
                pending_write("deleted", record["name"], exc)
            saved("deleted", pid, record["name"])


def discard_screen():
    heading(ADMIN_LABEL, "Bỏ thay đổi chưa lưu?", "Các giá trị vừa sửa sẽ được bỏ.")
    with st.container(horizontal=True):
        st.button("Tiếp tục chỉnh sửa", type="primary", on_click=go, args=("admin_edit",))
        if st.button("Bỏ thay đổi", key="ta_danger_discard"):
            target = st.session_state.pop("leave_target", "admin_manage")
            clear_editor()
            show(target)


def saved_screen():
    action, name = st.session_state["admin_result"]
    title = {"created": "Đã thêm địa điểm", "updated": "Đã lưu thay đổi", "deleted": "Đã xóa bản ghi"}[action]
    heading(ADMIN_LABEL, title, name)
    message = {"created": "Tạo bản ghi thành công", "updated": "Cập nhật bản ghi thành công", "deleted": "Đã xóa khỏi danh mục"}
    notice(message[action], "Danh mục đã được cập nhật từ Firestore.", "success")
    with st.container(horizontal=True):
        if action != "deleted":
            st.button("Xem bản ghi", type="primary", on_click=go, args=("admin_detail",))
        if action == "created":
            st.button("Thêm bản ghi khác", on_click=open_editor)
        st.button("Về danh sách", on_click=go, args=("admin_manage",))


def admin_page(service, token, screen):
    with st.container(key="ta_admin_shell"):
        side, body = st.columns([210, 924])
        with side, st.container(key="ta_rail"):
            st.html('<div class="ta-overline">QUẢN TRỊ DỮ LIỆU</div>')
            for label, route in (("Tổng quan", "admin_overview"), ("Địa điểm", "admin_manage"),
                                 ("Nguồn dữ liệu", None), ("Nhập dữ liệu", "admin_import"), ("Lịch sử nhập", "admin_history"),
                                 ("Đăng xuất", "admin_logout")):
                st.button(label, width="stretch", key="rail_" + label, disabled=route is None, on_click=go, args=(route,))
        with body, st.container(key="ta_admin_content"):
            if screen in ("admin_manage", "admin_search"):
                manage(service, screen == "admin_search")
            elif screen == "admin_detail":
                record_detail(service, token)
            elif screen == "admin_edit":
                edit_place(service, token)
            elif screen == "admin_duplicate":
                duplicate_screen(service, token)
            elif screen == "admin_delete":
                delete_screen(service, token)
            elif screen == "admin_check_write":
                check_write(service, token)
            elif screen == "admin_import":
                import_page(service, token)
            elif screen == "admin_api":
                api_source(service, token)
            elif screen in ("admin_api_preview", "admin_api_confirm"):
                api_review(service, token, screen == "admin_api_confirm")
            elif screen == "admin_history":
                history(service, token)
            elif screen == "admin_run":
                run_detail(service, token)
            elif screen == "admin_discard":
                discard_screen()
            elif screen == "admin_saved":
                saved_screen()
            elif screen == "admin_logout":
                heading("KHÔNG GIAN QUẢN TRỊ", "Đăng xuất khỏi quản trị?", "Phiên quản trị trên trình duyệt này sẽ kết thúc.")
                with st.container(horizontal=True):
                    if st.button("Đăng xuất", type="primary", key="confirm_logout"):
                        st.session_state.clear()
                        show("catalog")
                    st.button("Ở lại", on_click=go, args=("admin_manage",))
            else:
                heading("KHÔNG GIAN QUẢN TRỊ", "Tổng quan quản trị", "Quản lý danh mục địa điểm và nguồn dữ liệu khảo sát.")
                frame = service.scope_frame()
                left, right = st.columns(2)
                left.metric("Khách sạn", int(frame.kind.eq("hotel").sum()))
                right.metric("Điểm tham quan", int(frame.kind.eq("attraction").sum()))
                with st.container(horizontal=True):
                    st.button("Quản lý địa điểm", type="primary", on_click=go, args=("admin_manage",))
                    st.button("Làm mới", on_click=service.refresh)


