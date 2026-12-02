"""VTA v3.2 – deterministic A handoff from original data and real API snapshot.
No Firestore writes. Publication and source approval remain a separate gate.
"""
import argparse, json, tempfile, shutil
from pathlib import Path
from preview_pipeline import build as build_preview, read, write, sha, require, DATA, ROOT
from src.analytics import COLUMNS, to_dataframe, calculate_statistics, map_points

from src.sources import LEGAL, OFFICIAL, LAW, FEES, CONDITIONS
from src.build_output import publish
from src.validation import validate_place
from src.import_adapter import write_import_csv

BASE_KEYS='place_id name kind province area category address description latitude longitude source_id source_name source_url external_id collected_at manual_override'.split()
RATING_KEYS='score scale_min scale_max review_count period source_name source_url'.split()

def _generate(out):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    require(not (out/'ready.json').exists(),'Refusing to overwrite seed-ready folder')
    with tempfile.TemporaryDirectory() as temp:
        tmp=Path(temp); preview=build_preview(tmp)
        original=read(tmp/'hotels.json')+read(tmp/'attractions.json'); valid=[]; rejects=[]
        for x in original:
            p={k:x.get(k) for k in BASE_KEYS}; p['rating']={k:x['rating'].get(k) for k in RATING_KEYS} if x.get('rating') else None;p['price']=None
            if p['kind']=='attraction':
                p['fee_status']=x.get('fee_status','unknown');p['fee_status_source']=x.get('fee_status_source')
                if x['external_id'] in FEES:
                    r=x['price_reference'];amount,address=FEES[x['external_id']]
                    require(x['province']=='Đà Nẵng' and r['status']=='identity_reviewed_reference_rights_pending' and r['amount_vnd']==amount,'Legal fee identity mismatch')
                    p['address']=address
                    p['price']={'amount_vnd':amount,'unit':'person/visit','conditions':CONDITIONS,'observed_at':r['observed_date'],'source_url':LEGAL}
                    # Fee status retains OSM provenance, not authoritative tariff.
            try:valid.append(validate_place(p))
            except (ValueError,TypeError,KeyError) as exc:rejects.append({'place_id':x['place_id'],'reason':str(exc),'original':x})
        require(len({p['place_id'] for p in valid})==len(valid),'Duplicate stable IDs')
        h=[p for p in valid if p['kind']=='hotel'];a=[p for p in valid if p['kind']=='attraction']
        require(len(h)>=2 and len(a)>=2,'Insufficient samples')
        write_import_csv(out/'places_import.csv', valid)
        write(out/'hotels.json',h);write(out/'attractions.json',a);write(out/'rejects.json',rejects)
        df=to_dataframe(valid);df[COLUMNS].to_csv(out/'places.csv',index=False,encoding='utf-8-sig',lineterminator='\n');stats=calculate_statistics(df);write(out/'statistics.json',stats)
        df.groupby(['province','kind'],dropna=False).size().rename('records').reset_index().to_csv(out/'province_summary.csv',index=False,encoding='utf-8-sig',lineterminator='\n')
        df[df.kind=='attraction'].groupby(['province','category','fee_status'],dropna=False).size().rename('records').reset_index().to_csv(out/'attraction_summary.csv',index=False,encoding='utf-8-sig',lineterminator='\n')
        map_points(df)[COLUMNS].to_csv(out/'map_points.csv',index=False,encoding='utf-8-sig',lineterminator='\n')
        for name in ['hotel_ratings_by_platform.csv','hotel_rating_summary.csv']:
            shutil.copyfile(tmp/name,out/name)
        sources=[{'source_id':'vihorec','name':'ViHoRec','url':'https://huggingface.co/datasets/MinhDS/ViHoRec','license':'CC BY-NC 4.0 (publisher declaration)','scope':'Historical hotel reviews; noncommercial academic use','collected_at':h[0]['collected_at'],'notes':'Cite arXiv:2607.12946; no reviewer identifiers; upstream rights/public distribution pending review.'},{'source_id':'osm','name':'OpenStreetMap contributors','url':'https://www.openstreetmap.org/copyright','license':'ODbL 1.0','scope':'Five successfully collected provinces/cities; not representative','collected_at':max(p['collected_at'] for p in a),'notes':'© OpenStreetMap contributors; attribution and share-alike apply; review combined publication.'},{'source_id':'dn_47_2026','name':'HĐND thành phố Đà Nẵng, NQ 47/2026/NQ-HĐND','url':LEGAL,'license':'Statutory fee facts; Article 15(2),(3) IP Law excludes legislation and data from copyright','scope':'Four general-admission tariffs effective 2026-06-10; no copy of article text','collected_at':'2026-12-01T10:53:24.798390+00:00','notes':f'Official listing: {OFFICIAL}; legal basis: {LAW}; verify changes before current-price claims.'}]
        write(out/'data_sources.json',sources)
        # Raw candidate files are deliberately NOT in the clean contract directory.
        q=out/'review_only';q.mkdir(exist_ok=True)
        for name in ['hotel_price_matches_preview.csv','attraction_prices_consolidated_preview.csv','hotel_coordinate_candidates.csv','hanoi_historical_fee_candidates.csv','duplicate_audit.json','hotel_declared_price_candidates.csv','attraction_fee_candidates.csv']:
            shutil.copyfile(tmp/name,q/name)
        gates={'same_platform_hotel_rating_samples':max(g['n'] for g in stats['hotel_rating']['groups'])>=2,'attraction_category_location_available':len(map_points(df[df.kind=='attraction']))>=2,'compatible_admission_fee_samples':any(g['n']>=2 for g in stats['attraction_price']['groups']),'unique_ids':len(valid)==df.place_id.nunique()}
        report={'version':'3.2','status':'technical_handoff_internal','scope':'Selected Vietnamese destinations; no nationwide coverage','groups':{'hotel':{'count':len(h),'rated':sum(bool(p['rating']) for p in h),'priced':sum(bool(p['price']) for p in h),'coordinates':sum(p['latitude'] is not None for p in h)},'attraction':{'count':len(a),'rated':sum(bool(p['rating']) for p in a),'priced':sum(bool(p['price']) for p in a),'coordinates':sum(p['latitude'] is not None for p in a)}},'raw_display_candidates':len(original),'rejected':len(rejects),'reviews':preview['hotel_etl']['valid_interactions'],'suppressed_display_records':preview['suppressed_display_records'],'technical_gates':gates,'technical_ready':all(gates.values()),'seed_ready':False,'price_policy':'4 verified statutory tariff facts; all other price candidates quarantined; room prices null','source_rights':'ViHoRec CC BY-NC 4.0 publisher declaration; upstream rights and combined publication review remain. OSM ODbL attribution/share-alike. No public release or seed authorization implied.','remaining_limits':['No confirmed room prices or hotel coordinates; attraction ratings not required.','No independent verification of all OSM entities; possible aliases remain.','Use A preview payloads with UTC datetimes. B assigns server timestamps and checks write preconditions.','Group must review source permissions and approve import; Firestore/Streamlit integration outside A.']}
        write(out/'quality_report.json',report)
        write(out/'manifest.json',{'version':'3.2','inputs':{p.relative_to(DATA).as_posix():sha(p) for p in sorted(DATA.rglob('*')) if p.is_file()},'outputs':{p.relative_to(out).as_posix():sha(p) for p in sorted(out.rglob('*')) if p.is_file() and p.name!='manifest.json'}})
        return report

def build(out):
    return publish(out, _generate)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=ROOT/'handoff');args=p.parse_args(); print(json.dumps(build(args.output),ensure_ascii=False,indent=2))
