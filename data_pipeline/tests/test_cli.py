import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import part_a
from src.sources import CONDITIONS
from src.permissions import load_permissions

ROOT = Path(__file__).resolve().parents[1]


class LocalEntryTests(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = part_a.main(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()

    def test_validate_source_permissions(self):
        policy = load_permissions(ROOT / 'config/source_permissions.json')
        self.assertEqual(policy['public_csv'], {'osm', 'vihorec', 'dn_47_2026'})
        self.assertEqual(policy['api_refresh'], set())
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'policy.json'
            for value in ({}, {'api_refresh': ['vihorec'], 'public_csv': []}, {'public_csv': 'osm', 'api_refresh': []}):
                f.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    load_permissions(f)

    def test_preview_csv_against_existing_json(self):
        path = ROOT / 'handoff'
        code, output, _ = self.run_cli('preview', path / 'places_import.csv', '--existing', path / 'hotels.json',
                                       path / 'attractions.json')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)['counts']['duplicate_count'], 1188)

    def test_filtered_stats_cli(self):
        code, output, _ = self.run_cli('stats', '--kind', 'attraction', '--province', 'Đà Nẵng', '--price-conditions', CONDITIONS, '--price-max', 50000)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)['total'], 3)

    def test_cli_denial_preserves_file_approved_policy_writes_filtered_csv(self):
        # Server-side config in an isolated directory exists only for this test.
        with tempfile.TemporaryDirectory() as d, patch.object(part_a, 'ROOT', Path(d)):
            root = Path(d)
            (root / 'config').mkdir()
            policy = root / 'config/source_permissions.json'
            target = root / 'result.csv'
            target.write_bytes(b'previous')
            args = ('export', '--handoff', ROOT / 'handoff', '--kind', 'attraction', '--province', 'Đà Nẵng',
                    '--price-conditions', CONDITIONS, '--price-max', '50000', '--output', target)
            policy.write_text(json.dumps({'public_csv': [], 'api_refresh': []}))
            self.assertEqual(self.run_cli(*args)[0], 1)
            self.assertEqual(target.read_bytes(), b'previous')
            policy.write_text(json.dumps({'public_csv': ['osm', 'dn_47_2026'], 'api_refresh': []}))
            self.assertEqual(self.run_cli(*args)[0], 0)
            with target.open(encoding='utf-8-sig', newline='') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(sorted(int(x['price_amount_vnd']) for x in rows), [20000, 40000, 50000])
