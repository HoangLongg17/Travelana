"""Vietnam Travel Analytics v2.1 — offline reproducible ETL and opt-in OSM API."""
from __future__ import annotations
import argparse, hashlib, json, math, re, time, unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

ROOT=Path(__file__).resolve().parent
INPUT=ROOT/'data'/'input'
OSM='https://overpass-api.de/api/interpreter'
VIHOREC='https://huggingface.co/datasets/MinhDS/ViHoRec'
ADMIN='https://baochinhphu.vn/nghi-quyet-cua-quoc-hoi-ve-sap-xep-don-vi-hanh-chinh-cap-tinh-102250612191145158.htm'
LOC={'Đà Lạt':'Lâm Đồng','Nha Trang':'Khánh Hòa','Đà Nẵng':'Đà Nẵng','Vũng Tàu':'Thành phố Hồ Chí Minh','Phan Thiết':'Lâm Đồng','Phú Quốc':'An Giang','Hội An':'Đà Nẵng','Huế':'Huế','Quy Nhơn':'Gia Lai'}
CATEGORIES='attraction|museum|gallery|zoo|theme_park|viewpoint|aquarium'
PROVINCES='Hà Nội|Huế|Hải Phòng|Đà Nẵng|Thành phố Hồ Chí Minh|Cần Thơ|Tuyên Quang|Lào Cai|Thái Nguyên|Phú Thọ|Bắc Ninh|Hưng Yên|Ninh Bình|Quảng Trị|Quảng Ngãi|Gia Lai|Khánh Hòa|Lâm Đồng|Đắk Lắk|Đồng Nai|Tây Ninh|Vĩnh Long|Đồng Tháp|Cà Mau|An Giang|Cao Bằng|Điện Biên|Hà Tĩnh|Lai Châu|Lạng Sơn|Nghệ An|Quảng Ninh|Thanh Hóa|Sơn La'.split('|')
SOURCES=[{'source_id':'vihorec','url':VIHOREC,'license':'CC BY-NC 4.0 (publisher declaration; upstream rights to review)','notes':'Historical review events 2011–2023; platform-specific; no user identifiers; not a current score.'},{'source_id':'osm','url':'https://www.openstreetmap.org/copyright','license':'ODbL 1.0','notes':'© OpenStreetMap contributors; assess attribution and share-alike before distribution.'},{'source_id':'danang_fees','url':'https://cttdt.danangportal.gov.vn/','license':'review_required','notes':'Published fee facts; verify tariff conditions and reuse rights before deployment.'},{'source_id':'danang_declared_rates','url':'https://kekhaigia.danang.gov.vn/','license':'review_required','notes':'Declared room prices; not booking quotes; tariff applicability not verified.'}]

