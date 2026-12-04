"""Publish the public-file inventory after genuine first-use qualification."""
from pathlib import Path
import hashlib
import json
import os


def publish_copy_inventory(candidate: Path, sidecar: dict) -> Path | None:
    if not (candidate / 'instance.ini').is_file():
        return None  # Existing editions retain their previous publication format.
    receipt = sidecar['qualified_record']['build_receipt']
    verified = {row['relative_path']: row for row in receipt['candidate_manifest']['files']}
    info = candidate / 'release-info'
    info.mkdir(exist_ok=True)
    (info / 'distribution.json').write_text(json.dumps({
        'schema_version': 1, 'instance_settings_version': 1,
        'base_image_sha256': receipt['rootfs_sha256'],
    }, indent=2) + '\n', encoding='utf-8')
    allowed_dirs = {'src', 'config', 'contracts', 'engines', 'packaging', 'native',
                    'linux', 'release-info', 'guardian-state'}
    allowed_files = {'AgentRocko.exe', 'AgentRockoRuntime.exe', 'app.json', 'artifact-manifest.json',
        'pyproject.toml', 'webview.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll',
        'instance.ini', 'Create another copy.cmd', 'START HERE.txt', 'agent-rocko.sh',
        'rootfs-component-build-request.json', 'rootfs-component-build-receipt.json',
        'rootfs-component-graph-receipt.json', 'rootfs-component-first-use.json'}
    skip = {'__pycache__', '.git', 'target', 'build', 'node_modules', '.pytest_cache', '.ruff_cache'}
    rows = []
    for folder, dirs, files in os.walk(candidate, followlinks=False):
        relative = Path(folder).relative_to(candidate)
        dirs[:] = [d for d in sorted(dirs) if d not in skip and not d.endswith('.egg-info')]
        if relative == Path('.'):
            dirs[:] = [d for d in dirs if d in allowed_dirs]
            files = [f for f in files if f in allowed_files]
        elif relative == Path('guardian-state'):
            dirs[:] = []
            files = [f for f in files if f in ('active.guard', 'wsl-distro.guard')]
        for name in dirs + files:
            path = Path(folder) / name
            if path.is_symlink() or getattr(path.stat(), 'st_file_attributes', 0) & 0x400:
                raise ValueError('A public inventory cannot traverse a link')
        for name in sorted(files):
            path = Path(folder) / name
            key = path.relative_to(candidate).as_posix()
            if key == 'release-info/package-files.json' or path.suffix in ('.pyc', '.pyo'):
                continue
            if name in ('.env', 'auth.json', '.credentials.json', 'free-ai-keys.env'):
                raise ValueError('Private file found in public source')
            size = path.stat().st_size
            if key in verified:
                if size != verified[key]['bytes']:
                    raise ValueError('Qualified envelope changed before inventory publication')
                digest = verified[key]['sha256']  # Already content-verified by publication.
            else:
                with path.open('rb') as stream:
                    digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            rows.append({'path': key, 'bytes': size, 'sha256': digest})
    output = info / 'package-files.json'
    output.write_text(json.dumps(sorted(rows, key=lambda row: row['path']), indent=2) + '\n', encoding='utf-8')
    return output
