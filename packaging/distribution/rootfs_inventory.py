"""Read-only inventory of an AR Linux rootfs tar: where the bytes go, per installed package.

Streams the archive once (no extraction). Every regular file is attributed to the Python
distribution that owns it (from each ``*.dist-info/RECORD`` and top-level names), or to a
system area. Also records each distribution's version, wheel tag and declared licence, and
estimates compressibility from a deterministic byte sample.

Usage:
    python rootfs_inventory.py ROOTFS.tar OUTPUT.json [--sample-every N]

Works on Windows or Linux with Python 3.11+. ``zstd`` estimates use the standard library
``compression.zstd`` when available (Python 3.14+); gzip and xz estimates always run.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import lzma
import re
import sys
import tarfile
import time
import zlib
from email.parser import HeaderParser

try:  # Python 3.14+
    from compression import zstd  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - depends on interpreter
    zstd = None

SITE = re.compile(r"^(usr/local/lib/python3\.\d+/site-packages)/(.+)$")
DIST_INFO = re.compile(r"^([^/]+)-([^/-]+)\.dist-info/(RECORD|METADATA|WHEEL)$")
SAMPLE_CAP = 1 << 20


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def system_area(path: str) -> str:
    parts = path.split("/")
    if path.startswith("usr/local/share/agent-rocko/"):
        return "agent-rocko/" + (parts[4] if len(parts) > 4 else "")
    if path.startswith("usr/local/agent_rocko_config/"):
        return "agent-rocko/config"
    if path.startswith("usr/local/lib/agent-rocko/"):
        return "agent-rocko/lib"
    if path.startswith("usr/local/lib/python3") and "site-packages" not in path:
        return "python/stdlib"
    return "system/" + "/".join(parts[:3])


def licence_of(metadata: str) -> str:
    headers = HeaderParser().parsestr(metadata, headersonly=True)
    expression = headers.get("License-Expression")
    if expression:
        return expression.strip()[:120]
    classifiers = [c.split("::")[-1].strip() for c in headers.get_all("Classifier") or []
                   if c.startswith("License ::")]
    if classifiers:
        return "; ".join(sorted(set(classifiers)))[:120]
    value = (headers.get("License") or "").strip().splitlines()
    return (value[0][:120] if value else "UNKNOWN") or "UNKNOWN"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("rootfs")
    parser.add_argument("output")
    parser.add_argument("--sample-every", type=int, default=40,
                        help="compress a slice of every Nth file for the ratio estimate")
    args = parser.parse_args()

    started = time.time()
    site_files: dict[str, int] = {}          # path relative to site-packages -> size
    other = collections.Counter()
    other_files = collections.Counter()
    dists: dict[str, dict] = {}
    record_owner: dict[str, str] = {}         # relative path -> dist key
    toplevel_owner: dict[str, str] = {}
    sample = {"bytes": 0, "gzip": 0, "xz": 0, "zstd": 0}
    total = files = 0
    site_root = None

    with tarfile.open(args.rootfs, "r|*") as archive:
        for member in archive:
            if not member.isfile():
                continue
            path = member.name.lstrip("./")
            total += member.size
            files += 1
            match = SITE.match(path)
            need_bytes = files % args.sample_every == 0
            info = DIST_INFO.match(match.group(2)) if match else None
            data = None
            if info or need_bytes:
                stream = archive.extractfile(member)
                data = stream.read(SAMPLE_CAP if not info else 64 << 20)
            if need_bytes and data:
                chunk = data[:SAMPLE_CAP]
                sample["bytes"] += len(chunk)
                sample["gzip"] += len(zlib.compress(chunk, 6))
                sample["xz"] += len(lzma.compress(chunk, preset=6))
                if zstd is not None:
                    sample["zstd"] += len(zstd.compress(chunk, level=19))
            if not match:
                area = system_area(path)
                other[area] += member.size
                other_files[area] += 1
                continue
            site_root = match.group(1)
            relative = match.group(2)
            site_files[relative] = member.size
            if not info:
                continue
            key = normalize(info.group(1))
            entry = dists.setdefault(key, {"name": info.group(1), "version": info.group(2),
                                           "licence": "UNKNOWN", "wheel_tags": [],
                                           "dist_info": f"{info.group(1)}-{info.group(2)}.dist-info"})
            toplevel_owner[entry["dist_info"]] = key   # its own metadata, even if RECORD omits it
            text = data.decode("utf-8", "replace")
            if info.group(3) == "RECORD":
                for line in text.splitlines():
                    owned = line.split(",", 1)[0]
                    if owned and not owned.startswith(".."):
                        record_owner[owned] = key
                        toplevel_owner.setdefault(owned.split("/", 1)[0], key)
            elif info.group(3) == "METADATA":
                entry["licence"] = licence_of(text)
            else:
                entry["wheel_tags"] = [t.split(":", 1)[1].strip() for t in text.splitlines()
                                       if t.startswith("Tag:")][:4]

    per_dist = collections.Counter()
    per_dist_files = collections.Counter()
    unowned = collections.Counter()
    for relative, size in site_files.items():
        owner = record_owner.get(relative)
        if owner is None:
            top = relative.split("/", 1)[0]
            owner = toplevel_owner.get(top)
            if owner is None and "/__pycache__/" in "/" + relative:
                owner = toplevel_owner.get(top)
        if owner is None:
            unowned[relative.split("/", 1)[0]] += size
            continue
        per_dist[owner] += size
        per_dist_files[owner] += 1

    for key, entry in dists.items():
        entry["bytes"] = per_dist.get(key, 0)
        entry["files"] = per_dist_files.get(key, 0)
    estimate = {k: round(sample[k] / sample["bytes"], 4) if sample["bytes"] and sample[k] else None
                for k in ("gzip", "xz", "zstd")}
    result = {
        "schema_version": 1,
        "rootfs": {"path": args.rootfs, "files": files, "bytes": total},
        "site_packages_root": site_root,
        "elapsed_seconds": round(time.time() - started),
        "compression_ratio_estimate": {**estimate, "sampled_bytes": sample["bytes"],
                                       "method": f"first 1 MiB of every {args.sample_every}th file"},
        "distributions": dict(sorted(dists.items(), key=lambda kv: -kv[1]["bytes"])),
        "unowned_site_packages": dict(unowned.most_common(60)),
        "system_areas": {k: {"bytes": v, "files": other_files[k]} for k, v in other.most_common()},
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=1)
        handle.write("\n")
    digest = hashlib.sha256(open(args.output, "rb").read()).hexdigest()
    print(f"{files} files, {total / 2**30:.2f} GiB, {len(dists)} distributions, "
          f"{result['elapsed_seconds']} s -> {args.output} ({digest[:12]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
