import json
from html import escape
from urllib.parse import urlencode

import pandas as pd
import pydeck as pdk
import streamlit as st
import streamlit.components.v1 as components

from data_pipeline.collector_v2_1 import PROVINCES
from data_pipeline.src.analytics import map_points, normalize_text
from src.firestore_client import setting
from .browse import open_place
from .layout import CATEGORIES, KINDS, details, go, heading, markdown_text, notice, pager


PAGE_SIZE = 6


def _gmaps_search_url(name, address, province):
    query = ", ".join(v for v in (name, address, province) if v and pd.notna(v))
    return "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": query})


def _render_google_maps_embed(points, selected_id, api_key, map_id=None):
    payload = []
    for row in points.itertuples():
        payload.append(
            {
                "id": str(row.place_id),
                "name": str(row.name),
                "kind": str(row.kind),
                "province": str(row.province),
                "address": str(row.address) if pd.notna(row.address) and row.address else "Chưa có địa chỉ chi tiết",
                "lat": float(row.latitude),
                "lng": float(row.longitude),
            }
        )
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    selected_json = json.dumps(selected_id)
    key_param = urlencode({"key": api_key, "v": "weekly"})
    map_id_option = f"mapId: {json.dumps(map_id)}," if map_id else ""

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8" />
      <style>
        html, body, #map {{ height: 100%; width: 100%; margin: 0; padding: 0; border-radius: 12px; font-family: sans-serif; }}
        #fallback {{ display:none; padding: 24px; background: #f5edda; color: #172f2a; border-radius: 12px; font-size: 13px; }}
      </style>
    </head>
    <body>
      <div id="map"></div>
      <div id="fallback">Không tải được Google Maps JavaScript API (kiểm tra API key, domain hoặc quota). Vui lòng dùng chế độ dự phòng bên dưới.</div>
      <script>
        const POINTS = {data_json};
        const SELECTED_ID = {selected_json};
        window.gm_authFailure = function() {{
          document.getElementById('map').style.display = 'none';
          document.getElementById('fallback').style.display = 'block';
        }};
        function initMap() {{
          const mapEl = document.getElementById('map');
          const center = POINTS.length ? {{ lat: POINTS[0].lat, lng: POINTS[0].lng }} : {{ lat: 16.047079, lng: 108.206230 }};
          const map = new google.maps.Map(mapEl, {{
            center: center,
            zoom: 12,
            {map_id_option}
            mapTypeControl: false,
            streetViewControl: false,
          }});
          const bounds = new google.maps.LatLngBounds();
          const info = new google.maps.InfoWindow();
          POINTS.forEach((p) => {{
            const isSelected = p.id === SELECTED_ID;
            const color = isSelected ? '#123b32' : (p.kind === 'hotel' ? '#a7482d' : '#1a4d40');
            const marker = new google.maps.Marker({{
              position: {{ lat: p.lat, lng: p.lng }},
              map: map,
              title: p.name,
              icon: {{
                path: google.maps.SymbolPath.CIRCLE,
                scale: isSelected ? 10 : 7,
                fillColor: color,
                fillOpacity: 0.92,
                strokeColor: '#ffffff',
                strokeWeight: 2,
              }}
            }});
            bounds.extend(marker.getPosition());
            const content = '<div style="font-size:13px;line-height:1.4;color:#172f2a;">'
              + '<strong>' + p.name.replace(/</g, '&lt;') + '</strong><br/>'
              + '<span style="color:#52675f;">' + p.address.replace(/</g, '&lt;') + '</span>'
              + '</div>';
            if (isSelected) {{
              info.setContent(content);
              info.open(map, marker);
            }}
            marker.addListener('click', () => {{
              info.setContent(content);
              info.open(map, marker);
            }});
          }});
          if (POINTS.length > 1) {{
            map.fitBounds(bounds);
          }} else if (POINTS.length === 1) {{
            map.setCenter(bounds.getCenter());
            map.setZoom(15);
          }}
        }}
      </script>
      <script async defer src="https://maps.googleapis.com/maps/api/js?{key_param}&callback=initMap"
              onerror="window.gm_authFailure()"></script>
    </body>
    </html>
    """
    components.html(html, height=440)


def _render_pydeck_fallback(points, selected_id):
    df_map = points[["place_id", "name", "kind", "province", "address", "latitude", "longitude"]].copy()
    df_map["address_display"] = df_map["address"].fillna("Chưa có địa chỉ chi tiết")
    df_map["kind_label"] = df_map["kind"].map(KINDS).fillna("Địa điểm")
    df_map["color"] = df_map.apply(
        lambda r: [18, 59, 50, 240]
        if r["place_id"] == selected_id
        else ([167, 72, 45, 215] if r["kind"] == "hotel" else [26, 77, 64, 215]),
        axis=1,
    )
    df_map["radius"] = df_map["place_id"].map(lambda pid: 180 if pid == selected_id else 110)

    sel_rows = df_map.loc[df_map["place_id"].eq(selected_id)]
    if not sel_rows.empty:
        lat0, lng0, zoom = float(sel_rows.iloc[0]["latitude"]), float(sel_rows.iloc[0]["longitude"]), 14
    else:
        lat0, lng0, zoom = float(df_map["latitude"].mean()), float(df_map["longitude"].mean()), 11

    layer = pdk.Layer(
        "ScatterplotLayer",
        data=df_map,
        get_position="[longitude, latitude]",
        get_fill_color="color",
        get_radius="radius",
        radius_min_pixels=6,
        radius_max_pixels=18,
        pickable=True,
    )
    deck = pdk.Deck(
        layers=[layer],
        initial_view_state=pdk.ViewState(latitude=lat0, longitude=lng0, zoom=zoom, pitch=0),
        map_style=None,
        tooltip={"html": "<b>{name}</b><br/>{kind_label} · {address_display}", "style": {"color": "#172f2a", "backgroundColor": "#ffffff"}},
    )
    st.pydeck_chart(deck, width="stretch", height=440)


def map_view_page(service):
    heading(
        "BẢN ĐỒ  /  PHẠM VI KHẢO SÁT",
        "Bản đồ địa điểm",
        "Hiển thị các địa điểm có tọa độ xác minh từ Firestore; chọn điểm để xem địa chỉ và mở hồ sơ.",
    )

    f1, f2, f3, f4 = st.columns([2.2, 2.5, 2.5, 1.5], vertical_alignment="bottom")
    with f1:
        kind = st.selectbox(
            "Loại địa điểm",
            [None, "attraction", "hotel"],
            format_func=lambda k: KINDS.get(k, "Tất cả địa điểm"),
            key="map_kind",
        )
    with f2:
        provinces = [None, *sorted(PROVINCES, key=normalize_text)]
        province = st.selectbox(
            "Tỉnh / thành",
            provinces,
            format_func=lambda p: p or "Tất cả tỉnh / thành",
            key="map_province",
        )
    frame = service.scope_frame(kind, province)
    areas = [None, *sorted(frame["area"].dropna().unique(), key=normalize_text)]
    with f3:
        area = st.selectbox(
            "Khu vực",
            areas,
            format_func=lambda a: a or "Tất cả khu vực",
            key="map_area",
        )
    with f4:
        st.button("Làm mới", width="stretch", key="map_refresh", on_click=service.refresh)

    if area:
        frame = frame.loc[frame["area"].eq(area)].reset_index(drop=True)

    valid_points = map_points(frame).reset_index(drop=True)
    missing_points = frame.loc[~frame["place_id"].isin(valid_points["place_id"])].reset_index(drop=True)

    # Trạng thái không có điểm tọa độ (như kịch bản Khách sạn chưa có tọa độ trong Figma mapEmpty)
    if valid_points.empty:
        total_scope = len(frame)
        label_kind = KINDS.get(kind, "địa điểm").lower()
        heading("VIETNAM TRAVEL ANALYTICS", "Chưa có điểm để vẽ", f"Nhóm {label_kind} trong phạm vi đang chọn chưa có tọa độ xác minh.")
        notice(
            f"{len(missing_points)} / {total_scope} {label_kind} chưa có tọa độ",
            "Hệ thống không tạo tọa độ giả. Bạn vẫn có thể xem danh sách và tra cứu trực tiếp trên Google Maps.",
        )
        with st.container(horizontal=True):
            st.button(
                "Xem dạng danh sách",
                type="primary",
                on_click=lambda: st.session_state.update(
                    catalog_filters={k: v for k, v in (("kind", kind), ("province", province), ("area", area)) if v},
                    screen="catalog",
                ),
            )
            if kind == "hotel":
                st.button("Xem điểm tham quan trên bản đồ", on_click=lambda: st.session_state.update(map_kind="attraction"))
        return

    selected_id = st.session_state.get("map_selected_id")
    if selected_id not in set(valid_points["place_id"]):
        selected_id = str(valid_points.iloc[0]["place_id"])
        st.session_state["map_selected_id"] = selected_id

    provider = str(setting("MAP_PROVIDER", "google") or "google").strip().lower()
    browser_key = str(setting("GOOGLE_MAPS_BROWSER_KEY", "") or "").strip()
    map_id = str(setting("GOOGLE_MAPS_MAP_ID", "") or "").strip() or None
    use_google = provider == "google" and bool(browser_key)

    map_col, side_col = st.columns([680, 440], gap="large")
    with map_col:
        if use_google:
            _render_google_maps_embed(valid_points, selected_id, browser_key, map_id)
            st.caption("Bản đồ nhúng: Google Maps JavaScript API · © OpenStreetMap contributors · Màu xanh: Điểm tham quan, màu nâu đỏ: Khách sạn.")
        else:
            _render_pydeck_fallback(valid_points, selected_id)
            st.caption(
                "Chế độ bản đồ dự phòng (PyDeck) do chưa cấu hình GOOGLE_MAPS_BROWSER_KEY · "
                "© OpenStreetMap contributors · Bấm Google Maps ở khung bên phải để mở bản đồ trực tiếp."
            )

    with side_col:
        st.html(f'<h2 class="ta-section-title">{len(valid_points):,} điểm có tọa độ</h2>'.replace(",", "."))
        page = pager(len(valid_points), PAGE_SIZE, "map_page")
        visible = valid_points.iloc[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        with st.container(key="ta_rows"):
            for idx, row in enumerate(visible.itertuples(), start=page * PAGE_SIZE + 1):
                prefix = "● " if str(row.place_id) == selected_id else f"{idx}. "
                st.button(
                    markdown_text(f"{prefix}{row.name}"),
                    width="stretch",
                    key="mappoint_" + str(row.place_id),
                    on_click=st.session_state.update,
                    args=({"map_selected_id": str(row.place_id)},),
                )

        sel = valid_points.loc[valid_points["place_id"].eq(selected_id)].iloc[0]
        addr = sel["address"] if pd.notna(sel["address"]) and sel["address"] else "Chưa có địa chỉ chi tiết"
        cat_text = (
            CATEGORIES.get(sel["category"], sel["category"])
            if sel["kind"] == "attraction" and pd.notna(sel["category"])
            else KINDS.get(sel["kind"], sel["kind"])
        )
        details([
            ("Đang chọn", sel["name"]),
            ("Phân loại", cat_text),
            ("Địa chỉ", addr),
            ("Tỉnh / khu vực", f"{sel['province']}" + (f" · {sel['area']}" if pd.notna(sel["area"]) and sel["area"] else "")),
        ])
        with st.container(horizontal=True):
            st.button("Mở hồ sơ", type="primary", on_click=open_place, args=(str(sel["place_id"]),))
            st.link_button("Google Maps", _gmaps_search_url(sel["name"], sel["address"], sel["province"]))

    if not missing_points.empty:
        with st.expander(f"Bản ghi thiếu tọa độ trong phạm vi này ({len(missing_points)} địa điểm)"):
            st.caption("Các địa điểm chưa có tọa độ xác minh không hiển thị marker trên bản đồ nhưng vẫn tra cứu được bên ngoài.")
            for row in missing_points.head(15).itertuples():
                c_name, c_link = st.columns([4, 1], vertical_alignment="center")
                c_name.write(f"**{row.name}** · {row.province}")
                c_link.link_button("Google Maps", _gmaps_search_url(row.name, row.address, row.province))