def now(): return datetime.now(timezone.utc).isoformat()
def load(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def write(p,x): Path(p).write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def ident(source,external): return hashlib.sha256(f'vta:{source}:{external}'.encode()).hexdigest()
def norm(s):
 s=unicodedata.normalize('NFKD',str(s).lower().replace('đ','d'))
 return ' '.join(re.sub(r'[^a-z0-9]+',' ',''.join(c for c in s if not unicodedata.combining(c))).split())
def loc_norm(s):
 x=norm(s); return re.sub(r'^(tinh |thanh pho |tp )','',x)
def province_name(s):
 matches=[p for p in PROVINCES if loc_norm(p)==loc_norm(s)]
 return matches[0] if len(matches)==1 else None

def base(source,external,name,kind,**extra):
 return {'place_id':ident(source,external),'name':name,'kind':kind,'province':None,'area':None,'category':None,'address':None,'description':None,'latitude':None,'longitude':None,'price':None,'rating':None,'source_id':source,'source_name':{'vihorec':'ViHoRec','osm':'OpenStreetMap'}.get(source,source),'source_url':VIHOREC if source=='vihorec' else f'https://www.openstreetmap.org/{external}','external_id':external,'collected_at':now(),'manual_override':False,**extra}

def hotel_etl(folder):
 h=pd.read_csv(folder/'vihorec_hotels.csv',dtype=str,keep_default_na=False)
 r=pd.read_csv(folder/'vihorec_interactions_anonymous.csv',dtype={'hotel_id':str,'source':str})
 n_h,n_r=len(h),len(r)
 h=h.assign(name=h.name.str.strip(),location=h.location.str.strip(),hotel_id=h.hotel_id.str.strip())
 h=h[(h.hotel_id!='')&(h.name!='')].drop_duplicates('hotel_id',keep=False)
 r['rating']=pd.to_numeric(r.rating,errors='coerce'); r['date']=pd.to_datetime(r.date,errors='coerce'); r['source']=r.source.str.lower().str.strip()
 r=r[r.hotel_id.isin(h.hotel_id)&r.rating.between(1,10)&r.date.notna()&r.source.isin(['booking','ivivu','traveloka'])]
 agg=r.groupby(['hotel_id','source']).agg(score=('rating','mean'),review_count=('rating','size'),start=('date','min'),end=('date','max')).reset_index()
 grouped=defaultdict(list); platform_rows=[]
 for row in agg.itertuples(index=False):
  rating={'score':float(row.score),'scale_min':1.0,'scale_max':10.0,'review_count':int(row.review_count),'period':f'{row.start.date()} – {row.end.date()}','period_start':str(row.start.date()),'period_end':str(row.end.date()),'source_name':f'ViHoRec / {row.source}','source_url':VIHOREC,'platform':row.source,'historical':True}
  grouped[row.hotel_id].append(rating); platform_rows.append({'hotel_id':row.hotel_id,**rating})
 ids=load(folder/'v1_hotel_ids.json'); places=[]
 for row in h.sort_values('hotel_id').itertuples(index=False):
  ratings=sorted(grouped[row.hotel_id],key=lambda a:(-a['review_count'],a['platform']))
  place=base('vihorec',row.hotel_id,row.name,'hotel',province=LOC.get(row.location),area=row.location,location_label_original=row.location,province_mapping_source=ADMIN if row.location in LOC else None,rating=ratings[0] if ratings else None,rating_by_platform=ratings,collected_at='2026-11-29T16:36:32.325241+00:00')
  place['place_id']=ids.get(row.hotel_id,place['place_id']);places.append(place)
 return places,platform_rows,{'raw_hotels':n_h,'valid_hotels':len(places),'raw_interactions':n_r,'valid_interactions':len(r),'rejected_interactions':n_r-len(r),'rating_platform_counts':{k:int(v) for k,v in r.source.value_counts().items()},'unique_hotels_by_platform':{k:int(v) for k,v in r.groupby('source').hotel_id.nunique().items()},'primary_rating_policy':'Choose highest review count for each hotel; do not aggregate or compare across platforms as a single scale. Use rating_by_platform or hotel_ratings_by_platform.csv for same-platform comparison.'}

def coord_valid(lat,lon):
 try: return math.isfinite(float(lat)) and math.isfinite(float(lon)) and 8<=float(lat)<=24 and 101<=float(lon)<=112
 except (ValueError,TypeError): return False

def fee_from_osm(tags):
 # fee=no is explicit general no-fee tag, not proof all services are free.
 if tags.get('fee')=='no' and not any(tags.get(k) for k in ('charge','charge:conditional','fee:conditional')):
  return {'amount_vnd':0,'unit':'person/visit','conditions':'OSM fee=no; general entry marked free, optional services excluded; verify before travel.','price_kind':'osm_general_entry_free','source_name':'OpenStreetMap'}
 # numeric charge is only a comparable admission price if person unit explicit.
 m=re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)\s*VND\s*/\s*(?:person|people)',str(tags.get('charge','')),re.I)
 if m and not tags.get('charge:conditional') and not tags.get('fee:conditional') and tags.get('fee')!='no':
  return {'amount_vnd':float(m.group(1)),'unit':'person/visit','conditions':'OSM charge explicitly VND/person; verify applicability before travel.','price_kind':'osm_charge_per_person','source_name':'OpenStreetMap'}
 return None

