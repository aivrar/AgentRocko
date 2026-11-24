"""Exercise Windows refresh preflight with small real files, never WSL/imports."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')
    return digest(path)


@unittest.skipUnless(os.name == 'nt', 'Windows packaging boundary')
class PortableSourceRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base, self.source = self.root / 'base', self.root / 'qualified'
        self.base.mkdir()
        self.source.mkdir()
        for relative in ('pyproject.toml', 'config/product/optional-components.json',
                         'config/product/shared-python-graph.json', 'engines/omni/server/example.py',
                         'engines/comfy/bridge.py',
                         'packaging/linux/requirements/example.lock',
                         'packaging/linux/setup.sh', 'packaging/linux/verify_source_refresh.py',
                         'src/agent_rocko/__init__.py', 'src/vme_core/__init__.py',
                         'src/vme_core/render_plan.py', 'src/audiogen/__init__.py',
                         'src/tts_audio_core/__init__.py', 'native/windows_host/main.c',
                         'native/windows_guardian/Cargo.toml', 'native/windows_guardian/Cargo.lock',
                         'native/windows_guardian/src/main.rs'):
            for folder in (self.base, self.source):
                target = folder / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(relative, encoding='utf-8')
        for relative in ('AgentRocko.exe', 'AgentRockoRuntime.exe', 'webview.dll',
                         'app.json', 'linux/rootfs.setup_hash', 'linux/rootfs.tar.gz'):
            path = self.base / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode())
        native = {
            'schema_version': 1, 'tests_passed': True,
            'source_files': [{'path': 'main.c', 'sha256': digest(self.base / 'native/windows_host/main.c')}],
            'files': [{'path': label, 'bytes': (self.base / name).stat().st_size,
                       'sha256': digest(self.base / name)} for label, name in (
                ('Release/AgentRockoRuntime.exe', 'AgentRockoRuntime.exe'),
                ('_deps/webview-build/core/Release/webview.dll', 'webview.dll'))],
        }
        native_path = self.root / 'native.json'
        native_hash = write_json(native_path, native)
        image_hash = digest(self.base / 'linux/rootfs.tar.gz')
        artifact_hash = write_json(self.base / 'artifact-manifest.json', {
            'rootfs_sha256': image_hash, 'windows_guardian_sha256': digest(self.base / 'AgentRocko.exe'),
        })
        request_hash = write_json(self.base / 'rootfs-component-build-request.json', {
            'exact_lock_hashes': [{'relative_path': 'packaging/linux/requirements/example.lock'}],
            'component_request': {'dependency_identities': [
                {'kind': 'bundled_source', 'source': 'engines/omni/server'},
            ]},
        })
        graph_hash = write_json(self.base / 'rootfs-component-graph-receipt.json', {})
        files = ['AgentRockoRuntime.exe', 'app.json', 'artifact-manifest.json',
                 'linux/rootfs.setup_hash', 'linux/rootfs.tar.gz', 'webview.dll']
        receipt_hash = write_json(self.base / 'rootfs-component-build-receipt.json', {
            'schema_version': 1, 'portable_envelope_built': True, 'rootfs_sha256': image_hash,
            'candidate_build_id': 'build-' + image_hash, 'artifact_manifest_sha256': artifact_hash,
            'immutable_request_sha256': request_hash, 'immutable_graph_receipt_sha256': graph_hash,
            'candidate_manifest': {'files': [{'relative_path': name, 'sha256': digest(self.base / name),
                                            'bytes': (self.base / name).stat().st_size} for name in files]},
        })
        relocated = self.root / 'relocated.json'
        relocated_hash = write_json(relocated, {'status': 'passed',
            'qualification': 'agent-rocko-relocated-portable-backend', 'artifact': {'sha256': image_hash}})
        self.manifest_path = self.root / 'source.json'
        self.qual_path = self.root / 'qualification.json'
        self.options = {
            'BaseCandidate': str(self.base), 'BaseBuildReceiptSha256': receipt_hash,
            'BaseRelocatedEvidence': str(relocated), 'BaseRelocatedEvidenceSha256': relocated_hash,
            'QualifiedSource': str(self.source), 'QualifiedSourceManifest': str(self.manifest_path),
            'SourceQualificationReceipt': str(self.qual_path),
            'NativeBuildReceipt': str(native_path), 'NativeBuildReceiptSha256': native_hash,
        }
        self.seal_source()

    def qualified_native_host(self):
        root = self.root / 'tested-host'
        source = root / 'native/windows_host/main.c'
        source.parent.mkdir(parents=True)
        source.write_text('tested replacement host')
        runtime, webview = root / 'AgentRockoRuntime.exe', root / 'webview.dll'
        runtime.write_bytes(b'tested runtime binary')
        webview.write_bytes(b'tested webview binary')
        receipt = self.root / 'tested-native-build.json'
        receipt_hash = write_json(receipt, {'schema_version': 1, 'tests_passed': True,
            'source_files': [{'path': 'main.c', 'sha256': digest(source)}],
            'files': [{'path': label, 'bytes': binary.stat().st_size, 'sha256': digest(binary)}
                      for label, binary in [('Release/AgentRockoRuntime.exe', runtime),
                          ('_deps/webview-build/core/Release/webview.dll', webview)]]})
        self.options.update(NativeSourceRoot=str(root), NativeRuntimeExe=str(runtime), NativeWebViewDll=str(webview),
                            NativeBuildReceipt=str(receipt), NativeBuildReceiptSha256=receipt_hash)
        return root, runtime, webview, receipt

    def seal_source(self):
        rows = [{'path': path.relative_to(self.source).as_posix(), 'sha256': digest(path)}
                for path in sorted(self.source.rglob('*')) if path.is_file()]
        manifest_hash = write_json(self.manifest_path, rows)
        self.options['QualifiedSourceManifestSha256'] = manifest_hash
        self.options['SourceQualificationReceiptSha256'] = write_json(self.qual_path, {
            'schema_version': 1, 'status': 'qualified', 'source_manifest_sha256': manifest_hash,
        })

    def qualified_guardian(self):
        bundle = self.root / 'qualified-guardian'
        bundle.mkdir()
        binary = bundle / 'AgentRocko.exe'
        binary.write_bytes(b'qualified new guardian')
        rows = []
        for path in sorted((self.source / 'native/windows_guardian').rglob('*')):
            if path.is_file():
                path.write_bytes(path.read_bytes() + b' reviewed guardian change')
                relative = path.relative_to(self.source).as_posix()
                copied = bundle / relative
                copied.parent.mkdir(parents=True, exist_ok=True)
                copied.write_bytes(path.read_bytes())
                rows.append({'path': relative, 'sha256': digest(path)})
        identity = {'guardian_id': 'agent-rocko.windows-guardian/1',
                    'sha256': digest(binary), 'bytes': binary.stat().st_size}
        native = write_json(bundle / 'native-qualification.json', {'status': 'passed', 'guardian': identity})
        release_hash = write_json(bundle / 'qualification.json', {
            'schema_version': 1, 'binary': identity, 'source_files': rows, 'qualification_sha256': native})
        self.options.update(GuardianBundle=str(bundle), GuardianBundleSha256=release_hash)
        self.seal_source()
        return bundle

    def test_explicit_qualified_guardian_copies_its_sources_and_retains_the_native_host(self):
        bundle = self.qualified_guardian()
        result = self.run_preflight(copy=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = self.root / 'stage'
        self.assertEqual((stage / 'native/windows_guardian/src/main.rs').read_bytes(),
                         (bundle / 'native/windows_guardian/src/main.rs').read_bytes())
        self.assertEqual((stage / 'native/windows_host/main.c').read_bytes(),
                         (self.base / 'native/windows_host/main.c').read_bytes())
        value = json.loads(result.stdout)
        self.assertTrue(value['guardian_replaced'])
        self.assertNotIn('unchanged_guardian_sha256', value)
        self.assertEqual(value['selected_guardian_sha256'], digest(bundle / 'AgentRocko.exe'))

    def test_qualified_guardian_refuses_changed_binary_source_or_native_proof(self):
        bundle = self.qualified_guardian()
        for relative in ('AgentRocko.exe', 'native/windows_guardian/src/main.rs', 'native-qualification.json'):
            with self.subTest(relative=relative):
                path = bundle / relative
                before = path.read_bytes()
                path.write_bytes(before + b' tampered')
                result = self.run_preflight()
                path.write_bytes(before)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / 'stage').exists())

    def test_guardian_bundle_requires_complete_arguments_and_compiled_source_set(self):
        self.qualified_guardian()
        expected = self.options.pop('GuardianBundleSha256')
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('supplied together', result.stderr)
        self.options['GuardianBundleSha256'] = expected
        (self.source / 'native/windows_guardian/src/uncompiled.rs').write_bytes(b'new code')
        self.seal_source()
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('source set is incomplete', result.stderr)

    def run_preflight(self, *, copy=False, prelude=""):
        options = self.root / 'arguments.json'
        write_json(options, self.options)
        script = self.root / 'check.ps1'
        script.write_text("""
