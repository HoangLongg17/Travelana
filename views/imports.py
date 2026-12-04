from datetime import datetime, timedelta, timezone
from uuid import uuid4

import streamlit as st

from data_pipeline.src.refresh import COOLDOWN_SECONDS, SCOPES
from src.errors import AccessDenied, PlaceNotFound, TravelanaError
from .layout import ADMIN_LABEL, details, go, heading, markdown_text, notice, show


SOURCES = {"vihorec": "ViHoRec", "osm": "OpenStreetMap"}
STATUS = {"completed": "Hoàn tất", "success": "Hoàn tất", "partial": "Hoàn tất một phần",
          "failed": "Thất bại", "running": "Đang xử lý", "preview_ready": "Có bản xem trước",
          "expired": "Đã hết hạn"}
VIETNAM = timezone(timedelta(hours=7))
IMPORT_LABEL = "QUẢN TRỊ  /  NHẬP DỮ LIỆU"
CHANGE_FIELDS = {"name": "tên", "category": "loại hình", "latitude": "vĩ độ", "longitude": "kinh độ",
                 "address": "địa chỉ", "fee_status": "tình trạng phí", "fee_status_source": "nguồn phí"}


def import_steps(active):
    items = []
    for i, label in enumerate(("Chọn nguồn", "Kiểm tra", "Xác nhận", "Kết quả")):
        marker = ' aria-current="step"' if i == active else ""
        css = ' class="reached"' if i <= active else ""
        items.append(f"<li{css}{marker}>{label}</li>")
    st.html('<ol class="ta-import-steps" aria-label="Tiến trình nhập">' + "".join(items) + "</ol>")


def number(value):
    return f"{value:,}".replace(",", ".") if type(value) is int and value >= 0 else "Chưa ghi nhận"


