import json, unittest, tempfile
from pathlib import Path
from src.semantic_cleaning import apply_names,clean_names,read_policy,read_review,digest,BASE_HASH,HOTEL_HASH
from src.analytics import to_dataframe,calculate_statistics,filter_places
from src.import_adapter import preview_import,read_import
from pipeline import build
from src.price_cleaning import restore_original_prices
ROOT=Path(__file__).resolve().parents[1]
class SemanticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h=json.loads((ROOT/'handoff/hotels.json').read_text(encoding='utf-8'))
        cls.a=json.loads((ROOT/'handoff/attractions.json').read_text(encoding='utf-8'))
        source,_=restore_original_prices(cls.h+cls.a)
        cls.h=[p for p in source if p['kind']=='hotel']; cls.a=[p for p in source if p['kind']=='attraction']
        cls.changes=read_policy()['changes']; cls.oldnames={c['place_id']:c['old_name'] for c in cls.changes}
        cls.old=[dict(p,name=cls.oldnames[p['place_id']]) if p['place_id'] in cls.oldnames else dict(p) for p in cls.a]
    def test_exact_baseline_and_reproducible_names(self):
        self.assertEqual(digest(self.old),BASE_HASH);self.assertEqual(digest(self.h),HOTEL_HASH)
        new,report=clean_names(self.h+self.old);self.assertEqual(new,self.h+self.a);self.assertEqual(report['renamed'],49)
    def test_only_name_changes(self):
        self.assertEqual(len(self.a),628);self.assertEqual(len(self.h),560)
        self.assertEqual(sum(a['name']!=b['name'] for a,b in zip(self.old,self.a)),49)
        self.assertTrue(all({k:v for k,v in a.items() if k!='name'}=={k:v for k,v in b.items() if k!='name'} for a,b in zip(self.old,self.a)))
    def test_identity_mismatch_fails(self):
        c=self.changes[0]
        for field,value in [('old_name','wrong'),('external_id','wrong'),('source_url','wrong'),('place_id','wrong')]:
            with self.subTest(field=field), self.assertRaises(ValueError):apply_names(self.old,[dict(c,**{field:value})])
    def test_manual_override_protected(self):
        c=self.changes[0];old=[dict(p,manual_override=True) if p['place_id']==c['place_id'] else p for p in self.old]
        with self.assertRaises(ValueError):apply_names(old,[c])
    def test_duplicate_change_fails(self):
        with self.assertRaises(ValueError):apply_names(self.old,[self.changes[0]]*2)
    def test_flags_and_sensitivity(self):
        r=read_review();self.assertEqual(len(r),628);self.assertEqual(sum(x['rc5_review_required']=='yes' for x in r),292)
        excluded={x['place_id'] for x in r if x['sensitivity_exclude']=='yes'};self.assertEqual(len(excluded),159)
        self.assertEqual(len([p for p in self.h+self.a if p['place_id'] not in excluded]),1029)
        self.assertTrue(any(p['name']=='0 km' for p in self.a))
        self.assertTrue(any(p['name']=='7 wonders' for p in self.a))
    def test_search_both_names(self):
        df=to_dataframe(self.a)
        for name in ('Ngu Ho','5 lakes'):
            self.assertIn('Ngũ Hồ (5 lakes)',filter_places(df,{'query':name}).name.tolist())
    def test_statistics_and_import(self):
        self.assertEqual(calculate_statistics(to_dataframe(self.h+self.old)),calculate_statistics(to_dataframe(self.h+self.a)))
        p=preview_import(read_import(ROOT/'handoff/places_import.csv'));self.assertEqual(len(p.inserts),1188);self.assertFalse(p.rejected);self.assertFalse(p.skipped)
    def test_old_approval_rejected(self):
        with tempfile.TemporaryDirectory() as t, self.assertRaises(ValueError):
            build(Path(t)/'out',ROOT/'data/semantic_cleaning/rc4_seed_approval_archived.json')
        report=json.loads((ROOT/'handoff/quality_report.json').read_text(encoding='utf-8'))
        self.assertTrue(report['seed_ready']);self.assertTrue(report['cloud_write_authorized'])
        self.assertEqual(report['seed_approval']['package_version'],'3.3-rc5-price')
