"""The release inventory remains public after a native first-start check."""
import hashlib
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('portable_inventory', ROOT / 'packaging/portable_inventory.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_inventory_excludes_used_state_and_keeps_qualified_envelope(tmp_path):
    public = ['instance.ini', 'AgentRocko.exe', 'linux/rootfs.tar.gz', 'guardian-state/active.guard',
              'guardian-state/wsl-distro.guard', 'src/module.py', 'packaging/build-portable.ps1']
    private = ['state/accounts.json', 'storage/models.vhdx', 'cache/browser/profile',
               'guardian-state/wsl-generations/generation-1/ext4.vhdx', 'guardian-state/status.json',
               'native/windows_guardian/target/release/test.exe', 'src/__pycache__/module.pyc']
    for name in public + private:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(name.encode())
    image = tmp_path / 'linux/rootfs.tar.gz'
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    proof = {'qualified_record': {'build_receipt': {'rootfs_sha256': digest,
        'candidate_manifest': {'files': [{'relative_path': 'linux/rootfs.tar.gz',
            'bytes': image.stat().st_size, 'sha256': digest}]}}}}
    output = module.publish_copy_inventory(tmp_path, proof)
    rows = json.loads(output.read_text())
    names = {row['path'] for row in rows}
    assert set(public) <= names and not set(private) & names
    assert 'release-info/distribution.json' in names
    assert next(row for row in rows if row['path'] == 'linux/rootfs.tar.gz')['sha256'] == digest
