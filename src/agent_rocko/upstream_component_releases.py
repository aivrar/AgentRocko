"""Resolve an optional component once, before reviewing its exact installation.

These documents identify source, not permission or a qualified binary. Preparing
an install still has to acquire/check artifacts and use the component's known
recipe. Keeping resolution separate prevents a retry from following "latest"
again after the user has reviewed a different release.
"""
from __future__ import annotations

import hashlib
import json
import re
import socket
import time
from urllib.parse import quote, urlsplit
from urllib.error import HTTPError

from .bounded_json import BoundedJsonError, loads_bounded_json
from .contract_spine.json_value import thaw_json_value
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict
from .native_cli_updates import BoundedNativeCliUpdateFetcher, NativeCliUpdateError
from .runtime_update_inventory import ENGINE_RELEASES, PACKAGES, REPOSITORIES
from .model_http_control import HTTPExecutionStopped

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_REF = re.compile(r"[A-Za-z0-9@][A-Za-z0-9._+/@:-]{0,255}\Z")
_PYPI_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+!-]{0,255}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = {"schema_version", "component_id", "channel", "version", "revision",
           "upstream_ref", "source_url", "checked_at_ns", "metadata_sha256", "resolution_sha256"}


class UpstreamReleaseUnavailable(RuntimeError):
    """No exact upstream target was resolved; no bundled target was substituted."""

    def __init__(self, message, *, reason="not_supported"):
        if reason not in {"not_supported", "invalid_metadata", "lookup_failed", "cancelled"}:
            raise ValueError("Unknown upstream release failure reason")
        self.reason = reason
        super().__init__(message)


def _temporary_network_failure(error):
    """Retry metadata transport once, never HTTP refusals or invalid metadata."""
    seen = set()
    while isinstance(error, BaseException) and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, HTTPError):
            return False
        if isinstance(error, (TimeoutError, ConnectionError, socket.gaierror)):
            return True
        if isinstance(error, HTTPExecutionStopped) and str(error) == "timeout":
            return True
        error = error.__cause__ or getattr(error, "reason", None) or error.__context__
    return False


def _oversized_commit_response(error):
    """Detect oversized /commits/{ref} diffs so we can fall back to the diff-free list endpoint."""
    seen = set()
    while isinstance(error, BaseException) and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, BoundedJsonError):
            return True
        if isinstance(error, NativeCliUpdateError) and "byte bound" in str(error).lower():
            return True
        error = error.__cause__ or getattr(error, "reason", None) or error.__context__
    return False


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def _ref(value):
    if not isinstance(value, str) or not _REF.fullmatch(value):
        raise ValueError("Upstream release reference is invalid")
    return value


def _pypi_ref(value):
    from packaging.version import Version

    if not isinstance(value, str) or not _PYPI_REF.fullmatch(value):
        raise ValueError("Python package release reference is invalid")
    Version(value)
    return value


def _stable_python_release(value):
    # The installed foundation already supplies packaging. Source selection is
    # separate from the target interpreter/wheel compatibility check at prepare.
    from packaging.version import InvalidVersion, Version

    current = _pypi_ref(value["info"]["version"])
    parsed = Version(current)
    if not parsed.is_prerelease and not parsed.is_devrelease and value["info"].get("yanked", False) is False:
        return current
    candidates = []
    releases = value.get("releases", {})
    if not isinstance(releases, dict):
        raise ValueError("The registry stable release listing is invalid")
    for version, files in releases.items():
        try:
            parsed = Version(version)
        except InvalidVersion:
            continue
        if (not parsed.is_prerelease and not parsed.is_devrelease and isinstance(files, list)
                and any(isinstance(row, dict) and row.get("yanked", False) is False for row in files)):
            candidates.append((parsed, _pypi_ref(version)))
    if not candidates:
        raise ValueError("The registry has no non-yanked stable release")
    return max(candidates)[1]


