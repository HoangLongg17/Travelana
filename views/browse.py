from html import escape
from urllib.parse import urlencode

import pandas as pd
import streamlit as st

from data_pipeline.collector_v2_1 import PROVINCES
from data_pipeline.src.analytics import normalize_text
from src.errors import PlaceNotFound, TravelanaError
from src.search import metric_groups, search_places
from .layout import CATEGORIES, FEES, KINDS, UNITS, details, go, heading, markdown_text, notice, pager, show

AREAS = {"north": "Miền Bắc", "central": "Miền Trung", "south": "Miền Nam"}

SORTS = {"name_asc": "Tên từ A đến Z", "name_desc": "Tên từ Z đến A",
         "rating_desc": "Điểm đánh giá giảm dần", "rating_asc": "Điểm đánh giá tăng dần",
         "price_asc": "Giá thấp đến cao", "price_desc": "Giá cao đến thấp"}
PAGE_SIZE = 4


def apply_filters(filters, sort="name_asc"):
    st.session_state.update(catalog_filters=filters, catalog_sort=sort, catalog_page=0, screen="catalog")


def apply_query(term):
    filters = dict(st.session_state.get("catalog_filters", {}))
    if term.strip():
        filters["query"] = term.strip()
    else:
        filters.pop("query", None)
    apply_filters(filters, st.session_state.get("catalog_sort", "name_asc"))


def open_place(place_id):
    st.session_state.update(public_place_id=place_id, screen="place")


def rating_text(row):
    val = pd.to_numeric(row.get("rating_value"), errors="coerce")
    if pd.isna(val):
        return "Chưa có đánh giá"
    scale = pd.to_numeric(row.get("rating_scale"), errors="coerce")
    scale_str = f"/{int(scale) if pd.notna(scale) and float(scale).is_integer() else scale}" if pd.notna(scale) else ""
    parts = [f"{float(val):g}{scale_str}"]
    if row.get("rating_source"):
        parts.append(str(row["rating_source"]))
    if row.get("rating_period"):
        parts.append(str(row["rating_period"]))
    return " · ".join(parts)


def rating_text(row):
    val = pd.to_numeric(row.get("rating_score"), errors="coerce")
    if pd.isna(val):
        return "Chưa có đánh giá"
    scale = pd.to_numeric(row.get("scale_max"), errors="coerce")
    scale_str = f"/{int(scale) if pd.notna(scale) and float(scale).is_integer() else f'{float(scale):g}'}" if pd.notna(scale) else ""
    score_str = f"{float(val):.2f}".replace(".", ",") + scale_str
    rev = pd.to_numeric(row.get("review_count"), errors="coerce")
    if pd.notna(rev):
        return f"{score_str} · {int(rev):,} lượt".replace(",", ".")
    return score_str


def price_text(row):
    val = pd.to_numeric(row.get("price_amount_vnd"), errors="coerce")
    if pd.isna(val):
        return "Liên hệ / Chưa rõ"
    unit = UNITS.get(row.get("price_unit"), row.get("price_unit") or "")
    suffix = f" / {unit}" if unit else ""
    amount = f"{int(round(float(val))):,}".replace(",", ".")
    return f"{amount} đ{suffix}"


def card_summary(row):
    if row["kind"] == "hotel":
        metric = rating_text(row) if pd.notna(pd.to_numeric(row.get("rating_score"), errors="coerce")) else row["province"]
        return f"Khách sạn · {metric}"
    category = CATEGORIES.get(row["category"], row["category"]) or "Điểm tham quan"
    metric = price_text(row) if pd.notna(pd.to_numeric(row.get("price_amount_vnd"), errors="coerce")) else row["province"]
    return f"{category} · {metric}"


