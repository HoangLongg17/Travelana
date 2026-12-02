import tempfile, unittest, json
from pathlib import Path
import pandas as pd
from preview_pipeline import build, sha
class SnapshotTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory();cls.o=Path(cls.tmp.name);cls.r=build(cls.o);cls.h=json.loads((cls.o/'hotels.json').read_text(encoding='utf-8'));cls.a=json.loads((cls.o/'attractions.json').read_text(encoding='utf-8'));cls.df=pd.read_csv(cls.o/'places.csv');cls.rt=pd.read_csv(cls.o/'hotel_ratings_by_platform.csv')
 @classmethod
 def tearDownClass(cls):cls.tmp.cleanup()
 def test_counts(self):self.assertEqual((len(self.h),len(self.a)),(560,629))
 def test_ids(self):self.assertEqual(self.df.place_id.nunique(),1189)
 def test_reviews(self):self.assertEqual(self.rt.review_count.sum(),18267);self.assertEqual(self.rt.hotel_id.nunique(),560)
 def test_rating_platform(self):self.assertFalse(self.rt.duplicated(['hotel_id','platform']).any());self.assertTrue(self.rt.score.between(1,10).all());self.assertEqual(self.rt.groupby('platform').review_count.sum().to_dict(),{'booking':7595,'traveloka':6273,'ivivu':4399})
 def test_rating_optional(self):self.assertTrue(all(x['rating'] is None for x in self.a));self.assertFalse(self.r['analysis_preview_gates']['attraction_rating_required'])
 def test_coordinates(self):self.assertTrue(all(x['latitude'] is not None and x['longitude'] is not None for x in self.a));self.assertTrue(all(x['latitude'] is None for x in self.h))
 def test_hotel_price_reference(self):self.assertEqual(sum(bool(x['price_reference']) for x in self.h),40);self.assertTrue(all(x['price_reference']['unit']=='unknown' for x in self.h if x['price_reference']))
 def test_attraction_price_reference(self):self.assertEqual(sum(bool(x['price_reference']) for x in self.a),44)
 def test_missing_not_zero(self):self.assertTrue(self.df.price_amount_vnd.isna().all());self.assertEqual(self.df.reference_amount_vnd.notna().sum(),44);self.assertEqual(self.df.reference_amount_vnd.eq(0).sum(),19)
 def test_fee_status(self):self.assertEqual(self.r['groups']['attraction']['fee_status_counts'],{'unknown':592,'osm_marked_paid':23,'osm_marked_free':14})
 def test_price_comparison(self):s=pd.read_csv(self.o/'museum_fee_preview_summary.csv').iloc[0];self.assertEqual((s['count'],s['min_vnd'],s['max_vnd'],s['mean_vnd']),(4,20000,60000,42500))
 def test_scope(self):self.assertFalse(self.r['osm_collection']['complete']);self.assertTrue(self.r['local_analysis_preview_ready'])
 def test_seed_blocked(self):self.assertFalse(self.r['seed_ready']);self.assertFalse((self.o/'ready.json').exists())
 def test_manifest(self):m=json.loads((self.o/'manifest.json').read_text(encoding='utf-8'));self.assertTrue(all(sha(self.o/n)==v for n,v in m['outputs'].items()))
if __name__=='__main__':unittest.main()
