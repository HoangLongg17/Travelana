import csv
import json
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from src.analytics import filter_places, to_dataframe
from src.enrichment import fill_empty, read_changes
from src.semantic_cleaning import read_policy
from src.price_cleaning import restore_original_prices
from src.export import export_filtered_csv
from src.import_adapter import preview_import, read_import

HANDOFF = Path(__file__).resolve().parents[1] / 'handoff'


class EnrichmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = read_import(HANDOFF / 'hotels.json') + read_import(HANDOFF / 'attractions.json')
        cls.index = {row['place_id']: row for row in cls.rows}
        cls.source_index = {row["place_id"]:row for row in restore_original_prices(cls.rows)[0]}
        cls.changes = read_changes()
        cls.sample = next(x for x in cls.changes.values() if x['kind'] == 'hotel'
                          and {'price', 'latitude', 'address'} <= set(x['fields']))

    def test_fields_match_sources_and_preexisting_values_win(self):
        self.assertEqual(len(self.changes), 1101)
        names={c["place_id"]:c for c in read_policy()["changes"]}
        for pid, change in self.changes.items():
            final = self.source_index[pid]
            self.assertEqual(set(change['fields']), set(change['sources']))
            self.assertTrue(all(final[k] == value for k, value in change['fields'].items()))
            original=final
            if pid in names:
                self.assertEqual(final["name"], names[pid]["new_name"])
                original=dict(final,name=names[pid]["old_name"])
                with self.assertRaises(ValueError):fill_empty(final,change)
            self.assertEqual(fill_empty(original, change), original)
        existing = dict(self.index[self.sample['place_id']], address='Địa chỉ đã có', price=None)
        self.assertEqual(fill_empty(existing, self.sample)['address'], existing['address'])
        self.assertIsNone(existing['price'])

    def test_manual_and_mismatched_ids(self):
        old = dict(self.index[self.sample['place_id']], price=None, manual_override=True)
        self.assertEqual(fill_empty(old, self.sample), old)
        with self.assertRaises(ValueError):
            fill_empty(old, dict(self.sample, external_id='khac'))

    def test_reject_unpaired_coordinates(self):
        item = deepcopy(self.sample)
        del item['fields']['longitude']
        del item['sources']['longitude']
        with self.assertRaises(ValueError):
            fill_empty(self.index[item['place_id']], item)

    def test_missing_price_list_is_exact(self):
        with (HANDOFF / 'review_only/con_thieu_gia.csv').open(encoding='utf-8-sig', newline='') as f:
            gaps = list(csv.DictReader(f))
        self.assertEqual(len(gaps), 824)
        self.assertTrue(all(x['ly_do_thieu_gia'] for x in gaps))
        self.assertEqual({x['place_id'] for x in gaps}, {p['place_id'] for p in self.rows if p['price'] is None})

    def test_mixed_prices_require_a_condition(self):
        df = to_dataframe(self.rows)
        with self.assertRaises(ValueError):
            filter_places(df, dict(kind='attraction', province='Đà Nẵng', price_max=50000))
        selected = filter_places(df, dict(kind='hotel', price_conditions=self.index[self.sample['place_id']]['price']['conditions'],
                                          price_min=1))
        self.assertGreater(len(selected), 0)
        self.assertEqual(selected.price_conditions.nunique(), 1)

    def test_new_sources_are_not_authorized_by_original_source(self):
        place = self.index[self.sample['place_id']]
        with self.assertRaises(PermissionError):
            export_filtered_csv(to_dataframe([place]), [place], approved_sources={'vihorec'})
        no_price = dict(place, price=None)
        data = export_filtered_csv(to_dataframe([no_price]), [no_price], approved_sources={'vihorec'})
        row = next(csv.DictReader(data.decode('utf-8-sig').splitlines()))
        self.assertEqual(row['address'], '')

    def test_local_update_preview_requires_version_and_preserves_manual(self):
        new = self.index[self.sample['place_id']]
        before = dict(new, price=None)
        self.assertEqual(preview_import([new], [before]).counts['would_update'], 0)
        self.assertEqual(preview_import([new], [before], mode='update').skipped[0]['reason'], 'missing_version')
        before['updated_at'] = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.assertEqual(preview_import([new], [before], mode='update').counts['would_update'], 1)
        before['manual_override'] = True
        self.assertEqual(preview_import([new], [before], mode='update').counts['would_update'], 0)
