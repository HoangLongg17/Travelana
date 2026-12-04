import csv
import io
import unittest
from unittest.mock import Mock, patch

from data_pipeline.src.sources import FEES
from src.services import PlaceService


def osm_row(osm_id, name, **extra):
    return dict(place_id="p-" + osm_id.replace("/", "-"), source_id="osm", external_id=osm_id,
                source_name="© OpenStreetMap contributors", source_url="https://www.openstreetmap.org/" + osm_id,
                name=name, kind="attraction", province="Huế", category="museum", **extra)


class CatalogExportTests(unittest.TestCase):
    def setUp(self):
        self.repo = Mock()
        self.service = PlaceService(self.repo, cache_ttl=0)

    def test_same_snapshot_honours_sort_filters_all_pages_and_public_columns(self):
        rows = [osm_row(f"node/{n+1}", "Bảo tàng " + str(n), latitude=16.4, longitude=107.6,
                        updated_by="private-uid") for n in range(7)]
        rows.append(osm_row("node/8", "=Bảo tàng", address="+Dữ liệu"))
        rows.append(osm_row("node/9", "Chùa"))
        self.repo.list_places.side_effect = [rows, []]
        with patch.object(self.service, "source_permissions", return_value={"public_csv": {"osm"}}):
            result, data, note = self.service.catalog_with_csv({"kind": "attraction", "query": "bao tang"}, "name_desc")
        self.repo.list_places.assert_called_once_with("attraction", None)
        self.assertIsNone(note)
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        exported = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
        self.assertEqual(len(exported), 8)
        self.assertEqual([r["name"] for r in exported], ["[Text] " + n if n.startswith("=") else n for n in result.name])
        self.assertEqual(next(r["address"] for r in exported if r["name"].startswith("[Text]")), "[Text] +Dữ liệu")
        self.assertTrue(all("OpenStreetMap" in r["attribution"] for r in exported))
        self.assertFalse({"place_id", "source_id", "external_id", "latitude", "longitude", "updated_by"} & exported[0].keys())
        self.assertNotIn(b"private-uid", data)

    def test_mixed_rights_block_whole_export_and_a_narrower_selection_succeeds(self):
        curated = next(iter(FEES))
        self.repo.list_places.return_value = [osm_row("node/3", "Cổng thành"), osm_row(curated, "Bảo tàng", address="Địa chỉ")]
        with patch.object(self.service, "source_permissions", return_value={"public_csv": {"osm"}}):
            all_rows, data, reason = self.service.catalog_with_csv()
            self.assertEqual(len(all_rows), 2)
            self.assertIsNone(data)
            self.assertIn("nguồn", reason)
            _, data, _ = self.service.catalog_with_csv({"query": "cổng"})
            self.assertIsNotNone(data)
        with patch.object(self.service, "source_permissions", return_value={"public_csv": set()}):
            self.assertIsNone(self.service.catalog_with_csv({"query": "cổng"})[1])

    def test_config_failure_and_empty_results_do_not_offer_a_file(self):
        self.repo.list_places.return_value = [osm_row("node/4", "Cổng")]
        with patch("src.services.load_permissions", side_effect=ValueError("secret path")):
            selected, data, reason = self.service.catalog_with_csv()
        self.assertEqual(len(selected), 1)
        self.assertIsNone(data)
        self.assertNotIn("secret", reason)
        empty, data, reason = self.service.catalog_with_csv({"query": "khác"})
        self.assertTrue(empty.empty)
        self.assertIsNone(data)
