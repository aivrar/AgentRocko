"""Qualified-base request preflight and immutable-Python guards, without WSL."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

from tests.foundation.test_portable_source_refresh import (
    ROOT, PortableSourceRefreshTests, digest, write_json,
)

CONSTRAINTS = "packaging/linux/requirements/qualified-foundation-cp314.lock"


@unittest.skipUnless(os.name == "nt", "Windows packaging boundary")
class PortableDependencyUpdateTests(unittest.TestCase):
    def setUp(self):
        self.fixture = PortableSourceRefreshTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.options = {**f.options}
        for root in (f.base, f.source):
            (root / "packaging/linux/requirements/qualified-core-cp314.lock").write_text("fixed core")
            (root / CONSTRAINTS).write_text("# Qualified constraints\nNumPy==2.0\ntorch_c_dlpack_ext==0.1.5\n")
        (f.source / "packaging/linux/verify_dependency_update.py").write_text("qualified verifier")
        self.base_request = {
            "request_sha256": "a" * 64, "shared_python_group_ids": ["python.example"],
            "exact_lock_hashes": [{"owner_id": "python.example", "relative_path": "packaging/linux/requirements/example.lock",
                                   "sha256": digest(f.base / "packaging/linux/requirements/example.lock")},
                                  {"owner_id": "shared-python.constraints", "relative_path": CONSTRAINTS,
                                   "sha256": digest(f.base / CONSTRAINTS)}],
            "component_request": {"dependency_identities": [{"kind": "bundled_source", "source": "engines/omni/server"}]},
        }
        request_hash = write_json(f.base / "rootfs-component-build-request.json", self.base_request)
        receipt_path = f.base / "rootfs-component-build-receipt.json"
        receipt = json.loads(receipt_path.read_text())
        receipt.update(immutable_request_sha256=request_hash, receipt_sha256="c" * 64)
        self.options["BaseBuildReceiptSha256"] = write_json(receipt_path, receipt)
        f.options["BaseBuildReceiptSha256"] = self.options["BaseBuildReceiptSha256"]
        qualification = f.root / "base-qualification.json"
        self.qualification = {
            "status": "passed", "qualifier_id": "agent-rocko.rootfs-component-qualifier/1",
            "rootfs_sha256": receipt["rootfs_sha256"], "candidate_build_id": receipt["candidate_build_id"],
            "build_receipt_sha256": receipt["receipt_sha256"],
            "checks": {key: True for key in ("fresh_portable", "relocated_runtime", "pip_check",
                       "graph_environment", "immutable_request", "immutable_graph_receipt", "owned_cleanup")},
        }
        self.options.pop("BaseRelocatedEvidence")
        self.options.pop("BaseRelocatedEvidenceSha256")
        self.options["BaseQualificationEvidence"] = str(qualification)
        self.options["BaseQualificationEvidenceSha256"] = write_json(qualification, self.qualification)
        self.updated = copy.deepcopy(self.base_request)
        self.updated.update(request_sha256="b" * 64, builder_entrypoint="packaging/build-portable.ps1",
                            builder_id="agent-rocko.portable-rootfs-builder/1")
        self.updated["shared_python_group_ids"].append("python.vme-midi")
        self.request_path = f.root / "new-request.json"
        self.options["RootfsBuildRequest"] = str(self.request_path)
        self.seal()

    def seal(self):
        f = self.fixture
        f.seal_source()
        self.options.update({name: f.options[name] for name in ("QualifiedSourceManifestSha256", "SourceQualificationReceiptSha256")})
        self.options["RootfsBuildRequestFileSha256"] = write_json(self.request_path, self.updated)

    def run_update(self):
        f = self.fixture
        options = f.root / "update-input.json"
        write_json(options, self.options)
        script = f.root / "update.ps1"
        script.write_text("""