def _release_version(component_id, tag):
    # Magnitude publishes its engine source under the scoped CLI release tag.
    # Keep the complete Git tag for resolution, and its numeric version for UI.
    prefix = "@magnitudedev/cli@"
    if component_id == "inference.magnitude" and tag.startswith(prefix):
        return _ref(tag[len(prefix):])
    return tag.removeprefix("v")


def validate_resolved_release(document):
    """Check a saved resolution without fetching or silently updating it."""
    if (not isinstance(document, dict) or set(document) != _FIELDS
            or type(document["schema_version"]) is not int or document["schema_version"] != 1
            or type(document["checked_at_ns"]) is not int or document["checked_at_ns"] < 1):
        raise ValueError("Resolved component release has invalid fields")
    component = document["component_id"]
    if not isinstance(component, str):
        raise ValueError("Resolved component identity is invalid")
    repo = ENGINE_RELEASES.get(component) or REPOSITORIES.get(component)
    validate_ref = _pypi_ref if component in PACKAGES else _ref
    version, revision = validate_ref(document["version"]), validate_ref(document["revision"])
    upstream_ref = validate_ref(document["upstream_ref"])
    if ((document["channel"] == "stable" and _release_version(component, upstream_ref) != version)
            or (document["channel"] != "stable" and upstream_ref != version)):
        raise ValueError("Resolved upstream reference differs from its visible version")
    if repo:
        if not _SHA.fullmatch(revision):
            raise ValueError("GitHub source needs an exact commit")
        if document["channel"] not in {"stable", "default_branch", "explicit"}:
            raise ValueError("GitHub release channel is invalid")
        if ((document["channel"] == "stable" and version == revision)
                or (document["channel"] == "default_branch" and version != revision)):
            raise ValueError("Release channel differs from the component's source policy")
        expected = f"https://github.com/{repo}/archive/{revision}.tar.gz"
        # Saved Windows-fork resolutions remain exact historical records;
        # fresh Linux installations resolve the separately published Linux repo.
        if component == "inference.ninfer-3090" and document["source_url"] == f"https://github.com/Don-Chad/ninfer-3090/archive/{revision}.tar.gz":
            expected = document["source_url"]
    elif component in PACKAGES:
        if document["channel"] not in {"stable", "explicit"} or revision != version:
            raise ValueError("Python package release identity is invalid")
        expected = f"https://pypi.org/pypi/{PACKAGES[component]}/{quote(version, safe='')}/json"
    elif component == "sdk.lmstudio-js":
        if document["channel"] not in {"stable", "explicit"} or revision != version:
            raise ValueError("JavaScript package release identity is invalid")
        expected = f"https://registry.npmjs.org/@lmstudio%2Fsdk/{quote(version, safe='')}"
    else:
        raise ValueError("Component has no supported upstream release source")
    if document["source_url"] != expected:
        raise ValueError("Resolved source left the component's upstream authority")
    if (not isinstance(document["metadata_sha256"], str)
            or not _DIGEST.fullmatch(document["metadata_sha256"])
            or document["resolution_sha256"] != _digest(
                {key: value for key, value in document.items() if key != "resolution_sha256"})):
        raise ValueError("Resolved release fingerprint differs")
    return dict(document)


