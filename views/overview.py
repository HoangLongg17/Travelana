from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data_pipeline.collector_v2_1 import PROVINCES
from data_pipeline.src.analytics import calculate_statistics, filter_places, normalize_text
from .layout import CATEGORIES, FEES, UNITS, details, go, heading, notice


INK = "#172f2a"
MUTED = "#52675f"
GREEN = "#1a4d40"
RUST = "#a7482d"
SAGE = "#e6eee4"
PAPER = "#faf9f4"


def _bar_chart(labels, values, color=GREEN, height=280, x_title="", y_title=""):
    fig = go.Figure(
        go.Bar(
            x=labels,
            y=values,
            marker_color=color,
            marker_line_width=0,
            text=[f"{v:,}".replace(",", ".") for v in values],
            textposition="outside",
            cliponaxis=False,
        )
    )
    fig.update_layout(
        height=height,
        margin=dict(l=12, r=12, t=28, b=16),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Be Vietnam Pro, sans-serif", color=INK, size=12),
        xaxis=dict(title=x_title, showgrid=False, tickfont=dict(color=MUTED)),
        yaxis=dict(title=y_title, showgrid=True, gridcolor="#e4ebe3", zeroline=False, tickfont=dict(color=MUTED)),
        bargap=0.42,
    )
    return fig


def _horizontal_bars(items, total, accent_second=False):
    rows = []
    for idx, (label, count) in enumerate(items):
        pct = min(100.0, (count / total * 100.0) if total > 0 else 0.0)
        fill = RUST if (accent_second and idx % 2 == 1) else GREEN
        count_fmt = f"{count:,}".replace(",", ".")
        rows.append(
            f'<div class="ta-hbar-row">'
            f'<div class="ta-hbar-meta"><span>{escape(str(label))}</span><b>{count_fmt}</b></div>'
            f'<div class="ta-hbar-track"><div class="ta-hbar-fill" style="width:{pct:.1f}%;background:{fill};"></div></div>'
            f'</div>'
        )
    st.html('<div class="ta-hbar-list">' + "".join(rows) + "</div>")


def _scope_caption(province, area):
    p_text = province or "các địa phương đã khảo sát"
    a_text = area or "Tất cả"
    return f"Phạm vi: {p_text} · Khu vực: {a_text}"


def _filter_bar(base_frame, key_prefix):
    province = st.session_state.get("dash_province")
    area = st.session_state.get("dash_area")
    provinces = [None, *sorted(PROVINCES, key=normalize_text)]
    c1, c2, c3 = st.columns([3, 3, 2], vertical_alignment="bottom")
    with c1:
        sel_p = st.selectbox(
            "Tỉnh / thành",
            provinces,
            index=provinces.index(province) if province in provinces else 0,
            format_func=lambda v: "Tất cả tỉnh / thành" if v is None else v,
            key=f"{key_prefix}_province",
        )
    scoped_p = base_frame if sel_p is None else base_frame.loc[base_frame["province"].eq(sel_p)]
    areas = [None, *sorted(scoped_p["area"].dropna().unique(), key=normalize_text)]
    with c2:
        sel_a = st.selectbox(
            "Khu vực",
            areas,
            index=areas.index(area) if area in areas else 0,
            format_func=lambda v: "Tất cả khu vực" if v is None else v,
            key=f"{key_prefix}_area",
        )
    with c3:
        if st.button("Đặt lại phạm vi", width="stretch", key=f"{key_prefix}_reset"):
            st.session_state["dash_province"] = None
            st.session_state["dash_area"] = None
            st.rerun()
    st.session_state["dash_province"] = sel_p
    st.session_state["dash_area"] = sel_a
    filt = {}
    if sel_p:
        filt["province"] = sel_p
    if sel_a:
        filt["area"] = sel_a
    return filter_places(base_frame, filt), sel_p, sel_a


def _open_analytics(tab="dist"):
    st.session_state.update(overview_mode="analytics", analytics_tab=tab, screen="overview")


