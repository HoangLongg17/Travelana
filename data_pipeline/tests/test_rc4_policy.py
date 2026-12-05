"""Regression checks for the source policy merged in PR #4 (no network)."""
import csv
import io
import json
import unittest
from pathlib import Path
from src.analytics import to_dataframe
from src.export import export_filtered_csv
from src.permissions import load_permissions
from src.enrichment import read_changes

ROOT = Path(__file__).resolve().parents[1]


class RC4PolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = [r for name in ('hotels', 'attractions') for r in json.loads((ROOT/'handoff'/f'{name}.json').read_text(encoding='utf-8'))]
        cls.policy = load_permissions(ROOT/'config/source_permissions.json')

    def test_existing_policy_exactly_preserved(self):
        self.assertEqual(self.policy, {'public_csv': frozenset({'osm', 'vihorec', 'dn_47_2026'}), 'api_refresh': frozenset()})

    def test_full_dataset_exports_only_eligible_subset_and_redacts_unapproved_fields(self):
        approved = self.policy['public_csv']
        eligible, blocked = [], []
        frame = to_dataframe(self.rows)
        for p in self.rows:
            try:
                export_filtered_csv(frame.loc[frame.place_id.eq(p['place_id'])], [p], approved_sources=approved)
            except PermissionError:
                blocked.append(p)
            else:
                eligible.append(p)
        self.assertEqual((len(eligible), len(blocked)), (828, 360))
        raw = export_filtered_csv(to_dataframe(eligible), eligible, approved_sources=approved)
        results = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        self.assertEqual(len(results), len(eligible))
        changes = read_changes()
        for row, place in zip(results, eligible):
            for key in ('address', 'area'):
                if key in changes.get(place['place_id'], {}).get('sources', {}):
                    self.assertEqual(row[key], '')
        with self.assertRaises(PermissionError):
            export_filtered_csv(to_dataframe(self.rows), self.rows, approved_sources=approved)

    def test_single_old_price_exports_with_attribution(self):
        item = next(p for p in self.rows if p['price'] and p['price']['conditions'].startswith('NQ 47/2026'))
        raw = export_filtered_csv(to_dataframe([item]), [item], approved_sources=self.policy['public_csv'])
        row = next(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        self.assertEqual(int(row['price_amount_vnd']), item['price']['amount_vnd'])
        self.assertIn('NQ 47/2026', row['attribution'])
