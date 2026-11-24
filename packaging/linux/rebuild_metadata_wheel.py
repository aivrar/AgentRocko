"""Reproduce a hash-locked metadata-only wheel adaptation; execute no package code."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import zipfile


def build_metadata_wheel(spec: dict, publisher_wheel: Path, output_root: Path) -> Path:
    """Build a reviewed derivation; final qualification still verifies its hash."""
    original = publisher_wheel.read_bytes()
    base = spec.get('base_wheel', spec.get('publisher'))
    if hashlib.sha256(original).hexdigest() != base['sha256']:
        raise ValueError('Base wheel hash differs from the reviewed adaptation')
    old_info, new_info = spec['old_dist_info'], spec['new_dist_info']
    entries = {}
    with zipfile.ZipFile(publisher_wheel) as source:
        for name in source.namelist():
            if name.endswith('/') or name == old_info + '/RECORD':
                continue
            data = source.read(name)
            if name == old_info + '/METADATA':
                text = data.decode('utf-8')
                for before, after in spec['record']['changes'].items():
                    if not before.startswith(('Version: ', 'Requires-Python: ', 'Requires-Dist: ')):
                        raise ValueError('Adaptation may change only reviewed dependency/version metadata')
                    if text.count(before + '\n') != 1:
                        raise ValueError('Publisher metadata differs from the reviewed input')
                    text = text.replace(before + '\n', after + '\n')
                for header in spec.get('metadata_header_insertions', []):
                    if not header.startswith('Provides-Extra: ') or '\n' in header or '\r' in header:
                        raise ValueError('Unsupported metadata header insertion')
                    text = text.replace('\n\n', '\n' + header + '\n\n', 1)
                data = text.encode('utf-8')
            entries[name.replace(old_info, new_info, 1)] = data
    entries[new_info + '/AGENT_ROCKO_ADAPTATION.json'] = (json.dumps(spec['record'], indent=2) + '\n').encode()
    records = []
    for name, data in sorted(entries.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()
        records.append(f'{name},sha256={digest},{len(data)}')
    entries[new_info + '/RECORD'] = ('\n'.join(records) + '\n' + new_info + '/RECORD,,\n').encode()
    output_root.mkdir(parents=True, exist_ok=True)
    result = output_root / spec['result']['filename']
    with zipfile.ZipFile(result, 'w', compression=zipfile.ZIP_DEFLATED) as target:
        for name, data in sorted(entries.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(info, data)
    return result


def rebuild(spec_path: Path, publisher_wheel: Path, output_root: Path) -> Path:
    spec = json.loads(spec_path.read_text(encoding='utf-8'))
    result = build_metadata_wheel(spec, publisher_wheel, output_root)
    if hashlib.sha256(result.read_bytes()).hexdigest() != spec['result']['sha256']:
        raise ValueError('Reproduced wheel differs from the qualified artifact')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('publisher_wheel', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    print(rebuild(args.spec, args.publisher_wheel, args.out))