def _open_filtered_catalog(kind=None):
    filters = {}
    if kind:
        filters["kind"] = kind
    if st.session_state.get("dash_province"):
        filters["province"] = st.session_state["dash_province"]
    if st.session_state.get("dash_area"):
        filters["area"] = st.session_state["dash_area"]
    st.session_state.update(catalog_filters=filters, catalog_sort="name_asc", catalog_page=0, screen="catalog")


def overview_page(service):
    base_frame = service.scope_frame()
    if base_frame.empty:
        heading("VIETNAM TRAVEL ANALYTICS", "Tổng quan dữ liệu", "Chưa có dữ liệu địa điểm trong Firestore.")
        notice("Chưa có dữ liệu", "Quản trị viên cần nhập dữ liệu khảo sát trước khi xem thống kê.")
        st.button("Làm mới", on_click=service.refresh)
        return

    mode = st.session_state.get("overview_mode", "home")
    if mode == "analytics":
        _analytics_view(service, base_frame)
    else:
        _home_view(service, base_frame)


def _home_view(service, base_frame):
    # Hero Banner giống Figma 01
    with st.container(key="ta_hero"):
        left, right = st.columns([540, 620], gap=None)
        with left:
            st.html(
                '<div class="ta-hero-copy">'
                '<small>CÁC ĐỊA PHƯƠNG ĐÃ KHẢO SÁT · VIETNAM TRAVEL ANALYTICS</small>'
                '<h1>Việt Nam<br>qua dữ liệu</h1>'
                '<p>Tra cứu và so sánh khách sạn, điểm tham quan trong phạm vi dữ liệu có ghi nguồn.</p>'
                '</div>'
            )
            with st.container(horizontal=True, key="ta_hero_cta"):
                st.button("Tra cứu địa điểm", type="primary", on_click=go, args=("catalog",))
                st.button("Phân tích chi tiết", on_click=_open_analytics, args=("dist",))
        with right:
            st.html(
                '<div class="ta-hero-media">'
                '<img src="app/static/hoi-an.png" alt="Phố cổ Hội An">'
                '<span>HỘI AN · ẢNH MINH HỌA</span>'
                '</div>'
            )

    df, province, area = _filter_bar(base_frame, "home")
    stats = calculate_statistics(df)
    total = stats["total"]
    n_att = stats["by_kind"].get("attraction", 0)
    n_hot = stats["by_kind"].get("hotel", 0)
    total_reviews = int(df.loc[df["kind"].eq("hotel"), "review_count"].dropna().sum())

    # 4 thẻ KPI
    k1, k2, k3, k4 = st.columns(4)
    kpis = [
        (k1, f"{total:,}".replace(",", "."), "Địa điểm", "Mẫu phân tích"),
        (k2, f"{n_att:,}".replace(",", "."), "Điểm tham quan", "OpenStreetMap · có tọa độ"),
        (k3, f"{n_hot:,}".replace(",", "."), "Khách sạn", "ViHoRec · có điểm lịch sử"),
        (k4, f"{total_reviews:,}".replace(",", "."), "Lượt đánh giá", "ViHoRec · lịch sử"),
    ]
    for col, num, title, sub in kpis:
        with col:
            st.html(
                f'<div class="ta-kpi-card">'
                f'<b>{num}</b>'
                f'<span>{escape(title)}</span>'
                f'<small>{escape(sub)}</small>'
                f'</div>'
            )

    st.caption(_scope_caption(province, area))

    # 2 thẻ phân bố & độ phủ thông tin
    left_card, right_card = st.columns(2)
    with left_card, st.container(key="ta_dash_card_left"):
        st.html('<h2 class="ta-section-title">Phân bố địa điểm</h2>')
        if total > 0:
            _horizontal_bars([("Điểm tham quan", n_att), ("Khách sạn", n_hot)], total, accent_second=True)
        else:
            st.info("Chưa có dữ liệu trong phạm vi đã chọn.")
        with st.container(horizontal=True):
            st.button("Xem phân tích", on_click=_open_analytics, args=("dist",))
            st.button("Làm mới", key="home_refresh", on_click=service.refresh)

    with right_card, st.container(key="ta_dash_card_right"):
        n_rated = stats["hotel_rating"]["valid"]
        n_priced = stats["hotel_price"]["valid"] + stats["attraction_price"]["valid"]
        n_coords = stats["coordinate_coverage"]["hotel"]["valid"] + stats["coordinate_coverage"]["attraction"]["valid"]
        st.html(
            f'<div class="ta-coverage-box">'
            f'<h2 class="ta-section-title">Độ phủ thông tin</h2>'
            f'<div class="ta-coverage-big">{n_rated:,} <span>/ {total:,}</span></div>'.replace(",", ".")
            + f'<p>Có điểm lịch sử: {total_reviews:,} lượt đánh giá gốc · {n_priced:,} giá hợp lệ · {n_coords:,} có tọa độ.</p>'
            .replace(",", ".")
            + '</div>'
        )
        st.button("Xem độ phủ", on_click=_open_analytics, args=("coverage",))


