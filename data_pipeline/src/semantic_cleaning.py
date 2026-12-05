"""Deterministic offline normalization; no deletion, merging or Firebase calls."""
import csv
import hashlib
import json
from pathlib import Path
from .validation import validate_place
from .analytics import calculate_statistics, to_dataframe

ROOT=Path(__file__).resolve().parents[1]/'data/semantic_cleaning'
BASE_HASH='d46dfed407dc9d8e56e317be825779334708fbe0e49533ede0508a914ab622ff'
HOTEL_HASH='36552f512482fd9f2daae61a206beb17af7f784c5ef68dca81e35586aa40c640'

def require(ok,message):
    if not ok: raise ValueError(message)

def digest(rows):
    return hashlib.sha256(json.dumps(rows,ensure_ascii=False,indent=2,allow_nan=False).encode('utf-8')).hexdigest()

def read_policy():
    return json.loads((ROOT/'name_changes.json').read_text(encoding='utf-8'))

def read_review():
    with (ROOT/'review_628.csv').open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

def apply_names(records,changes):
    indexed={p['place_id']:p for p in records}
    require(len(indexed)==len(records),'Duplicate record ID')
    mapping={}
    for c in changes:
        pid=c['place_id'];p=indexed.get(pid)
        require(pid not in mapping and p is not None,'Unknown or duplicate change ID')
        require(p['kind']=='attraction' and p['source_id']=='osm' and p['external_id']==c['external_id'] and p['source_url']==c['source_url'] and p['name']==c['old_name'] and p.get('manual_override') is False,'Identity, original name or manual override mismatch')
        name=c['new_name'];require(isinstance(name,str) and name.strip()==name and bool(name) and name!=p['name'],'Invalid normalized name')
        mapping[pid]=name
    output=[dict(p,name=mapping[p['place_id']]) if p['place_id'] in mapping else dict(p) for p in records]
    require(all(validate_place(p)==p for p in output),'Schema validation failed')
    return output

def clean_names(records):
    policy=read_policy();a=[p for p in records if p['kind']=='attraction'];h=[p for p in records if p['kind']=='hotel']
    require(policy['status']=='local_rc5_name_normalization_not_seed_approved' and policy['baseline_sha256']==BASE_HASH and digest(a)==BASE_HASH and digest(h)==HOTEL_HASH,'RC4 baseline mismatch; re-review before normalization')
    output=apply_names(records,policy['changes'])
    require(calculate_statistics(to_dataframe(records))==calculate_statistics(to_dataframe(output)),'Unexpected change in statistics')
    review=read_review();by={r['place_id']:r for r in review}
    require(len(by)==len(review)==len(a)==628 and set(by)=={p['place_id'] for p in a},'Review ID coverage mismatch')
    require(all(by[p['place_id']]['name_original']==p['name'] for p in a),'Review original name mismatch')
    require(all(by[p['place_id']]['rc5_name']==p['name'] for p in output if p['kind']=='attraction'),'Review final name mismatch')
    return output,{'reviewed':len(review),'renamed':len(policy['changes']),'review_pending':sum(r['rc5_review_required']=='yes' for r in review),'deleted':0,'inserted':0,'hypothetical_exclusions':sum(r['sensitivity_exclude']=='yes' for r in review),'scope':'Name normalization only, no identity verification or automatic quarantine; reference scenario is not application data.'}

def write_review(records,out):
    out.mkdir(exist_ok=True,parents=True);review=read_review()
    for name,rows in [('semantic_review_628.csv',review),('semantic_name_changes.csv',[r for r in review if r['rc5_action']=='NORMALIZE_NAME']),('semantic_pending.csv',[r for r in review if r['rc5_review_required']=='yes'])]:
        with (out/name).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(review[0]),lineterminator='\n');w.writeheader();w.writerows(rows)
    excluded={r['place_id'] for r in review if r['sensitivity_exclude']=='yes'}
    scenario=[p for p in records if p['place_id'] not in excluded]
    (out/'semantic_sensitivity.json').write_text(json.dumps({'status':'hypothetical_only_not_importable','excluded_count':len(excluded),'official':calculate_statistics(to_dataframe(records)),'scenario':calculate_statistics(to_dataframe(scenario))},ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8',newline='\n')