def osm_element(e,prov,stamp,old_ids):
 t=e.get('tags',{}); name=str(t.get('name:vi') or t.get('name') or '').strip(); typ=e.get('type'); eid=e.get('id')
 if not name or typ not in ('node','way','relation') or not isinstance(eid,int) or t.get('tourism') not in CATEGORIES.split('|'):return None
 lat=e.get('lat',e.get('center',{}).get('lat')); lon=e.get('lon',e.get('center',{}).get('lon'))
 if not coord_valid(lat,lon):return None
 external=f'{typ}/{eid}'; price=fee_from_osm(t)
 if price:price.update(source_url=f'https://www.openstreetmap.org/{external}',observed_at=stamp)
 p=base('osm',external,name,'attraction',province=prov,category=t['tourism'],latitude=float(lat),longitude=float(lon),address=' '.join(str(t.get(k,'')) for k in ('addr:housenumber','addr:street')).strip() or None,collected_at=stamp,price=price,osm_fee=t.get('fee'),osm_charge=t.get('charge'),osm_charge_conditional=t.get('charge:conditional'),osm_fee_conditional=t.get('fee:conditional'))
 p['place_id']=old_ids.get(external,p['place_id']); return p

class Overpass:
 def __init__(self,cache):
  import requests
  self.cache=cache; cache.mkdir(parents=True,exist_ok=True);self.session=requests.Session();self.session.headers['User-Agent']='VietnamTravelAnalytics/2.1 (student noncommercial research; single sequential requests)';self.last=0
 def query(self,q):
  key=hashlib.sha256(q.encode()).hexdigest(); f=self.cache/f'{key}.json'
  if f.exists():
   data=load(f)
   if isinstance(data.get('elements'),list) and not data.get('remark'):
    print('  [cache] Reused existing response',flush=True);return data
  time.sleep(max(0,3-(time.monotonic()-self.last)))
  try:
   response=self.session.post(OSM,data={'data':q},timeout=(15,100)); response.raise_for_status(); data=response.json()
   if not isinstance(data.get('elements'),list) or data.get('remark'):raise ValueError(f'Incomplete Overpass result: {data.get("remark")}')
   data['_fetched_at']=now();write(f,data);return data
  finally:self.last=time.monotonic()

def collect_osm(cache,old,limit_provinces=None):
 import requests
 # Require known current province names; report missing/ambiguous boundaries.
 api=Overpass(cache); summary={'mode':'online','success':[],'failed':[],'unmatched_boundaries':[],'api_url':OSM,'unattempted':[],'requested_provinces':limit_provinces or PROVINCES,'complete':False}
 print('[OSM] Discovering provincial boundaries...',flush=True)
 discovery='[out:json][timeout:60];area["ISO3166-1"="VN"]["admin_level"="2"]->.vn;rel["boundary"="administrative"]["admin_level"="4"](area.vn);out tags;'
 old_ids={a['external_id']:a['place_id'] for a in old}; by={a['external_id']:a for a in old}
 try: data=api.query(discovery)
 except (requests.RequestException,ValueError,OSError) as e:
  summary['failed'].append({'stage':'discover_provinces','error':str(e)});summary['unattempted']=list(summary['requested_provinces']);print(f'[OSM] Discovery failed: {e}',flush=True);return list(by.values()),summary
 boundaries=defaultdict(list)
 for e in data['elements']:
  tags=e.get('tags',{}); name=tags.get('name:vi') or tags.get('name'); prov=province_name(name)
  if prov and e.get('type')=='relation' and isinstance(e.get('id'),int):boundaries[prov].append(e['id'])
  else:summary['unmatched_boundaries'].append({'name':name,'id':e.get('id')})
 wanted=limit_provinces or PROVINCES
 consecutive_gateway_errors=0
 for index,prov in enumerate(wanted):
  print(f'[OSM {index+1}/{len(wanted)}] {prov}',flush=True)
  ids=list(set(boundaries.get(prov,[])))
  if len(ids)!=1:summary['failed'].append({'province':prov,'error':'missing or ambiguous current boundary'});continue
  q=f'[out:json][timeout:60];area({3600000000+ids[0]})->.p;nwr["tourism"~"^({CATEGORIES})$"]["name"](area.p);out center;'
  try:
   d=api.query(q); stamp=d.get('_fetched_at') or d.get('osm3s',{}).get('timestamp_osm_base') or now(); count=0
   for e in d['elements']:
    p=osm_element(e,prov,stamp,old_ids)
    if p:
     # IDs at shared provincial border flagged, not silently duplicated.
     if p['external_id'] in by and by[p['external_id']]['province']!=prov:
      p['province_conflict']=sorted({v for v in [*by[p['external_id']].get('province_conflict',[]),by[p['external_id']]['province'],prov] if v});p['province']=None
     by[p['external_id']]=p;count+=1
   summary['success'].append({'province':prov,'elements':len(d['elements']),'valid':count});consecutive_gateway_errors=0
   print(f'  OK: {count} valid records',flush=True)
  except (requests.RequestException,ValueError,OSError) as e:
   summary['failed'].append({'province':prov,'error':str(e)})
   print(f'  FAILED: {e}',flush=True)
   # Continue after an isolated gateway error, with cooldown. Stop on rate limits,
   # access denial, general network errors or repeated gateway errors. No endpoint rotation.
   if isinstance(e,requests.RequestException):
    status=e.response.status_code if e.response is not None else None
    if status in (502,503,504):
     consecutive_gateway_errors+=1
     if consecutive_gateway_errors<2:
      print('  Gateway unavailable; cooldown 20 seconds, then next province.',flush=True);time.sleep(20);continue
    summary['unattempted']=wanted[index+1:]
    print('  Stopping requests safely; rerun later to reuse cache.',flush=True);break
   if isinstance(e,OSError):
    summary['unattempted']=wanted[index+1:];break
 summary['requested_provinces']=wanted;summary['complete']=len(summary['success'])==len(wanted)
 return list(by.values()),summary