def _analytics_view(service, base_frame):
    heading(
        "PHÂN TÍCH  /  DỮ LIỆU KHẢO SÁT",
        "Phân tích dữ liệu",
        "Thống kê trên tập dữ liệu khảo sát có ghi nguồn; không đại diện toàn quốc.",
    )
    df, province, area = _filter_bar(base_frame, "ana")
    stats = calculate_statistics(df)

    tab = st.session_state.get("analytics_tab", "dist")
    with st.container(horizontal=True, key="ta_ana_tabs"):
        for t_key, t_label in (
            ("dist", "Phân bố"),
            ("rating", "Đánh giá khách sạn"),
            ("price", "Giá hợp lệ"),
            ("coverage", "Độ phủ dữ liệu"),
        ):
            st.button(
                t_label,
                key="tab_" + t_key,
                type="primary" if tab == t_key else "secondary",
                on_click=_open_analytics,
                args=(t_key,),
            )
        st.button("Về tổng quan", on_click=lambda: st.session_state.update(overview_mode="home"))

    st.caption(_scope_caption(province, area))

    if df.empty:
        notice("Chưa có dữ liệu", "Không có bản ghi nào trong tỉnh/thành hoặc khu vực đã chọn.")
        return

    if tab == "dist":
        _tab_distribution(stats)
    elif tab == "rating":
        _tab_ratings(stats)
    elif tab == "price":
        _tab_prices(stats)
    else:
        _tab_coverage(stats)

    with st.container(horizontal=True):
        st.button("Xem địa điểm", type="primary", on_click=_open_filtered_catalog, args=(None,))
        st.button("Xem bản đồ", on_click=go, args=("map",))
        st.button("Làm mới", key="ana_refresh", on_click=service.refresh)


def _tab_distribution(stats):
    left, right = st.columns([680, 420])
    n_att = stats["by_kind"].get("attraction", 0)
    with left, st.container(key="ta_place_info"):
        st.html('<h2 class="ta-section-title">Phân bố loại hình điểm tham quan</h2>')
        cat_counts = stats["attraction_categories"]
        if n_att == 0 or not cat_counts:
            st.info("Chưa có dữ liệu điểm tham quan trong phạm vi đã chọn.")
        else:
            items = [(CATEGORIES.get(k, k), v) for k, v in cat_counts.items()]
            items.append(("Tổng điểm tham quan", n_att))
            _horizontal_bars(items, n_att, accent_second=False)
    with right:
        fee_map = stats["attraction_fee_status"]
        paid = fee_map.get("osm_marked_paid", 0)
        free = fee_map.get("osm_marked_free", 0)
        unk = fee_map.get("unknown", 0)
        notice(
            "Đơn vị thống kê & tình trạng phí",
            f"{n_att:,} điểm tham quan thuộc {len(cat_counts)} loại hình OSM. "
            f"OSM ghi nhận: {paid} có phí, {free} miễn phí, {unk} chưa rõ. Giá thiếu không phải 0.".replace(",", "."),
            "success",
        )
        if stats["by_province"]:
            st.html('<h2 class="ta-section-title" style="margin-top:14px;">Phân bố theo tỉnh / thành</h2>')
            prov_items = list(stats["by_province"].items())
            _horizontal_bars(prov_items, stats["total"], accent_second=True)


