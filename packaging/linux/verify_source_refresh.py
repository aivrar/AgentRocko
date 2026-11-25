"""Verify the source-only image refresh before/after its offline installation."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import runpy
import sys


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def packages():
    return sorted((dist.metadata['Name'].lower().replace('_', '-'), dist.version)
                  for dist in importlib.metadata.distributions()
                  if dist.metadata['Name'].lower().replace('_', '-') != 'agent-rocko')


def verify_installed_source(rows, installed_source, site_packages):
    for row in rows:
        relative = row['path']
        if digest(installed_source / relative) != row['sha256']:
            raise ValueError(f'installed source differs from merged manifest: {relative}')
        if relative.startswith('src/'):
            target = site_packages / relative.removeprefix('src/')
            if digest(target) != row['sha256']:
                raise ValueError(f'installed runtime differs from merged manifest: {relative}')


def verify_envelope(stage, marker=Path('/etc/agent-rocko-build-id')):
    """A source refresh must retain the installed native/rootfs identity."""
    manifest_path = stage / 'artifact-manifest.json'
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ValueError('source refresh envelope manifest is missing or unsafe')
    raw = manifest_path.read_bytes()
    if not 1 <= len(raw) <= 64 * 1024:
        raise ValueError('source refresh envelope manifest exceeds its byte bound')
    manifest = json.loads(raw)
    rootfs_hash = manifest.get('rootfs_sha256')
    if (manifest.get('schema_version') != '1.0.0'
            or manifest.get('product') != 'agent-rocko'
            or not isinstance(rootfs_hash, str)
            or re.fullmatch(r'[0-9A-Fa-f]{64}', rootfs_hash) is None):
        raise ValueError('source refresh envelope identity is invalid')
    if not marker.is_file() or marker.is_symlink():
        raise ValueError('installed build marker is missing or unsafe')
    expected = f'build-{rootfs_hash.lower()}'
    if marker.read_text(encoding='ascii').strip() != expected:
        raise ValueError('source refresh envelope does not match installed build')
    coherence = runpy.run_path(str(Path(__file__).with_name('verify_source_coherence.py')))
    coherence['verify_release_source'](stage, manifest_path)
    return expected


def verify_dependencies(stage, root):
    """Reject dependency changes before any source-refresh filesystem mutation."""
    for name in ('optional-components.json', 'shared-python-graph.json'):
        if digest(root / 'source/config/product' / name) != digest(stage / 'config/product' / name):
            raise ValueError('source refresh cannot change catalog or graph')
    request_path = root / 'rootfs-component-build-request.json'
    if request_path.is_symlink():
        raise ValueError('source refresh dependency request must be a regular file')
    if not request_path.exists():
        return  # Legacy images have no optional immutable component projection.
    request = json.loads(request_path.read_bytes())
    if request['component_request']['schema_version'] == 2:
        from agent_rocko.mixed_rootfs_runtime import verify_mixed_dependency_requirements
        from agent_rocko.optional_components import load_optional_component_catalog
        from agent_rocko.shared_dependency_graph import SharedPythonGraph
        verify_mixed_dependency_requirements(
            request['component_request'],
            catalog=load_optional_component_catalog(stage / 'config/product/optional-components.json'),
            graph=SharedPythonGraph(json.loads((stage / 'config/product/shared-python-graph.json').read_bytes())),
            repository_root=stage,
        )
    else:
        for row in request['exact_lock_hashes']:
            if digest(stage / row['relative_path']) != row['sha256']:
                raise ValueError('source refresh cannot change approved dependency locks')


def verify(stage, phase):
    if sys.platform != 'linux' or not sys.flags.isolated or sys.version_info[:3] != (3, 14, 7):
        raise ValueError('source refresh requires isolated installed AR CPython 3.14.7')
    if sys.prefix != sys.base_prefix:
        raise ValueError('source refresh refuses a virtual environment')
    root = Path('/usr/local/share/agent-rocko')
    dependency_source = root / 'source' if phase == 'after' else stage
    everyday = runpy.run_path(str(Path(__file__).with_name('verify_everyday_python.py')))
    everyday['verify_everyday'](dependency_source / 'packaging/linux/requirements/qualified-everyday-cp314.lock', report=False)
    if phase == 'dependencies':
        verify_envelope(stage)
        verify_dependencies(stage, root)
        print(json.dumps({'phase':phase, 'dependencies_unchanged':True}))
        return
    request_path = root / 'rootfs-component-build-request.json'
    graph_path = root / 'shared-python-graph-build.json'
    original = json.loads((stage / 'source-refresh-base-receipt.json').read_bytes())
    if (digest(request_path) != original['immutable_request_sha256']
            or digest(graph_path) != original['immutable_graph_receipt_sha256']):
        raise ValueError('source refresh cannot change the immutable dependency proof')
    request = json.loads(request_path.read_bytes())
    verify_dependencies(dependency_source, root)
    snapshot = Path('/tmp/agent-rocko-source-refresh-packages.json')
    if phase == 'before':
        with snapshot.open('x', encoding='utf-8') as stream:
            json.dump(packages(), stream)
        return
    if json.loads(snapshot.read_bytes()) != [list(row) for row in packages()]:
        raise ValueError('source refresh changed dependency distributions')
    provenance = json.loads((stage / 'source-refresh-provenance.json').read_bytes())
    manifest = stage / 'source-refresh-manifest.json'
    if digest(manifest) != provenance['merged_source_manifest_sha256']:
        raise ValueError('merged source manifest changed')
    verify_installed_source(json.loads(manifest.read_bytes()), root / 'source',
                            Path(sys.prefix) / 'lib/python3.14/site-packages')
    from agent_rocko.shared_dependency_graph import SharedPythonGraph
    observation = SharedPythonGraph().observe(request['shared_python_group_ids'])
    if observation['environment_ready'] is not True or observation['plan_digest'] != request['shared_python_plan_digest']:
        raise ValueError('source refresh did not retain the exact dependency graph')
    for name in ('source-refresh-provenance.json', 'source-refresh-manifest.json',
                 'source-refresh-qualification.json', 'source-refresh-input-manifest.json'):
        target = root / name
        if target.exists():
            raise ValueError('source refresh metadata already exists in base image')
        target.write_bytes((stage / name).read_bytes())
    print(json.dumps({'phase': phase, 'source_verified': True,
                      'dependency_packages': len(packages()), 'dependency_rebuild_performed': False}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--phase', required=True, choices=('before', 'after', 'dependencies'))
    args = parser.parse_args()
    try:
        verify(args.stage, args.phase)
    except ValueError as error:
        raise SystemExit(str(error)) from None
