import csv
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4
from unittest.mock import Mock, patch

from src.analytics import calculate_statistics, compare_places, filter_places, to_dataframe
from src.build_output import publish
from src.export import PUBLIC_FIELDS, export_filtered_csv
from src.import_adapter import firestore_payload, preview_import, read_import, write_import_csv
from src.refresh import COOLDOWN_SECONDS, LEASE_SECONDS, RefreshBusy, SourceError, _query, fetch_osm_scope, request_refresh
from src.validation import validate_place
from verify_part_a import checks

ROOT = Path(__file__).resolve().parents[1]
HANDOFF = ROOT / 'handoff'
HOTELS = read_import(HANDOFF / 'hotels.json')
ATTRACTIONS = read_import(HANDOFF / 'attractions.json')
PAID = next(p for p in ATTRACTIONS if p['price'])
HOTEL = next(p for p in HOTELS if p['price'] is None)
OSM = next(p for p in ATTRACTIONS if p['price'] is None)
VERSION = datetime(2026, 12, 1, tzinfo=timezone.utc)


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline='')))


class PublicationTests(unittest.TestCase):
    @staticmethod
    def generate(path):
        path.mkdir()
        (path / 'manifest.json').write_text('{}', encoding='utf-8')
        (path / 'places.csv').write_text('ready', encoding='utf-8')
        return True

    def test_failed_build_keeps_previous_snapshot(self):
        def fail(path):
            self.generate(path)
            raise ValueError('incomplete')
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / 'handoff'
            publish(out, self.generate)
            with self.assertRaises(ValueError):
                publish(out, fail)
            self.assertEqual((out / 'places.csv').read_text(), 'ready')

    def test_unknown_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / 'handoff'
            publish(out, self.generate)
            (out / 'ready.json').write_text('keep', encoding='utf-8')
            with self.assertRaises(ValueError):
                publish(out, self.generate)
            self.assertTrue((out / 'ready.json').exists())


