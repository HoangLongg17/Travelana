import unittest
from pathlib import Path
from analysis_report import build_report


class AnalysisReportTests(unittest.TestCase):
    def test_report_matches_snapshot(self):
        report = build_report()
        self.assertIn('326', report)
        self.assertIn('2.674.653', report)
        self.assertIn('16.192', report)
        self.assertIn('50 bản ghi', report)
        self.assertIn('3 bản ghi', report)
        self.assertIn('price_comparable=True', report)
        self.assertEqual(report, (Path(__file__).resolve().parents[1]/'docs/phan_tich_RC5.md').read_text(encoding='utf-8'))