# Exact, manually reviewed correspondence to the four OSM records in the input snapshot.
MUSEUMS=[('Bảo tàng Điêu khắc Chăm Đà Nẵng','way/302872188','01 Trưng Nữ Vương'),('Bảo tàng Đà Nẵng','way/1368599361','31 Trần Phú'),('Bảo tàng Mỹ thuật Đà Nẵng','way/1574932306','78 Lê Duẩn'),('Bảo tàng Đà Nẵng - Cơ sở 2','way/595471597','281 Phan Bội Châu')]

def parse_vnd(text):
 m=re.fullmatch(r'\s*(\d{1,3}(?:[.,]\d{3})+|\d+)\s*(?:₫|đồng|VND|đ)\s*',str(text),re.I)
 return int(re.sub(r'[.,]','',m.group(1))) if m else None

def price_etl(snapshot,attractions):
 by={a['external_id']:a for a in attractions}; fee_rows=[]; room_rows=[]; matched=0
 for i,src in enumerate(snapshot['attraction_sources']):
  lines=src.get('fee_lines',[]); url=src['url']
  if i==0:
   for line,(name,external,address) in zip(lines,MUSEUMS):
    if norm(name) not in norm(line):raise ValueError('Unexpected museum line, do not guess identity')
    m=re.search(r'(\d{1,3}(?:\.\d{3})+)\s*đồng/người/lượt',line)
    if not m:continue
    amount=parse_vnd(m.group(1)+' đồng')
    rec={'name':name,'amount_vnd':amount,'unit':'person/visit','price_kind':'published_admission_fee','conditions':'General visitor; discounts/exemptions excluded. NQ 47/2026/NQ-HĐND, effective 2026-06-10.','source_url':url,'observed_at':snapshot['collected_at'],'reuse_status':'review_required','matched_external_id':external,'raw_evidence':line}
    fee_rows.append(rec)
    if external in by:
     a=by[external];a['address_original_osm']=a['address'];a['address']=address;a['price']={k:v for k,v in rec.items() if k not in ('name','matched_external_id','raw_evidence')};a['price']['source_name']='Cổng thông tin điện tử Đà Nẵng';a['price']['verification_status']='identity_reviewed_preview_only';matched+=1
  elif i==1:
   line=' '.join(lines); targets=[('Đô thị cổ Hội An',20000,'person/monument'),('Khu đền tháp Mỹ Sơn',40000,'person/visit'),('Tháp Chăm Bằng An',20000,'person/visit'),('Tháp Chăm Chiên Đàn',20000,'person/visit'),('Tháp Chăm Khương Mỹ',20000,'person/visit'),('Bảo tàng Văn hóa Sa Huỳnh - Chămpa',20000,'person/visit')]
   if all(norm(n) in norm(line) for n,_,_ in targets) and '20.000' in line and '40.000' in line:
    for name,amount,unit in targets:fee_rows.append({'name':name,'amount_vnd':amount,'unit':unit,'price_kind':'published_component_fee','conditions':'Fee component only; total ticket, applicability and effective year require verification.','source_url':url,'observed_at':snapshot['collected_at'],'reuse_status':'review_required','matched_external_id':None,'raw_evidence':line})
  elif i==2:
   line=' '.join(lines);m=re.search(r'(\d{1,3}(?:\.\d{3})+)\s*đồng/người/lượt',line)
   if m and 'rung dua bay mau' in norm(line):fee_rows.append({'name':'Rừng dừa Bảy Mẫu','amount_vnd':parse_vnd(m.group(1)+' đồng'),'unit':'person/visit','price_kind':'published_component_fee','conditions':'Site fee, not boat/tour price; applicability/effective year require verification.','source_url':url,'observed_at':snapshot['collected_at'],'reuse_status':'review_required','matched_external_id':None,'raw_evidence':line})
 for h in snapshot['hotel_sources']:
  names=h.get('headings',[])
  if not names:continue
  for r in h.get('price_rows',[]):
   if len(r)<4:continue
   amount=parse_vnd(r[-1]);unit=norm(r[-2]);
   if amount is None or 'phong' not in unit or ('dem' not in unit and 'ngay' not in unit):continue
   room_rows.append({'hotel_name':names[0],'room_name':r[-3],'amount_vnd':amount,'unit_raw':r[-2],'price_kind':'declared_room_rate','source_url':h['url'],'observed_at':snapshot['collected_at'],'reuse_status':'review_required','identity_status':'unmatched','conditions':'Declared rate, not confirmed booking price or stay date. Do not average with online booking quotes.'})
 return fee_rows,room_rows,matched

