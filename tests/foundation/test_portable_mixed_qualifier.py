"""Exercise the real Windows qualification wrapper with an inert WSL boundary."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / "packaging/windows/qualify_portable_candidate.ps1"


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


@unittest.skipUnless(os.name == "nt", "Windows packaging boundary")
class MixedPortableQualifierTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.driver = self.root / "packaging/windows/qualify_portable_candidate.ps1"
        self.driver.parent.mkdir(parents=True)
        self.driver.write_bytes(DRIVER.read_bytes())
        self.candidate = self.root / "build/portable/exact-candidate"
        self.evidence = self.root / "docs/qualification"
        self.evidence.mkdir(parents=True)
        self.candidate.mkdir(parents=True)
        for name in ("AgentRocko.exe", "AgentRockoRuntime.exe", "webview.dll", "app.json",
                     "linux/rootfs.setup_hash", "guardian-state/active.guard"):
            path = self.candidate / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"inert qualification fixture")
        archive = self.candidate / "linux/rootfs.tar.gz"
        archive.write_bytes(b"x" * (10 * 1024 * 1024))
        self.digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.size = archive.stat().st_size
        write_json(self.candidate / "artifact-manifest.json", {
            "schema_version": "1.0.0", "product": "agent-rocko", "release": "0.1.0",
            "distro": "linbox-Agent_Rocko", "ingress": "127.0.0.1:10190",
            "python": "direct-ar-owned-cpython-3.14.7", "build_toolchain_included": False,
            "rootfs_sha256": self.digest, "rootfs_component_lifecycle": {},
        })
        (self.candidate / "guardian-state/active.guard").write_text(
            f"build_id\tbuild-{self.digest}\nfile\tlinux/rootfs.tar.gz\t{self.size}\t{self.digest}\n",
            encoding="utf-8",
        )
        write_json(self.candidate / "rootfs-component-build-request.json", {"request_sha256": "a" * 64})
        write_json(self.candidate / "rootfs-component-build-receipt.json", {
            "rootfs_sha256": self.digest, "candidate_build_id": "build-" + self.digest,
            "candidate_root": str(self.candidate), "build_request_sha256": "a" * 64,
            "receipt_sha256": "b" * 64,
        })
        for mode, qualification in (("fresh", "agent-rocko-fresh-portable-rootfs"),
                                    ("relocated", "agent-rocko-relocated-portable-backend")):
            write_json(self.evidence / f"{mode}.json", {
                "qualification": qualification, "status": "passed",
                "artifact": {"sha256": self.digest, "bytes": self.size},
                "wsl_distro": f"linbox-Agent_Rocko-qualify-{mode}-42-20260919-080000-1234567",
            })

    def run_driver(self, *, failure="", fresh=None):
        mock = self.root / "run.ps1"
        mock.write_text(r"""
