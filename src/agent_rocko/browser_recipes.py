"""Immutable, owner-scoped HAR recipes adapted from TQ's web_adapter.

Captured traffic is evidence, never code or permission to execute. Derivation,
listing, inspection and preview use the existing artifact authority. Execution
stays with the separately reviewed browser navigation/interaction tools.
"""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .browser_capture import MAX_CAPTURE_BYTES
from .product_artifacts import ProductArtifactReference

MAX_RECIPE_BYTES = 128 * 1024
MAX_OPERATIONS = 64
_SECRET = re.compile(r"auth|cookie|password|passwd|secret|token|api.?key|csrf|xsrf|otp|session|credential|signature|^code$", re.I)
_STATIC = (".css", ".js", ".mjs", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".mp3", ".mp4", ".webm")


def _json(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def _owner(principal: str) -> str:
    return hashlib.sha256(principal.encode()).hexdigest()


def _origin(value: str) -> str:
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("Recipe origin must be a bounded HTTP(S) origin")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Recipe origin must be HTTP(S) without credentials")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("Recipe origin must contain only scheme, host and optional port")
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port
    if port and port != {"https": 443, "http": 80}[parsed.scheme]:
        host += f":{port}"
    return f"{parsed.scheme}://{host}"


class BrowserRecipeStore:
    def __init__(self, artifacts):
        self.artifacts = artifacts

    def _read(self, artifact_id: str, limit: int):
        manifest = self.artifacts.require(artifact_id)
        if manifest.size_bytes > limit:
            raise ValueError("Recipe input exceeds its size limit")
        manifest = self.artifacts.verify(artifact_id)
        return manifest, json.loads(b"".join(self.artifacts.iter_verified_range(manifest)))

    def derive(self, principal: str, *, har_artifact_id: str, title: str, origin: str):
        if not isinstance(title, str) or not title.strip() or len(title) > 96:
            raise ValueError("Recipe title must contain 1–96 characters")
        origin = _origin(origin)
        source, har = self._read(har_artifact_id, MAX_CAPTURE_BYTES)
        if source.producer != "browser.control" or source.metadata.get("format") != "har":
            raise ValueError("Choose a HAR artifact exported by Browser tools")
        exporter = source.metadata.get("owner")
        # Every Browser export records provenance, so one without an owner (saved
        # by an older version) is refused. Only a manifest with no provenance at
        # all, which Browser tools never write, carries no ownership to check.
        if exporter != _owner(principal) and not (exporter is None and not source.provenance):
            raise ValueError("Choose a HAR artifact you exported with Browser tools; export it again if it is old")
        log = har.get("log") if isinstance(har, dict) else None
        entries = log.get("entries") if isinstance(log, dict) else None
        if not isinstance(entries, list) or len(entries) > 200:
            raise ValueError("HAR must contain at most 200 request entries")
        operations = {}
        omitted = 0
        for entry in entries:
            request = entry.get("request", {}) if isinstance(entry, dict) else {}
            if not isinstance(request, dict):
                continue
            url = request.get("url", "")
            if not isinstance(url, str) or len(url) > 2048:
                continue
            try:
                parsed = urlsplit(url)
                if parsed.username or parsed.password or _origin(urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))) != origin:
                    continue
                path = parsed.path or "/"
                if path.lower().endswith(_STATIC):
                    continue
                # Keep names only, including for an imported older HAR whose
                # values were not redacted by the current exporter.
                query = list(dict.fromkeys(key for key, _ in parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=32)))
                if any(not key or len(key) > 128 for key in query):
                    continue
            except ValueError:
                continue
            method = request.get("method", "GET")
            if not isinstance(method, str) or method not in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}:
                continue
            identity = "op-" + hashlib.sha256(_json([method, path, query])).hexdigest()[:16]
            if identity in operations:
                continue
            if len(operations) >= MAX_OPERATIONS:
                omitted += 1
                continue
            operations[identity] = {"id": identity, "method": method, "path": path, "query_names": query,
                                    "sensitive_query": any(_SECRET.search(key) for key in query)}
        if not operations:
            raise ValueError("No non-static requests for this exact origin were found in the HAR")
        recipe = {"schema_version": 1, "status": "candidate", "owner": _owner(principal),
                  "title": title.strip(), "origin": origin, "source_artifact_id": har_artifact_id,
                  "operations": list(operations.values()), "omitted_operations": omitted}
        content = _json(recipe)
        if len(content) > MAX_RECIPE_BYTES:
            raise ValueError("Recipe exceeds its size limit; use a shorter capture")
        manifest = self.artifacts.put_bytes(content, media_type="application/json", producer="browser.recipe",
            provenance={"capability_id": "browser.control"}, parent_artifact_ids=(har_artifact_id,),
            metadata={"owner": recipe["owner"], "title": recipe["title"], "origin": origin})
        self.artifacts.ensure_reference(ProductArtifactReference(
            reference_id="browser-recipe:" + manifest.artifact_id[7:], artifact_id=manifest.artifact_id,
            owner_kind="system", owner_id="browser-recipes:" + recipe["owner"], purpose="saved-recipe",
            created_at_ns=manifest.created_at_ns, retain_until_ns=None,
        ))
        return {"schema_version": 1, "artifact": manifest.as_dict(), "recipe": recipe, "content_exposed_as_path": False}

    def get(self, principal: str, artifact_id: str):
        manifest = self.artifacts.require(artifact_id)
        if manifest.producer != "browser.recipe" or manifest.metadata.get("owner") != _owner(principal):
            raise ValueError("Recipe is not available to this owner")
        _, recipe = self._read(artifact_id, MAX_RECIPE_BYTES)
        if (not isinstance(recipe, dict) or recipe.get("schema_version") != 1
                or recipe.get("owner") != _owner(principal) or recipe.get("status") != "candidate"):
            raise ValueError("Recipe schema is not supported")
        return {"schema_version": 1, "artifact_id": artifact_id, "recipe": recipe}

    def list(self, principal: str, *, after_artifact_id=None):
        page = self.artifacts.enumerate_manifest_page(after_artifact_id=after_artifact_id, limit=100)
        entries = [{"artifact_id": item.artifact_id, "title": item.metadata.get("title"), "origin": item.metadata.get("origin")}
                   for item in page.manifests if item.producer == "browser.recipe" and item.metadata.get("owner") == _owner(principal)]
        return {"schema_version": 1, "recipes": entries,
                "next_cursor": page.manifests[-1].artifact_id if len(page.manifests) == 100 else None}

    def preview(self, principal: str, *, artifact_id: str, operation_id: str, inputs):
        recipe = self.get(principal, artifact_id)["recipe"]
        operation = next((item for item in recipe["operations"] if item["id"] == operation_id), None)
        if operation is None:
            raise ValueError("Recipe operation was not found")
        if not isinstance(inputs, Mapping) or set(inputs) != set(operation["query_names"]):
            raise ValueError("Supply exactly the operation's query parameters")
        if any(not isinstance(value, str) or len(value) > 512 for value in inputs.values()):
            raise ValueError("Query parameter values must be strings of at most 512 characters")
        if operation["sensitive_query"]:
            raise ValueError("This captured request needs credentials; use the separately authorized browser session")
        origin = urlsplit(recipe["origin"])
        url = urlunsplit((origin.scheme, origin.netloc, operation["path"], urlencode(inputs), ""))
        if len(url.encode()) > 2048:
            raise ValueError("Preview URL exceeds the browser URL limit")
        return {"schema_version": 1, "artifact_id": artifact_id, "operation_id": operation_id,
                "method": operation["method"], "url": url, "execution_allowed": False,
                "review_required": True,
                "note": "Preview only. Review the exact URL, then use a separate browser navigation for GET requests. Other methods require their own reviewed workflow."}
