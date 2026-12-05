"""Offline RC5 price normalization. Original source observations retained; no new permissions."""
import csv, hashlib, json
from collections import Counter, defaultdict
from pathlib import Path
from .analytics import to_dataframe, calculate_statistics
from .validation import validate_place
POLICY = Path(__file__).resolve().parents[1]/'data/price_cleaning/price_rules.json'

def require(ok,msg):
    if not ok: raise ValueError(msg)
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def write(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8',newline='\n')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def fingerprint(rows):
    payload=sorted([(r['place_id'],r['kind'],r['price']) for r in rows],key=lambda t:t[0])
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def group(r):
    q=r['price'];return (r['kind'],q['unit'],q['conditions']) if q is not None else None

def normalize(rows,policy):
    require(len(rows)==len({r['place_id'] for r in rows})==1188,'Unexpected or duplicate place IDs')
    require(Counter(r['kind'] for r in rows)=={'hotel':560,'attraction':628},'Unexpected kind counts')
    require(fingerprint(rows)==policy['baseline_price_sha256'],'Price data has changed; re-review before applying rules')
    rules={(r['kind'],r['unit'],r['original']):r['compact'] for r in policy['rules']}
    expected={(r['kind'],r['unit'],r['original']):r['count'] for r in policy['rules']}
    require(len(rules)==len(policy['rules'])==30,'Unexpected or duplicated rules')
    require(len({(k,u,v) for (k,u,_),v in rules.items()})==len(rules),'Group collision: different original price groups cannot merge')
    require(Counter(group(r) for r in rows if r['price'] is not None)==expected,'Rule coverage mismatch')
    new=[]; audit=[]; pairs=defaultdict(set)
    for r in rows:
        p=dict(r);q=r['price']
        if q is not None:
            key=group(r);label=rules[key]
            require(isinstance(label,str) and label.strip()==label and label and len(label)<=len(q['conditions']),'Invalid compact label')
            require(q['amount_vnd']>0,'Zero/negative price requires separate approval review')
            if label!=q['conditions']:
                require(r.get('manual_override') is False,'Manual override must not be changed')
                p['price']=dict(q,conditions=label)
                audit.append({'place_id':r['place_id'],'external_id':r['external_id'],'name':r['name'],'kind':r['kind'],'amount_vnd':q['amount_vnd'],'unit':q['unit'],'original_conditions':q['conditions'],'compact_conditions':label,'observed_at':q['observed_at'],'source_url':q['source_url']})
            pairs[key].add(group(p))
        new.append(p)
    require(len(audit)==360 and all(len(v)==1 for v in pairs.values()),'Unexpected transformation counts')
    require(len({next(iter(v)) for v in pairs.values()})==len(pairs)==30,'Group membership changed')
    return new,audit,rules

def load_policy():
    return read(POLICY)


def restore_original_prices(rows):
    policy = load_policy()
    inverse = {(r['kind'], r['unit'], r['compact']): r['original'] for r in policy['rules']}
    require(len(inverse)==30, 'Ambiguous reverse mapping')
    restored = []
    for r in rows:
        q=r['price']
        if q is None:
            restored.append(dict(r)); continue
        key=group(r)
        require(key in inverse, 'Unexpected normalized condition')
        restored.append(dict(r,price=dict(q,conditions=inverse[key])))
    expected, audit, _ = normalize(restored,policy)
    require(expected==rows, 'Price normalization not reversible')
    return restored,audit


def compact_prices(rows,out):
    new,audit,rules=normalize(rows,load_policy())
    require(all(validate_place(r)==r for r in new),'Schema validation failed')
    def group_stats(s):
        return {(kind,g['price_unit'],g['price_conditions']):{k:v for k,v in g.items() if k not in ('price_unit','price_conditions')} for kind in ('hotel','attraction') for g in s[kind+'_price']['groups']}
    oldstats=calculate_statistics(to_dataframe(rows));stats=calculate_statistics(to_dataframe(new))
    require({(k,u,rules[(k,u,c)]):v for (k,u,c),v in group_stats(oldstats).items()}==group_stats(stats),'Group price statistics changed')
    require({k:v for k,v in oldstats.items() if k not in ('hotel_price','attraction_price')}=={k:v for k,v in stats.items() if k not in ('hotel_price','attraction_price')},'Other statistics changed')
    require(restore_original_prices(new)[0]==rows,'Source values not recoverable')
    out.mkdir(parents=True,exist_ok=True)
    with (out/'price_conditions_before_after.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(audit[0]),lineterminator='\n');w.writeheader();w.writerows(audit)
    return new,{'changed_records':len(audit),'priced_records':364,'missing_price':824,'groups_before':30,'groups_after':30,'groups_merged':0,'legal_records_unchanged':4,'same_amounts_units_sources_dates':True,'same_group_statistics':True,'max_length_of_changed_labels':max(len(r['compact_conditions']) for r in audit),'rule_sha256':sha(POLICY),'original_terms':'review_only/price_conditions_before_after.csv','source_audits':'Original observations retained','status':'local_review_not_seed_approved'}