class OptionalComponentReleaseResolver:
    """Bounded public metadata reads; no install, command or catalog mutation."""

    def __init__(self, *, fetcher=None, clock=time.time_ns):
        self.fetcher = fetcher or BoundedNativeCliUpdateFetcher()
        self.clock = clock

    def resolve(self, component_id, *, ref=None, cancelled=lambda: False):
        if not isinstance(component_id, str):
            raise ValueError("Component identity must be text")
        if component_id == "inference.llama-cpp.expert-cache":
            raise UpstreamReleaseUnavailable(
                "Expert cache is a pinned unmerged proposal. Use its bundled tested version; "
                "a current stock release does not preserve that feature.")
        repo = ENGINE_RELEASES.get(component_id) or REPOSITORIES.get(component_id)
        package = PACKAGES.get(component_id)
        if ref is not None:
            if package:
                _pypi_ref(ref)
            else:
                _ref(ref)
        if not repo and not package and component_id != "sdk.lmstudio-js":
            raise UpstreamReleaseUnavailable("This component has no supported upstream release resolver")
        observations = []

        def read(url):
            for attempt in range(2):
                if cancelled():
                    raise UpstreamReleaseUnavailable("Release check was cancelled; nothing was installed", reason="cancelled")
                try:
                    raw = self.fetcher.fetch(url, accept="application/json", timeout_seconds=3)
                    break
                except (NativeCliUpdateError, OSError) as error:
                    if attempt or not _temporary_network_failure(error):
                        raise
            value = loads_bounded_json(raw, max_bytes=1024 * 1024)
            observations.append(hashlib.sha256(raw).hexdigest())
            if cancelled():
                raise UpstreamReleaseUnavailable("Release check was cancelled; nothing was installed", reason="cancelled")
            return value

        try:
            channel = "explicit" if ref is not None else "stable"
            if repo:
                api = f"https://api.github.com/repos/{repo}"

                def read_commit_sha(target):
                    quoted = quote(target, safe="")
                    try:
                        return read(f"{api}/commits/{quoted}")["sha"]
                    except (BoundedJsonError, NativeCliUpdateError) as error:
                        if not _oversized_commit_response(error):
                            raise
                        rows = read(f"{api}/commits?sha={quoted}&per_page=1")
                        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
                            raise ValueError("Upstream returned no exact source revision")
                        return rows[0]["sha"]

                if ref is not None:
                    version, revision = ref, read_commit_sha(ref)
                    upstream_ref = ref
                else:
                    try:
                        release = read(f"{api}/releases/latest")
                    except (NativeCliUpdateError, HTTPError) as error:
                        # Only an authoritative 404 means no stable release.
                        # Timeouts, rate limits and broken metadata stay failures.
                        cause = error
                        for _ in range(8):
                            if isinstance(cause, HTTPError) and cause.code == 404:
                                release = None
                                break
                            cause = cause.__cause__
                            if cause is None:
                                raise error
                        else:
                            raise error
                    if release is not None:
                        if (not isinstance(release, dict) or release.get("draft") is not False
                                or release.get("prerelease") is not False):
                            raise ValueError("Upstream did not return a stable release")
                        tag = _ref(release["tag_name"])
                        version = _release_version(component_id, tag)
                        upstream_ref = tag
                        revision = read_commit_sha(tag)
                    else:
                        channel = "default_branch"
                        value = read(f"{api}/commits?per_page=1")
                        if not isinstance(value, list) or len(value) != 1:
                            raise ValueError("Upstream returned no exact source revision")
                        version = revision = upstream_ref = value[0]["sha"]
                source = f"https://github.com/{repo}/archive/{revision}.tar.gz"
            elif package:
                suffix = "" if ref is None else f"/{quote(ref, safe='')}"
                value = read(f"https://pypi.org/pypi/{package}{suffix}/json")
                if ref is None:
                    stable = _stable_python_release(value)
                    if stable != value["info"]["version"]:
                        value = read(f"https://pypi.org/pypi/{package}/{quote(stable, safe='')}/json")
                        if value["info"]["version"] != stable or _stable_python_release(value) != stable:
                            raise ValueError("The registry stable release changed during resolution")
                version = revision = upstream_ref = _pypi_ref(value["info"]["version"])
                if ref is not None and version != ref:
                    raise ValueError("Python release differs from the requested version")
                source = f"https://pypi.org/pypi/{package}/{quote(version, safe='')}/json"
            else:
                value = read("https://registry.npmjs.org/@lmstudio%2Fsdk/" + quote(ref or "latest", safe=""))
                version = revision = upstream_ref = _ref(value["version"])
                if ref is not None and version != ref:
                    raise ValueError("JavaScript release differs from the requested version")
                tarball = urlsplit(value["dist"]["tarball"])
                if tarball.scheme != "https" or tarball.hostname != "registry.npmjs.org":
                    raise ValueError("JavaScript artifact left its official registry")
                source = f"https://registry.npmjs.org/@lmstudio%2Fsdk/{quote(version, safe='')}"
            document = {"schema_version": 1, "component_id": component_id,
                "channel": channel, "version": version, "revision": revision, "upstream_ref": upstream_ref,
                "source_url": source, "checked_at_ns": self.clock(),
                "metadata_sha256": _digest(observations)}
            document["resolution_sha256"] = _digest(document)
            return validate_resolved_release(document)
        except UpstreamReleaseUnavailable:
            raise
        except (OSError, ValueError, TypeError, KeyError, IndexError, NativeCliUpdateError) as error:
            if not isinstance(error, (OSError, NativeCliUpdateError)):
                raise UpstreamReleaseUnavailable(
                    "The current upstream release metadata is unsupported or incomplete. No version was installed. "
                    "Choose the bundled tested version or wait for a compatibility update.",
                    reason="invalid_metadata") from error
            raise UpstreamReleaseUnavailable(
                "The current upstream release could not be resolved. No version was installed. "
                "Retry the check, or explicitly choose the bundled tested version.", reason="lookup_failed") from error