def _column_chart_html(labels, values):
    max_val = max(values) if values and max(values) > 0 else 1
    cols = []
    for label, val in zip(labels, values):
        pct = max(4.0, (val / max_val) * 100.0) if val > 0 else 2.0
        val_fmt = f"{val:,}".replace(",", ".")
        cols.append(
            f'<div class="ta-vbar-col">'
            f'<span class="ta-vbar-val">{val_fmt}</span>'
            f'<div class="ta-vbar-track"><div class="ta-vbar-fill" style="height:{pct:.1f}%;"></div></div>'
            f'<span class="ta-vbar-lbl">{escape(str(label))}</span>'
            f'</div>'
        )
    return '<div class="ta-vbar-chart">' + "".join(cols) + "</div>"


def _tab_ratings(stats):
    dists = stats["hotel_distributions"]
    rating_summary = stats["hotel_rating"]
    if not dists or not rating_summary["available"]:
        notice("Chưa có dữ liệu đánh giá", "Không có khách sạn nào có điểm đánh giá hợp lệ trong phạm vi đã chọn.")
        return

    groups = rating_summary["groups"]
    labels = [f"{g['rating_source']} · thang {g['scale_min']:g}–{g['scale_max']:g} ({g['n']} khách sạn)" for g in groups]
    idx = 0
    if len(labels) > 1:
        idx = st.selectbox(
            "Nền tảng & thang điểm (không trộn nguồn khác nhau)",
            range(len(labels)),
            format_func=lambda i: labels[i],
            key="rating_platform_idx",
        )
    grp = groups[idx]
    dist = next(
        (d for d in dists if d["rating_source"] == grp["rating_source"] and d["scale_min"] == grp["scale_min"]),
        dists[0],
    )
    total_hotels = stats["by_kind"].get("hotel", 0)
    period = f"{grp['period_start']} – {grp['period_end']}" if grp["period_start"] and grp["period_end"] else "Dữ liệu lịch sử"
    reviews_sum = dist["representative_reviews"] or 0
    source_display = grp["rating_source"] if str(grp["rating_source"]).startswith("ViHoRec") else f"ViHoRec / {grp['rating_source']}"

    details([
        ("Nguồn / thang điểm", f"{source_display} · {grp['scale_min']:g}–{grp['scale_max']:g}"),
        ("Số khách sạn có điểm", f"{grp['n']} / {total_hotels}"),
        ("Điểm thấp nhất", f"{grp['min']:.2f} / {grp['scale_max']:g}".replace(".", ",")),
        ("Điểm cao nhất", f"{grp['max']:.2f} / {grp['scale_max']:g}".replace(".", ",")),
        ("Kỳ dữ liệu", period),
    ])

    notice(
        f"Điểm trung bình {grp['mean']:.2f} / {grp['scale_max']:g} · {reviews_sum:,} lượt đánh giá".replace(".", ","),
        "Trung bình không trọng số theo từng khách sạn đại diện trong cùng nền tảng; không gộp nguồn khác thang đo.",
    )

    with st.container(key="ta_place_info"):
        st.html(
            f'<h2 class="ta-section-title">Phân bố điểm · {dist["hotels"]} khách sạn đại diện '
            f'{escape(dist["rating_source"])} ({dist["scale_min"]:g}–{dist["scale_max"]:g})</h2>'
        )
        bin_labels = []
        bin_values = []
        for b in dist["score_bins"]:
            sep = "–" if b["upper_inclusive"] else "–<"
            bin_labels.append(f"{b['lower']:g}{sep}{b['upper']:g}")
            bin_values.append(b["hotels"])
        st.html(_column_chart_html(bin_labels, bin_values))