$ErrorActionPreference = 'Stop'
$global:FakeDistro = ''
$global:FakeRunning = $false
$global:Actions = [System.Collections.Generic.List[object]]::new()
function global:wsl.exe {
    $global:LASTEXITCODE = 0
    $arguments = @($args)
    if ($arguments[0] -ceq '--list') {
        'linbox-Agent_Rocko'
        if ($global:FakeDistro -and (($arguments -notcontains '--running') -or $global:FakeRunning)) { $global:FakeDistro }
        return
    }
    if ($arguments[0] -ceq '--import') { $global:FakeDistro = $arguments[1]; $global:FakeRunning = $true }
    $global:Actions.Add($arguments)
    if ($arguments[0] -ceq '--terminate') { $global:FakeRunning = $false; return }
    if ($arguments[0] -ceq '--unregister') {
        if ($arguments[1] -cne $global:FakeDistro) { throw 'Unregister escaped owned distro' }
        $global:FakeDistro = ''
        return
    }
    if ($arguments -contains '/usr/local/share/agent-rocko/source/packaging/linux/qualify_rootfs_component_candidate.py') {
        if ($env:QUALIFIER_FAILURE -ceq 'probe') { $global:LASTEXITCODE = 23; return }
        $evidenceIndex = [Array]::IndexOf($arguments, '--evidence')
        $idIndex = [Array]::IndexOf($arguments, '--evidence-id')
        $output = $arguments[$evidenceIndex + 1] -replace '^/mnt/([a-z])/', '$1:/'
        $receipt = Get-Content -LiteralPath (Join-Path $env:CANDIDATE 'rootfs-component-build-receipt.json') -Raw | ConvertFrom-Json
        $value = @{status='passed'; qualifier_id='agent-rocko.rootfs-component-qualifier/1';
            evidence_id=$arguments[$idIndex + 1]; candidate_build_id=$receipt.candidate_build_id;
            rootfs_sha256=$receipt.rootfs_sha256; build_request_sha256=$receipt.build_request_sha256;
            build_receipt_sha256=$receipt.receipt_sha256}
        if ($env:QUALIFIER_FAILURE -ceq 'output') { $value.build_receipt_sha256 = 'c' * 64 }
        [IO.File]::WriteAllText($output, ($value | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    }
}
$exit = 0
try {
    & $env:DRIVER -CandidateGeneration $env:CANDIDATE -Mode Mixed -Evidence $env:OUTPUT `
        -FreshEvidence $env:FRESH -RelocatedEvidence $env:RELOCATED
} catch { [Console]::Error.WriteLine($_.Exception.Message); $exit = 1 }
finally {
    @{actions=@($global:Actions.ToArray()); registered=$global:FakeDistro} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $env:TRACE
}
exit $exit
""", encoding="utf-8")
        env = {**os.environ, "DRIVER": str(self.driver), "CANDIDATE": str(self.candidate),
               "OUTPUT": str(self.evidence / "mixed.json"), "FRESH": str(fresh or self.evidence / "fresh.json"),
               "RELOCATED": str(self.evidence / "relocated.json"), "TRACE": str(self.root / "trace.json"),
               "QUALIFIER_FAILURE": failure}
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(mock)],
                                env=env, capture_output=True, text=True, timeout=30, check=False)
        trace = json.loads((self.root / "trace.json").read_text(encoding="utf-8-sig"))
        return result, trace

    def test_mixed_dispatches_once_with_exact_inputs_and_owned_cleanup(self):
        result, trace = self.run_driver()
        self.assertEqual(result.returncode, 0, result.stderr)
        actions = trace["actions"]
        self.assertEqual([row[0] for row in actions], ["--import", "--distribution", "--distribution", "--terminate", "--unregister"])
        marker, probe = actions[1:3]
        self.assertIn("build-" + self.digest, marker)
        self.assertIn("/etc/agent-rocko-build-id", marker)
        self.assertIn("--build-receipt", probe)
        self.assertIn("--build-request", probe)
        self.assertIn("--fresh-evidence", probe)
        self.assertIn("--relocated-evidence", probe)
        self.assertNotIn("--artifact-sha256", probe)
        self.assertNotIn("--expected-distro", probe)
        self.assertEqual(trace["registered"], "")
        self.assertEqual(list((self.root / "build/qualification-work").iterdir()), [])

    def test_wrong_profile_candidate_rejected_before_import(self):
        path = self.evidence / "fresh.json"
        value = json.loads(path.read_text())
        value["artifact"]["sha256"] = "0" * 64
        write_json(path, value)
        result, trace = self.run_driver()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(trace["actions"], [])

    def test_profile_outside_evidence_root_rejected_before_import(self):
        path = self.root / "outside.json"
        path.write_bytes((self.evidence / "fresh.json").read_bytes())
        result, trace = self.run_driver(fresh=path)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(trace["actions"], [])

    def test_stale_receipt_request_rejected_before_import(self):
        path = self.candidate / "rootfs-component-build-request.json"
        write_json(path, {"request_sha256": "c" * 64})
        result, trace = self.run_driver()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(trace["actions"], [])

    def test_probe_failure_and_mismatched_result_still_remove_only_owned_import(self):
        for failure in ("probe", "output"):
            with self.subTest(failure=failure):
                result, trace = self.run_driver(failure=failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("cleanup failures", result.stderr)
                self.assertIn("failed with exit 23" if failure == "probe" else "Mixed evidence does not bind", result.stderr)
                self.assertEqual([row[0] for row in trace["actions"]][-2:], ["--terminate", "--unregister"])
                self.assertEqual(trace["registered"], "")


class MixedImportIdentityTests(unittest.TestCase):
    def test_exact_marker_initializer_rejects_different_identity_and_wrong_distro(self):
        script = re.search(r"\$identityScript = @'\n(.*?)\n'@", DRIVER.read_text(encoding="utf-8"), re.S).group(1)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, marker = root / "artifact-manifest.json", root / "identity"
            build = "build-" + "a" * 64
            distro = "linbox-Agent_Rocko-qualify-mixed-42-20260919-080000-1234567"
            write_json(manifest, {"schema_version": "1.0.0", "product": "agent-rocko", "rootfs_sha256": "a" * 64})
            args = [sys.executable, "-I", "-B", "-c", script, str(marker), str(manifest), build, distro]
            env = {**os.environ, "WSL_DISTRO_NAME": distro}
            first = subprocess.run(args, env=env, capture_output=True, timeout=10, check=False)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(marker.read_bytes(), (build + "\n").encode("ascii"))
            marker.write_bytes(b"another-identity\n")
            second = subprocess.run(args, env=env, capture_output=True, timeout=10, check=False)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(marker.read_bytes(), b"another-identity\n")
            marker.unlink()
            third = subprocess.run(args, env={**env, "WSL_DISTRO_NAME": "linbox-Agent_Rocko"}, capture_output=True, timeout=10, check=False)
            self.assertNotEqual(third.returncode, 0)
            self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