class FrozenComponentReleaseSelections:
    """Use the install job's durable store to bind an operation to one target.

    A saved selection is metadata only. It does not approve acquisition or
    publication. A different component/ref needs a different operation identity.
    Concurrent admissions converge on the first committed selection.
    """
    schema = "components.release-selection"

    def __init__(self, store, resolver):
        if not isinstance(store, DurableJobDocumentStore):
            raise TypeError("Release selections need the owning durable job store")
        if not callable(getattr(resolver, "resolve", None)):
            raise TypeError("Release selections need a release resolver")
        self.store, self.resolver = store, resolver

    def get_or_resolve(self, operation_id, component_id, *, ref=None, cancelled=lambda: False):
        if (not isinstance(operation_id, str)
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", operation_id) is None):
            raise ValueError("Release operation identity is invalid")
        if not isinstance(component_id, str):
            raise ValueError("Component identity must be text")
        if ref is not None:
            _ref(ref)
        if cancelled():
            raise UpstreamReleaseUnavailable("Release selection was cancelled", reason="cancelled")
        identity = hashlib.sha256(operation_id.encode()).hexdigest()
        document_id = "component-release-" + identity

        def existing():
            try:
                row = self.store.load(document_id, include_deleted=True)
            except KeyError:
                return None
            value = thaw_json_value(row.document)
            if (row.deleted or row.revision != 1 or row.document_schema != self.schema
                    or row.document_schema_version != 1 or not isinstance(value, dict)
                    or set(value) != {"operation_id", "component_id", "requested_ref", "release"}
                    or value["operation_id"] != operation_id
                    or value["component_id"] != component_id or value["requested_ref"] != ref):
                raise ValueError("Saved release selection differs from this operation")
            release = validate_resolved_release(value["release"])
            if (release["component_id"] != component_id
                    or (ref is None and release["channel"] == "explicit")
                    or (ref is not None and (release["channel"] != "explicit" or release["version"] != ref))):
                raise ValueError("Saved release target differs from its request")
            return release

        release = existing()
        if release is not None:
            return release
        release = self.resolver.resolve(component_id, ref=ref, cancelled=cancelled)
        if cancelled():
            raise UpstreamReleaseUnavailable("Release selection was cancelled", reason="cancelled")
        document = {"operation_id": operation_id, "component_id": component_id,
                    "requested_ref": ref, "release": release}
        try:
            self.store.create(document_id, document, document_schema=self.schema,
                document_schema_version=1, command_id="select-release-" + identity)
        except JobDocumentConflict:
            # Another admission may have resolved the same moving channel first.
            # Load that winner; never overwrite it with the later observation.
            winner = existing()
            if winner is None:
                raise
            return winner
        return release