def supplement(path,places):
 # Explicit ID and source-approved only; never fuzzy-merge or substitute missing metrics.
 by={p['place_id']:p for p in places}; report={'accepted':0,'rejected':[]};seen=set()
 if not path:return report
 data=load(path)
 if not isinstance(data,list):raise ValueError('supplement must be JSON array')
 for i,r in enumerate(data):
  try:
   pid=r['place_id']; field=r['field']; key=(pid,field)
   if pid not in by or field not in ('price','rating') or key in seen:raise ValueError('unknown ID, unsupported field or duplicate update')
   if r['identity_verified'] is not True or r['reuse_approved'] is not True or not str(r['license']).strip() or not str(r['source_url']).startswith('https://') or not str(r['source_name']).strip():raise ValueError('identity/reuse/provenance not approved')
   datetime.fromisoformat(r['verified_on']); v=dict(r['value']); p=by[pid]
   if field=='price':
    amount=float(v['amount_vnd']); expected='room/night' if p['kind']=='hotel' else 'person/visit'
    if not math.isfinite(amount) or amount<0 or v['unit']!=expected or not v.get('conditions') or not v.get('price_kind'):raise ValueError('invalid price, unit or missing conditions')
    datetime.fromisoformat(v['observed_at']);v['amount_vnd']=amount
   else:
    score,lo,hi=map(float,(v['score'],v['scale_min'],v['scale_max']));cnt=v['review_count']
    if not all(map(math.isfinite,(score,lo,hi))) or not lo<hi or not lo<=score<=hi or type(cnt)!=int or cnt<1 or not v.get('platform') or not v.get('period'):raise ValueError('invalid rating')
    v.update(score=score,scale_min=lo,scale_max=hi)
   v.update(source_url=r['source_url'],source_name=r['source_name'],license=r['license'],verified_on=r['verified_on'],verification_status='approved_by_operator')
   p[field]=v
   if field=='rating':p.setdefault('rating_by_platform',[]).append(v)
   seen.add(key);report['accepted']+=1
  except (KeyError,TypeError,ValueError) as e:report['rejected'].append({'index':i,'error':str(e)})
 return report

