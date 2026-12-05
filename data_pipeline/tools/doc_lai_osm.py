"""Đọc các mã OSM đã có trong danh mục Travelana, giữ nguyên giá trị thẻ gốc."""
import argparse
import csv
import json
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
INPUT = ROOT.parent / 'data' / 'enrichment' / '20261203'
TAGS = ['name','fee','charge','opening_hours','website','addr:housenumber','addr:street','wikidata']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--id', help='Chỉ đọc một mã, ví dụ way/39598493')
    args = parser.parse_args()
    batches = defaultdict(list)
    with (INPUT/'Travelana_1188.csv').open(encoding='utf-8-sig', newline='') as file:
        for row in csv.DictReader(file):
            key = row['external_id']
            if row['kind'] != 'attraction' or (args.id and key != args.id):
                continue
            if not re.fullmatch(r'(node|way|relation)/[0-9]+', key):
                parser.error('Mã OSM sai định dạng')
            typ, num = key.split('/')
            batches[typ].append((num,row))
    if not batches:
        parser.error('Không có mã này trong danh mục')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    path = ROOT / ('osm_doc_lai_' + stamp + '.csv')
    done = 0
    total = 0
    with path.open('x', encoding='utf-8-sig', newline='') as file:
        writer = csv.DictWriter(file,fieldnames=['external_id','place_id','ten_goc','status','source_url','checked_at_utc']+TAGS)
        writer.writeheader()
        for typ, group in batches.items():
            for i in range(0,len(group),50):
                if total:
                    time.sleep(1)
                batch = group[i:i+50]
                url = 'https://api.openstreetmap.org/api/0.6/'+typ+'s.json?'+typ+'s='+','.join(x[0] for x in batch)
                try:
                    request = Request(url,headers={'User-Agent':'TravelanaDataStudy/1.0 (OSM ID lookup)'})
                    with urlopen(request,timeout=30) as res:
                        items = {str(x['id']):x.get('tags',{}) for x in json.load(res)['elements'] if x['type']==typ}
                    error = 'Không thấy mã trong phản hồi'
                except Exception as exc:
                    items, error = {}, str(exc)
                for num,row in batch:
                    found = num in items
                    done += int(found)
                    total += 1
                    values = {k:items.get(num,{}).get(k,'') for k in TAGS}
                    for key, value in list(values.items()):
                        if value.lstrip().startswith(('=','+','-','@')):
                            values[key] = "'" + value
                    writer.writerow(dict(external_id=row['external_id'],place_id=row['place_id'],ten_goc=row['name'],
                        status='Đọc được thẻ OSM' if found else error,source_url='https://www.openstreetmap.org/'+row['external_id'],
                        checked_at_utc=datetime.now(timezone.utc).isoformat(),**values))
                file.flush()
    print(f'Đọc được {done}/{total} mã. Xem {path}')
    print('© OpenStreetMap contributors, ODbL. https://www.openstreetmap.org/copyright')


if __name__=='__main__':
    main()
