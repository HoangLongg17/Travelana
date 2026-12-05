import json
import unittest
from pathlib import Path

from src.errors import TravelanaError
from src.search import metric_groups, search_frame, search_places


HANDOFF = Path(__file__).resolve().parents[1] / "data_pipeline" / "handoff"


class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hotels = json.loads((HANDOFF / "hotels.json").read_text(encoding="utf-8"))
        cls.attractions = json.loads((HANDOFF / "attractions.json").read_text(encoding="utf-8"))
        cls.frame = search_frame(cls.hotels + cls.attractions)

    def test_vietnamese_and_combined_facets(self):
        query = {"kind": "hotel", "province": "Lâm Đồng", "area": "Đà Lạt", "query": "DRAGON KING 1 DA LAT"}
        result = search_places(self.frame, query)
        self.assertIn(self.hotels[0]["place_id"], result.place_id.to_list())
        self.assertEqual(len(search_places(self.frame, {"query": "XYZ vắng mặt"})), 0)
        self.assertEqual(len(search_places(self.frame)), 1188)

    def test_verified_attraction_prices_and_hotel_price_groups(self):
        filters = {"kind": "attraction", "province": "Đà Nẵng", "price_min": 20000, "price_max": 50000}
        with self.assertRaises(TravelanaError):
            search_places(self.frame, filters, "price_asc")
        ordinary = next(p["price"]["conditions"] for p in self.attractions
                        if p.get("price") and p["price"]["conditions"].startswith("NQ 47/2026"))
        filters["price_group"] = ("attraction", "person/visit", ordinary)
        self.assertEqual(search_places(self.frame, filters, "price_asc").price_amount_vnd.tolist(),
                         [20000, 40000, 50000])
        hotels = self.frame[self.frame.kind.eq("hotel")]
        self.assertEqual(len(metric_groups(hotels, "price")), 2)
        self.assertEqual(hotels.price_amount_vnd.notna().sum(), 327)
        with self.assertRaises(TravelanaError):
            search_places(self.frame, {"kind": "hotel", "price_max": 0})
        starting = next(g for g in metric_groups(hotels, "price") if g[2].startswith("Vietnam Booking"))
        self.assertTrue(search_places(self.frame, {"kind": "hotel", "price_group": starting, "price_max": 0}).empty)
        result = search_places(self.frame, {"kind": "hotel", "price_group": starting,
                                           "price_min": 500000, "price_max": 1000000}, "price_asc")
        self.assertEqual(len(result), 50)
        self.assertTrue(result.price_amount_vnd.is_monotonic_increasing)
        fee = search_places(self.frame, {"kind": "attraction", "fee_status": "osm_marked_free"})
        self.assertTrue(len(fee) > 0 and fee.fee_status_source.notna().all())

    def test_search_by_area_province_coordinates_and_verified_price(self):
        place = next(p for p in self.attractions if p.get("price"))
        known = dict(place, place_id="known", name="Bảo tàng", area="Hải Châu", province="Đà Nẵng",
                     latitude=16.07, longitude=108.22)
        nearby = dict(known, place_id="nearby", name="Điểm khác", area=None, latitude=None, price=None)
        frame = search_frame([known, nearby])
        self.assertEqual(search_places(frame, {"query": "HAI CHAU"}).place_id.tolist(), ["known"])
        self.assertEqual(len(search_places(frame, {"query": "da nang"})), 2)
        for flag in ("has_coordinates", "has_price"):
            self.assertEqual(search_places(frame, {flag: True}).place_id.tolist(), ["known"])
        self.assertTrue(search_places(frame, {"kind": "hotel", "query": "da nang"}).empty)

    def test_hotel_ratings_must_match_platform_and_scale(self):
        item = self.hotels[0]
        rating = dict(item["rating"], source_name="Nền tảng A")
        rows = [dict(item, rating=rating), dict(item, place_id="other", rating=dict(rating, scale_max=20)),
                dict(item, place_id="missing", rating=None)]
        frame = search_frame(rows)
        with self.assertRaises(TravelanaError):
            search_places(frame, {"rating_source": "Nền tảng A"}, "rating_desc")
        result = search_places(frame, {"rating_group": ("Nền tảng A", 1, 10), "rating_min": 7}, "rating_desc")
        self.assertEqual(result.place_id.tolist(), [item["place_id"]])

    def test_incompatible_price_conditions_and_missing_are_separate(self):
        item = next(p for p in self.attractions if p.get("price"))
        price = item["price"]
        rows = [item, dict(item, place_id="child", price=dict(price, conditions="Trẻ em")),
                dict(item, place_id="invalid", price=dict(price, amount_vnd=0)),
                dict(item, place_id="wrong-unit", price=dict(price, unit="room/night"))]
        frame = search_frame(rows)
        self.assertEqual(len(metric_groups(frame, "price")), 2)
        self.assertEqual(frame.price_amount_vnd.notna().sum(), 2)
        with self.assertRaises(TravelanaError):
            search_places(frame, {}, "price_desc")
        group = ("attraction", "person/visit", "Trẻ em")
        self.assertEqual(search_places(frame, {"price_group": group}, "price_desc").place_id.tolist(), ["child"])

    def test_fee_without_provenance_and_missing_values(self):
        item = dict(self.attractions[0], fee_status="osm_marked_free", fee_status_source=None)
        frame = search_frame([item])
        self.assertEqual(frame.fee_status.tolist(), ["unknown"])
        with self.assertRaises(TravelanaError):
            search_places(frame, {"price_min": 100, "price_max": 50})