def catalog(service):
    filters = st.session_state.get("catalog_filters", {})
    sort = st.session_state.get("catalog_sort", "name_asc")
    kind = filters.get("kind")
    label = KINDS.get(kind, "Tất cả địa điểm")
    description = {
        "hotel": "Tìm theo tên, khu vực và lọc điểm cùng nền tảng khi có dữ liệu.",
        "attraction": "Tìm theo tên, khu vực, loại hình, tình trạng phí và giá vé có nguồn.",
    }.get(kind, "Tìm theo tên, khu vực hoặc loại hình tại các địa phương đã khảo sát.")
    try:
        result, csv_data, export_note = service.catalog_with_csv(filters, sort)
    except TravelanaError as exc:
        result, csv_data, export_note = None, None, str(exc)
    if result is not None and result.empty and filters:
        with st.container(key="ta_narrow"):
            term, province = filters.get("query"), filters.get("province")
            context = f'Kết quả tìm kiếm cho “{term}”' if term else "Kết quả theo bộ lọc đã chọn"
            context += f" tại {province}." if province else " trong danh mục."
            heading("VIETNAM TRAVEL ANALYTICS", "Không tìm thấy địa điểm", context)
            notice("0 địa điểm phù hợp", "Thử tên ngắn hơn hoặc xóa bộ lọc để xem lại danh mục.")
            with st.container(horizontal=True, key="ta_actions"):
                st.button("Sửa từ khóa", type="primary", on_click=go, args=("search",))
                st.button("Xóa bộ lọc", on_click=apply_filters, args=({},))
                st.button("Làm mới", on_click=service.refresh)
        return
    with st.container(key="ta_catalog"):
        heading("DANH MỤC  /  " + KINDS.get(kind, "Việt Nam").upper(), "Tra cứu địa điểm", description)
        with st.container(horizontal=True, key="ta_catalog_tools"):
            st.button(filters.get("query") or "Tìm tên hoặc khu vực", key="ta_search_open", width=495,
                      on_click=go, args=("search",))
            st.button("Bộ lọc & sắp xếp", width=185, key="ta_filters", on_click=go, args=("filter",))
            st.button("Làm mới", width=145, on_click=service.refresh)
            if csv_data is None:
                st.button("Xuất CSV", width=145, disabled=True, help=export_note)
            else:
                st.download_button("Xuất CSV", csv_data, file_name="travelana-dia-diem.csv",
                                   mime="text/csv; charset=utf-8", width=145, on_click="ignore",
                                   help=f"Tải toàn bộ {len(result)} địa điểm theo bộ lọc và thứ tự hiện tại.")
        if result is None:
            st.error(export_note)
            return
        total = len(result)
        if not total:
            notice("Danh mục chưa có địa điểm", "Địa điểm đã lưu trong Firestore sẽ xuất hiện tại đây.")
            return
        page = min(st.session_state.get("catalog_page", 0), (total - 1) // PAGE_SIZE)
        start = page * PAGE_SIZE
        visible = result.iloc[start:start + PAGE_SIZE].to_dict("records")
        count = f"{start + 1}–{start + len(visible)} / {total:,} địa điểm".replace(",", ".")
        st.html(f'<div class="ta-results"><span class="ta-chip">{escape(label)}</span>'
                f'<span class="ta-count" role="status">{count}</span></div>')
        with st.container(key="ta_cards"):
            for i in range(0, len(visible), 2):
                cols = st.columns(2)
                for col, row in zip(cols, visible[i:i + 2]):
                    title = markdown_text(row["name"])
                    sub = markdown_text(card_summary(row))
                    col.button(f"**{title}**\n\n{sub}", width="stretch", key="place_" + row["place_id"],
                               on_click=open_place, args=(row["place_id"],))
        pager(total, PAGE_SIZE, "catalog_page")
        if export_note:
            st.caption("Xuất CSV · " + export_note)


def search_screen():
    with st.container(key="ta_narrow"):
        heading("VIETNAM TRAVEL ANALYTICS", "Tìm địa điểm", "Tìm theo tên địa điểm, tỉnh/thành hoặc khu vực.")
        with st.form("public_search"):
            entry, submit = st.columns([820, 124], vertical_alignment="center")
            term = entry.text_input("Từ khóa", value=st.session_state.get("catalog_filters", {}).get("query", ""),
                                   placeholder="Nhập tên địa điểm hoặc khu vực", label_visibility="collapsed")
            if submit.form_submit_button("Tìm kiếm", type="primary", width="stretch"):
                apply_query(term)
                st.rerun()
        st.html('<h2 class="ta-section-title">Từ khóa mẫu</h2>')
        with st.container(key="ta_rows"):
            for sample in ("Bảo tàng", "Hội An", "Sa Pa"):
                st.button(sample, width="stretch", on_click=apply_query, args=(sample,))
        with st.container(horizontal=True):
            st.button("Xóa từ khóa", on_click=apply_query, args=("",))
            st.button("Quay lại", on_click=go, args=("catalog",))


def facet(title, values, field, applied, display=str):
    options = [None, *values]
    default = applied.get(field)
    key = "facet_" + field
    if key in st.session_state and st.session_state[key] not in options:
        st.session_state[key] = None
    return st.selectbox(title, options, index=options.index(default) if default in options else 0, key=key,
                        format_func=lambda v: "Tất cả" if v is None else display(v))


def metric_controls(frame, metric, applied, draft):
    groups = metric_groups(frame, metric)
    price = metric == "price"
    title = "Đơn vị và điều kiện giá" if price else "Nền tảng và thang điểm"

    def describe(group):
        if price:
            return f"VND/{UNITS[group[1]]} · {group[2]}"
        return f"{group[0]} · {group[1]:g}–{group[2]:g}"

    key = metric + "_group"
    group = facet(title, groups, key, applied, describe) if groups else None
    active = group or (groups[0] if len(groups) == 1 else None)
    if group:
        draft[key] = group
    if not groups:
        st.caption("Chưa có mẫu giá hợp lệ." if price else "Chưa có mẫu đánh giá hợp lệ.")
    elif active is None:
        st.caption("Chọn một nhóm tương thích để lọc theo khoảng hoặc sắp xếp.")
    elif group is None:
        st.caption(describe(active))
    columns = st.columns(2)
    bounds = {}
    for col, suffix, label in zip(columns, ("_min", "_max"), ("từ", "đến")):
        field = metric + suffix
        value = col.number_input(f"{'Giá (VND)' if price else 'Điểm'} {label}", disabled=not active,
                                 key=f"bound_{field}_{active}",
                                 value=applied.get(field) if active and applied.get(key) == active else None,
                                 step=1.0 if price else 0.1)
        if active and value is not None:
            bounds[field] = value
    if len(bounds) == 2 and bounds[metric + "_min"] > bounds[metric + "_max"]:
        st.error("Mức thấp nhất phải nhỏ hơn hoặc bằng mức cao nhất.")
        return False
    if bounds:
        draft.update(bounds)
        draft[key] = active
    return True


def filter_screen(service):
    applied = st.session_state.get("catalog_filters", {})
    draft = {"query": applied["query"]} if applied.get("query") else {}
    kinds = {"all": "Tất cả địa điểm", "attraction": "Điểm tham quan", "hotel": "Khách sạn", "museum": "Bảo tàng"}
    default = "museum" if applied.get("category") == "museum" else (applied.get("kind") or "all")
    with st.container(key="ta_narrow"):
        heading("VIETNAM TRAVEL ANALYTICS", "Lọc và sắp xếp",
                "Lọc theo loại, khu vực, điểm khách sạn cùng nguồn hoặc giá vé có cùng điều kiện.")
        with st.container(key="ta_filter_types"):
            typ = st.radio("Loại hình", list(kinds), index=list(kinds).index(default), format_func=kinds.get,
                           key="facet_type", width="stretch")
        kind = "attraction" if typ == "museum" else (None if typ == "all" else typ)
        if kind:
            draft["kind"] = kind
        left, right = st.columns(2)
        with left:
            province = facet("Tỉnh / thành", sorted(PROVINCES, key=normalize_text), "province", applied)
        frame = service.scope_frame(kind, province)
        with right:
            area = facet("Khu vực", sorted(frame.area.dropna().unique(), key=normalize_text), "area", applied)
        if province:
            draft["province"] = province
        if area:
            draft["area"] = area
        if kind == "attraction":
            left, right = st.columns(2)
            with left:
                category = "museum" if typ == "museum" else facet("Loại hình tham quan", sorted(frame.category.dropna().unique()),
                                                                  "category", applied, lambda v: CATEGORIES.get(v, v))
            with right:
                fee = facet("Tình trạng phí", [s for s in FEES if frame.fee_status.eq(s).any()], "fee_status", applied, FEES.get)
            if category:
                draft["category"] = category
            if fee:
                draft["fee_status"] = fee
        if st.checkbox("Có tọa độ", value=bool(applied.get("has_coordinates")), key="facet_coordinates"):
            draft["has_coordinates"] = True
        scoped = search_places(frame, draft)
        allowed_sorts = ["name_asc", "name_desc"]
        valid = True
        if kind == "hotel":
            valid = metric_controls(scoped, "rating", applied, draft)
        if kind:
            valid = metric_controls(search_places(frame, draft), "price", applied, draft) and valid
            has_prices = bool(metric_groups(scoped, "price"))
            if st.checkbox("Chỉ hiển thị giá hợp lệ", value=bool(applied.get("has_price")) and has_prices,
                           disabled=not has_prices, key="facet_has_price") and has_prices:
                draft["has_price"] = True
        result = search_places(frame, draft)
        st.caption(f"{len(result):,} địa điểm phù hợp".replace(",", "."))
        if kind == "hotel" and len(metric_groups(result, "rating")) == 1:
            allowed_sorts.extend(("rating_desc", "rating_asc"))
        if kind and len(metric_groups(result, "price")) == 1:
            allowed_sorts.extend(("price_asc", "price_desc"))
        current = st.session_state.get("catalog_sort")
        if "facet_sort" in st.session_state and st.session_state["facet_sort"] not in allowed_sorts:
            st.session_state["facet_sort"] = "name_asc"
        sort = st.selectbox("Sắp xếp", allowed_sorts, index=allowed_sorts.index(current) if current in allowed_sorts else 0,
                            format_func=SORTS.get, key="facet_sort")
        metric = sort.split("_")[0]
        if metric in ("rating", "price"):
            draft[metric + "_group"] = metric_groups(result, metric)[0]
        with st.container(horizontal=True, key="ta_actions"):
            if st.button("Áp dụng", type="primary", disabled=not valid):
                apply_filters(draft, sort)
                st.rerun()
            st.button("Xóa bộ lọc", on_click=apply_filters, args=({},))
            st.button("Quay lại", on_click=go, args=("catalog",))


def public_place(service):
    try:
        row = service.public_detail(st.session_state["public_place_id"])
    except PlaceNotFound:
        heading("Hồ sơ địa điểm", "Địa điểm không còn khả dụng")
        notice("Bản ghi đã thay đổi", "Hãy quay lại danh mục và làm mới dữ liệu.")
        st.button("Về danh sách", on_click=go, args=("catalog",))
        return
    with st.container(key="ta_profile"):
        kind = row["kind"]
        province = row.get("province") or "Chưa rõ"
        heading("Hồ sơ địa điểm", row["name"], f"{KINDS[kind]} · {AREAS.get(row.get('area'), row.get('area') or 'Chưa rõ')} · {province}")
        info, metric = st.columns([1.35, 1], gap="medium")
        with info:
            st.html('<h2 class="ta-section-title">Thông tin cơ bản</h2>')
            facts = [("Khu vực", AREAS.get(row.get("area"), row.get("area") or "Chưa rõ")),
                     ("Tỉnh / thành", province),
                     ("Địa chỉ", row.get("address") or "Chưa có địa chỉ chi tiết")]
            if kind == "hotel":
                facts.append(("Đánh giá", rating_text(row)))
            else:
                facts.extend([("Loại hình", CATEGORIES.get(row.get("category"), row.get("category")) or "Chưa có dữ liệu"),
                              ("Tình trạng phí", FEES.get(row.get("fee_status"), "Chưa rõ"))])
            details(facts)
        with metric:
            if kind == "hotel":
                title = "Đánh giá lịch sử"
                score = rating_text(row).split(" · ")[0].replace("/", " / ")
                rev = pd.to_numeric(row.get("review_count"), errors="coerce")
                reviews = f"{int(rev)} lượt" if pd.notna(rev) else ""
                context = " · ".join(v for v in (reviews, row.get("rating_source"), row.get("rating_period")) if v)
                foot = "Giá phòng · " + price_text(row)
            else:
                title, score = "Giá tham quan", price_text(row)
                context = row.get("price_conditions") or "Chưa có điều kiện giá được xác minh."
                foot = FEES.get(row.get("fee_status"), "Chưa rõ tình trạng phí")
            st.html(f'<section class="ta-metric"><span class="ta-overline">{title.upper()}</span>'
                    f'<h2>{escape(score)}</h2><p>{escape(context)}</p><small>{escape(foot)}</small></section>')
            has_coords = bool(
                pd.notna(pd.to_numeric(row.get("latitude"), errors="coerce"))
                and pd.notna(pd.to_numeric(row.get("longitude"), errors="coerce"))
            )
            with st.container(horizontal=True):
                if st.button("So sánh mẫu", type="primary"):
                    from .compare import add_to_compare
                    add_to_compare(row["place_id"])
                    st.rerun()
                st.button(
                    "Xem trên bản đồ",
                    disabled=not has_coords,
                    help="" if has_coords else "Địa điểm này chưa có tọa độ xác minh.",
                    on_click=lambda: st.session_state.update(map_selected_id=row["place_id"], screen="map"),
                )
                st.button("Về danh sách", on_click=go, args=("catalog",))
            st.caption("Mô tả · " + (row.get("description") or "Chưa có dữ liệu"))
        query = ", ".join(v for v in (row["name"], row.get("address"), province) if v)
        st.link_button("Google Maps", "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": query}))
        collected = pd.to_datetime(row.get("collected_at"), errors="coerce", utc=True)
        source = row.get("source_name") or "Chưa có dữ liệu"
        st.caption(f"Nguồn · {source}" + (f" · Thu thập {collected.strftime('%d/%m/%Y')}" if pd.notna(collected) else ""))