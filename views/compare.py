from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data_pipeline.src.analytics import compare_places, normalize_text
from .browse import open_place, price_text, rating_text
from .layout import CATEGORIES, FEES, KINDS, UNITS, details, go, heading, markdown_text, notice


GREEN = "#1a4d40"
INK = "#172f2a"
MUTED = "#52675f"


def add_to_compare(place_id):
    ids = list(st.session_state.get("compare_ids", []))
    st.session_state.pop("compare_notice", None)
    if place_id in ids:
        st.session_state["compare_notice"] = ("Lựa chọn trùng", "Địa điểm này đã có trong bảng so sánh; mỗi địa điểm chỉ xuất hiện một lần.")
        st.session_state["screen"] = "compare"
        return
    if len(ids) >= 3:
        st.session_state["compare_notice"] = ("Đã chọn tối đa 3 địa điểm", "Chỉ so sánh 2–3 địa điểm khác nhau cùng loại. Hãy bỏ một lựa chọn trước khi thêm.")
        st.session_state["screen"] = "compare"
        return
    ids.append(place_id)
    st.session_state["compare_ids"] = ids
    st.session_state["screen"] = "compare"


def remove_from_compare(place_id):
    ids = [pid for pid in st.session_state.get("compare_ids", []) if pid != place_id]
    st.session_state.pop("compare_notice", None)
    st.session_state["compare_ids"] = ids


def clear_compare():
    st.session_state.pop("compare_notice", None)
    st.session_state["compare_ids"] = []


def _compare_chart(names, values, max_val, unit_suffix=""):
    fig = go.Figure(
        go.Bar(
            x=values,
            y=names,
            orientation="h",
            marker_color=GREEN,
            text=[f"{v:.2f}".replace(".", ",") + unit_suffix for v in values],
            textposition="outside",
            cliponaxis=False,
        )
    )
    xaxis_cfg = dict(showgrid=True, gridcolor="#e4ebe3", zeroline=False, tickfont=dict(color=MUTED))
    if max_val is not None:
        xaxis_cfg["range"] = [0, max_val * 1.15]
    fig.update_layout(
        height=175,
        margin=dict(l=12, r=48, t=10, b=16),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Be Vietnam Pro, sans-serif", color=INK, size=12),
        xaxis=xaxis_cfg,
        yaxis=dict(autorange="reversed", showgrid=False, tickfont=dict(color=INK)),
        bargap=0.45,
    )
    return fig


def _selector_box(frame, active_kind, selected_ids):
    kind_label = KINDS.get(active_kind, "địa điểm").lower()
    st.html(f'<h2 class="ta-section-title" style="margin-top:12px;">Thêm {escape(kind_label)} để so sánh</h2>')
    term = st.text_input(
        "Tìm tên địa điểm cùng loại",
        placeholder=f"Nhập tên {kind_label}…",
        key="compare_search_term",
        label_visibility="collapsed",
    )
    pool = frame.loc[~frame["place_id"].isin(selected_ids)].copy()
    if active_kind:
        pool = pool.loc[pool["kind"].eq(active_kind)]
    if term.strip():
        norm = normalize_text(term)
        pool = pool.loc[
            pool["name"].map(lambda v: norm in normalize_text(v)).astype(bool)
            | pool["province"].map(lambda v: norm in normalize_text(v)).astype(bool)
        ]
    st.caption("Gợi ý cùng loại · không hiển thị địa điểm đã chọn")
    if pool.empty:
        st.info("Không còn địa điểm cùng loại phù hợp từ khóa này.")
        return
    options = pool["place_id"].tolist()[:40]
    labels = {
        r.place_id: f"{r.name} · {r.province}"
        for r in pool.head(40).itertuples()
    }
    c_sel, c_btn = st.columns([5, 1], vertical_alignment="center")
    picked = c_sel.selectbox(
        "Chọn địa điểm",
        options,
        format_func=lambda pid: labels.get(pid, pid),
        key="compare_candidate_pick",
        label_visibility="collapsed",
    )
    if c_btn.button("Thêm", type="primary", width="stretch", key="compare_add_btn"):
        add_to_compare(picked)
        st.rerun()