class ImportTests(unittest.TestCase):
    def test_real_csv_json_roundtrip(self):
        records = HOTELS + ATTRACTIONS
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'places.csv'
            write_import_csv(f, records)
            plan = preview_import(read_import(f))
        self.assertEqual(plan.inserts, [firestore_payload(p) for p in records])
        self.assertEqual(plan.coverage['attraction']['priced'], 37)
        self.assertEqual(plan.coverage['hotel']['priced'], 327)

    def test_idempotent_replay_entire_snapshot(self):
        records = HOTELS + ATTRACTIONS
        first = preview_import(records)
        again = preview_import(records, first.inserts, mode='update')
        self.assertEqual(again.counts, dict(input_count=1188, valid_count=1188, would_insert=0,
                                            would_update=0, duplicate_count=1188, rejected_count=0))

    def test_missing_header_format_bad_json(self):
        with tempfile.TemporaryDirectory() as d:
            for name, value in [('p.csv', 'name,name\nX,X'), ('p.json', '{}'), ('p.json', '['), ('p.txt', '')]:
                with self.subTest(name=name, value=value):
                    p = Path(d) / name
                    p.write_text(value)
                    with self.assertRaises(ValueError):
                        read_import(p)

    def test_one_bad_csv_row_preserves_good_rows(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'places.csv'
            write_import_csv(p, [HOTEL, OSM])
            rows = read_import(p)
            rows[0]['rating'] = '{'
            plan = preview_import(rows)
        self.assertEqual(plan.counts['would_insert'], 1)
        self.assertEqual(plan.rejected[0]['row'], 1)

    def test_exact_duplicate_and_counts(self):
        result = preview_import([HOTEL, HOTEL, {'name': 'A'}, OSM])
        self.assertEqual(result.counts, dict(input_count=4, valid_count=3, would_insert=2, would_update=0,
                                             duplicate_count=1, rejected_count=1))
        self.assertEqual(result.skipped[0]['reason'], 'repeated_input')

    def test_conflicting_duplicates_quarantined(self):
        for changed in [dict(HOTEL, name='Tên khác'), dict(HOTEL, place_id='other_id')]:
            with self.subTest(id=changed['place_id']):
                plan = preview_import([HOTEL, changed, OSM])
                self.assertEqual((plan.counts['rejected_count'], plan.counts['would_insert']), (2, 1))
                self.assertEqual(plan.inserts[0]['place_id'], OSM['place_id'])

    def test_existing_identity_and_manual_priority(self):
        for changed in [dict(HOTEL, external_id='different'), dict(HOTEL, place_id='another')]:
            with self.subTest(id=changed['place_id']):
                self.assertEqual(preview_import([changed], [HOTEL]).counts['rejected_count'], 1)
        edited = dict(HOTEL, name='Đã cập nhật')
        for flag in (True, None):
            previous = dict(HOTEL, manual_override=flag, updated_at=VERSION)
            plan = preview_import([edited], [previous], mode='update')
            self.assertEqual(plan.skipped[0]['reason'], 'manual_or_unknown_override')

    def test_update_preserves_version_and_skips_without_version(self):
        new = dict(HOTEL, name='Tên đã đối chiếu')
        self.assertEqual(preview_import([new], [HOTEL], mode='update').skipped[0]['reason'], 'missing_version')
        previous = dict(HOTEL, updated_at=VERSION)
        self.assertEqual(preview_import([new], [previous]).counts['would_update'], 0)
        item = preview_import([new], [previous], mode='update').updates[0]
        self.assertEqual(item['expected_updated_at'], VERSION)
        self.assertEqual(item['place']['name'], new['name'])
        self.assertNotIn('updated_at', item['place'])

    def test_import_timestamps_and_technical_metadata(self):
        record = deepcopy(PAID)
        record['price']['observed_at'] = '2026-12-01'
        record['updated_by'] = 'internal'
        wire = preview_import([record]).inserts[0]
        self.assertEqual(wire['price']['observed_at'], VERSION)
        self.assertIsInstance(wire['collected_at'], datetime)
        self.assertNotIn('updated_by', wire)
        self.assertEqual(record['price']['observed_at'], '2026-12-01')

    def test_validation_numeric_bounds_metadata_and_nulls(self):
        invalid = [dict(OSM, latitude=False), dict(OSM, latitude=49, longitude=-77),
                   dict(OSM, province='?'), dict(OSM, collected_at='2026-12-01T09:00:00'),
                   dict(OSM, place_id='invalid/id'), dict(OSM, source_url='https://'),
                   dict(OSM, fee_status='osm_marked_paid', fee_status_source=None)]
        for key, value in [('scale_max', float('inf')), ('score', True), ('review_count', -1), ('review_count', True)]:
            invalid.append(dict(HOTEL, rating=dict(HOTEL['rating'], **{key: value})))
        for row in invalid:
            with self.subTest(row=row['place_id']):
                with self.assertRaises(ValueError):
                    validate_place(row)
        self.assertIsNone(validate_place(HOTEL)['price'])

    def test_zero_requires_specific_free_entry_evidence(self):
        zero = dict(PAID, price=dict(PAID['price'], amount_vnd=0, conditions='Vé miễn phí đã đối chiếu trong test'))
        with self.assertRaises(ValueError):
            validate_place(zero)
        key = (zero['place_id'], zero['price']['source_url'], zero['price']['conditions'])
        self.assertEqual(validate_place(zero, reviewed_free={key})['price']['amount_vnd'], 0)
        with self.assertRaises(ValueError):
            validate_place(dict(zero, place_id='other_id'), reviewed_free={key})


class AnalysisTests(unittest.TestCase):
    def test_independent_reconciliation(self):
        results = checks(HANDOFF)
        self.assertEqual([r for r in results if r[-1] != 'Đạt'], [])

    def test_filtered_real_scope_with_repeated_ids(self):
        df = to_dataframe(HOTELS + ATTRACTIONS + [PAID])
        selected = filter_places(df, dict(kind='attraction', province='Đà Nẵng', query='bao tang'))
        s = calculate_statistics(selected)
        self.assertEqual(s['total'], selected.place_id.nunique())
        self.assertEqual(s['attraction_price']['valid'], 4)
        self.assertEqual(s['coordinate_coverage']['attraction']['valid'], s['total'])
        self.assertEqual(len(df), 1189)

    def test_empty_filter_and_absent_groups(self):
        empty = filter_places(to_dataframe([]), {'query': 'Đà Nẵng', 'rating_min': 8})
        stats = calculate_statistics(empty)
        self.assertEqual(stats['hotel_distributions'], [])
        self.assertEqual(stats['attraction_price'], dict(valid=0, missing=0, groups=[], available=False, min=None, max=None, mean=None))

    def test_distribution_limits_and_unknown_review_count(self):
        samples = [dict(HOTEL, place_id=str(i), rating=dict(HOTEL['rating'], score=s, review_count=n))
                   for i, (s, n) in enumerate([(1, 0), (2.8, None), (10, 100)])]
        groups = calculate_statistics(to_dataframe(samples))['hotel_distributions']
        self.assertEqual([v['hotels'] for v in groups[0]['score_bins']], [2, 0, 0, 0, 1])
        self.assertEqual((groups[0]['representative_reviews'], groups[0]['reviews_missing']), (100, 1))
        samples[0]['rating']['review_count'] = None
        self.assertIsNone(calculate_statistics(to_dataframe(samples[:1]))['hotel_distributions'][0]['representative_reviews'])

    def test_fixed_ten_point_bands_and_boundaries(self):
        scores = [1, 3.99, 4, 5.99, 6, 6.99, 7, 7.99, 8, 8.99, 9, 10]
        samples = [dict(HOTEL, place_id=str(i), rating=dict(HOTEL['rating'], score=s))
                   for i, s in enumerate(scores)]
        dist = calculate_statistics(to_dataframe(samples))['hotel_distributions'][0]
        bins = dist['score_bins']
        self.assertEqual([(b['lower'], b['upper']) for b in bins], [(1, 6), (6, 7), (7, 8), (8, 9), (9, 10)])
        self.assertEqual([b['hotels'] for b in bins], [4, 2, 2, 2, 2])
        self.assertEqual([b['upper_inclusive'] for b in bins], [False, False, False, False, True])
        self.assertEqual(sum(b['hotels'] for b in bins), len(scores))

    def test_other_scale_retains_equal_bins(self):
        samples = [dict(HOTEL, place_id=str(i), rating=dict(HOTEL['rating'], score=s, scale_min=0, scale_max=5))
                   for i, s in enumerate([0, 1, 2, 3, 4, 5])]
        bins = calculate_statistics(to_dataframe(samples))['hotel_distributions'][0]['score_bins']
        self.assertEqual([(b['lower'], b['upper']) for b in bins], [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5)])
        self.assertEqual([b['hotels'] for b in bins], [1, 1, 1, 1, 2])

    def test_source_period_and_empty_metric(self):
        s = calculate_statistics(to_dataframe([HOTEL, PAID]))
        rating = s['hotel_rating']['groups'][0]
        self.assertEqual(rating['source_urls'], [HOTEL['rating']['source_url']])
        self.assertEqual(rating['period_start'], HOTEL['rating']['period'].split(' – ')[0])
        self.assertEqual(s['attraction_price']['groups'][0]['period_start'], PAID['price']['observed_at'][:10])
        self.assertIsNone(s['hotel_price']['mean'])
        self.assertEqual(s['attraction_fee_by_source'][0]['source_name'], PAID['source_name'])

    def test_compatibility_and_nonfinite_bounds(self):
        a = to_dataframe([HOTEL, dict(HOTEL, place_id='hotel2', rating=dict(HOTEL['rating'], scale_max=11))])
        self.assertFalse(compare_places(a, a.place_id.tolist())['rating_comparable'])
        for v in (float('nan'), True, '8'):
            with self.assertRaises(ValueError):
                filter_places(a, dict(rating_min=v))


