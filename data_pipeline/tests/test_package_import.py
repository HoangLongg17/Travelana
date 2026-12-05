"""Check A can be imported by root-level B/C, even when B has its own src directory."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class PackageImportTests(unittest.TestCase):
    def test_root_package_import_and_preview(self):
        root = Path(__file__).resolve().parents[2]
        script = """
from pathlib import Path
from data_pipeline.src.validation import validate_fee_status, validate_price, validate_rating
from data_pipeline.src import analytics, validation, import_adapter, enrichment, enrichment_sources, export, permissions, price_audit, refresh
folder = Path('data_pipeline/handoff')
rows = import_adapter.read_import(folder / 'hotels.json') + import_adapter.read_import(folder / 'attractions.json')
plan = import_adapter.preview_import(rows)
assert len(plan.inserts) == 1188 and not plan.rejected and not plan.skipped
assert len(analytics.map_points(analytics.to_dataframe(rows))) == 1044
assert len(export.CREDITS) == 33
assert validate_fee_status(None, None) == ("unknown", None)
assert sum(validate_price(r.get("price"), r["place_id"], r["kind"], frozenset()) is not None for r in rows) == 364
assert sum(validate_rating(r.get("rating")) is not None for r in rows) == 560
"""
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', script], cwd=root, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