def compare_page(service):
    frame = service.scope_frame()
    raw_ids = list(st.session_state.get("compare_ids", []))
    valid_set = set(frame["place_id"]) if not frame.empty else set()
    kept_ids = [pid for pid in raw_ids if pid in valid_set]
    removed_missing = len(kept_ids) != len(raw_ids)
    if removed_missing:
        st.session_state["compare_ids"] = kept_ids

    # Đảm bảo không trộn loại nếu state bị thay đổi ngoài luồng
    if len(kept_ids) >= 2:
        kinds_present = frame.set_index("place_id").loc[kept_ids]["kind"].unique()
        if len(kinds_present) > 1:
            kept_ids = [kept_ids[0]]
            st.session_state["compare_ids"] = kept_ids

    count = len(kept_ids)
    subtitle = {
        0: "Chọn từ 2 đến 3 địa điểm khác nhau cùng loại để đối chiếu.",
        1: "Chọn thêm 1 hoặc 2 địa điểm cùng loại để bắt đầu so sánh.",
    }.get(count, f"Đối chiếu {count} địa điểm cùng loại trong phạm vi dữ liệu khảo sát.")

    heading("LỰA CHỌN  /  SO SÁNH", "So sánh địa điểm", subtitle)
    st.html(f'<span class="ta-chip-dark">{count} / 3 địa điểm</span>')

    if removed_missing:
        notice("Bản ghi đã thay đổi", "Một địa điểm đã chọn trước đó không còn tồn tại trên Firestore nên đã được loại khỏi bảng.")
    if alert := st.session_state.pop("compare_notice", None):
        notice(alert[0], alert[1])

    if frame.empty:
        notice("Chưa có dữ liệu", "Danh mục hiện chưa có địa điểm để so sánh.")
        return

    # Trạng thái 0: chưa chọn địa điểm nào
    if count == 0:
        notice("Bảng so sánh đang trống", "Chọn một địa điểm bên dưới hoặc từ trang Tra cứu, sau đó thêm 1–2 địa điểm cùng loại.", "success")
        with st.container(horizontal=True):
            st.button("Tra cứu địa điểm", type="primary", on_click=go, args=("catalog",))
            st.button("Làm mới", on_click=service.refresh)

        st.html('<h2 class="ta-section-title" style="margin-top:8px;">Chọn mẫu bắt đầu nhanh</h2>')
        sample_att = frame.loc[frame["kind"].eq("attraction")].head(1)
        sample_hot = frame.loc[frame["kind"].eq("hotel")].head(1)
        with st.container(key="ta_rows"):
            for sample_df in (sample_att, sample_hot):
                if not sample_df.empty:
                    r = sample_df.iloc[0]
                    st.button(
                        markdown_text(f"{r['name']} · {KINDS[r['kind']]} ({r['province']})"),
                        width="stretch",
                        key="cmp_quick_" + str(r["place_id"]),
                        on_click=add_to_compare,
                        args=(str(r["place_id"]),),
                    )
        return

    # Trạng thái 1: đã chọn 1 địa điểm
    if count == 1:
        row = frame.loc[frame["place_id"].eq(kept_ids[0])].iloc[0]
        kind = row["kind"]
        with st.container(key="ta_place_info"):
            st.html(f'<span class="ta-chip">{KINDS[kind]}</span>')
            st.html(f'<h2 class="ta-section-title" style="margin:8px 0;">{escape(row["name"])}</h2>')
            if kind == "hotel":
                facts = [
                    ("Tỉnh / khu vực", f"{row['province']}" + (f" · {row['area']}" if pd.notna(row["area"]) and row["area"] else "")),
                    ("Giá phòng", price_text(row)),
                    ("Lượt đánh giá", str(int(row["review_count"])) if pd.notna(row["review_count"]) else "Chưa có dữ liệu"),
                    ("Đánh giá", rating_text(row).split(" · ")[0]),
                ]
            else:
                facts = [
                    ("Khu vực", row["area"] if pd.notna(row["area"]) and row["area"] else row["province"]),
                    ("Loại hình", CATEGORIES.get(row["category"], row["category"]) or "Chưa có dữ liệu"),
                    ("Giá vé", price_text(row)),
                    ("Địa chỉ", row["address"] if pd.notna(row["address"]) and row["address"] else "Chưa có địa chỉ chi tiết"),
                    ("Tình trạng phí", FEES.get(row["fee_status"], "Chưa rõ")),
                ]
            details(facts)
            with st.container(horizontal=True):
                st.button("Bỏ lựa chọn", on_click=remove_from_compare, args=(kept_ids[0],))
                st.button("Mở hồ sơ", on_click=open_place, args=(kept_ids[0],))

        _selector_box(frame, kind, kept_ids)
        st.button("Xóa tất cả", on_click=clear_compare)
        return

    # Trạng thái 2–3: gọi compare_places() của A để đối chiếu
    result = compare_places(frame, kept_ids)
    chosen = result["rows"]
    kind = chosen["kind"].iloc[0]

    # Bảng đối chiếu tiêu chí ngang theo Figma (không có tọa độ số; khách sạn không có loại hình)
    header_cells = "<th>Tiêu chí</th>" + "".join(
        f'<th><div class="ta-cmp-col-head"><b>{escape(r.name)}</b><span>{escape(KINDS[kind])}</span></div></th>'
        for r in chosen.itertuples()
    )

    if kind == "hotel":
        spec_rows = [
            ("Khu vực / địa chỉ", [
                " · ".join(v for v in (r.province, r.area, r.address) if pd.notna(v) and v) or "Chưa có dữ liệu"
                for r in chosen.itertuples()
            ]),
            ("Giá phòng", [price_text(r._asdict()) for r in chosen.itertuples()]),
            ("Điểm đánh giá", [
                f"{r.rating_score:.2f} / {r.scale_max:g}".replace(".", ",") if pd.notna(r.rating_score) else "Chưa có dữ liệu"
                for r in chosen.itertuples()
            ]),
            ("Lượt đánh giá", [
                f"{int(r.review_count):,}".replace(",", ".") if pd.notna(r.review_count) else "Chưa có dữ liệu"
                for r in chosen.itertuples()
            ]),
            ("Kỳ đánh giá", [r.rating_period if pd.notna(r.rating_period) and r.rating_period else "Chưa có dữ liệu" for r in chosen.itertuples()]),
            ("Nguồn", [
                " / ".join(v for v in (r.source_name, r.rating_source) if pd.notna(v) and v) or "Chưa có dữ liệu"
                for r in chosen.itertuples()
            ]),
        ]
    else:
        spec_rows = [
            ("Loại hình", [CATEGORIES.get(r.category, r.category) if pd.notna(r.category) and r.category else "Chưa có dữ liệu" for r in chosen.itertuples()]),
            ("Khu vực", [
                " · ".join(v for v in (r.province, r.area) if pd.notna(v) and v) or "Chưa có dữ liệu"
                for r in chosen.itertuples()
            ]),
            ("Địa chỉ", [r.address if pd.notna(r.address) and r.address else "Chưa có địa chỉ chi tiết" for r in chosen.itertuples()]),
            ("Giá vé", [price_text(r._asdict()) for r in chosen.itertuples()]),
            ("Tình trạng phí", [FEES.get(r.fee_status, "Chưa rõ") for r in chosen.itertuples()]),
            ("Nguồn", [r.source_name if pd.notna(r.source_name) and r.source_name else "Chưa có dữ liệu" for r in chosen.itertuples()]),
        ]

    body_html = []
    for label, vals in spec_rows:
        tds = "".join(f"<td>{escape(str(v))}</td>" for v in vals)
        body_html.append(f"<tr><th>{escape(label)}</th>{tds}</tr>")

    st.html(
        '<div class="ta-cmp-wrap"><table class="ta-cmp-table">'
        f"<thead><tr>{header_cells}</tr></thead>"
        f"<tbody>{''.join(body_html)}</tbody>"
        "</table></div>"
    )

    # Nút bỏ từng địa điểm
    rm_cols = st.columns(count)
    for col, r in zip(rm_cols, chosen.itertuples()):
        with col:
            st.button(f"Bỏ “{r.name[:24]}”", key="rm_cmp_" + str(r.place_id), width="stretch",
                       on_click=remove_from_compare, args=(str(r.place_id),))

    # Biểu đồ đối chiếu chỉ hiển thị khi chỉ số số tương thích
    if kind == "hotel":
        if result["rating_comparable"]:
            src_name = chosen["rating_source"].iloc[0]
            s_min, s_max = chosen["scale_min"].iloc[0], chosen["scale_max"].iloc[0]
            with st.container(key="ta_place_info"):
                st.html(f'<h2 class="ta-section-title">Điểm đánh giá lịch sử · {escape(str(src_name))} · thang {s_min:g}–{s_max:g}</h2>')
                bars = []
                for r in chosen.itertuples():
                    pct = max(4.0, min(100.0, (float(r.rating_score) / float(s_max)) * 100.0)) if float(s_max) > 0 else 0.0
                    rev = f" · {int(r.review_count)} lượt" if pd.notna(r.review_count) else ""
                    score_txt = f"{float(r.rating_score):.2f}".replace(".", ",") + f" / {s_max:g}{rev}"
                    bars.append(
                        f'<div class="ta-hbar-row">'
                        f'<div class="ta-hbar-meta"><span>{escape(str(r.name))}</span><b>{escape(score_txt)}</b></div>'
                        f'<div class="ta-hbar-track"><div class="ta-vbar-hfill" style="width:{pct:.1f}%;"></div></div>'
                        f'</div>'
                    )
                st.html('<div class="ta-hbar-list">' + "".join(bars) + "</div>")
        else:
            notice(
                "Không vẽ biểu đồ điểm đánh giá",
                "Các khách sạn đang chọn thiếu điểm hoặc thuộc các nền tảng/thang đo khác nhau nên không xếp hạng chung.",
            )
    else:
        if result["price_comparable"]:
            unit_lbl = UNITS.get(chosen["price_unit"].iloc[0], str(chosen["price_unit"].iloc[0]))
            cond = chosen["price_conditions"].iloc[0]
            parts = [f"{r.name}: {r.price_amount_vnd:,.0f} ₫".replace(",", ".") for r in chosen.itertuples()]
            notice(
                f"So sánh giá vé ({unit_lbl})",
                " · ".join(parts) + (f" ({cond})" if pd.notna(cond) and cond else ""),
                "success",
            )
        else:
            notice(
                "Không vẽ biểu đồ giá vé",
                "Một hoặc nhiều điểm tham quan chưa có giá vé hợp lệ hoặc không cùng đơn vị/điều kiện áp dụng.",
            )

    if count < 3:
        _selector_box(frame, kind, kept_ids)
    else:
        st.caption("Đã đủ 3 địa điểm. Bỏ một lựa chọn trước khi thêm địa điểm khác.")

    with st.container(horizontal=True):
        st.button("Xóa tất cả", on_click=clear_compare)
        st.button("Về tra cứu", on_click=go, args=("catalog",))