class ExportTests(unittest.TestCase):
    def test_exact_filtered_order_and_no_internal_fields(self):
        records = [dict(p, updated_by='private', note='private') for p in [r for r in HOTELS if r['price'] is None][:4]]
        subset = to_dataframe(records).iloc[[3, 1]]
        result = export_filtered_csv(subset, records, approved_sources={'vihorec'})
        self.assertTrue(result.startswith(b'\xef\xbb\xbf'))
        rows = csv_rows(result)
        self.assertEqual([r['name'] for r in rows], [records[i]['name'] for i in [3, 1]])
        self.assertEqual(set(rows[0]), set(PUBLIC_FIELDS))
        self.assertFalse({'place_id', 'manual_override', 'latitude', 'longitude', 'updated_by'} & rows[0].keys())
        self.assertEqual(rows[0]['price_amount_vnd'], '')
        self.assertIn('CC BY-NC', rows[0]['attribution'])
        self.assertEqual(rows[0]['category'], '')

    def test_permission_includes_secondary_field_sources(self):
        records = [OSM, PAID]
        df = to_dataframe(records)
        for perms in (set(), {'osm'}, {'dn_47_2026'}):
            with self.assertRaises(PermissionError):
                export_filtered_csv(df, records, approved_sources=perms)
        csv_data = export_filtered_csv(df, records, approved_sources={'osm', 'dn_47_2026'})
        self.assertEqual(len(csv_rows(csv_data)), 2)
        self.assertIn('OpenStreetMap', csv_rows(csv_data)[0]['attribution'])
        self.assertIn('47/2026', csv_rows(csv_data)[1]['attribution'])
        with self.assertRaises(PermissionError):
            export_filtered_csv(df.iloc[[1]], [dict(PAID, price=None)], approved_sources={'osm'})

    def test_unknown_secondary_and_mismatched_origin(self):
        changes = [dict(HOTEL, source_id='osm'), dict(HOTEL, rating=dict(HOTEL['rating'], source_url='https://example.org/'))]
        for record in changes:
            with self.assertRaises(PermissionError):
                export_filtered_csv(to_dataframe([record]), [record], approved_sources={'vihorec', 'osm'})

    def test_formula_prefixes_and_quoted_vietnamese(self):
        for name in ('=1+1', ' +2', '-3', '@abc', '＝1', '\tX', '\rA', '\nA', '\ufeff@1', '－1'):
            with self.subTest(name=name):
                p = dict(HOTEL, name=name)
                cell = csv_rows(export_filtered_csv(to_dataframe([p]), [p], approved_sources={'vihorec'}))[0]['name']
                self.assertEqual(cell, '[Text] ' + name)
        name = 'Đà Lạt, "A";\nDòng 2'
        p = dict(HOTEL, name=name)
        self.assertEqual(csv_rows(export_filtered_csv(to_dataframe([p]), [p], approved_sources={'vihorec'}))[0]['name'], name)

    def test_no_partial_export_stale_or_duplicate_ids(self):
        for frame in (to_dataframe([HOTEL, HOTEL]), to_dataframe([OSM])):
            with self.assertRaises(ValueError):
                export_filtered_csv(frame, [HOTEL], approved_sources={'vihorec'})

    def test_empty_has_header(self):
        b = export_filtered_csv(to_dataframe([]), [], approved_sources={'osm'})
        self.assertEqual(csv_rows(b), [])
        self.assertIn('attribution', b.decode('utf-8-sig'))


