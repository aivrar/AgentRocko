"""Fixed, data-only rollback of a reviewed catalog/startup state transition.

Embedded in the guardian so it also works after recovering an older Linux image.
It never executes saved commands or loads product code from the mutable state.
"""

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

if 'validate_overlay_receipt' not in globals():
    from agent_rocko.catalog_overlay import validate_overlay_receipt, catalog_overlay_base, incorporated_overlay

MAX_STATE = 2 * 1024 * 1024
MAX_JOURNAL = 2 * MAX_STATE + 16384


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value, *, ascii=False):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=ascii, allow_nan=False).encode("utf-8")


def digest(value, field):
    return hashlib.sha256(canonical({key: item for key, item in value.items() if key != field}, ascii=True)).hexdigest()


def safe_path(path):
    require(path.is_absolute() and not any(item.is_symlink() for item in (path, *path.parents)),
            "Recovery path contains a link")


def read_bytes(path, maximum):
    safe_path(path)
    info = path.stat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum, "Recovery file is outside its bound")
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    require(len(raw) <= maximum, "Recovery file grew beyond its bound")
    return raw


def unique_object(items):
    result = {}
    for key, value in items:
        require(key not in result, "Recovery JSON has duplicate keys")
        result[key] = value
    return result


def read_json(path, maximum):
    value = json.loads(read_bytes(path, maximum), object_pairs_hook=unique_object)
    require(isinstance(value, dict), "Recovery JSON must be an object")
    canonical(value)  # Reject NaN/infinities too.
    return value


