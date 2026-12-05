"""RC5 price-only regression tests, without a network or Firebase connection."""
import csv, copy, json, tempfile, unittest
from pathlib import Path
from collections import Counter
from src.price_cleaning import normalize, load_policy, restore_original_prices, group, compact_prices
from src.analytics import calculate_statistics, to_dataframe
from src.sources import CONDITIONS
from verify_part_a import checks
from pipeline import build
ROOT=Path(__file__).resolve().parents[1]
class PriceCleaningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current=[p for n in ('hotels.json','attractions.json') for p in json.loads((ROOT/'handoff'/n).read_text(encoding='utf-8'))]
        cls.original,cls.audit=restore_original_prices(cls.current)
        cls.policy=load_policy()
    def test_only_price_condition_changes(self):
        new,audit,_=normalize(self.original,self.policy)
        self.assertEqual(new,self.current);self.assertEqual(len(audit),360)
        for a,b in zip(self.original,new):
            self.assertEqual({k:v for k,v in a.items() if k!='price'},{k:v for k,v in b.items() if k!='price'})
            if a['price'] is None:self.assertIsNone(b['price'])
            else:self.assertEqual({k:v for k,v in a['price'].items() if k!='conditions'},{k:v for k,v in b['price'].items() if k!='conditions'})
    def test_exact_group_membership_and_legal_prices(self):
        rules={(x['kind'],x['unit'],x['original']):x['compact'] for x in self.policy['rules']}
        old=Counter((k,u,rules[k,u,c]) for k,u,c in [group(r) for r in self.original if r['price']])
        self.assertEqual(old,Counter(group(r) for r in self.current if r['price']));self.assertEqual(len(old),30)
        self.assertEqual([p for p in self.original if p['price'] and p['price']['conditions']==CONDITIONS],[p for p in self.current if p['price'] and p['price']['conditions']==CONDITIONS])
        self.assertEqual(sum(p['price'] is not None for p in self.current),364)
    def test_reject_stale_amount(self):
        rows=copy.deepcopy(self.original);next(p for p in rows if p['price'])['price']['amount_vnd']+=1
        with self.assertRaises(ValueError):normalize(rows,self.policy)
    def test_reject_rule_collision(self):
        policy=copy.deepcopy(self.policy);policy['rules'][2]['compact']=policy['rules'][1]['compact']
        with self.assertRaises(ValueError):normalize(self.original,policy)
    def test_manual_override_protected(self):
        rows=copy.deepcopy(self.original);pid=self.audit[0]['place_id'];next(p for p in rows if p['place_id']==pid)['manual_override']=True
        with self.assertRaises(ValueError):normalize(rows,self.policy)
    def test_reject_unknown_compact_label(self):
        rows=copy.deepcopy(self.current);next(p for p in rows if p['price'])['price']['conditions']='unknown'
        with self.assertRaises(ValueError):restore_original_prices(rows)
    def test_exact_audit_and_verifier(self):
        with (ROOT/'handoff/review_only/price_conditions_before_after.csv').open(encoding='utf-8-sig',newline='') as f:actual=list(csv.DictReader(f))
        self.assertEqual(actual,[{k:str(v) for k,v in row.items()} for row in self.audit])
        results=checks(ROOT/'handoff');self.assertEqual(len(results),229);self.assertTrue(all(r[-1]=='Đạt' for r in results))
    def test_pipeline_reproduces_price_dataset_and_denies_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'handoff';report=build(out)
            self.assertFalse(report['seed_ready']);self.assertFalse(report['cloud_write_authorized'])
            for n in ('hotels.json','attractions.json','statistics.json','places_import.csv','manifest.json'):
                self.assertEqual((out/n).read_bytes(),(ROOT/'handoff'/n).read_bytes(),n)
            with self.assertRaises(ValueError):build(Path(tmp)/'approved',ROOT/'config/seed_approval.json')
