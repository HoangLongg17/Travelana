"""Read the team's server-side source decisions. Empty lists disable the actions."""
import json
from pathlib import Path

from src.export import CREDITS


def load_permissions(path):
    value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict) or set(value) != {'public_csv', 'api_refresh'}:
        raise ValueError('Tệp quyền nguồn thiếu hoặc sai khóa.')
    result = {}
    for key, allowed in [('public_csv', set(CREDITS)), ('api_refresh', {'osm'})]:
        ids = value[key]
        if not isinstance(ids, list) or not all(isinstance(i, str) and i in allowed for i in ids):
            raise ValueError('Tệp quyền nguồn có giá trị không hợp lệ.')
        result[key] = frozenset(ids)
    return result