def local_time(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return "Chưa ghi nhận"
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(VIETNAM).strftime("%d/%m/%Y %H:%M")
    return "Chưa ghi nhận"


def source_name(run):
    ids = run.get("source_ids") or [run.get("source_id")]
    if not isinstance(ids, list):
        return "Chưa ghi nhận"
    return ", ".join(SOURCES.get(key, key) for key in ids if isinstance(key, str)) or "Chưa ghi nhận"


def open_run(run_id):
    st.session_state.update(active_run_id=run_id, screen="admin_run")


def history(service, token):
    heading(ADMIN_LABEL, "Lịch sử nhập", "Theo dõi kết quả và thời điểm của 30 lần nhập hoặc cập nhật nguồn gần nhất.")
    st.html('<h2 class="ta-section-title">Các lần nhập</h2>')
    runs = service.list_import_runs(token)
    if runs:
        with st.container(key="ta_rows"):
            for run in runs:
                if run.get("type") == "api_refresh":
                    label = "Cập nhật nguồn"
                elif run.get("type") == "api_import":
                    label = "Nhập từ API"
                else:
                    label = "Tệp " + number(run.get("input_count")) + " dòng"
                label += " · " + STATUS.get(run.get("status"), "Chưa rõ trạng thái")
                st.button(markdown_text(f"{label} · {source_name(run)} · {local_time(run.get('started_at'))}"),
                          width="stretch", key="run_" + run["run_id"], on_click=open_run, args=(run["run_id"],))
    else:
        notice("Chưa có lần nhập", "Nhật ký sẽ xuất hiện khi quản trị viên bắt đầu một lần nhập.")
    with st.container(horizontal=True):
        st.button("Nhập dữ liệu", type="primary", on_click=go, args=("admin_import",))
        st.button("Về quản trị", on_click=go, args=("admin_overview",))
        st.button("Làm mới", key="refresh_history")


def submit(service, token, source, run_id, digest):
    # Only an explicit button event may start or resume a write.
    try:
        with st.spinner("Đang đối chiếu và ghi dữ liệu vào Firestore…"):
            service.import_handoff(token, source, run_id, digest)
    except AccessDenied:
        raise
    except TravelanaError as exc:
        st.error(str(exc))
        if st.session_state.get("screen") == "admin_import":
            open_run(run_id)
            st.session_state["run_notice"] = str(exc)
            st.rerun()
        return
    st.session_state.pop("handoff_preview", None)
    open_run(run_id)
    st.rerun()


def import_page(service, token):
    heading(IMPORT_LABEL, "Nhập dữ liệu", "Chọn tệp bàn giao hoặc nguồn API để đối chiếu với Firestore.")
    preview = st.session_state.get("handoff_preview")
    import_steps(1 if preview else 0)
    if not preview:
        st.html('<h2 class="ta-section-title">Nguồn nhập</h2>')
        with st.container(key="ta_rows"):
            for source, label in (("vihorec", "Khách sạn · ViHoRec"), ("osm", "Điểm tham quan · OpenStreetMap")):
                if st.button(label, width="stretch"):
                    digest, counts = service.preview_handoff(token, source)
                    st.session_state["handoff_preview"] = dict(source=source, digest=digest, counts=counts, run_id=uuid4().hex)
                    st.rerun()
            st.button("API được phép", width="stretch", on_click=go, args=("admin_api",))
    else:
        st.html('<h2 class="ta-section-title">Kiểm tra trước khi nhập</h2>')
        counts = preview["counts"]
        details([("Nguồn", SOURCES[preview["source"]]), ("Đầu vào", number(counts["input_count"])),
                 ("Dự kiến thêm mới", number(counts["would_insert"])), ("Trùng / bỏ qua", number(counts["duplicate_count"])),
                 ("Sai dữ liệu", number(counts["rejected_count"]))])
        st.caption("Khi xác nhận, hệ thống kiểm tra lại từng địa điểm và giữ bản đã có trên Firestore.")
        with st.container(horizontal=True):
            confirmed = st.button("Xác nhận nhập", type="primary")
            if st.button("Chọn tệp khác"):
                del st.session_state["handoff_preview"]
                st.rerun()
        if confirmed:
            submit(service, token, preview["source"], preview["run_id"], preview["digest"])
    with st.container(horizontal=True):
        st.button("Xem lịch sử", on_click=go, args=("admin_history",))
        st.button("Về quản trị", on_click=go, args=("admin_overview",))


def open_api_preview(run_id, screen="admin_api_preview"):
    st.session_state.update(api_request_id=run_id, screen=screen)


def api_source(service, token):
    heading(IMPORT_LABEL, "Kết nối nguồn API", "Kiểm tra các điểm tham quan OpenStreetMap đã có tại tỉnh/thành được chọn.")
    import_steps(0)
    details([("Nguồn", "© OpenStreetMap contributors · Overpass"), ("Định dạng trả về", "JSON")])
    province = st.selectbox("Tỉnh / thành", SCOPES, key="api_province")
    allowed = "osm" in service.source_permissions()["api_refresh"]
    if not allowed:
        notice("Nguồn chưa được duyệt", "Quyền cập nhật OpenStreetMap trực tuyến đang tắt trong cấu hình của nhóm.")
    else:
        st.caption(f"Mỗi lượt do quản trị viên yêu cầu. Thời gian chờ giữa hai lượt của nguồn là {COOLDOWN_SECONDS} giây.")
    with st.container(horizontal=True):
        fetch = st.button("Kiểm tra dữ liệu", type="primary", disabled=not allowed)
        st.button("Chọn lại", on_click=go, args=("admin_import",))
        st.button("Xem lịch sử", on_click=go, args=("admin_history",))
    if fetch:
        with st.spinner("Đang đối chiếu dữ liệu OpenStreetMap…"):
            run_id = service.preview_api_update(token, province)
        open_api_preview(run_id)
        st.rerun()


def api_review(service, token, confirm):
    run = service.get_import_run(token, st.session_state["api_request_id"])
    if run.get("type") != "api_refresh" or run.get("status") != "preview_ready" or "batch_count" not in run:
        notice("Bản xem trước chưa sẵn sàng", "Mở lịch sử cập nhật để kiểm tra trạng thái nguồn.")
        st.button("Xem lịch sử", on_click=go, args=("admin_history",))
        return
    heading(IMPORT_LABEL, "Xác nhận nhập dữ liệu" if confirm else "Xem trước kết quả",
            f"OpenStreetMap · {run['province']} · Lấy dữ liệu lúc {local_time(run['fetched_at'])}.")
    import_steps(2 if confirm else 1)
    rows = [("Dự kiến cập nhật", number(run["would_update"])), ("Giữ nguyên", number(run["duplicate_count"])),
            ("Thiếu tại nguồn", number(run["missing_count"])), ("Dữ liệu bị loại", number(run["rejected_count"] - run["missing_count"]))]
    if not confirm:
        rows = [("Đầu vào", number(run["input_count"])), ("Hợp lệ", number(run["valid_count"])), *rows,
                ("Mốc dữ liệu nguồn", local_time(run.get("source_timestamp")))]
    details(rows)
    if not confirm and run.get("samples"):
        st.html('<h2 class="ta-section-title">Một số dòng mẫu</h2>')
        details([(s["name"], ", ".join(CHANGE_FIELDS[k] for k in s["fields"] if k in CHANGE_FIELDS)) for s in run["samples"]])
    if not confirm and (run.get("missing_sample") or run.get("invalid_sample")):
        with st.expander("Địa điểm cần đối chiếu"):
            details([(label, ", ".join(run[field])) for label, field in (
                ("Thiếu tại nguồn", "missing_sample"), ("Sai định dạng", "invalid_sample")) if run.get(field)])
    st.caption("Địa điểm thiếu tại nguồn được giữ lại. Bản đã chỉnh sửa sau khi xem trước sẽ được bỏ qua.")
    owner = run.get("actor_uid") == service.verify_admin(token)
    approved = "osm" in service.source_permissions()["api_refresh"]
    if not approved:
        notice("Nguồn chưa được duyệt", "Quyền cập nhật OpenStreetMap trực tuyến đang tắt.")
    if not owner:
        st.info("Chỉ quản trị viên đã tạo bản xem trước có thể xác nhận nhập.")
    import_id = run.get("import_run_id")
    terminal = False
    if import_id:
        receipt = service.get_import_run(token, import_id)
        terminal = receipt["next_batch"] == receipt["batch_count"] and receipt["finished_at"] is not None
        st.button("Xem kết quả nhập", on_click=open_run, args=(import_id,))
    with st.container(horizontal=True):
        if confirm:
            apply = st.button("Tiếp tục lần nhập" if import_id else "Xác nhận nhập", type="primary",
                              disabled=not (approved and owner) or terminal)
            st.button("Về xem trước", on_click=go, args=("admin_api_preview",))
        else:
            apply = False
            st.button("Tiếp tục", type="primary", on_click=go, args=("admin_api_confirm",),
                      disabled=not (approved and owner) or terminal)
            st.button("Đổi nguồn", on_click=go, args=("admin_import",))
    if apply:
        try:
            with st.spinner("Đang kiểm tra phiên bản và ghi các thay đổi…"):
                receipt = service.confirm_api_update(token, run["run_id"])
        except AccessDenied:
            raise
        except TravelanaError as exc:
            st.session_state["run_notice"] = str(exc)
            open_run(run["run_id"])
        else:
            open_run(receipt["run_id"])
        st.rerun()


def run_detail(service, token):
    if message := st.session_state.pop("run_notice", None):
        st.warning(message)
    try:
        run = service.get_import_run(token, st.session_state["active_run_id"])
    except PlaceNotFound as exc:
        heading(ADMIN_LABEL, "Chưa tìm thấy lần nhập")
        notice("Chưa có nhật ký cho mã này", str(exc))
        with st.container(horizontal=True):
            st.button("Đối chiếu nhật ký")
            st.button("Về lịch sử", on_click=go, args=("admin_history",))
            if st.session_state.get("handoff_preview"):
                st.button("Về bản xem trước", on_click=go, args=("admin_import",))
        return
    status = run.get("status")
    refresh = run.get("type") == "api_refresh"
    api_import = run.get("type") == "api_import"
    titles = {"success": "Lần nhập thành công", "completed": "Lần nhập thành công", "partial": "Lần nhập một phần",
              "failed": "Lần nhập thất bại", "running": "Lần nhập đang xử lý"}
    heading(ADMIN_LABEL, "Lần cập nhật nguồn" if refresh else titles.get(status, "Chi tiết lần nhập"), source_name(run))
    if api_import:
        import_steps(3)
    status_row = ("Trạng thái", STATUS.get(status, "Chưa rõ trạng thái"))
    audit = [status_row]
    if refresh:
        rows = [status_row, ("Tỉnh / thành", run.get("province") or "Chưa ghi nhận")]
        if "import_status" in run:
            rows.append(("Trạng thái nhập", STATUS.get(run["import_status"], "Chưa nhập")))
        if run.get("fetched_at"):
            rows.extend([("Lấy dữ liệu", local_time(run["fetched_at"])),
                         ("Mốc dữ liệu nguồn", local_time(run.get("source_timestamp")))])
    else:
        inserted, updated = run.get("inserted_count"), run.get("updated_count")
        written = inserted + updated if type(inserted) is int and type(updated) is int else None
        rows = [("Đầu vào", number(run.get("input_count")) + " dòng"), ("Đã ghi", number(written)),
                ("Trùng / bỏ qua", number(run.get("duplicate_count", run.get("skipped_count"))))]
        for label, key in (("Sai dữ liệu", "rejected_count"), ("Chưa xử lý do lỗi", "failed_count")):
            if run.get(key):
                rows.append((label, number(run[key])))
        audit.extend((label, number(run.get(key))) for label, key in (
            ("Hợp lệ", "valid_count"), ("Thêm mới", "inserted_count"), ("Cập nhật", "updated_count")))
    details(rows)
    audit.extend([("Bắt đầu", local_time(run.get("started_at"))), ("Kết thúc", local_time(run.get("finished_at"))),
                  ("Người thực hiện", run.get("actor_uid") or run.get("created_by") or "Chưa ghi nhận"),
                  ("Mã lần nhập", run["run_id"])])
    with st.expander("Chi tiết nhật ký"):
        details(audit)
    if api_import and run.get("conflict_count"):
        notice("Bản ghi đã thay đổi", f"{number(run['conflict_count'])} địa điểm được giữ nguyên khi kiểm tra phiên bản.")
    if run.get("rejected_count") and not (refresh or api_import):
        samples = run.get("row_errors") or []
        if samples:
            with st.expander("Xem các dòng lỗi"):
                rendered = [(f"Dòng {item['row']}", "Định danh mâu thuẫn" if item.get("code") == "identity_conflict"
                             else "Dữ liệu sai định dạng") for item in samples if isinstance(item, dict)
                            and type(item.get("row")) is int]
                details(rendered)
                if len(rendered) < run["rejected_count"]:
                    st.caption(f"Hiển thị {len(rendered)} trong {number(run['rejected_count'])} dòng bị từ chối.")
        else:
            notice("Dòng bị từ chối", "Dữ liệu không hợp lệ hoặc có định danh mâu thuẫn với địa điểm khác.")
    if run.get("failed_count"):
        notice("Lượt nhập bị gián đoạn", "Số dòng chưa xử lý được ghi riêng trong nhật ký.")
    if refresh and status == "preview_ready":
        if "batch_count" in run:
            st.button("Mở bản xem trước", on_click=open_api_preview, args=(run["run_id"],))
        if run.get("import_run_id"):
            st.button("Xem kết quả nhập", on_click=open_run, args=(run["import_run_id"],))
    if api_import:
        st.button("Xem yêu cầu nguồn", on_click=open_run, args=(run["refresh_run_id"],))
        if run["next_batch"] < run["batch_count"] and run.get("actor_uid") == service.verify_admin(token):
            st.button("Mở xác nhận nhập", on_click=open_api_preview, args=(run["refresh_run_id"], "admin_api_confirm"))
    if (run.get("type") == "handoff" and run.get("source_id") in SOURCES and run.get("input_digest")
            and (status == "running" or run.get("failed_count")) and run.get("actor_uid") == service.verify_admin(token)):
        if st.button("Tiếp tục lần nhập", type="primary"):
            submit(service, token, run["source_id"], run["run_id"], run["input_digest"])
    with st.container(horizontal=True):
        st.button("Về lịch sử", on_click=go, args=("admin_history",))
        st.button("Làm mới", key="refresh_run")