def flat(p):
 price=p.get('price') or {}; rating=p.get('rating') or {}
 return {k:p.get(k) for k in ('place_id','name','kind','province','area','category','address','latitude','longitude','source_id','source_url','external_id','collected_at')}|{'price_vnd':price.get('amount_vnd'),'price_unit':price.get('unit'),'price_kind':price.get('price_kind'),'price_source_url':price.get('source_url'),'price_verification':price.get('verification_status'),'rating_score':rating.get('score'),'rating_scale_min':rating.get('scale_min'),'rating_scale_max':rating.get('scale_max'),'review_count':rating.get('review_count'),'rating_platform':rating.get('platform'),'rating_period':rating.get('period'),'rating_source_url':rating.get('source_url')}

def coverage(places):
 return {'count':len(places),'rated':sum(x.get('rating') is not None for x in places),'priced':sum(x.get('price') is not None for x in places),'both':sum(x.get('rating') is not None and x.get('price') is not None for x in places),'coordinates':sum(coord_valid(x.get('latitude'),x.get('longitude')) for x in places),'address':sum(bool(x.get('address')) for x in places),'province':sum(bool(x.get('province')) for x in places)}

def export_csv(p,rows,columns=None):
 pd.DataFrame(rows,columns=columns).to_csv(p,index=False,encoding='utf-8-sig')

