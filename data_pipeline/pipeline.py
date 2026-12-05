"""VTA v3.2 – deterministic A handoff with the 2026-12-03 offline additions.
No Firestore writes. Publication and source approval remain a separate gate.
"""
import argparse, json, tempfile, shutil
from pathlib import Path
from preview_pipeline import build as build_preview, read, write, sha, require, DATA, ROOT
from src.analytics import COLUMNS, to_dataframe, calculate_statistics, map_points

from src.sources import LEGAL, OFFICIAL, LAW, FEES, CONDITIONS
from src.build_output import publish
from src.validation import validate_place
from src.enrichment import enrich
from src.enrichment_sources import source_metadata
from src.price_audit import price_observation_audit
from src.import_adapter import write_import_csv
from src.semantic_cleaning import clean_names, write_review
from src.price_cleaning import compact_prices

BASE_KEYS='place_id name kind province area category address description latitude longitude source_id source_name source_url external_id collected_at manual_override'.split()
RATING_KEYS='score scale_min scale_max review_count period source_name source_url'.split()

def _seed_approval(path, out, technical_ready, *, package_version='3.3-rc2'):
    if path is None:
        return None
    approval = read(Path(path))
    expected = {name: sha(out / name) for name in ('hotels.json', 'attractions.json')}
    policies = {
        '3.3-rc2': ('internal_academic_seed_only', False),
        '3.3-rc5-price': ('firebase_test_only', True),
    }
    policy = policies.get(package_version)
    require(isinstance(approval, dict) and policy is not None
            and technical_ready and approval.get('approved_for_seed') is True
            and approval.get('scope') == policy[0]
            and approval.get('package_version') == package_version
            and approval.get('contract_version') == '3.2'
            and approval.get('project') == 'travelana-21226'
            and approval.get('dataset_sha256') == expected
            and isinstance(approval.get('approval_reference'), str)
            and bool(approval['approval_reference'].strip())
            and approval.get('cloud_write_authorized') is policy[1]
            and approval.get('public_csv_authorized') is False
            and approval.get('api_refresh_authorized') is False,
            'Seed approval missing, invalid or not for this exact dataset')
    if package_version == '3.3-rc5-price':
        from datetime import date
        try:
            approved_date = approval.get('approval_date')
            valid_date = isinstance(approved_date, str) and date.fromisoformat(approved_date).isoformat() == approved_date
        except ValueError:
            valid_date = False
        require(valid_date, 'RC5 approval date missing or invalid')
    return approval