param([string]$Repository, [string]$Arguments, [string]$Stage)
$ErrorActionPreference='Stop'
__PRELUDE__
. (Join-Path $Repository 'packaging/windows/native_source_identity.ps1')
. (Join-Path $Repository 'packaging/windows/portable_source_refresh.ps1')
$inputValue=Get-Content -Raw -LiteralPath $Arguments | ConvertFrom-Json
$parameters=@{}
foreach($row in $inputValue.PSObject.Properties) { $parameters[$row.Name]=$row.Value }
$result=Read-PortableSourceRefresh @parameters
if($Stage) { New-Item -ItemType Directory -Path $Stage | Out-Null; Copy-PortableRefreshSource $result $Stage }
$result.Provenance | ConvertTo-Json -Depth 5
""".replace('__PRELUDE__', prelude), encoding='utf-8')
        return subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File', str(script),
                               '-Repository', str(ROOT), '-Arguments', str(options),
                               '-Stage', str(self.root / 'stage') if copy else ''],
                              capture_output=True, text=True, timeout=20)

    def test_validated_merge_preserves_candidate_native_and_qualified_code(self):
        (self.source / 'native/windows_host/main.c').write_text('later unrelated native source')
        (self.source / 'src/agent_rocko/__init__.py').write_text('qualified later Python')
        (self.source / 'src/vme_core/render_plan.py').write_text('qualified VME adaptation')
        (self.source / 'engines/comfy/bridge.py').write_text('qualified AR bridge adaptation')
        self.seal_source()
        result = self.run_preflight(copy=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = self.root / 'stage'
        self.assertEqual((stage / 'native/windows_host/main.c').read_bytes(),
                         (self.base / 'native/windows_host/main.c').read_bytes())
        self.assertEqual((stage / 'src/agent_rocko/__init__.py').read_text(), 'qualified later Python')
        self.assertEqual((stage / 'src/vme_core/render_plan.py').read_text(), 'qualified VME adaptation')
        self.assertEqual((stage / 'src/audiogen/__init__.py').read_bytes(), (self.source / 'src/audiogen/__init__.py').read_bytes())
        self.assertEqual((stage / 'src/tts_audio_core/__init__.py').read_bytes(), (self.source / 'src/tts_audio_core/__init__.py').read_bytes())
        self.assertEqual((stage / 'engines/comfy/bridge.py').read_text(), 'qualified AR bridge adaptation')
        self.assertEqual(digest(stage / 'config/product/native-host-build-receipt.json'),
                         self.options['NativeBuildReceiptSha256'])
        self.assertEqual((stage / 'native/windows_guardian/src/main.rs').read_bytes(),
                         (self.base / 'native/windows_guardian/src/main.rs').read_bytes())
        provenance = json.loads(result.stdout)
        self.assertFalse(provenance['native_host_replaced'])
        self.assertEqual(provenance['selected_native_runtime_sha256'], digest(self.base / 'AgentRockoRuntime.exe'))
        self.assertEqual(provenance['unchanged_guardian_sha256'], digest(self.base / 'AgentRocko.exe'))

    def test_reviewed_host_replacement_preserves_base_guardian_and_dependency_inputs(self):
        root, runtime, webview, receipt = self.qualified_native_host()
        foreign_guardian = root / 'native/windows_guardian/src/main.rs'
        foreign_guardian.parent.mkdir(parents=True)
        foreign_guardian.write_bytes(b'not selected guardian source')
        result = self.run_preflight(copy=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = self.root / 'stage'
        self.assertEqual((stage / 'native/windows_host/main.c').read_bytes(),
                         (root / 'native/windows_host/main.c').read_bytes())
        self.assertEqual((stage / 'native/windows_guardian/src/main.rs').read_bytes(),
                         (self.base / 'native/windows_guardian/src/main.rs').read_bytes())
        self.assertEqual(digest(stage / 'config/product/native-host-build-receipt.json'), digest(receipt))
        self.assertEqual(digest(stage / 'config/product/shared-python-graph.json'),
                         digest(self.base / 'config/product/shared-python-graph.json'))
        provenance = json.loads(result.stdout)
        self.assertTrue(provenance['native_host_replaced'])
        self.assertFalse(provenance['dependency_rebuild_performed'])
        self.assertEqual(provenance['selected_native_runtime_sha256'], digest(runtime))
        self.assertEqual(provenance['selected_native_webview_sha256'], digest(webview))
        self.assertEqual(provenance['unchanged_guardian_sha256'], digest(self.base / 'AgentRocko.exe'))
        self.assertEqual(provenance['native_build_receipt_sha256'], digest(receipt))

    def test_native_host_partial_inputs_are_rejected(self):
        self.qualified_native_host()
        for field in ('NativeSourceRoot', 'NativeRuntimeExe', 'NativeWebViewDll'):
            with self.subTest(field=field):
                original = self.options.pop(field)
                result = self.run_preflight()
                self.options[field] = original
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('must be supplied together', result.stderr)

    def test_unshipped_guardian_override_is_not_accepted(self):
        self.options['GuardianSourceRoot'] = str(self.source)
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('GuardianSourceRoot', result.stderr)

    def test_native_host_replacement_rejects_wrong_binary_source_and_unreviewed_members(self):
        root, runtime, webview, _receipt = self.qualified_native_host()
        for target, content, expected in (
            (runtime, b'wrong runtime', 'Native binary differs'),
            (webview, b'wrong webview', 'Native binary differs'),
            (root / 'native/windows_host/main.c', b'wrong source', 'Native source differs'),
            (root / 'native/windows_host/extra.c', b'unreviewed source', 'Native source inventory differs'),
        ):
            with self.subTest(target=str(target)):
                original = target.read_bytes() if target.exists() else None
                target.write_bytes(content)
                result = self.run_preflight()
                if original is None:
                    target.unlink()
                else:
                    target.write_bytes(original)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)

    def test_native_host_receipt_requires_passing_tests_and_reviewed_hash(self):
        _root, _runtime, _webview, receipt = self.qualified_native_host()
        value = json.loads(receipt.read_bytes())
        value['tests_passed'] = False
        write_json(receipt, value)
        changed = self.run_preflight()
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn('Native receipt differs', changed.stderr)
        self.options['NativeBuildReceiptSha256'] = digest(receipt)
        failed = self.run_preflight()
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('must record a tested', failed.stderr)

    def test_qualification_must_bind_manifest(self):
        self.options['SourceQualificationReceiptSha256'] = write_json(self.qual_path, {
            'schema_version': 1, 'status': 'qualified', 'source_manifest_sha256': '0' * 64,
        })
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bind the exact', result.stderr)

    def test_qualified_asset_bundle_accepts_byte_limit_and_rejects_oversize_before_hash(self):
        original_bytes = sum(p.stat().st_size for p in self.source.rglob('*') if p.is_file())
        payload = self.source / 'config/product/python-wheels/qualified-large.whl'
        payload.parent.mkdir(parents=True)
        payload.write_bytes(b'qualified offline runtime fixture')
        self.seal_source()
        # Simulate filesystem lengths at the boundary. Hashes and all other
        # preflight behavior still use real files; avoid a 16-GiB test allocation.
        def size_report(size):
            return r"""