def run(args):
 folder=Path(args.input); out=Path(args.output);out.mkdir(parents=True,exist_ok=True)
 # Never leave a stale ready flag in output from another run.
 (out/'ready.json').unlink(missing_ok=True)
 hotels,ratings,hstat=hotel_etl(folder);old=load(folder/'osm_danang_snapshot.json');attractions=old;online={'mode':'offline_snapshot','complete':False,'note':'30 attractions from prior Da Nang sample; nationwide collection not run.'}
 if args.online:attractions,online=collect_osm(Path(args.cache),old,args.province)
 fees,rooms,matched=price_etl(load(folder/'price_snapshot.json'),attractions)
 places=hotels+attractions;assert len({p['place_id'] for p in places})==len(places)
 supp=supplement(args.supplement,places)
 cov={'hotel':coverage(hotels),'attraction':coverage(attractions)}
 # Report completeness separately from source rights. No ready marker for unapproved preview.
 reviews=load(args.source_review) if args.source_review else {}
 approved_sources={s['source_id'] for s in SOURCES if isinstance(reviews.get(s['source_id']),dict) and reviews[s['source_id']].get('approved') is True and reviews[s['source_id']].get('evidence') and reviews[s['source_id']].get('reviewed_on')}
 gate={'hotel_count_at_least_30':cov['hotel']['count']>=30,'attraction_count_at_least_30':cov['attraction']['count']>=30,'hotel_both_at_least_30':cov['hotel']['both']>=30,'attraction_both_at_least_30':cov['attraction']['both']>=30,'national_osm_collection_complete':online.get('complete',False) and not args.province,'source_reuse_review_complete':len(approved_sources)==len(SOURCES)}
 report={'version':'2.1','status':'preview_not_seed_ready','generated_at':now(),'scope':'Vietnam; coverage as reported, not nationwide representative sample','groups':cov,'hotel_etl':hstat,'osm_collection':online,'price_candidates':{'published_fee_rows':len(fees),'museum_rows_linked_preview':matched,'declared_room_rate_rows':len(rooms),'declared_hotel_names':len({r['hotel_name'] for r in rooms}),'approved_room_rate_matches':0},'supplement':supp,'source_reviews_approved':sorted(approved_sources),'quality_gates':gate,'passes_full_data_gate':all(gate.values()),'limitations':['Hotel review ratings historical; compare same-platform records.','Declared rates not booking prices; do not mix price_kind or units.','Missing values stay null; do not substitute star classification for review scores.','No public release/Firestore seeding before identity, source rights and schema review.','Candidate count is not verified unique real-world entities; OSM IDs are not deduped across different object IDs.']}
 for kind,rows in [('hotels',hotels),('attractions',attractions)]:write(out/f'{kind}.json',rows);export_csv(out/f'{kind}.csv',[flat(x) for x in rows])
 export_csv(out/'places.csv',[flat(x) for x in places]); export_csv(out/'hotel_ratings_by_platform.csv',ratings);export_csv(out/'attraction_fee_candidates.csv',fees);export_csv(out/'hotel_declared_price_candidates.csv',rooms)
 # Price summaries separated by kind and unit; only linked preview / approved numeric prices, no null-as-zero.
 df=pd.DataFrame([flat(x) for x in places]); priced=df[df.price_vnd.notna()]
 if not priced.empty: priced.groupby(['kind','price_kind','price_unit'],dropna=False).price_vnd.agg(['count','min','max','mean','median']).reset_index().to_csv(out/'price_summary.csv',index=False,encoding='utf-8-sig')
 else: export_csv(out/'price_summary.csv',[],['kind','price_kind','price_unit','count','min','max','mean','median'])
 rs=pd.DataFrame(ratings).merge(pd.DataFrame([{'hotel_id':x['external_id'],'area':x['area'],'province':x['province']} for x in hotels]),on='hotel_id',validate='many_to_one');rs['weighted']=rs.score*rs.review_count
 sums=rs.groupby(['province','area','platform'],dropna=False).agg(hotel_count=('hotel_id','nunique'),review_count=('review_count','sum'),mean_hotel_score=('score','mean'),weighted_sum=('weighted','sum')).reset_index();sums['mean_review_score']=sums.weighted_sum/sums.review_count;sums.drop(columns='weighted_sum').to_csv(out/'rating_summary.csv',index=False,encoding='utf-8-sig')
 # Mark suspected duplicate names within province for manual review; don't silently delete distinct branches.
 groups=defaultdict(list)
 for p in places:groups[(p['kind'],p['province'],norm(p['name']))].append(p['place_id'])
 write(out/'duplicate_name_candidates.json',[{'kind':k[0],'province':k[1],'normalized_name':k[2],'place_ids':v} for k,v in groups.items() if len(v)>1]);write(out/'data_sources.json',SOURCES);write(out/'quality_report.json',report)
 names=['hotels.json','hotels.csv','attractions.json','attractions.csv','places.csv','hotel_ratings_by_platform.csv','attraction_fee_candidates.csv','hotel_declared_price_candidates.csv','price_summary.csv','rating_summary.csv','duplicate_name_candidates.json','data_sources.json','quality_report.json']
 write(out/'manifest.json',{'pipeline_version':'2.1','status':'preview_not_seed_ready','input_sha256':{p.name:sha(p) for p in folder.iterdir() if p.is_file()},'supplement_sha256':sha(args.supplement) if args.supplement else None,'source_review_sha256':sha(args.source_review) if args.source_review else None,'output_sha256':{n:sha(out/n) for n in names}})
 print(json.dumps({'status':report['status'],'groups':cov,'price_candidates':report['price_candidates'],'online_complete':online.get('complete',False),'report':str(out/'quality_report.json')},ensure_ascii=False,indent=2))
 return 2 if args.require_complete and not report['passes_full_data_gate'] else 0

def main():
 p=argparse.ArgumentParser();p.add_argument('--input',default=INPUT);p.add_argument('--output',default=ROOT/'output');p.add_argument('--cache',default=ROOT/'data'/'cache');p.add_argument('--online',action='store_true',help='Opt-in Overpass province-by-province; offline fallback on failure');p.add_argument('--province',action='append',choices=PROVINCES);p.add_argument('--supplement',type=Path);p.add_argument('--source-review',type=Path,help='Operator review of source rights, evidence and date; does not authorize automatic Firestore seed');p.add_argument('--require-complete',action='store_true',help='Exit 2 unless all full-data gates are satisfied (preview never released automatically).');args=p.parse_args();return run(args)
if __name__=='__main__':raise SystemExit(main())
