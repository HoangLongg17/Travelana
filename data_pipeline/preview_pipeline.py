"""VTA 3.0: reproducible local-development dataset, no network or Firestore writes."""
from pathlib import Path
import argparse, json, hashlib, math
from collections import Counter
import pandas as pd
from collector_v2_1 import hotel_etl, coord_valid
ROOT=Path(__file__).resolve().parent
DATA=ROOT/'data'
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def write(p,v): p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8',newline='\n')
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def csv(p): return pd.read_csv(p,keep_default_na=False,encoding='utf-8-sig')
def save_csv(p, rows): pd.DataFrame(rows).to_csv(p,index=False,encoding='utf-8-sig',lineterminator='\n')
def require(x,msg):
 if not x: raise ValueError(msg)
def build(out):
 s=DATA/'snapshot'; e=DATA/'enrichment'; i=DATA/'input'; m=read(s/'manifest.json')
 for name,digest in m['output_sha256'].items(): require(sha(s/name)==digest,'Snapshot hash mismatch: '+name)
 for name,digest in m['input_sha256'].items(): require(sha(i/name)==digest,'Input hash mismatch: '+name)
 h,ratings,hotel_audit=hotel_etl(i)
 old=read(s/'hotels.json'); require({x['place_id'] for x in h}=={x['place_id'] for x in old},'Hotel IDs changed')
 raw=read(s/'attractions.json'); byid={x['place_id']:x for x in raw}; suppressed=set()
 for g in read(e/'duplicate_audit.json'):
  if g['decision']=='group_in_preview_only':
   keep=g['display_representative_id']; require(keep in g['place_ids'],'Missing duplicate representative')
   for pid in g['place_ids']:
    require(pid in byid,'Unknown duplicate ID')
    if pid!=keep: suppressed.add(pid)
 a=[x for x in raw if x['place_id'] not in suppressed]
 places=h+a; ids={x['place_id']:x for x in places};require(len(ids)==len(places),'Duplicate place_id')
 hp=csv(e/'hotel_price_matches_preview.csv'); ap=csv(e/'attraction_prices_consolidated_preview.csv')
 def check_links(df,kind):
  require(df.place_id.is_unique,'Duplicate reference IDs')
  for row in df.to_dict('records'):
   require(row['place_id'] in ids and ids[row['place_id']]['kind']==kind,'Reference kind or ID mismatch')
   require(str(row['source_url']).startswith('https://'),'Missing reference source')
 check_links(hp,'hotel');check_links(ap,'attraction')
 for row in hp.to_dict('records'):
  require(0<=row['published_min_vnd']<=row['published_max_vnd'],'Invalid published range')
  require(row['hotel_id']==ids[row['place_id']]['external_id'],'Hotel external ID mismatch')
 for row in ap.to_dict('records'):
  require(row['amount_vnd']>=0 and row['external_id']==ids[row['place_id']]['external_id'],'Invalid attraction amount or external ID')
 hlinks={x['place_id']:x for x in hp.to_dict('records')}; alinks={x['place_id']:x for x in ap.to_dict('records')}
 flat=[]
 for x in places:
  pid=x['place_id']; kind=x['kind']; prior=x.get('price'); x['price']=None # no approved prices in this snapshot
  x['price_reference']=None; x['fee_status']=None; x['fee_status_source']=None
  if kind=='hotel' and pid in hlinks:
   r=hlinks[pid]; x['price_reference']={'raw':r['price_raw'],'min_candidate_vnd':int(r['published_min_vnd']),'max_candidate_vnd':int(r['published_max_vnd']),'currency_assumption':r['currency_assumption'],'unit':'unknown','kind':'published_range','source_url':r['source_url'],'observed_date':r['observation_date'],'status':'unverified_reference_only','address_candidate':r['address']}
  elif kind=='attraction':
   fee=x.get('osm_fee'); conditional=any(x.get(k) for k in ['osm_charge_conditional','osm_fee_conditional']);charge=x.get('osm_charge')
   x['fee_status']='unknown'
   if not conditional and fee=='no' and not charge:x['fee_status']='osm_marked_free'
   elif not conditional and fee=='yes':x['fee_status']='osm_marked_paid'
   if x['fee_status']!='unknown':x['fee_status_source']=x['source_url']
   if pid in alinks:
    r=alinks[pid]; x['price_reference']={'amount_vnd':int(r['amount_vnd']),'kind':r['price_kind'],'unit':r['unit'],'conditions':r['conditions'],'effective_from':r['effective_from'] or None,'observed_date':r['observed_date'],'source_url':r['source_url'],'status':'unverified_reference_only','identity_status':r['identity_status']}
    if prior and prior.get('price_kind')=='published_admission_fee':x['price_reference']['status']='identity_reviewed_reference_rights_pending'
  x['data_status']='local_development_preview'; r=x.get('rating') or {}; pr=x['price_reference'] or {}
  flat.append({k:x.get(k) for k in ['place_id','name','kind','province','area','category','address','latitude','longitude','source_url','fee_status','fee_status_source']}|{'rating_score':r.get('score'),'rating_platform':r.get('platform'),'review_count':r.get('review_count'),'rating_period':r.get('period'),'price_amount_vnd':None,'reference_amount_vnd':pr.get('amount_vnd'),'reference_min_candidate_vnd':pr.get('min_candidate_vnd'),'reference_max_candidate_vnd':pr.get('max_candidate_vnd'),'reference_raw':pr.get('raw'),'reference_kind':pr.get('kind'),'reference_unit':pr.get('unit'),'reference_status':pr.get('status'),'reference_source_url':pr.get('source_url'),'reference_conditions':pr.get('conditions'),'reference_currency_assumption':pr.get('currency_assumption')})
  if kind=='attraction': require(x.get('rating') is None,'Unexpected attraction rating'); require(coord_valid(x['latitude'],x['longitude']),'Invalid OSM coordinates')
 out.mkdir(parents=True,exist_ok=True); require(not (out/'ready.json').exists(),'Remove stale ready.json or choose new output directory')
 write(out/'hotels.json',h);write(out/'attractions.json',a);save_csv(out/'places.csv',flat)
 df=pd.DataFrame(flat); r=pd.DataFrame(ratings).merge(pd.DataFrame(h)[['external_id','place_id','province','area']],left_on='hotel_id',right_on='external_id',validate='many_to_one');r.to_csv(out/'hotel_ratings_by_platform.csv',index=False,encoding='utf-8-sig',lineterminator='\n')
 r['weighted_score']=r.score*r.review_count
 rs=r.groupby(['province','area','platform','scale_min','scale_max'],dropna=False).agg(hotels=('hotel_id','nunique'),review_count=('review_count','sum'),mean_hotel_score=('score','mean'),weighted_score_sum=('weighted_score','sum')).reset_index();rs['mean_review_score']=rs.weighted_score_sum/rs.review_count;rs.drop(columns='weighted_score_sum').to_csv(out/'hotel_rating_summary.csv',index=False,encoding='utf-8-sig',lineterminator='\n')
 df.groupby(['province','kind'],dropna=False).size().rename('records').reset_index().to_csv(out/'province_summary.csv',index=False,encoding='utf-8-sig',lineterminator='\n')
 ad=df[df.kind=='attraction'];ad.groupby(['province','category','fee_status'],dropna=False).size().rename('records').reset_index().to_csv(out/'attraction_summary.csv',index=False,encoding='utf-8-sig',lineterminator='\n')
 # No statistical mixing of room ranges of unknown units or unlike ticket types. These 4 fees share visitor scope and unit.
 four=ad[ad.reference_status=='identity_reviewed_reference_rights_pending'];require(len(four)==4,'Unexpected reviewed museum count')
 f=four.reference_amount_vnd.astype(float);save_csv(out/'museum_fee_preview_summary.csv',[{'scope':'4 reviewed Da Nang museum reference fees; rights pending','unit':'person/visit','count':len(f),'min_vnd':f.min(),'max_vnd':f.max(),'mean_vnd':f.mean()}])
 # Reference observations and all ancillary candidates kept separate for review.
 for name in ['hotel_price_matches_preview.csv','attraction_prices_consolidated_preview.csv','hotel_coordinate_candidates.csv','hanoi_historical_fee_candidates.csv','duplicate_audit.json']:(out/name).write_bytes((e/name).read_bytes())
 for name in ['hotel_declared_price_candidates.csv','attraction_fee_candidates.csv']:(out/name).write_bytes((s/name).read_bytes())
 sources=read(s/'data_sources.json')+[{'source_id':'tourism_portal_ranges','url':'https://csdl.vietnamtourism.gov.vn/cslt/','license':'review_required','notes':'40 candidate ranges, unknown unit/effective date, VND assumption.'},{'source_id':'additional_admission_references','license':'review_required','notes':'Per-row source URL, scope, observed date in attraction_prices_consolidated_preview.csv.'},{'source_id':'zenodo_coordinate_candidates','url':'https://zenodo.org/records/7967494','license':'review_required','notes':'19 candidates, 2 rejected; not promoted.'}];write(out/'data_sources.json',sources)
 gates={'hotel_ratings_at_least_30':sum(x.get('rating') is not None for x in h)>=30,'attractions_with_coordinates_at_least_30':sum(coord_valid(x['latitude'],x['longitude']) for x in a)>=30,'same_scope_museum_reference_fees_at_least_2':len(four)>=2,'attraction_rating_required':False}
 report={'version':'3.0','status':'local_development_preview_not_seed_ready','scope':'Selected Vietnamese destinations; not nationwide coverage','groups':{'hotel':{'count':len(h),'rated':sum(x.get('rating') is not None for x in h),'price_reference':len(hlinks),'approved_price':0,'coordinates':0},'attraction':{'count':len(a),'rated':0,'price_reference':len(alinks),'approved_price':0,'coordinates':len(a),'identity_reviewed_fee_reference':len(four),'fee_status_counts':dict(Counter(x['fee_status'] for x in a))}},'hotel_etl':hotel_audit,'osm_collection':read(s/'quality_report.json')['osm_collection'],'suppressed_display_records':len(suppressed),'analysis_preview_gates':gates,'local_analysis_preview_ready':all(v for k,v in gates.items() if k!='attraction_rating_required'),'seed_ready':False,'blockers':['Source rights and publication approval outstanding','All price observations remain reference-only; hotel unit/currency/effective dates unconfirmed','Schema compatibility with official SRS/KTHT not reviewed','No verified hotel coordinates; not required for attraction map','OSM real-world identity/category and duplicate checks incomplete'],'policy':'Compare hotel ratings on same platform; attraction comparison by category/location/fee reference. No attraction ratings required; no false zero for unknown fees.'}
 write(out/'quality_report.json',report);write(out/'manifest.json',{'version':'3.0','inputs':{str(p.relative_to(DATA)):sha(p) for p in sorted(DATA.rglob('*')) if p.is_file()},'outputs':{p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file() and p.name!='manifest.json'}})
 return report
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=ROOT/'output'); args=p.parse_args(); print(json.dumps(build(args.output),ensure_ascii=False,indent=2))
