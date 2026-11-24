"""Apply layer-plan.json to a rootfs inventory and report each layer's size.

Usage:
    python layer_plan.py rootfs-inventory.json [layer-plan.json] [--out layer-sizes.json]

Sizes are uncompressed bytes from the inventory. Download sizes use the inventory's sampled
xz ratio and are estimates until real layer archives are built.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("inventory")
    parser.add_argument("plan", nargs="?", default=str(Path(__file__).with_name("layer-plan.json")))
    parser.add_argument("--out")
    args = parser.parse_args()
    inventory = json.loads(Path(args.inventory).read_text(encoding="utf-8"))
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    ratio = inventory["compression_ratio_estimate"].get("xz") or 0.4
    layers = {layer["id"]: {**layer, "bytes": 0, "members": []} for layer in plan["layers"]}
    rules = [(layer["id"], [re.compile(p) for p in layer.get("distributions", [])]) for layer in plan["layers"]]

    for key, dist in inventory["distributions"].items():
        name = normalize(dist["name"])
        target = next((layer_id for layer_id, patterns in rules if any(p.search(name) for p in patterns)), "base")
        layers[target]["bytes"] += dist["bytes"]
        layers[target]["members"].append((dist["bytes"], f"{dist['name']}=={dist['version']}"))

    area_rules = [(layer["id"], layer.get("system_areas", [])) for layer in plan["layers"]]
    for area, facts in inventory["system_areas"].items():
        target = next((layer_id for layer_id, prefixes in area_rules if layer_id != "base"
                       and any(area.startswith(p) for p in prefixes)), "base")
        layers[target]["bytes"] += facts["bytes"]
        layers[target]["members"].append((facts["bytes"], f"[area] {area}"))

    report = {"schema_version": 1, "compression_ratio_used": ratio, "layers": []}
    for layer in layers.values():
        members = sorted(layer["members"], reverse=True)
        report["layers"].append({
            "id": layer["id"], "install": layer.get("install"), "requires": layer.get("requires", []),
            "bytes": layer["bytes"], "estimated_download_bytes": int(layer["bytes"] * ratio),
            "member_count": len(members), "largest_members": [[size, name] for size, name in members[:15]],
        })
    total = sum(layer["bytes"] for layer in report["layers"])
    report["total_bytes"] = total
    for layer in report["layers"]:
        print(f"{layer['id']:17} {layer['install'] or '':10} {layer['bytes'] / 2**30:6.2f} GiB  "
              f"~{layer['estimated_download_bytes'] / 2**30:5.2f} GiB download  ({layer['member_count']} members)")
    print(f"{'total':17} {'':10} {total / 2**30:6.2f} GiB")
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