def _generate(out, seed_approval=None, *, semantic_cleaning=True):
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
        valid, enrichment = enrich(valid, out / 'review_only')
        semantic_report = None
        price_report = None
        if semantic_cleaning:
            valid, semantic_report = clean_names(valid)
            original_price_rows = valid
            valid, price_report = compact_prices(valid, out / "review_only")
            write_review(valid, out / "review_only")
        else:
            original_price_rows = valid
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
        write(out/'data_sources.json',sources + source_metadata())
        # Raw candidate files are deliberately NOT in the clean contract directory.
        q=out/'review_only';q.mkdir(exist_ok=True)
        audit=price_observation_audit(original_price_rows);write(q/'price_observation_audit.json',audit)
        for name in ['hotel_price_matches_preview.csv','attraction_prices_consolidated_preview.csv','hotel_coordinate_candidates.csv','hanoi_historical_fee_candidates.csv','duplicate_audit.json','hotel_declared_price_candidates.csv','attraction_fee_candidates.csv']:
            shutil.copyfile(tmp/name,q/name)
        gates={'same_platform_hotel_rating_samples':max(g['n'] for g in stats['hotel_rating']['groups'])>=2,'attraction_category_location_available':len(map_points(df[df.kind=='attraction']))>=2,'compatible_admission_fee_samples':any(g['n']>=2 for g in stats['attraction_price']['groups']),'unique_ids':len(valid)==df.place_id.nunique()}
        report={'version':'3.2','status':'technical_handoff_internal','scope':'Selected Vietnamese destinations; no nationwide coverage','groups':{'hotel':{'count':len(h),'rated':sum(bool(p['rating']) for p in h),'priced':sum(bool(p['price']) for p in h),'coordinates':sum(p['latitude'] is not None for p in h)},'attraction':{'count':len(a),'rated':sum(bool(p['rating']) for p in a),'priced':sum(bool(p['price']) for p in a),'coordinates':sum(p['latitude'] is not None for p in a)}},'raw_display_candidates':len(original),'rejected':len(rejects),'reviews':preview['hotel_etl']['valid_interactions'],'suppressed_display_records':preview['suppressed_display_records'],'technical_gates':gates,'technical_ready':all(gates.values()),'seed_ready':False,'enrichment':enrichment,'price_policy':'Original statutory fees retained. Additional dated reference prices include terms and source. No booking availability is implied.','source_rights':'ViHoRec CC BY-NC 4.0 publisher declaration; upstream rights and combined publication review remain. OSM ODbL attribution/share-alike. No public release or seed authorization implied.','remaining_limits':['Check current room rates, location precision and fee terms. Attraction ratings remain optional.','No independent verification of all OSM entities; possible aliases remain.','Use A preview payloads with UTC datetimes. B assigns server timestamps and checks write preconditions.','Group must review source permissions and approve import; Firestore/Streamlit integration outside A.']}
        report['package_version']='3.3-rc5-price' if semantic_cleaning else '3.3-rc2'
        if semantic_cleaning:
            report.update(price_compaction=price_report, semantic_cleaning=semantic_report, status='technical_handoff_local_review', cloud_write_authorized=False)
            report['remaining_limits'].append('Price condition labels shortened without merging groups; original terms retained in review_only. New hash requires separate approval.')
            report['remaining_limits'].append('292 flagged identities/scope remain; no automatic removal or merge. RC4 approval does not cover RC5. OSM refresh may restore original names; coordinate with B before live refresh.')
        report['price_audit']={'report':'review_only/price_observation_audit.json','status':audit['status'],'hotel_observation_duplicates':audit['hotel_price']['repeated_observations_excluded'],'shared_ticket_observation_duplicates':audit['attraction_price']['repeated_observations_excluded'],'standard_statistics':'record_based'}
        approval = _seed_approval(seed_approval, out, report['technical_ready'],
                                  package_version=report['package_version'])
        if approval is not None:
            report.update(seed_ready=True, status='seed_approved_internal', seed_approval=approval)
            if semantic_cleaning:
                report['cloud_write_authorized'] = approval['cloud_write_authorized']
                report['price_compaction']['status'] = 'approved_for_firebase_test_only'
                report['source_rights'] = ('Group approval for RC5 internal academic Firebase test integration reported by member A; '
                    'upstream rights and public distribution not independently verified. '
                    'ViHoRec CC BY-NC 4.0 publisher declaration; OSM ODbL attribution/share-alike. '
                    'No new public export or API refresh rights granted by this approval.')
                report['remaining_limits'][3] = ('RC5 internal test import approved by group as reported by member A; '
                    'live Firestore reconciliation and Streamlit integration acceptance remain separate.')
                report['remaining_limits'][4] = ('Price condition labels shortened without merging groups; original terms retained '
                    'in review_only. Approval applies only to exact RC5 hashes; changed hashes require new approval.')
                report['remaining_limits'][5] = ('292 flagged identities/scope remain; no automatic removal or merge. '
                    'OSM refresh may restore original names; coordinate with B before live refresh.')
            else:
                report['source_rights'] = ('Group approval for internal academic seed reported by project member; '
                    'upstream rights and public distribution not independently verified. '
                    'ViHoRec CC BY-NC 4.0 publisher declaration; OSM ODbL attribution/share-alike. '
                    'No public export or cloud write authorization.')
                report['remaining_limits'][-1] = ('Group approved internal seed; Firestore remains read-only '
                    'until separately authorized. Emulator integration and public-use rights remain separate.')
        write(out/'quality_report.json',report)
        write(out/'manifest.json',{'version':'3.2','inputs':{p.relative_to(DATA).as_posix():sha(p) for p in sorted(DATA.rglob('*'), key=lambda p: p.relative_to(DATA).as_posix()) if p.is_file()},'outputs':{p.relative_to(out).as_posix():sha(p) for p in sorted(out.rglob('*'), key=lambda p: p.relative_to(out).as_posix()) if p.is_file() and p.name!='manifest.json'}})
        return report

def build(out, seed_approval=None, *, semantic_cleaning=True):
    return publish(out, lambda stage: _generate(stage, seed_approval, semantic_cleaning=semantic_cleaning))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=ROOT/'handoff');p.add_argument('--seed-approval',type=Path,default=None,help='Exact-dataset approval for RC5 or legacy RC4');p.add_argument('--legacy-rc4',action='store_true',help='Reproduce pre-cleaning baseline in a separate output folder');args=p.parse_args()
    if args.legacy_rc4 and args.output.resolve()==(ROOT/'handoff').resolve():p.error('Choose separate --output for legacy RC4')
    if not args.legacy_rc4 and args.output.resolve()==(ROOT/'handoff').resolve() and args.seed_approval is None:
        configured = ROOT/'config/seed_approval.json'
        if configured.is_file() and read(configured).get('approved_for_seed') is True:
            args.seed_approval = configured
    print(json.dumps(build(args.output,args.seed_approval,semantic_cleaning=not args.legacy_rc4),ensure_ascii=False,indent=2))
