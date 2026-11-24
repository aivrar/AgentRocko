"""Only a matching fresh native test may clear a prepared delivery marker."""
import hashlib
import json
from pathlib import Path


def digest(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Native publication requires a plain file')
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def finalize_native_release(master, tested_copy, evidence):
    master, tested_copy = Path(master), Path(tested_copy)
    required = ('passed', 'native_webview2', 'successful_fresh_import', 'import_completeness_passed',
                'empty_accounts_and_routes')
    if any(evidence.get(key) is not True for key in required) or evidence.get('inherited_administrator_context') is not False:
        raise ValueError('A fresh non-elevated native qualification is required')
    if evidence.get('shutdown_http') != 200 or evidence.get('exit_code') != 0 or evidence.get('page_errors') != []:
        raise ValueError('Native shutdown or UI qualification is incomplete')
    expected = evidence.get('publication_files', {})
    names = ('AgentRocko.exe', 'AgentRockoRuntime.exe', 'artifact-manifest.json',
             'rootfs-component-first-use.json')
    if set(expected) != set(names):
        raise ValueError('Native publication envelope is incomplete')
    # These are small exact envelope files. Their manifest and first-use proof
    # bind the already verified immutable archive, without reading it again.
    for root in (master, tested_copy):
        for name in names:
            if digest(root / name) != expected[name]:
                raise ValueError('Native qualification belongs to a different envelope')
    if digest(tested_copy / 'instance.ini') != evidence.get('qualified_copy_profile_sha256'):
        raise ValueError('Native qualification belongs to another copy profile')
    for root in (master, tested_copy):
        (root / 'release-info/native-first-start.json').write_text(json.dumps(evidence, indent=2)+'\n', encoding='utf-8')
        marker = root / 'PREPARING.txt'
        if marker.is_symlink():
            raise ValueError('Prepared release marker is unsafe')
        marker.unlink(missing_ok=True)
