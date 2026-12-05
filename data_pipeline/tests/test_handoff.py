import unittest,tempfile,json
from pathlib import Path
from src.sources import CONDITIONS
from pipeline import build, validate_place, sha, _seed_approval
from src.analytics import to_dataframe, calculate_statistics, filter_places, compare_places, map_points

class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.o=Path(cls.tmp.name);cls.report=build(cls.o)
        cls.h=json.loads((cls.o/'hotels.json').read_text(encoding='utf-8'));cls.a=json.loads((cls.o/'attractions.json').read_text(encoding='utf-8'));cls.df=to_dataframe(cls.h+cls.a)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def test_contract(self):
        self.assertEqual((len(self.h),len(self.a)),(560,628));self.assertEqual(self.df.place_id.nunique(),1188)
        self.assertTrue(all(validate_place(p) for p in self.h+self.a))
    def test_rejected_province(self):
        r=json.loads((self.o/'rejects.json').read_text(encoding='utf-8'));self.assertEqual(len(r),1);self.assertEqual(r[0]['original']['name'],'Hải Vân Quan');self.assertEqual(r[0]['reason'],'Missing province')
    def test_legal_fees(self):
        original = filter_places(self.df, {'kind':'attraction','price_conditions':CONDITIONS})
        self.assertEqual(sorted(original.price_amount_vnd.tolist()), [20000,40000,50000,60000])
        self.assertEqual(sum(p['price'] is not None for p in self.h), 327)
        s=calculate_statistics(self.df)['attraction_price'];self.assertEqual(s['valid'],37);self.assertEqual(s['missing'],591)
        self.assertEqual(calculate_statistics(original)['attraction_price']['mean'],42500)
    def test_quarantine(self):
        self.assertTrue((self.o/'review_only/hotel_price_matches_preview.csv').exists());self.assertTrue(all('price_reference' not in p for p in self.h+self.a))
        self.assertFalse(self.report['seed_ready']);self.assertFalse((self.o/'ready.json').exists())
    def test_stats(self):
        s=calculate_statistics(self.df);self.assertEqual(s['total'],1188);self.assertEqual(s['hotel_rating']['valid'],560);self.assertEqual(sum(g['n'] for g in s['hotel_rating']['groups']),560);self.assertTrue(s['hotel_price']['available']);self.assertIsNone(s['hotel_price']['mean'])
        self.assertEqual(sum(s['attraction_categories'].values()),628)
    def test_search(self):
        x=filter_places(self.df,{'query':'bao tang','kind':'attraction'});self.assertGreater(len(x),0);self.assertTrue(x.kind.eq('attraction').all())
        self.assertEqual(len(filter_places(self.df,{'query':'xyz-nonexistent-123'})),0)
    def test_price_filter(self):
        x=filter_places(self.df,{'kind':'attraction','price_conditions':CONDITIONS,'price_min':20000,'price_max':50000});self.assertEqual(sorted(x.price_amount_vnd.tolist()),[20000,40000,50000])
        with self.assertRaises(ValueError):filter_places(self.df,{'kind':'hotel','price_max':1000000})
    def test_rating_filter(self):
        with self.assertRaises(ValueError):filter_places(self.df,{'kind':'hotel','rating_min':8})
        x=filter_places(self.df,{'kind':'hotel','rating_source':'ViHoRec / ivivu','rating_min':8});self.assertTrue(x.rating_score.ge(8).all());self.assertGreater(len(x),0)
    def test_compare(self):
        a=self.df[self.df.price_amount_vnd.notna()].place_id.tolist();self.assertTrue(compare_places(self.df,a[:2])['price_comparable']);self.assertFalse(compare_places(self.df,a[:2])['rating_comparable'])
        with self.assertRaises(ValueError):compare_places(self.df,[self.h[0]['place_id'],self.a[0]['place_id']])
        with self.assertRaises(ValueError):compare_places(self.df,[a[0],a[0]])
    def test_map_empty(self):
        self.assertEqual(len(map_points(self.df)),1044);self.assertEqual(len(map_points(self.df[self.df.kind.eq('attraction')])),628);empty=to_dataframe([]);self.assertEqual(calculate_statistics(empty)['total'],0);self.assertEqual(len(map_points(empty)),0)
    def test_manifest(self):
        m=json.loads((self.o/'manifest.json').read_text(encoding='utf-8'));self.assertTrue(all(sha(self.o/n)==v for n,v in m['outputs'].items()));self.assertTrue(self.report['technical_ready'])
    def test_exact_seed_approval(self):
        root=Path(__file__).resolve().parents[1]
        path=root/'data/semantic_cleaning/rc4_seed_approval_archived.json'
        with self.assertRaises(ValueError):_seed_approval(path,self.o,True)
        with tempfile.TemporaryDirectory() as tmp:
            legacy=Path(tmp)/'legacy';build(legacy,semantic_cleaning=False)
            self.assertTrue(_seed_approval(path,legacy,True)['approved_for_seed'])
            with self.assertRaises(ValueError):_seed_approval(path,legacy,False)
            approval=json.loads(path.read_text(encoding='utf-8'));approval['dataset_sha256']['hotels.json']='0'*64
            bad=Path(tmp)/'bad.json';bad.write_text(json.dumps(approval),encoding='utf-8')
            with self.assertRaises(ValueError):_seed_approval(bad,legacy,True)
    def test_invalid(self):
        bad=dict(self.h[0],province=None)
        with self.assertRaises(ValueError):validate_place(bad)
        bad=dict(self.h[0],latitude=500,longitude=10)
        with self.assertRaises(ValueError):validate_place(bad)
if __name__=='__main__':unittest.main()