def _tab_prices(stats):
    att_price = stats["attraction_price"]
    hot_price = stats["hotel_price"]
    if not att_price["available"] and not hot_price["available"]:
        notice(
            "Chưa có dữ liệu giá chính thức",
            "Các khoảng giá tham khảo chưa chốt điều kiện/thời hạn được lưu riêng và không đưa vào thống kê.",
        )
        return

    if att_price["available"]:
        st.html('<h2 class="ta-section-title">Giá vé điểm tham quan hợp lệ</h2>')
        for g in att_price["groups"]:
            unit_lbl = UNITS.get(g["price_unit"], g["price_unit"])
            details([
                ("Đơn vị & điều kiện", f"VND / {unit_lbl} · {g['price_conditions']}"),
                ("Số mẫu hợp lệ", f"{g['n']} điểm tham quan (thiếu: {att_price['missing']})"),
                ("Giá thấp nhất", f"{g['min']:,.0f} ₫".replace(",", ".")),
                ("Giá trung bình", f"{g['mean']:,.0f} ₫".replace(",", ".")),
                ("Giá cao nhất", f"{g['max']:,.0f} ₫".replace(",", ".")),
            ])
    else:
        st.info("Điểm tham quan: Chưa có mẫu giá vé hợp lệ trong phạm vi đã chọn.")

    if hot_price["available"]:
        st.html('<h2 class="ta-section-title" style="margin-top:14px;">Giá phòng khách sạn hợp lệ</h2>')
        for g in hot_price["groups"]:
            unit_lbl = UNITS.get(g["price_unit"], g["price_unit"])
            details([
                ("Đơn vị & điều kiện", f"VND / {unit_lbl} · {g['price_conditions']}"),
                ("Số mẫu hợp lệ", f"{g['n']} khách sạn (thiếu: {hot_price['missing']})"),
                ("Giá thấp nhất", f"{g['min']:,.0f} ₫".replace(",", ".")),
                ("Giá trung bình", f"{g['mean']:,.0f} ₫".replace(",", ".")),
                ("Giá cao nhất", f"{g['max']:,.0f} ₫".replace(",", ".")),
            ])
    else:
        st.info("Khách sạn: Chưa có giá phòng hợp lệ (các giá tham khảo chưa xác minh được tách riêng).")


def _tab_coverage(stats):
    total = stats["total"]
    n_hot = stats["by_kind"].get("hotel", 0)
    n_att = stats["by_kind"].get("attraction", 0)
    n_priced = stats["hotel_price"]["valid"] + stats["attraction_price"]["valid"]
    n_coords = stats["coordinate_coverage"]["hotel"]["valid"] + stats["coordinate_coverage"]["attraction"]["valid"]
    n_rated = stats["hotel_rating"]["valid"]

    left, right = st.columns([680, 420])
    with left, st.container(key="ta_place_info"):
        st.html('<h2 class="ta-section-title">Độ phủ theo trường dữ liệu</h2>')
        _horizontal_bars(
            [
                ("Có nguồn danh mục", total),
                ("Có thông tin giá hợp lệ", n_priced),
                ("Có tọa độ xác minh", n_coords),
                ("Khách sạn có đánh giá", n_rated),
            ],
            total,
            accent_second=True,
        )
    with right:
        notice(
            "Cách đọc dữ liệu thiếu",
            f"{stats['hotel_price']['valid']}/{n_hot} khách sạn có giá phòng; "
            f"{stats['attraction_price']['valid']}/{n_att} điểm tham quan có giá vé. "
            f"{total - n_priced} thiếu giá; {total - n_coords} thiếu tọa độ. Giá trị thiếu giữ null, không coi là 0.",
            "success",
        )