def atomic_json(path, value):
    safe_path(path)
    raw = canonical(value)
    maximum = MAX_STATE if path.name == "installed-state.json" else MAX_JOURNAL
    require(len(raw) <= maximum, "Recovery output exceeds its bound")
    descriptor, name = tempfile.mkstemp(prefix=".catalog-recovery-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def component_lock(root):
    path = root / "installed-state.lock"
    safe_path(path)
    if path.exists():
        require(path.is_file(), "Component lock is not a regular file")
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def qualified_component_request(state_root, build_id):
    token = hashlib.sha256(build_id.encode("ascii")).hexdigest()
    record = read_json(state_root / "rootfs-lifecycle" / "qualified" / f"{token}.json", 1024 * 1024)
    require(record.get("record_sha256") == digest(record, "record_sha256"), "Qualified recovery record changed")
    require(record.get("candidate_build_id") == build_id and record.get("rootfs_sha256") == build_id[6:],
            "Qualified recovery record belongs to another build")
    request = record["build_request"]
    require(record["build_request_sha256"] == request["request_sha256"] == digest(request, "request_sha256"),
            "Qualified recovery request changed")
    component = request["component_request"]
    require(request["component_request_sha256"] == hashlib.sha256(canonical(component, ascii=True)).hexdigest(),
            "Qualified component recovery request changed")
    return component


def recover_overlay_incorporation(root, current_request, prior_request, live_catalog):
    """A new image may incorporate an already adopted catalog, with no transition.

    Prove the actual retained catalog and exact qualified state token. A stale
    historical transition journal is neither overwritten nor treated as intent.
    """
    overlay_path = root / "catalog-overlay.json"
    if not overlay_path.exists():
        return None
    overlay = read_json(overlay_path, 65536)
    if (overlay.get("base_catalog_fingerprint") != prior_request["catalog_fingerprint"]
            or overlay.get("target_catalog_fingerprint") != current_request["catalog_fingerprint"]):
        return None
    catalog_overlay_base(read_json(live_catalog, 4 * MAX_STATE), prior_request, overlay)
    state_path = root / "installed-state.json"
    current = read_json(state_path, MAX_STATE)
    def matches(value):
        return (value.get("catalog_fingerprint") == current_request["catalog_fingerprint"]
            and value.get("revision") == current_request["state_revision"]
            and "components:sha256:" + hashlib.sha256(canonical(value)).hexdigest()[:24]
                == current_request["state_change_token"])
    if matches(current):
        return {"status": "not_applicable", "reason": "incorporated_overlay"}
    projection_path = root / "rootfs-projection.json"
    projection = read_json(projection_path, MAX_JOURNAL)
    require(set(projection) == {"schema_version", "build_id", "operation_id", "before", "after", "aborted"}
        and type(projection["schema_version"]) is int and projection["schema_version"] == 1
        and type(projection["aborted"]) is bool and matches(projection["before"])
        and projection["after"] == current
        and current["revision"] == projection["before"]["revision"] + 1,
        "Later component work prevents incorporated-overlay recovery")
    # The caller also checks the exact candidate before allowing this write.
    return projection


def recover(state_root, active_path, installed_path, candidate, prior,
            live_catalog=Path("/usr/local/share/agent-rocko/source/config/product/optional-components.json")):
    root = state_root / "components"
    catalog_path = root / "catalog-recovery.json"
    safe_path(catalog_path)
    if not catalog_path.exists() and not (root / "catalog-overlay.json").exists():
        return {"status": "not_applicable", "reason": "no_catalog_transition"}
    for build_id in (candidate, prior):
        require(re.fullmatch(r"build-[0-9a-f]{64}", build_id) is not None, "Recovery build identity is invalid")
    require(candidate != prior, "Recovery requires distinct generations")
    # Windows files are already rolled back; Linux may still contain the candidate
    # or a recovered prior image. A missing marker is allowed only before startup.
    lines = read_bytes(active_path, 65536).decode("utf-8").splitlines()
    require(lines[0] == "AGENT_ROCKO_GUARDIAN_ACTIVE\t1", "Guardian identity header differs")
    ids = [line.split("\t", 1)[1] for line in lines if line.startswith("build_id\t")]
    require(ids == [prior], "Guardian has not selected the exact prior build")
    safe_path(installed_path)
    installed = read_bytes(installed_path, 257).decode("ascii").strip() if installed_path.exists() else None
    require(installed in (None, candidate, prior), "Installed Linux image belongs to another generation")
    current_request = qualified_component_request(state_root, candidate)
    prior_request = qualified_component_request(state_root, prior)
    if current_request["catalog_fingerprint"] == prior_request["catalog_fingerprint"]:
        return {"status": "not_applicable", "reason": "unchanged_catalog"}
    with component_lock(root):
        incorporated = recover_overlay_incorporation(root, current_request, prior_request, live_catalog)
        if incorporated is not None:
            if "before" not in incorporated:
                return incorporated
            require(installed is not None and incorporated["build_id"] == candidate,
                "Unidentified image has incorporated-overlay startup state effects")
            incorporated["aborted"] = True
            atomic_json(root / "rootfs-projection.json", incorporated)
            atomic_json(root / "installed-state.json", incorporated["before"])
            return {"status": "recovered", "reason": "incorporated_overlay"}
        catalog = read_json(catalog_path, MAX_JOURNAL)
        require(set(catalog) - {"catalog_overlay_sha256"} == {"schema_version", "prior_build_id", "review_sha256", "before", "after",
                                 "observed_after_change_token", "built_in_projection", "aborted"}, "Catalog recovery shape differs")
        require(type(catalog["schema_version"]) is int and catalog["schema_version"] == 1
                and type(catalog["aborted"]) is bool, "Catalog recovery version differs")
        require(catalog["prior_build_id"] == prior == current_request["expected_active_build_id"],
                "Catalog transition belongs to another prior build")
        before, after = catalog["before"], catalog["after"]
        fields = {"schema_version", "product_id", "revision", "updated_at", "catalog_fingerprint", "components", "shared_dependency_groups"}
        for snapshot in (before, after):
            require(set(snapshot) == fields and snapshot["schema_version"] == "1.0.0"
                    and snapshot["product_id"] == "agent-rocko" and type(snapshot["revision"]) is int
                    and snapshot["revision"] >= 0, "Catalog state envelope differs")
        expected_after = {**before, "revision": before["revision"] + 1,
                          "updated_at": after["updated_at"], "catalog_fingerprint": after["catalog_fingerprint"]}
        require(expected_after == after, "Catalog recovery is not metadata-only")
        builtins = catalog["built_in_projection"]
        require(isinstance(builtins, dict) and all(key not in after["components"] or after["components"][key] == value
                                                for key, value in builtins.items()), "Built-in projection changes retained rows")
        observed_after = {**after, "components": {**after["components"], **builtins}}
        observed_token = "components:sha256:" + hashlib.sha256(canonical(observed_after)).hexdigest()[:24]
        before_fingerprint = before["catalog_fingerprint"]
        if before_fingerprint != prior_request["catalog_fingerprint"]:
            overlay_path = root / "catalog-overlay.json"
            overlay_raw = read_bytes(overlay_path, 65536)
            require(hashlib.sha256(overlay_raw).hexdigest() == catalog.get("catalog_overlay_sha256"),
                "Catalog overlay changed since the reviewed runtime transition")
            overlay = read_json(overlay_path, 65536)
            validate_overlay_receipt(overlay)
            require(overlay["base_catalog_fingerprint"] == prior_request["catalog_fingerprint"]
                and overlay["target_catalog_fingerprint"] == before_fingerprint,
                "Catalog overlay is not anchored to the prior qualified build")
            before_fingerprint = overlay["base_catalog_fingerprint"]
        require(after["catalog_fingerprint"] == current_request["catalog_fingerprint"]
                and before_fingerprint == prior_request["catalog_fingerprint"]
                and after["revision"] == current_request["state_revision"] == before["revision"] + 1
                and catalog["observed_after_change_token"] == observed_token == current_request["state_change_token"],
                "Catalog snapshots differ from qualified build intent")
        require(before["components"] == after["components"]
                and before["shared_dependency_groups"] == after["shared_dependency_groups"],
                "Catalog recovery would change payload rows")
        for snapshot in (before, after):
            require(len(canonical(snapshot)) <= MAX_STATE, "Catalog snapshot exceeds state limit")
        state_path = root / "installed-state.json"
        current = read_json(state_path, MAX_STATE)
        projection = None
        projection_path = root / "rootfs-projection.json"
        if current not in (before, after):
            require(installed is not None, "Unidentified image has startup state effects")
            projection = read_json(projection_path, MAX_JOURNAL)
            require(set(projection) == {"schema_version", "build_id", "operation_id", "before", "after", "aborted"}
                    and type(projection["schema_version"]) is int and projection["schema_version"] == 1
                    and type(projection["aborted"]) is bool, "Startup recovery shape differs")
            require(projection["build_id"] == candidate and projection["before"] == after
                    and projection["after"] == current
                    and current["revision"] == after["revision"] + 1,
                    "Later component work prevents automatic catalog rollback")
        # Write replay fences first. Every interruption leaves either the exact
        # original or exact candidate state; retry revalidates everything above.
        if projection is not None and not projection["aborted"]:
            projection["aborted"] = True
            atomic_json(projection_path, projection)
        if not catalog["aborted"]:
            catalog["aborted"] = True
            atomic_json(catalog_path, catalog)
        replayed = current == before
        if not replayed:
            atomic_json(state_path, before)
        return {"status": "recovered", "replayed": replayed}


def retire_incorporated(state_root, installed_path, candidate,
                       live_catalog=Path("/usr/local/share/agent-rocko/source/config/product/optional-components.json")):
    root = state_root / "components"
    receipt = root / "catalog-overlay.json"
    safe_path(receipt)
    if not receipt.exists():
        return False
    require(read_bytes(installed_path, 257).decode("ascii").strip() == candidate, "Accepted image differs")
    request = qualified_component_request(state_root, candidate)
    with component_lock(root):
        if not receipt.exists():
            return False
        overlay = read_json(receipt, 65536)
        catalog = read_json(live_catalog, 4 * MAX_STATE)
        if not incorporated_overlay(catalog, request, overlay):
            return False
        require(read_json(root / "installed-state.json", MAX_STATE)["catalog_fingerprint"]
                == request["catalog_fingerprint"], "Installed catalog state differs")
        receipt.unlink()
        return True


if __name__ == "__main__":
    state = Path("/var/lib/agent-rocko")
    installed = Path("/etc/agent-rocko-build-id")
    if sys.argv[3:] == ["accepted"]:
        result = retire_incorporated(state, installed, sys.argv[1])
    else:
        result = recover(state, Path(os.environ["AGENT_ROCKO_RECOVERY_ACTIVE_GUARD"]),
                         installed, sys.argv[1], sys.argv[2])
    print(json.dumps(result))