param([string]$Repository,[string]$Inputs)
$ErrorActionPreference='Stop'
. (Join-Path $Repository 'packaging/windows/native_source_identity.ps1')
. (Join-Path $Repository 'packaging/windows/portable_source_refresh.ps1')
. (Join-Path $Repository 'packaging/windows/portable_dependency_update.ps1')
$value=Get-Content -LiteralPath $Inputs -Raw|ConvertFrom-Json
$parameters=@{}
foreach($row in $value.PSObject.Properties){$parameters[$row.Name]=$row.Value}
$result=Read-PortableDependencyUpdate @parameters
@{request=$result.RequestPath;provenance=$result.Provenance}|ConvertTo-Json -Depth 5
""", encoding="utf-8")
        return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script),
                               "-Repository", str(ROOT), "-Inputs", str(options)],
                              capture_output=True, text=True, timeout=20, check=False)

    def test_new_request_allows_reviewed_payload_catalog_and_packaging_changes(self):
        f = self.fixture
        for name in ("engines/omni/server/example.py", "pyproject.toml", "config/product/optional-components.json"):
            (f.source / name).write_text("new qualified " + name)
        self.seal()
        result = self.run_update()
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value["request"], str(self.request_path))
        self.assertTrue(value["provenance"]["dependency_rebuild_performed"])
        self.assertTrue(value["provenance"]["retained_python_required"])
        self.assertEqual(value["provenance"]["new_request_sha256"], self.updated["request_sha256"])

    def test_removal_or_retained_lock_migration_rejected(self):
        initial = copy.deepcopy(self.updated)
        for defect in ("remove", "migrate"):
            with self.subTest(defect=defect):
                self.updated = copy.deepcopy(initial)
                if defect == "remove":
                    self.updated["shared_python_group_ids"].remove("python.example")
                else:
                    self.updated["exact_lock_hashes"][0]["sha256"] = "f" * 64
                self.seal()
                result = self.run_update()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("cannot", result.stderr)

    def test_failed_or_other_image_base_evidence_rejected(self):
        for defect in ("failed", "identity"):
            with self.subTest(defect=defect):
                value = copy.deepcopy(self.qualification)
                if defect == "failed":
                    value["checks"]["fresh_portable"] = False
                else:
                    value["rootfs_sha256"] = "0" * 64
                self.options["BaseQualificationEvidenceSha256"] = write_json(Path(self.options["BaseQualificationEvidence"]), value)
                self.assertNotEqual(self.run_update().returncode, 0)

    def test_same_request_and_unqualified_source_drift_rejected(self):
        self.updated["request_sha256"] = self.base_request["request_sha256"]
        self.seal()
        self.assertNotEqual(self.run_update().returncode, 0)
        self.updated["request_sha256"] = "b" * 64
        self.seal()
        (self.fixture.source / "pyproject.toml").write_text("unqualified source drift")
        self.assertNotEqual(self.run_update().returncode, 0)

    def test_conflicting_modes_fail_before_any_builder_work(self):
        command = "& '" + str(ROOT / "packaging/build-portable.ps1") + "' -SourceRefresh @{} -DependencyUpdate @{}"
        result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command],
                                capture_output=True, text=True, timeout=10, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("mutually exclusive", result.stderr)

    def set_constraints(self, payload):
        path = self.fixture.source / CONSTRAINTS
        path.write_text(payload)
        self.updated["exact_lock_hashes"][1]["sha256"] = digest(path)
        self.seal()

    def test_additive_constraints_accept_normalized_retained_pins_but_source_refresh_rejects(self):
        self.set_constraints("numpy==2.0\ntorch-c-dlpack-ext==0.1.5\n# New qualified root\nnew-root==1.2.3.post1+cpu\n")
        updated = self.run_update()
        self.assertEqual(updated.returncode, 0, updated.stderr)
        refreshed = self.fixture.run_preflight()
        self.assertNotEqual(refreshed.returncode, 0)
        self.assertRegex(refreshed.stderr, r"change a dependency or install\s+contract")

    def test_constraints_reject_removal_version_changes_duplicates_and_non_pins(self):
        retained = "numpy==2.0\ntorch_c_dlpack_ext==0.1.5\n"
        defects = {
            "removed": "numpy==2.0\n",
            "version": retained.replace("numpy==2.0", "numpy==3.0"),
            "duplicate": retained + "torch-c-dlpack-ext==0.1.5\n",
            "wildcard": retained + "new==1.*\n",
            "marker": retained + 'new==1.0;python_version>="3.14"\n',
            "url": retained + "new @ https://example.test/new.whl\n",
            "option": retained + "--extra-index-url https://example.test/\n",
            "range": retained + "new>=1.0\n",
            "arbitrary": retained + "new===1.0\n",
        }
        for name, payload in defects.items():
            with self.subTest(defect=name):
                self.set_constraints(payload)
                result = self.run_update()
                self.assertNotEqual(result.returncode, 0)
                self.assertRegex(result.stderr, "[Cc]onstraint")

    def test_constraints_cannot_change_owner_path_or_request_bound_bytes(self):
        initial = copy.deepcopy(self.updated)
        for defect in ("owner", "path", "hash", "duplicate"):
            with self.subTest(defect=defect):
                self.updated = copy.deepcopy(initial)
                row = self.updated["exact_lock_hashes"][1]
                if defect == "owner":
                    row["owner_id"] = "different.constraints"
                elif defect == "path":
                    row["relative_path"] = "packaging/linux/requirements/example.lock"
                elif defect == "duplicate":
                    self.updated["exact_lock_hashes"].append(copy.deepcopy(row))
                else:
                    row["sha256"] = "f" * 64
                self.seal()
                self.assertNotEqual(self.run_update().returncode, 0)


class DependencyUpdateGuestGuardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = runpy.run_path(str(ROOT / "packaging/linux/verify_dependency_update.py"))

    def test_python_inventory_excludes_dependencies_but_detects_runtime_change(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "bin/python3.14"
            executable.parent.mkdir()
            executable.write_bytes(b"qualified Python")
            stdlib = root / "lib/python3.14"
            dependencies = stdlib / "site-packages"
            dependencies.mkdir(parents=True)
            module = stdlib / "os.py"
            module.write_bytes(b"qualified stdlib")
            before = self.module["python_identity"](root, executable)
            (dependencies / "mido.py").write_bytes(b"new qualified package")
            (stdlib / "os.pyc").write_bytes(b"generated cache")
            self.assertEqual(before, self.module["python_identity"](root, executable))
            module.write_bytes(b"changed Python runtime")
            self.assertNotEqual(before, self.module["python_identity"](root, executable))

    def test_package_additions_are_constrained_and_old_versions_cannot_move(self):
        check = self.module["assert_package_extension"]
        check({"numpy": "2"}, {"numpy": "2", "mido": "1"}, {"numpy": "2", "mido": "1"})
        for after in ({"numpy": "3"}, {}, {"numpy": "2", "unknown": "1"}):
            with self.subTest(after=after), self.assertRaises(ValueError):
                check({"numpy": "2"}, after, {"numpy": "2", "mido": "1"})

    def test_packaging_only_pyproject_change_allowed_but_runtime_dependencies_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before, after = root / "old.toml", root / "new.toml"
            base = '[build-system]\nrequires=["setuptools==84"]\n[project]\nname="agent-rocko"\ndependencies=["one==1"]\n'
            before.write_text(base)
            after.write_text(base + '[tool.setuptools.package-data]\nagent_rocko=["*.json"]\n')
            self.module["assert_project_runtime_unchanged"](before, after)
            after.write_text(base.replace('one==1', 'one==2'))
            with self.assertRaises(ValueError):
                self.module["assert_project_runtime_unchanged"](before, after)

    def test_guest_rechecks_additive_constraint_content_and_request_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            base_root, updated_root = Path(temporary) / "base", Path(temporary) / "updated"
            for root in (base_root, updated_root):
                (root / CONSTRAINTS).parent.mkdir(parents=True)
            old = base_root / CONSTRAINTS
            new = updated_root / CONSTRAINTS
            old.write_text("# Existing pins\nNumPy==2.0\ntorch_c_dlpack_ext==0.1.5\n")
            base = {"request_sha256": "a" * 64, "shared_python_group_ids": ["python.example"],
                    "exact_lock_hashes": [{"owner_id": "shared-python.constraints", "relative_path": CONSTRAINTS,
                                           "sha256": digest(old)}]}
            updated = copy.deepcopy(base)
            updated["request_sha256"] = "b" * 64
            new.write_text("numpy==2.0\ntorch-c-dlpack-ext==0.1.5\nnew==1.2.3.post1+cpu\n")
            updated["exact_lock_hashes"][0]["sha256"] = digest(new)
            check = self.module["assert_additive_requests"]
            check(base, updated, base_root, updated_root)
            for content in ("numpy==2.0\n", "numpy==3.0\ntorch-c-dlpack-ext==0.1.5\n",
                            "numpy==2.0\nnumpy==2.0\n", "new==1.*\n", "--index-url example\n",
                            "new===1.0\n", "new>=1.0\n", 'new==1.0;os_name=="nt"\n'):
                with self.subTest(content=content):
                    new.write_text(content)
                    updated["exact_lock_hashes"][0]["sha256"] = digest(new)
                    with self.assertRaises(ValueError):
                        check(base, updated, base_root, updated_root)
            new.write_text(old.read_text())
            updated["exact_lock_hashes"][0]["sha256"] = digest(new)
            old.write_text("numpy==3.0\n")
            with self.assertRaisesRegex(ValueError, "request hash"):
                check(base, updated, base_root, updated_root)


if __name__ == "__main__":
    unittest.main()