function Get-Item {
    param([string]$LiteralPath, [switch]$Force)
    $item = Microsoft.PowerShell.Management\Get-Item -LiteralPath $LiteralPath -Force:$Force
    if ($LiteralPath.EndsWith('qualified-large.whl')) {
        $copy = $item | Select-Object *; $copy.Length = __SIZE__; return $copy
    }
    return $item
}
""".replace('__SIZE__', str(size))
        result = self.run_preflight(prelude=size_report(16 * 1024**3 - original_bytes))
        self.assertEqual(result.returncode, 0, result.stderr)
        payload.write_bytes(b'tampered; size refusal must precede hash refusal')
        result = self.run_preflight(prelude=size_report(16 * 1024**3 + 1))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Frozen source exceeds the supported byte bound', result.stderr)
        self.assertNotIn('Frozen qualified source changed', result.stderr)

    def test_frozen_source_tampering_rejected(self):
        (self.source / 'src/agent_rocko/__init__.py').write_text('unreviewed mutation')
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Frozen qualified source changed', result.stderr)

    def test_reviewed_dependency_change_still_refused(self):
        (self.source / 'config/product/optional-components.json').write_text('another catalog')
        self.seal_source()
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('dependency or install contract', result.stderr)

    def test_native_and_base_tampering_rejected(self):
        for relative, error in [('native/windows_host/main.c', 'Native source differs'),
                                ('AgentRockoRuntime.exe', 'Base envelope differs'),
                                ('rootfs-component-graph-receipt.json', 'identity or size differs')]:
            with self.subTest(relative=relative):
                target = self.base / relative
                original = target.read_bytes()
                target.write_bytes(b'changed')
                result = self.run_preflight()
                target.write_bytes(original)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)

    def test_request_bound_payload_content_and_membership_stay_exact(self):
        target = self.source / 'engines/omni/server/example.py'
        original = target.read_bytes()
        target.write_bytes(b'changed protected code')
        self.seal_source()
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('dependency or install contract', result.stderr)
        target.write_bytes(original)
        extra = target.with_name('added.py')
        extra.write_bytes(b'new protected file')
        self.seal_source()
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('add or remove request-bound payloads', result.stderr)

    def test_source_manifest_cannot_omit_shipped_packages(self):
        manifest = json.loads(self.manifest_path.read_bytes())
        manifest = [row for row in manifest if not row['path'].startswith('src/vme_core/')]
        manifest_hash = write_json(self.manifest_path, manifest)
        self.options['QualifiedSourceManifestSha256'] = manifest_hash
        self.options['SourceQualificationReceiptSha256'] = write_json(self.qual_path, {
            'schema_version': 1, 'status': 'qualified', 'source_manifest_sha256': manifest_hash,
        })
        result = self.run_preflight()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('omits a shipped source file', result.stderr)

    def test_installed_verification_catches_vme_package_drift(self):
        verifier = runpy.run_path(str(ROOT / 'packaging/linux/verify_source_refresh.py'))
        runtime = self.root / 'site-packages'
        rows = []
        for relative in ('src/vme_core/render_plan.py', 'src/audiogen/__init__.py', 'src/tts_audio_core/__init__.py'):
            target = runtime / relative.removeprefix('src/')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((self.source / relative).read_bytes())
            rows.append({'path': relative, 'sha256': digest(self.source / relative)})
        verifier['verify_installed_source'](rows, self.source, runtime)
        (runtime / 'vme_core/render_plan.py').write_bytes(b'older installed VME')
        with self.assertRaisesRegex(ValueError, 'installed runtime differs.*vme_core'):
            verifier['verify_installed_source'](rows, self.source, runtime)


if __name__ == '__main__':
    unittest.main()
