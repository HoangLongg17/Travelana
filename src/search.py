from data_pipeline.src.analytics import PRICE_GROUP, RATING_GROUP, filter_places, map_points, normalize_text, to_dataframe
from data_pipeline.src.validation import validate_fee_status, validate_price, validate_rating

from .errors import InvalidStoredData, TravelanaError, log_event


METRICS = {
    "rating": ("rating_score", RATING_GROUP),
    "price": ("price_amount_vnd", ["kind", *PRICE_GROUP]),
}
SORTS = ("name_asc", "name_desc", "rating_desc", "rating_asc", "price_asc", "price_desc")


def check_display_fields(record):
    fields = ("place_id", "name", "province")
    optional = ("area", "category", "address", "description", "source_name", "source_url")
    if (not isinstance(record, dict) or record.get("kind") not in ("hotel", "attraction")
            or any(not isinstance(record.get(k), str) or not record[k].strip() for k in fields)
            or any(record.get(k) is not None and not isinstance(record[k], str) for k in optional)):
        log_event("INVALID_RECORD", "read_place", record.get("place_id") if isinstance(record, dict) else None)
        raise InvalidStoredData("Thông tin địa điểm trên Firestore sai định dạng. Vui lòng kiểm tra bản ghi nguồn.")


def public_records(records, reviewed_free=frozenset()):
    """Keep a place searchable even if an older document has unusable metrics."""
    rows = []
    for record in records:
        check_display_fields(record)
        p = dict(record)
        try:
            p["price"] = validate_price(p.get("price"), p["place_id"], p["kind"], reviewed_free)
        except (ValueError, TypeError, KeyError, OverflowError):
            log_event("INVALID_PRICE", "read_public_place", p["place_id"])
            p["price"] = None
        try:
            p["rating"] = validate_rating(p.get("rating")) if p.get("kind") == "hotel" else None
        except (ValueError, TypeError, OverflowError):
            log_event("INVALID_RATING", "read_public_place", p["place_id"])
            p["rating"] = None
        if p.get("kind") == "attraction":
            try:
                p["fee_status"], p["fee_status_source"] = validate_fee_status(p.get("fee_status"), p.get("fee_status_source"))
            except ValueError:
                log_event("INVALID_FEE", "read_public_place", p["place_id"])
                p.update(fee_status="unknown", fee_status_source=None)
        else:
            p.update(category=None, fee_status=None, fee_status_source=None)
        rows.append(p)
    return rows


def search_frame(records, reviewed_free=frozenset()):
    return to_dataframe(public_records(records, reviewed_free))


def metric_groups(frame, metric):
    column, keys = METRICS[metric]
    groups = frame.dropna(subset=[column, *keys])[keys].drop_duplicates()
    return sorted(groups.itertuples(index=False, name=None))


def search_places(frame, filters=None, sort="name_asc"):
    filters = dict(filters or {})
    if sort not in SORTS:
        raise TravelanaError("Kiểu sắp xếp không hợp lệ.")
    # Apply text and facets first. A rating group includes the scale, even for the same platform.
    bounds = {key: filters.pop(key) for key in list(filters)
              if key in ("rating_min", "rating_max", "price_min", "price_max")}
    term = normalize_text(filters.pop("query", "") or "")
    out = filter_places(frame, filters)
    if term:
        matches = out["name"].map(lambda value: term in normalize_text(value)).astype(bool)
        for field in ("area", "province"):
            matches |= out[field].map(lambda value: term in normalize_text(value)).astype(bool)
        out = out.loc[matches]
    if filters.get("has_coordinates"):
        out = map_points(out)
    if filters.get("has_price"):
        out = out.dropna(subset=["price_amount_vnd"])
    for metric, (column, keys) in METRICS.items():
        group = filters.get(metric + "_group")
        if group is not None:
            if not isinstance(group, (list, tuple)) or len(group) != len(keys):
                raise TravelanaError("Nhóm so sánh không hợp lệ.")
            for key, value in zip(keys, group):
                out = out.loc[out[key].eq(value)]
            out = out.dropna(subset=[column])
    for metric, (column, _) in METRICS.items():
        numeric = any(bounds.get(metric + suffix) is not None for suffix in ("_min", "_max"))
        if (numeric or sort.startswith(metric + "_")) and not out.empty:
            groups = metric_groups(out, metric)
            if len(groups) > 1:
                label = "nền tảng và thang điểm" if metric == "rating" else "đơn vị và điều kiện giá"
                raise TravelanaError(f"Hãy chọn một nhóm cùng {label}.")
            out = out.dropna(subset=[column])
    try:
        out = filter_places(out, bounds)
    except ValueError as exc:
        raise TravelanaError("Khoảng lọc không hợp lệ. Mức thấp nhất phải nhỏ hơn hoặc bằng mức cao nhất.") from exc
    field, direction = sort.split("_")
    out = out.assign(_name=out["name"].map(normalize_text))
    columns, ascending = ["_name", "place_id"], [True, True]
    if field == "name":
        ascending[0] = direction == "asc"
    else:
        columns.insert(0, METRICS[field][0])
        ascending.insert(0, direction == "asc")
    return out.sort_values(columns, ascending=ascending).drop(columns="_name").reset_index(drop=True)
