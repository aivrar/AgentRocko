"""Build a reviewed ``+agentrocko`` pure-Python wheel from an adapted source tree.

Usage::

    python packaging/linux/build_adapted_wheel.py SPEC.json SOURCE_ROOT [--out DIR]

SPEC fields: ``name``, ``version`` (``<upstream>+agentrocko.N``), ``summary``,
``license_expression``, ``homepage``, ``requires_python``, ``requires_dist``,
``packages`` (top-level package directories under SOURCE_ROOT), and an
``adaptation`` object recorded verbatim as ``AGENT_ROCKO_ADAPTATION.json``
(upstream identity, scope, the list of code changes and limits). Optional
``license_file`` is copied into ``dist-info/licenses``.

The output is deterministic (sorted entries, fixed timestamps) so its SHA-256
can be bound in ``shared-python-graph.json``. Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_EPOCH = (2026, 1, 1, 0, 0, 0)
_SKIP_PARTS = {"__pycache__", ".git", "tests", "test"}


def _record_hash(data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"sha256={digest}"


def build(spec: dict, source_root: Path, out_dir: Path) -> Path:
    name, version = spec["name"], spec["version"]
    if not re.fullmatch(r"[0-9][0-9A-Za-z.]*\+agentrocko\.[0-9]+", version):
        raise SystemExit("version must be <upstream>+agentrocko.N")
    distribution = re.sub(r"[-_.]+", "_", name).lower()
    dist_info = f"{distribution}-{version}.dist-info"
    entries: dict[str, bytes] = {}
    for package in spec["packages"]:
        base = source_root / package
        if not (base / "__init__.py").is_file():
            raise SystemExit(f"{package} is not a package under {source_root}")
        for path in sorted(base.rglob("*")):
            relative = path.relative_to(source_root)
            if path.is_dir() or _SKIP_PARTS & set(relative.parts) or path.suffix in {".pyc", ".pyo"}:
                continue
            entries[relative.as_posix()] = path.read_bytes()

    metadata = [
        "Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}",
        f"Summary: {spec['summary']}", f"License-Expression: {spec['license_expression']}",
        f"Project-URL: Homepage, {spec['homepage']}", f"Requires-Python: {spec['requires_python']}",
    ]
    metadata += [f"Requires-Dist: {item}" for item in spec.get("requires_dist", [])]
    if spec.get("license_file"):
        metadata.append(f"License-File: {Path(spec['license_file']).name}")
        entries[f"{dist_info}/licenses/{Path(spec['license_file']).name}"] = (
            source_root / spec["license_file"]).read_bytes()
    entries[f"{dist_info}/METADATA"] = ("\n".join(metadata) + "\n").encode()
    entries[f"{dist_info}/WHEEL"] = (
        "Wheel-Version: 1.0\nGenerator: agent-rocko-adapted-wheel\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    ).encode()
    entries[f"{dist_info}/top_level.txt"] = ("\n".join(spec["packages"]) + "\n").encode()
    adaptation = {"version": version, **spec["adaptation"]}
    entries[f"{dist_info}/AGENT_ROCKO_ADAPTATION.json"] = (json.dumps(adaptation, indent=2) + "\n").encode()
    record_name = f"{dist_info}/RECORD"
    record = [f"{path},{_record_hash(data)},{len(data)}" for path, data in sorted(entries.items())]
    record.append(f"{record_name},,")
    entries[record_name] = ("\n".join(record) + "\n").encode()

    out_dir.mkdir(parents=True, exist_ok=True)
    wheel = out_dir / f"{distribution}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(entries):
            info = zipfile.ZipInfo(path, date_time=_EPOCH)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, entries[path])
    return wheel


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec", type=Path)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "config/product/python-wheels")
    args = parser.parse_args()
    wheel = build(json.loads(args.spec.read_text(encoding="utf-8")), args.source_root, args.out)
    data = wheel.read_bytes()
    print(json.dumps({"relative_path": wheel.resolve().relative_to(ROOT).as_posix() if wheel.resolve().is_relative_to(ROOT) else str(wheel),
                      "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}))


if __name__ == "__main__":
    main()