class MemoryRefreshLog:
    """Test double only: models the required atomic ledger contract in one process.

    NOT a production ledger or evidence of Firestore transaction correctness.
    """
    def __init__(self):
        self.now = 0
        self.runs = {}
        self.latest = {}
        self.lock = Lock()

    def start(self, source, province):
        with self.lock:
            prior_id = self.latest.get(source)
            if prior_id:
                prior = self.runs[prior_id]
                age = self.now - prior['started']
                if age < COOLDOWN_SECONDS or (prior['status'] == 'running' and age < LEASE_SECONDS):
                    raise RefreshBusy('Source busy')
                if prior['status'] == 'running':
                    prior.update(status='expired', finished=self.now)
            run_id = uuid4().hex
            self.runs[run_id] = dict(source=source, province=province, started=self.now,
                                     finished=None, status='running')
            self.latest[source] = run_id
            return run_id

    def finish(self, run_id, status):
        with self.lock:
            run = self.runs[run_id]
            if (run['status'] != 'running' or self.latest[run['source']] != run_id
                    or self.now - run['started'] >= LEASE_SECONDS):
                raise RefreshBusy('Stale run')
            run.update(status=status, finished=self.now)


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.log = MemoryRefreshLog()
        self.old = dict(PAID, updated_at=VERSION)

    def element(self):
        p = self.old
        kind, raw_id = p['external_id'].split('/')
        return dict(type=kind, id=int(raw_id), tags={'tourism': p['category'], 'name': p['name'], 'fee': 'yes'},
                    center={'lat': p['latitude'], 'lon': p['longitude']})

    def run_request(self, **options):
        args = dict(token='test-session', source_id='osm', province=self.old['province'], existing=[self.old],
                    verify_admin=lambda _: {'admin': True, 'uid': 'test-user'}, approved_sources={'osm'}, log=self.log,
                    fetch=lambda *_: {'elements': [self.element()]})
        return request_refresh(**(args | options))

    def test_permissions_before_network(self):
        transport = Mock()
        for changes in [dict(token=''), dict(verify_admin=lambda _: {'admin': False, 'uid': 'u'}),
                        dict(verify_admin=Mock(side_effect=ValueError('expired'))), dict(verify_admin=lambda _: True),
                        dict(source_id='vihorec'), dict(approved_sources=set()), dict(province='Cần Thơ')]:
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                self.run_request(fetch=transport, **changes)
        transport.assert_not_called()

    def test_preview_only_preserves_price_and_curated_address(self):
        result = self.run_request()
        self.assertEqual(result.status, 'preview_ready')
        self.assertEqual(result.import_status, 'not_started')
        self.assertIsNotNone(datetime.fromisoformat(result.fetched_at).utcoffset())
        change = result.plan.updates[0]
        self.assertEqual(change['expected_updated_at'], VERSION)
        self.assertEqual(change['place']['price'], firestore_payload(self.old)['price'])
        self.assertEqual(change['place']['address'], self.old['address'])
        self.assertEqual(change['place']['fee_status'], 'osm_marked_paid')
        self.assertEqual(self.old['fee_status'], PAID['fee_status'])

    def test_manual_override_survives_refresh(self):
        result = self.run_request(existing=[dict(self.old, manual_override=True)])
        self.assertEqual(result.plan.updates, [])
        self.assertEqual(result.plan.skipped[0]['reason'], 'manual_or_unknown_override')

    def test_missing_and_invalid_elements_never_delete(self):
        r = self.run_request(fetch=lambda *_: {'elements': []})
        self.assertEqual(r.missing, [self.old['external_id']])
        self.assertFalse(r.plan.inserts or r.plan.updates)
        elem = self.element()
        elem['center']['lat'] = 80
        other_log = MemoryRefreshLog()
        r = self.run_request(fetch=lambda *_: {'elements': [elem]}, log=other_log)
        self.assertEqual(r.invalid, [self.old['external_id']])
        self.assertEqual(r.plan.counts['would_update'], 0)

    def test_failure_recorded_and_suppresses_retry(self):
        fetch = Mock(return_value={'remark': 'incomplete', 'elements': []})
        with self.assertRaises(SourceError):
            self.run_request(fetch=fetch)
        with self.assertRaises(RefreshBusy):
            self.run_request(fetch=fetch, log=self.log)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(next(iter(self.log.runs.values()))['status'], 'failed')

    def test_concurrent_requests_share_limit(self):
        def start(_):
            try:
                return bool(self.log.start('osm', 'Huế'))
            except RefreshBusy:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(start, range(2))), [False, True])

    def test_source_wide_cooldown_and_expired_lease(self):
        first = self.log.start('osm', 'Huế')
        self.log.now = COOLDOWN_SECONDS
        with self.assertRaises(RefreshBusy):
            self.log.start('osm', 'Đà Nẵng')
        self.log.now = LEASE_SECONDS
        second = self.log.start('osm', 'Đà Nẵng')
        self.assertEqual(self.log.runs[first]['status'], 'expired')
        with self.assertRaises(RefreshBusy):
            self.log.finish(first, 'preview_ready')
        self.assertEqual(self.log.runs[second]['status'], 'running')
        self.log.finish(second, 'failed')
        with self.assertRaises(RefreshBusy):
            self.log.start('osm', 'Huế')
        self.log.now += COOLDOWN_SECONDS
        self.assertTrue(self.log.start('osm', 'Huế'))

    def test_missing_or_failed_ledger_never_calls_network(self):
        fetch = Mock()
        with self.assertRaises(TypeError):
            self.run_request(log=None, fetch=fetch)
        with self.assertRaises(OSError):
            self.run_request(log=Mock(start=Mock(side_effect=OSError('storage'))), fetch=fetch)
        with self.assertRaises(RuntimeError):
            self.run_request(log=Mock(start=Mock(return_value=None)), fetch=fetch)
        fetch.assert_not_called()

    def test_success_with_unconfirmed_finish_is_not_returned(self):
        ledger = Mock(start=Mock(return_value='run'), finish=Mock(side_effect=OSError('storage')))
        with self.assertRaises(OSError):
            self.run_request(log=ledger)
        ledger.finish.assert_called_once_with('run', 'preview_ready')

    def test_query_scope_and_ambiguous_boundary(self):
        boundary = {'type': 'relation', 'id': 123, 'tags': {'name': 'Thành phố Đà Nẵng'}}
        query = Mock(side_effect=[{'elements': [boundary]}, {'elements': [self.element()]}])
        result = fetch_osm_scope('Đà Nẵng', {self.old['external_id']}, query=query)
        self.assertEqual(result['elements'], [self.element()])
        self.assertIn('area(3600000123)', query.call_args_list[1].args[0])
        self.assertIn('way(id:', query.call_args_list[1].args[0])
        for bad in ([], [boundary, dict(boundary, id=124)]):
            with self.assertRaises(SourceError):
                fetch_osm_scope('Đà Nẵng', {self.old['external_id']}, query=lambda _: {'elements': bad})

    def test_partial_or_unrequested_response(self):
        elem = self.element()
        for response in [dict(elements=[elem, elem]), dict(elements=[dict(elem, id=1)]),
                         dict(elements='invalid'), dict(remark='timeout', elements=[])]:
            with self.assertRaises(SourceError):
                self.run_request(fetch=lambda *_: response, log=MemoryRefreshLog())

    def test_rc3_rate_limit_retains_backend_exception(self):
        from urllib.error import HTTPError
        from src.refresh import SourceRateLimited
        opener = Mock()
        opener.open.side_effect = HTTPError('https://example.org', 429, 'rate limited', {}, None)
        with patch('src.refresh.build_opener', return_value=opener), self.assertRaises(SourceRateLimited):
            _query('test')
        opener.open.assert_called_once()

    def test_rc3_stages_preview_before_releasing_lease(self):
        from src.refresh import request_refresh
        def stage(preview):
            self.assertEqual(self.log.runs[preview.run_id]['status'], 'running')
            self.assertEqual(preview.status, 'preview_ready')
        staged = Mock(side_effect=stage)
        result = self.run_request(prepare_preview=staged, reviewed_free=frozenset())
        staged.assert_called_once_with(result)
        self.assertEqual(self.log.runs[result.run_id]['status'], 'preview_ready')

    def test_rc3_failed_stage_records_failure(self):
        staged = Mock(side_effect=OSError('stage failed'))
        with self.assertRaises(OSError):
            self.run_request(prepare_preview=staged)
        self.assertEqual(next(iter(self.log.runs.values()))['status'], 'failed')

    def test_rc3_invalid_source_timestamp_rejected(self):
        with self.assertRaises(SourceError):
            self.run_request(fetch=lambda *_: {'elements': [self.element()],
                             'osm3s': {'timestamp_osm_base': 'invalid'}})
        self.assertEqual(next(iter(self.log.runs.values()))['status'], 'failed')

    def test_http_transport_success_bad_http_and_partial(self):
        def transport(data):
            opener = Mock()
            opener.open.return_value = io.BytesIO(data)
            return opener
        with patch('src.refresh.build_opener', return_value=transport(b'{"elements":[]}')):
            self.assertEqual(_query('test'), {'elements': []})
        for data in [b'not-json', b'{}', b'{"elements":[], "remark":"stopped"}']:
            with patch('src.refresh.build_opener', return_value=transport(data)), self.assertRaises(SourceError):
                _query('test')
        with patch('src.refresh.build_opener', side_effect=OSError('network')), self.assertRaises(SourceError):
            _query('test')
