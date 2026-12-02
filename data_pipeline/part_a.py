"""Command-line entry points to the local Part A handoff."""
import argparse
import csv
import json
import os
import sys
import tempfile
from pathlib import Path

from src.analytics import calculate_statistics, filter_places, to_dataframe
from src.export import export_filtered_csv
from src.import_adapter import preview_import, read_import
from src.permissions import load_permissions

ROOT = Path(__file__).resolve().parent


def _write_complete(target, data):
    target = Path(target)
    fd, filename = tempfile.mkstemp(dir=target.parent)
    tmp = Path(filename)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _existing_files(paths):
    records = []
    for path in paths:
        rows = read_import(path)
        if path.suffix.lower() == '.csv':
            plan = preview_import(rows)
            if plan.rejected or plan.skipped:
                raise ValueError('Tập hiện có chứa bản ghi lỗi hoặc trùng.')
            rows = plan.inserts
        records.extend(rows)
    return records


def main(argv=None):
    p = argparse.ArgumentParser(description='Vietnam Travel Analytics — dữ liệu và phân tích')
    commands = p.add_subparsers(dest='command', required=True)
    preview = commands.add_parser('preview', help='Xem trước tệp nhập')
    preview.add_argument('files', type=Path, nargs='+')
    preview.add_argument('--existing', nargs='*', type=Path, default=[])
    preview.add_argument('--mode', choices=('skip', 'update'), default='skip')
    stats = commands.add_parser('stats', help='Thống kê trên tập đã lọc')
    export = commands.add_parser('export', help='Xuất tập đã lọc theo quyền nguồn đã cấu hình')
    for sub in (stats, export):
        sub.add_argument('--handoff', type=Path, default=ROOT / 'handoff')
        sub.add_argument('--kind', choices=('hotel', 'attraction'))
        for name in ('province', 'area', 'category', 'query', 'fee-status', 'rating-source', 'price-unit', 'price-conditions'):
            sub.add_argument('--' + name)
        for name in ('price-min', 'price-max', 'rating-min', 'rating-max'):
            sub.add_argument('--' + name, type=float)
    export.add_argument('--output', type=Path, required=True)
    args = p.parse_args(argv)
    try:
        if args.command == 'preview':
            rows = [r for path in args.files for r in read_import(path)]
            existing = _existing_files(args.existing)
            plan = preview_import(rows, existing, mode=args.mode)
            result = {'status': 'preview_only', 'counts': plan.counts, 'coverage': plan.coverage,
                      'rejected': plan.rejected}
        else:
            records = read_import(args.handoff / 'hotels.json') + read_import(args.handoff / 'attractions.json')
            df = filter_places(to_dataframe(records), vars(args))
            if args.command == 'stats':
                result = calculate_statistics(df)
            else:
                perms = load_permissions(ROOT / 'config/source_permissions.json')
                data = export_filtered_csv(df, records, approved_sources=perms['public_csv'])
                _write_complete(args.output, data)
                result = {'records': len(df), 'file': str(args.output)}
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
