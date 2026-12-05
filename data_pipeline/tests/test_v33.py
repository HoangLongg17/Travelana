import csv
import json
import unittest
from pathlib import Path
from src.analytics import to_dataframe
from src.enrichment import read_changes
from src.enrichment_sources import registry, field_source
from src.export import export_filtered_csv
from src.price_audit import price_observation_audit

ROOT = Path(__file__).resolve().parents[1]


class V33Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = sum((json.loads((ROOT/'handoff'/f'{kind}.json').read_text(encoding='utf-8')) for kind in ('hotels','attractions')), [])
        cls.index = {p['place_id']:p for p in cls.records}
        cls.changes = read_changes()
        cls.sample = next(p for p in cls.records if p['kind']=='hotel' and p['price'] and 'vietnambooking.com' in p['price']['source_url'] and 'address' in cls.changes[p['place_id']]['fields'])

    def test_registry_covers_all_selected_fields_and_urls(self):
        for pid, row in self.changes.items():
            for field, url in row['sources'].items():
                self.assertIn(field_source(pid, field, url), registry())
        sources = json.loads((ROOT/'handoff/data_sources.json').read_text(encoding='utf-8'))
        self.assertEqual(set(registry()) | {'vihorec','osm','dn_47_2026'}, {s['source_id'] for s in sources})

    def test_approved_price_and_address_export(self):
        p = self.sample
        price_sid = field_source(p['place_id'], 'price', p['price']['source_url'])
        address_sid = field_source(p['place_id'], 'address', self.changes[p['place_id']]['sources']['address'])
        data = export_filtered_csv(to_dataframe([p]), [p], approved_sources={'vihorec',price_sid,address_sid})
        row = next(csv.DictReader(data.decode('utf-8-sig').splitlines()))
        self.assertEqual(int(row['price_amount_vnd']),p['price']['amount_vnd'])
        self.assertEqual(row['address'],p['address'])
        self.assertIn('Vietnam Booking',row['attribution'])

    def test_other_property_and_unknown_url_fail_even_if_domain_approved(self):
        p = self.sample
        sid = field_source(p['place_id'],'price',p['price']['source_url'])
        other = next(x for x in self.records if x['kind']=='hotel' and x['price'] and 'vietnambooking.com' in x['price']['source_url'] and x['price']['source_url']!=p['price']['source_url'])
        for url in (other['price']['source_url'],'https://www.vietnambooking.com/unknown.html'):
            bad = dict(p,price=dict(p['price'],source_url=url))
            with self.assertRaises(PermissionError):
                export_filtered_csv(to_dataframe([bad]),[bad],approved_sources={'vihorec',sid})

    def test_all_selected_prices_export_with_explicit_test_permissions(self):
        # Simulated approvals only, do not change config.
        priced = [p for p in self.records if p['price']]
        raw = export_filtered_csv(to_dataframe(priced),priced,approved_sources=set(registry())|{'vihorec','osm','dn_47_2026'})
        rows = list(csv.DictReader(raw.decode('utf-8-sig').splitlines()))
        self.assertEqual(len(rows),364)
        self.assertEqual([int(r['price_amount_vnd']) for r in rows],[p['price']['amount_vnd'] for p in priced])

    def test_sensitivity_only_preserves_all_original_records(self):
        before = json.dumps(self.records, sort_keys=True)
        audit = price_observation_audit(self.records)
        self.assertEqual(audit['hotel_price']['valid'],319)
        self.assertEqual(audit['hotel_price']['repeated_observations_excluded'],8)
        self.assertEqual(audit['hotel_price']['missing'],233)
        self.assertEqual(audit['attraction_price']['valid'],35)
        self.assertEqual(audit['attraction_price']['repeated_observations_excluded'],2)
        self.assertEqual(len(audit['groups']),10)
        self.assertEqual(json.dumps(self.records, sort_keys=True),before)

    def test_filtered_subset_never_drops_lone_member(self):
        audit = price_observation_audit(self.records)
        group = next(g for g in audit['groups'] if g['reason']=='suspected_hotel_alias')
        only = self.index[group['excluded_from_sensitivity_price_only'][0]]
        self.assertEqual(price_observation_audit([only])['hotel_price']['valid'],1)
        self.assertEqual(price_observation_audit([only])['groups'],[])
