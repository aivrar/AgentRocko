"""GitHub repository administration operations and the opt-in all-repositories access rule."""

from __future__ import annotations

import base64
import json
import urllib.parse

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.connector_application_services import (
    CONNECTOR_EFFECT_ACTIONS,
    CONNECTOR_OPERATIONS,
    CONNECTOR_READ_ACTIONS,
)
from agent_rocko.connectors.access_rules import (
    GITHUB_REPOSITORY_OPERATIONS,
    ConnectorCaller,
    normalize_access_rules,
    scoped_arguments,
)
from agent_rocko.connectors.core import ConnectorError, ConnectorPolicyError, normalize_policy
from agent_rocko.connectors.providers import GITHUB_TOOL_OPERATIONS, GitHubAdapter
from agent_rocko.mediated_application_services import _validate_connector_account_access

from .test_connector_account_access import ROCKO, _agent, _call, _connect, world  # noqa: F401  (fixture)
from .test_connector_application_services import _ui

SHA = "a" * 40
SHA2 = "b" * 40


class _Response:
    def __init__(self, status, payload, headers=None):
        self.status = status
        self._raw = b"" if payload is None else json.dumps(payload).encode()
        self.headers = headers or {}

    def read(self, _limit):
        return self._raw

    def close(self):
        pass


class Opener:
    """Routes (METHOD, path) to canned GitHub responses and records every request."""

    def __init__(self, routes):
        self.routes = routes
        self.requests = []
        self.raw_paths = []

    def open(self, request, timeout=None):
        parsed = urllib.parse.urlsplit(request.full_url)
        self.raw_paths.append(parsed.path)
        parsed = parsed._replace(path=urllib.parse.unquote(parsed.path))
        if request.data:
            try:
                body = json.loads(request.data)
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = request.data
        else:
            body = None
        self.requests.append((request.get_method(), parsed.path, parsed.query, body))
        route = self.routes.get((request.get_method(), parsed.path))
        if route is None:
            return _Response(404, {"message": "Not Found"})
        status, payload, *headers = route if isinstance(route, tuple) else (200, route)
        return _Response(status, payload, headers[0] if headers else None)


def adapter(routes):
    opener = Opener(routes)
    return GitHubAdapter(opener=opener), opener


def run(routes, operation, args):
    github, opener = adapter(routes)
    return github.execute(operation, "token", args), opener.requests


def sent(requests, method):
    return [row for row in requests if row[0] == method]


# --- registration -----------------------------------------------------------------------------------------------

NEW_OPERATIONS = {
    "create_repository": "write", "update_repository": "write", "create_branch": "write",
    "create_or_update_file": "write", "delete_repository": "destructive", "delete_branch": "destructive",
    "delete_file": "destructive",
}


def test_new_operations_are_registered_with_their_effects_and_repository_scope():
    registered = {op: effect for op, effect in GITHUB_TOOL_OPERATIONS.values()}
    for operation, effect in NEW_OPERATIONS.items():
        assert registered[operation] == effect
        assert operation in GITHUB_REPOSITORY_OPERATIONS
        assert f"github.{operation}" in CONNECTOR_EFFECT_ACTIONS
        assert CONNECTOR_OPERATIONS[f"github.{operation}"][2] == effect
    assert registered["create_private_repository"] == "write"
    assert CONNECTOR_READ_ACTIONS.isdisjoint(CONNECTOR_EFFECT_ACTIONS)


# --- list_repositories ------------------------------------------------------------------------------------------

def test_list_repositories_returns_activity_fields_and_honors_sort():
    item = {"id": 1, "full_name": "octo/site", "private": False, "pushed_at": "2026-12-01T00:00:00Z",
            "fork": True, "archived": True, "stargazers_count": 7, "topics": ["web", "docs"],
            "default_branch": "main", "visibility": "public"}
    result, requests = run({("GET", "/user/repos"): [item]}, "list_repositories",
                           {"sort": "pushed", "direction": "asc"})
    [repository] = result["repositories"]
    assert repository["pushed_at"] == "2026-12-01T00:00:00Z" and repository["fork"] is True
    assert repository["archived"] is True and repository["stargazers_count"] == 7
    assert repository["topics"] == ["web", "docs"] and repository["full_name"] == "octo/site"
    query = urllib.parse.parse_qs(requests[0][2])
    assert query["sort"] == ["pushed"] and query["direction"] == ["asc"]
    _result, requests = run({("GET", "/user/repos"): []}, "list_repositories", {})
    query = urllib.parse.parse_qs(requests[0][2])
    assert query["sort"] == ["updated"] and query["direction"] == ["desc"]
    for bad in ({"sort": "stars"}, {"direction": "up"}, {"sort": " Updated "}, {"direction": "ASC"},
                *({"sort": value} for value in ("", None, False, [])),
                *({"direction": value} for value in ("", None, 0, {}))):
        github, opener = adapter({})
        with pytest.raises(ConnectorError):
            github.execute("list_repositories", "token", bad)
        assert opener.requests == []


# --- create_repository ------------------------------------------------------------------------------------------

def _created(full_name, private):
    return {"full_name": full_name, "private": private, "visibility": "private" if private else "public",
            "html_url": f"https://github.com/{full_name}", "clone_url": f"https://github.com/{full_name}.git",
            "default_branch": "main"}


@pytest.mark.parametrize("license_template", ["mit", "apache-2.0", "gpl-3.0", "bsd-3-clause", ""])
def test_create_public_personal_repository_with_any_license(license_template):
    routes = {("GET", "/user"): {"login": "octo"}, ("POST", "/user/repos"): (201, _created("octo/site", False))}
    result, requests = run(routes, "create_repository", {
        "owner": "octo", "repo": "site", "private": False, "license_template": license_template,
        "homepage": "https://octo.example", "description": "Site", "has_projects": True})
    [(_, path, _, body)] = sent(requests, "POST")
    assert path == "/user/repos" and body["private"] is False and body["name"] == "site"
    assert body.get("license_template", "") == license_template and body["homepage"] == "https://octo.example"
    assert body["has_projects"] is True and body["auto_init"] is True
    assert result["created"] is True and result["repository"] == "octo/site"
    assert result["private"] is False and result["visibility"] == "public" and result["warnings"] == []
    assert result["clone_url"] == "https://github.com/octo/site.git" and result["default_branch"] == "main"


def test_create_private_organization_repository_and_default_is_private():
    routes = {("GET", "/user"): {"login": "octo"}, ("POST", "/orgs/acme/repos"): (201, _created("acme/tool", True))}
    result, requests = run(routes, "create_repository", {"owner": "acme", "repo": "tool",
                                                         "license_template": "gpl-3.0"})
    [(_, path, _, body)] = sent(requests, "POST")
    assert path == "/orgs/acme/repos" and body["private"] is True and body["license_template"] == "gpl-3.0"
    assert result["owner_type"] == "organization" and result["private"] is True


def test_create_repository_warns_when_github_reports_other_visibility_and_refuses_wrong_identity():
    routes = {("GET", "/user"): {"login": "octo"}, ("POST", "/user/repos"): (201, _created("octo/site", False))}
    result, _ = run(routes, "create_repository", {"owner": "octo", "repo": "site", "private": True})
    assert result["private"] is False and "PUBLIC" in result["warnings"][0]
    routes[("POST", "/user/repos")] = (201, _created("octo/other", True))
    with pytest.raises(ConnectorError, match="unexpected repository identity"):
        run(routes, "create_repository", {"owner": "octo", "repo": "site"})


@pytest.mark.parametrize("args", [
    {"owner": "octo", "repo": "x."}, {"owner": "octo", "repo": "x.git"}, {"owner": "-octo", "repo": "x"},
    {"owner": "octo", "repo": "x.GIT"},
    {"owner": "octo_x", "repo": "x"}, {"owner": "octo", "repo": "x", "license_template": "MIT License!"},
    {"owner": "octo", "repo": "x", "license_template": "../mit"}, {"owner": "octo", "repo": "x", "homepage": "ftp://x"},
    {"owner": "octo", "repo": "x", "homepage": "https://[bad"},
    {"owner": "octo", "repo": "x", "homepage": "https://example.com:bad"},
    {"owner": "octo", "repo": "x", "license_template": 123}, {"owner": "octo", "repo": "x", "license_template": "mit."},
    {"owner": "octo", "repo": "x", "private": "maybe"}, {"owner": "octo", "repo": "x", "visibility": "public"},
    {"owner": "octo", "repo": "x", "initialize": False, "license_template": "mit"},
    {"owner": "octo", "repo": "x", "initialize": True, "auto_init": False},
])
def test_create_repository_rejects_invalid_input_before_any_request(args):
    github, opener = adapter({("GET", "/user"): {"login": "octo"}})
    with pytest.raises(ConnectorError):
        github.execute("create_repository", "token", args)
    assert opener.requests == []


@pytest.mark.parametrize("field,value", [("private", "false"), ("initialize", "true"), ("auto_init", 0),
                                         ("has_projects", 1), ("has_issues", None), ("has_wiki", "false")])
def test_create_repository_rejects_non_boolean_flags(field, value):
    github, opener = adapter({})
    with pytest.raises(ConnectorError, match=f"{field} must be a boolean"):
        github.execute("create_repository", "token", {"owner": "octo", "repo": "site", field: value})
    assert opener.requests == []


@pytest.mark.parametrize("repo", [".github", ".github-private"])
def test_dot_prefixed_repository_names_are_valid(repo):
    slug = f"octo/{repo}"
    routes = {("GET", "/user"): {"login": "octo"}, ("POST", "/user/repos"): (201, _created(slug, True)),
              ("GET", f"/repos/{slug}"): _created(slug, True)}
    args = {"owner": "octo", "repo": repo}
    for operation in ("create_repository", "create_private_repository"):
        result, requests = run(routes, operation, args)
        assert result["created"] and sent(requests, "POST")[0][3]["name"] == repo
    assert normalize_access_rules({"github_repositories": [slug]})["github_repositories"] == [slug]


@pytest.mark.parametrize("owner,repo", [(".", "site"), ("..", "site"), ("octo", "."), ("octo", ".."),
                                        (123, "site"), ("octo", 123)])
def test_unsafe_repository_segments_are_refused_in_paths_and_rules(owner, repo):
    github, opener = adapter({})
    with pytest.raises(ConnectorError, match="valid owner and repository"):
        github.execute("delete_repository", "token", {"owner": owner, "repo": repo,
                                                       "confirm_repository": f"{owner}/{repo}"})
    assert opener.requests == []
    rule = f"{owner}/{repo}" if isinstance(owner, str) and isinstance(repo, str) else (owner, repo)
    with pytest.raises(ConnectorPolicyError):
        normalize_access_rules({"github_repositories": [rule]})


def test_create_private_repository_is_unchanged():
    routes = {("GET", "/user"): {"login": "octo"}, ("POST", "/user/repos"): (201, _created("octo/p", True)),
              ("GET", "/repos/octo/p"): {**_created("octo/p", True), "has_wiki": True}}
    result, requests = run(routes, "create_private_repository", {"owner": "octo", "repo": "p"})
    [(_, _, _, body)] = sent(requests, "POST")
    assert body["private"] is True and body["license_template"] == "mit" and result["verified_private"] is True
    with pytest.raises(ConnectorError, match="only the MIT license"):
        run(routes, "create_private_repository", {"owner": "octo", "repo": "p", "license_template": "apache-2.0"})


# --- update_repository ------------------------------------------------------------------------------------------

def test_update_repository_changes_visibility_description_archive_and_topics():
    patched = {"full_name": "octo/site", "private": False, "archived": True, "description": "New"}
    routes = {("PATCH", "/repos/octo/site"): patched, ("PUT", "/repos/octo/site/topics"): {"names": ["web", "ai"]}}
    result, requests = run(routes, "update_repository", {
        "owner": "octo", "repo": "site", "private": False, "description": "New", "archived": True,
        "topics": ["web", "AI"]})
    [(_, _, _, body)] = sent(requests, "PATCH")
    assert body == {"description": "New", "private": False, "archived": True}
    [(_, _, _, topics)] = sent(requests, "PUT")
    assert topics == {"names": ["web", "ai"]}
    assert [method for method, *_ in requests] == ["PUT", "PATCH"]
    assert result["repository"]["private"] is False and result["repository"]["topics"] == ["web", "ai"]
    assert result["changed"] == ["archived", "description", "private", "topics"] and result["warnings"] == []
    assert result["repository_updated"] is True and result["topics_updated"] is True


@pytest.mark.parametrize("status", [401, 403, 500])
def test_repository_update_reports_topics_applied_and_never_replays_them(world, monkeypatch, status):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    manager.set_policy(connection["id"], {"allow_write": True, "agent_access": {
        "principals": [ROCKO], "allow_all_repositories": True}})
    github, opener = adapter({("PUT", "/repos/octo/site/topics"): {"names": ["docs"]},
                              ("PATCH", "/repos/octo/site"): (status, {"message": "untrusted provider error"})})
    manager.adapters["github"] = github
    monkeypatch.setattr(manager, "_refresh_connection", lambda _: pytest.fail("A partial write must not be replayed"))
    result = _call(invoke, _agent(), {"action": "github.update_repository", "connection_id": connection["id"],
                                     "arguments": {"owner": "octo", "repo": "site", "archived": True,
                                                   "topics": ["docs"]}})
    assert result["ok"] is False
    outcome = result["result"]
    assert outcome["repository_updated"] is False and outcome["topics_updated"] is True
    assert outcome["changed"] == ["topics"] and outcome["retry_safe"] is False
    assert outcome["repository"]["topics"] == ["docs"] and "untrusted provider error" not in outcome["error"]
    assert [method for method, *_ in opener.requests] == ["PUT", "PATCH"]
    assert manager.store.list_audit(1)[0]["outcome"] == "partial"


def test_repository_topics_only_reads_summary_before_writing():
    routes = {("GET", "/repos/octo/site"): _created("octo/site", True),
              ("PUT", "/repos/octo/site/topics"): {"names": []}}
    result, requests = run(routes, "update_repository", {"owner": "octo", "repo": "site", "topics": []})
    assert [method for method, *_ in requests] == ["GET", "PUT"]
    assert result["repository_updated"] is False and result["topics_updated"] is True
    assert result["repository"]["topics"] == [] and result["changed"] == ["topics"]


def test_update_repository_requires_a_valid_field():
    for args in ({}, {"name": "renamed"}, {"topics": ["Not valid!"]}, {"homepage": "javascript:alert(1)"},
                 {"homepage": "https://[invalid"}, {"default_branch": "bad..branch"}, {"default_branch": ""},
                 {"visibility": "internal"}, {"private": 0}, {"archived": "false"}):
        github, opener = adapter({})
        with pytest.raises(ConnectorError):
            github.execute("update_repository", "token", {"owner": "octo", "repo": "site", **args})
        assert opener.requests == []


# --- delete_repository ------------------------------------------------------------------------------------------

def test_delete_repository_requires_the_exact_confirmation():
    for confirm in (None, 123, "", "octo/sit", "other/site", "site", "Octo/Site", " octo/site", "octo/site "):
        github, opener = adapter({("DELETE", "/repos/octo/site"): (204, None)})
        args = {"owner": "octo", "repo": "site"}
        if confirm is not None:
            args["confirm_repository"] = confirm
        with pytest.raises(ConnectorError, match="confirm_repository"):
            github.execute("delete_repository", "token", args)
        assert opener.requests == []
    result, requests = run({("DELETE", "/repos/Octo/Site"): (204, None)}, "delete_repository",
                           {"owner": "Octo", "repo": "Site", "confirm_repository": "Octo/Site"})
    assert result["deleted"] is True and [row[:2] for row in requests] == [("DELETE", "/repos/Octo/Site")]


def test_delete_repository_needs_destructive_permission(world):  # noqa: F811
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    args = {"owner": "octo", "repo": "site", "confirm_repository": "octo/site"}
    request = {"action": "github.delete_repository", "connection_id": connection["id"], "arguments": args}
    manager.set_policy(connection["id"], {"allow_write": True, "agent_access": {
        "principals": [ROCKO], "allow_all_repositories": True}})
    with pytest.raises(ApplicationServiceError, match="destructive"):
        _call(invoke, _agent(), request)
    manager.set_policy(connection["id"], {"allow_write": True, "allow_destructive": True, "agent_access": {
        "principals": [ROCKO, "api-token:remote"], "allow_all_repositories": True}})
    for context in (_agent("api-token:remote", transport="http", remote=True, mediated=False),
                    _agent("api-token:remote", transport="http", mediated=False),
                    _agent(mediated=False)):
        with pytest.raises(ApplicationServiceError) as refused:
            _call(invoke, context, request)
        assert (refused.value.code, refused.value.status) == ("connectors.approval_required", 403)
    assert manager.adapters["github"].calls == []
    result = _call(invoke, _agent(), request)
    assert result["ok"] and manager.adapters["github"].calls[-1] == ("delete_repository", args)
    assert _call(invoke, _ui(), request)["ok"]


# --- branches ---------------------------------------------------------------------------------------------------

def test_create_branch_from_default_branch_head_or_exact_sha():
    routes = {("GET", "/repos/octo/site"): {"default_branch": "main"},
              ("GET", "/repos/octo/site/git/ref/heads/main"): {"object": {"sha": SHA}},
              ("POST", "/repos/octo/site/git/refs"): (201, {"ref": "refs/heads/feature/x", "object": {"sha": SHA}})}
    result, requests = run(routes, "create_branch", {"owner": "octo", "repo": "site", "branch": "feature/x"})
    [(_, _, _, body)] = sent(requests, "POST")
    assert body == {"ref": "refs/heads/feature/x", "sha": SHA}
    assert result == {"created": True, "repository": "octo/site", "branch": "feature/x", "sha": SHA,
                      "from_branch": "main"}
    _result, requests = run(routes, "create_branch", {"owner": "octo", "repo": "site", "branch": "feature/x",
                                                      "from_sha": SHA2})
    assert [row[0] for row in requests] == ["POST"] and requests[0][3]["sha"] == SHA2


@pytest.mark.parametrize("branch", ["", "a..b", "/lead", "trail/", "has space", "tab\tname", "x.lock", "a//b",
                                    "-dash", "a~1", "a:b", ".hidden", "ctrl\x01", "a.lock/b", "a/.hidden",
                                    "a/@{b}", "a/white\u00a0space", "a/ctrl\x85", None, 7])
def test_unsafe_branch_names_are_refused(branch):
    github, opener = adapter({})
    with pytest.raises(ConnectorError):
        github.execute("create_branch", "token", {"owner": "octo", "repo": "site", "branch": branch,
                                                   "from_sha": SHA})
    assert opener.requests == []


def test_create_branch_checks_supplied_source_and_quotes_each_ref_segment():
    routes = {("GET", "/repos/octo/.github/git/ref/heads/release/a#%"): {"object": {"sha": SHA}},
              ("POST", "/repos/octo/.github/git/refs"): {"ref": "refs/heads/new"}}
    github, opener = adapter(routes)
    args = {"owner": "octo", "repo": ".github", "branch": "new"}
    for bad in ("", " a", "a.lock/b", None, 1):
        with pytest.raises(ConnectorError, match="from_branch"):
            github.execute("create_branch", "token", {**args, "from_branch": bad})
    assert opener.requests == []
    github.execute("create_branch", "token", {**args, "from_branch": "release/a#%"})
    assert opener.raw_paths[0] == "/repos/octo/.github/git/ref/heads/release/a%23%25"


def test_delete_branch_refuses_the_default_branch():
    routes = {("GET", "/repos/octo/site"): {"default_branch": "main"},
              ("DELETE", "/repos/octo/site/git/refs/heads/old/work"): (204, None)}
    github, opener = adapter(routes)
    with pytest.raises(ConnectorError, match="default branch"):
        github.execute("delete_branch", "token", {"owner": "octo", "repo": "site", "branch": "main"})
    assert sent(opener.requests, "DELETE") == []
    result = github.execute("delete_branch", "token", {"owner": "octo", "repo": "site", "branch": "old/work"})
    assert result["deleted"] is True
    assert sent(opener.requests, "DELETE")[0][1] == "/repos/octo/site/git/refs/heads/old/work"


# --- files ------------------------------------------------------------------------------------------------------

ROOT_TREE = "c" * 40
DOCS_TREE = "d" * 40


def file_lookup(branch="main", entries=()):
    return {("GET", "/repos/octo/site"): {"default_branch": branch},
            ("GET", f"/repos/octo/site/branches/{branch}"): {
                "name": branch, "commit": {"commit": {"tree": {"sha": ROOT_TREE}}}},
            ("GET", f"/repos/octo/site/git/trees/{ROOT_TREE}"): {"tree": list(entries), "truncated": False}}


def test_create_new_file_then_update_existing_file_with_fetched_sha():
    path = "/repos/octo/site/contents/docs/read me #%?.md"
    written = {"content": {"sha": SHA2, "html_url": "https://github.com/x"}, "commit": {"sha": SHA, "html_url": "c"}}
    branch = "changes/today#%"
    routes = file_lookup(branch)
    routes[("PUT", path)] = (201, written)
    github, opener = adapter(routes)
    args = {"owner": "octo", "repo": "site", "path": "docs/read me #%?.md", "content": "héllo", "message": "Add"}
    result = github.execute("create_or_update_file", "token", {**args, "branch": branch})
    assert opener.raw_paths == ["/repos/octo/site/branches/changes%2Ftoday%23%25",
                                f"/repos/octo/site/git/trees/{ROOT_TREE}",
                                "/repos/octo/site/contents/docs/read%20me%20%23%25%3F.md"]
    assert opener.requests[-1][3] == {
        "message": "Add", "content": base64.b64encode("héllo".encode()).decode(), "branch": branch,
    }
    assert result["created"] is True and result["updated"] is False and result["commit_sha"] == SHA
    routes = file_lookup(entries=[{"type": "tree", "mode": "040000", "path": "docs", "sha": DOCS_TREE}])
    routes[("GET", f"/repos/octo/site/git/trees/{DOCS_TREE}")] = {
        "tree": [{"type": "blob", "mode": "100755", "path": "read me #%?.md", "sha": SHA}], "truncated": False,
    }
    routes[("PUT", path)] = written
    result, requests = run(routes, "create_or_update_file", {**args, "content": "new", "message": "Edit"})
    assert [row[1] for row in requests] == [
        "/repos/octo/site", "/repos/octo/site/branches/main", f"/repos/octo/site/git/trees/{ROOT_TREE}",
        f"/repos/octo/site/git/trees/{DOCS_TREE}", path,
    ]
    assert requests[-1][3]["sha"] == SHA and requests[-1][3]["branch"] == "main"
    assert result["updated"] is True and result["previous_sha"] == SHA


def test_create_first_file_on_pinned_empty_default_branch():
    routes = {("GET", "/repos/octo/site"): {"default_branch": "main"},
              ("GET", "/repos/octo/site/branches"): [],
              ("PUT", "/repos/octo/site/contents/a.txt"): (201, {"content": {}, "commit": {}})}
    result, requests = run(routes, "create_or_update_file", {
        "owner": "octo", "repo": "site", "path": "a.txt", "content": "x", "message": "Add"})
    assert result["created"] and requests[-1][3]["branch"] == "main"


@pytest.mark.parametrize("operation", ["create_or_update_file", "delete_file"])
@pytest.mark.parametrize("kind,mode,path", [
    ("blob", "120000", "entry"), ("commit", "160000", "entry"), ("tree", "040000", "entry"),
    ("blob", "120000", "entry/child.txt"), ("commit", "160000", "entry/child.txt"),
])
def test_file_mutation_rejects_non_regular_targets_even_with_matching_sha(operation, kind, mode, path):
    routes = file_lookup(entries=[{"path": "entry", "type": kind, "mode": mode, "sha": SHA}])
    github, opener = adapter(routes)
    args = {"owner": "octo", "repo": "site", "path": path, "message": "Edit"}
    if operation == "create_or_update_file":
        args["content"] = "new"
    for supplied in ({}, {"sha": SHA}):
        with pytest.raises(ConnectorError, match="regular file|regular directory"):
            github.execute(operation, "token", {**args, **supplied})
    assert all(row[0] == "GET" for row in opener.requests)


@pytest.mark.parametrize("operation,method", [("create_or_update_file", "PUT"), ("delete_file", "DELETE")])
def test_caller_sha_must_match_verified_regular_file(operation, method):
    path = "/repos/octo/site/contents/a.txt"
    routes = file_lookup(entries=[{"path": "a.txt", "type": "blob", "mode": "100644", "sha": SHA}])
    routes[(method, path)] = {"content": {}, "commit": {}}
    github, opener = adapter(routes)
    args = {"owner": "octo", "repo": "site", "path": "a.txt", "message": "Edit"}
    if method == "PUT":
        args["content"] = "new"
    with pytest.raises(ConnectorError, match="supplied sha does not match"):
        github.execute(operation, "token", {**args, "sha": SHA2})
    assert all(row[0] == "GET" for row in opener.requests)
    result = github.execute(operation, "token", {**args, "sha": SHA})
    assert sent(opener.requests, method)[0][3]["sha"] == result["previous_sha"] == SHA


@pytest.mark.parametrize("args", [
    {"path": "../x"}, {"path": "/abs"}, {"path": "a/\x00b"}, {"path": "a/./b"}, {"path": "a\\b"}, {"path": ""},
    {"message": ""}, {"content": 5}, {"sha": "not-a-sha"}, {"branch": "bad..ref"}, {"branch": ""},
    {"branch": None}, {"branch": []},
    {"content": "x" * (1024 * 1024 + 1)},
])
def test_unsafe_file_writes_are_refused_before_any_request(args):
    github, opener = adapter({})
    with pytest.raises(ConnectorError):
        github.execute("create_or_update_file", "token", {
            "owner": "octo", "repo": "site", "path": "a.txt", "content": "x", "message": "m", **args})
    assert opener.requests == []


def test_delete_file_pins_the_default_branch_and_uses_verified_current_sha():
    path = "/repos/octo/site/contents/old.txt"
    routes = file_lookup(entries=[{"path": "old.txt", "type": "blob", "mode": "100644", "sha": SHA}])
    routes[("DELETE", path)] = {"commit": {"sha": SHA2}}
    result, requests = run(routes, "delete_file", {"owner": "octo", "repo": "site", "path": "old.txt",
                                                   "message": "Remove"})
    assert [row[1] for row in requests[:2]] == ["/repos/octo/site", "/repos/octo/site/branches/main"]
    assert sent(requests, "DELETE")[0][3] == {"message": "Remove", "sha": SHA, "branch": "main"}
    assert result["deleted"] is True and result["previous_sha"] == SHA and result["commit_sha"] == SHA2
    with pytest.raises(ConnectorError, match="does not exist"):
        run(routes, "delete_file", {"owner": "octo", "repo": "site", "path": "missing.txt", "message": "Remove"})


def test_implicit_file_branch_is_not_resolved_again_after_401(world, monkeypatch):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    manager.set_policy(connection["id"], {"allow_write": True, "agent_access": {
        "principals": [ROCKO], "allow_all_repositories": True}})
    routes = file_lookup()
    routes[("PUT", "/repos/octo/site/contents/a.txt")] = (401, {"message": "Reauthorize GitHub"})
    github, opener = adapter(routes)
    manager.adapters["github"] = github
    monkeypatch.setattr(manager, "_refresh_connection", lambda _: pytest.fail("The default branch must stay pinned"))
    with pytest.raises(ApplicationServiceError) as error:
        _call(invoke, _agent(), {"action": "github.create_or_update_file", "connection_id": connection["id"],
                                "arguments": {"owner": "octo", "repo": "site", "path": "a.txt",
                                              "content": "x", "message": "Add"}})
    assert error.value.code == "connectors.reauthorize"
    assert [row[1] for row in opener.requests].count("/repos/octo/site") == 1
    assert opener.requests[-1][3]["branch"] == "main"


# --- allow_all_repositories -------------------------------------------------------------------------------------

def _github_connection(**rules):
    return {"policy": {"agent_access": {"principals": [ROCKO], **rules}}}


def test_all_repositories_rule_is_off_by_default_and_must_be_boolean():
    assert normalize_access_rules({})["allow_all_repositories"] is False
    assert normalize_policy({})["agent_access"]["allow_all_repositories"] is False
    for bad in ("true", 1, None, [True]):
        with pytest.raises(ConnectorPolicyError, match="All-repositories permission"):
            normalize_access_rules({"allow_all_repositories": bad})


def test_default_rules_still_refuse_unlisted_github_writes():
    caller = ConnectorCaller(ROCKO)
    for operation in ("create_issue", "create_repository", "delete_repository"):
        with pytest.raises(ConnectorPolicyError, match="allow_all_repositories"):
            scoped_arguments(_github_connection(), caller, "github", operation, "write", {"owner": "o", "repo": "r"})
    with pytest.raises(ConnectorPolicyError, match="account-wide"):
        scoped_arguments(_github_connection(), caller, "github", "mark_notification_thread_read", "write", {})


def test_all_repositories_rule_waives_only_repository_membership():
    caller = ConnectorCaller(ROCKO)
    connection = _github_connection(allow_all_repositories=True)
    for operation, args in (("create_issue", {"owner": "any", "repo": "thing"}),
                            ("create_repository", {"owner": "acme", "repo": "new"}),
                            ("mark_notifications_read", {"owner": "o", "repo": "r"})):
        assert scoped_arguments(connection, caller, "github", operation, "write", args) == args
    assert scoped_arguments(connection, caller, "github", "list_repositories", "read", {}) == {}
    for operation in ("mark_notification_thread_read", "mark_notification_thread_done", "list_repositories"):
        with pytest.raises(ConnectorPolicyError, match="account-wide"):
            scoped_arguments(connection, caller, "github", operation, "write", {"owner": "o", "repo": "r"})
    with pytest.raises(ConnectorPolicyError):
        scoped_arguments(connection, caller, "github", "mark_notifications_read", "write", {})
    # An explicit list still wins when both are set.
    both = _github_connection(allow_all_repositories=True, github_repositories=["o/allowed"])
    scoped_arguments(both, caller, "github", "create_issue", "write", {"owner": "o", "repo": "allowed"})
    with pytest.raises(ConnectorPolicyError):
        scoped_arguments(both, caller, "github", "create_issue", "write", {"owner": "o", "repo": "other"})
    # Other providers are unaffected by the GitHub rule.
    with pytest.raises(ConnectorPolicyError):
        scoped_arguments(_github_connection(allow_all_repositories=True), caller, "discord", "send_channel_message",
                         "write", {"channel_id": "1"})


def test_all_repositories_rule_reaches_the_service_without_listing_repositories(world):  # noqa: F811
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    manager.set_policy(connection["id"], {"allow_write": True, "agent_access": {"principals": [ROCKO]}})
    request = {"action": "github.create_issue", "connection_id": connection["id"],
               "arguments": {"owner": "octo", "repo": "anything", "title": "Hi"}}
    with pytest.raises(ApplicationServiceError, match="outside the allowed repository list"):
        _call(invoke, _agent(), request)
    manager.set_policy(connection["id"], {"allow_write": True, "agent_access": {
        "principals": [ROCKO], "allow_all_repositories": True}})
    assert _call(invoke, _agent(), request)["ok"]
    assert manager.adapters["github"].calls[-1][0] == "create_issue"


def test_connector_service_preserves_explicit_null_for_strict_github_validation(world):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    manager.set_policy(connection["id"], {"allow_write": True, "agent_access": {
        "principals": [ROCKO], "allow_all_repositories": True}})
    github, opener = adapter({})
    manager.adapters["github"] = github
    with pytest.raises(ApplicationServiceError, match="private must be a boolean"):
        _call(invoke, _agent(), {"action": "github.create_repository", "connection_id": connection["id"],
                                "arguments": {"owner": "octo", "repo": "site", "private": None}})
    assert opener.requests == []


def test_account_access_card_can_turn_on_all_repositories(world):  # noqa: F811
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    payload = {"action": "account_access", "connection_id": connection["id"],
               "expected_policy_sha256": manager._connection(connection["id"])["policy_sha256"],
               "allow_write": True, "allow_all_repositories": True, "github_repositories": []}
    _validate_connector_account_access({"payload_json": json.dumps(payload)})
    result = _call(invoke, _agent(), payload)
    saved = manager._connection(connection["id"])["policy"]
    assert saved["agent_access"]["allow_all_repositories"] is True and saved["agent_access"]["principals"] == [ROCKO]
    assert result["policy"]["agent_access"] == {"principals": [ROCKO], "allow_all_repositories": True}
    view = _call(invoke, _agent(), {"action": "accounts"})["connections"][0]["policy"]["agent_access"]
    assert view["allow_all_repositories"] is True
    for bad in ("yes", 1, None):
        refused = {**payload, "expected_policy_sha256": manager._connection(connection["id"])["policy_sha256"],
                   "allow_all_repositories": bad}
        with pytest.raises(ValueError):
            _validate_connector_account_access({"payload_json": json.dumps(refused)})
        with pytest.raises(ApplicationServiceError) as invalid:
            _call(invoke, _agent(), refused)
        assert invalid.value.code == "connectors.invalid_request"


# --- comment_discussion & directory pagination ------------------------------------------------------------------

def test_comment_discussion_registration_and_graphql_mutation():
    assert GITHUB_TOOL_OPERATIONS["github_comment_discussion"] == ("comment_discussion", "write")
    assert "comment_discussion" in GITHUB_REPOSITORY_OPERATIONS
    assert "github.comment_discussion" in CONNECTOR_EFFECT_ACTIONS
    assert CONNECTOR_OPERATIONS["github.comment_discussion"][2] == "write"

    calls = []

    class GraphQLOpener:
        def open(self, request, timeout=None):
            body = json.loads(request.data)
            calls.append((request.get_method(), urllib.parse.urlsplit(request.full_url).path, body))
            if "TQDiscussionId" in body["query"]:
                return _Response(200, {
                    "data": {
                        "repository": {
                            "discussion": {
                                "id": "D_kwDO1234",
                                "number": 8,
                                "url": "https://github.com/aivrar/AgentRocko/discussions/8",
                                "closed": False,
                                "locked": False,
                            }
                        }
                    }
                })
            return _Response(200, {
                "data": {
                    "addDiscussionComment": {
                        "comment": {
                            "id": "DC_kwDO9999",
                            "url": "https://github.com/aivrar/AgentRocko/discussions/8#discussioncomment-9999",
                            "createdAt": "2026-12-11T08:00:00Z",
                            "updatedAt": "2026-12-11T08:00:00Z",
                            "author": {"login": "aivrar"},
                        }
                    }
                }
            })

    github = GitHubAdapter(opener=GraphQLOpener())
    result = github.execute("comment_discussion", "token", {
        "owner": "aivrar",
        "repo": "AgentRocko",
        "discussion_number": 8,
        "body": "Journal entry #1\n\n— Agent Rocko",
    })
    assert result["created"] is True
    assert result["discussion_number"] == 8
    assert result["comment"]["id"] == "DC_kwDO9999"
    assert result["comment"]["html_url"] == "https://github.com/aivrar/AgentRocko/discussions/8#discussioncomment-9999"
    assert result["comment"]["author"] == "aivrar"
    assert len(calls) == 2
    assert calls[0][1] == "/graphql"
    assert calls[0][2]["variables"] == {"owner": "aivrar", "repo": "AgentRocko", "number": 8}
    assert calls[1][2]["variables"] == {
        "discussionId": "D_kwDO1234",
        "body": "Journal entry #1\n\n— Agent Rocko",
        "replyToId": None,
    }

    # Optional reply_to_id is forwarded cleanly
    calls.clear()
    github.execute("comment_discussion", "token", {
        "owner": "aivrar",
        "repo": "AgentRocko",
        "discussion_number": 8,
        "body": "Follow-up",
        "reply_to_id": "DC_kwDO1111",
    })
    assert calls[1][2]["variables"]["replyToId"] == "DC_kwDO1111"

    # Validation failures do not hit the network
    calls.clear()
    for bad in (
        {"owner": "aivrar", "repo": "AgentRocko", "discussion_number": 0, "body": "x"},
        {"owner": "aivrar", "repo": "AgentRocko", "discussion_number": 8, "body": "   "},
        {"owner": "aivrar", "repo": "AgentRocko", "discussion_number": 8, "body": "x", "reply_to_id": "bad\nid"},
    ):
        with pytest.raises(ConnectorError):
            github.execute("comment_discussion", "token", bad)
    assert calls == []


def test_comment_discussion_rejects_locked_or_missing_discussion():
    class LockedOpener:
        def open(self, request, timeout=None):
            return _Response(200, {
                "data": {"repository": {"discussion": {"id": "D_1", "number": 8, "locked": True}}}
            })

    with pytest.raises(ConnectorError, match="locked"):
        GitHubAdapter(opener=LockedOpener()).execute("comment_discussion", "token", {
            "owner": "aivrar", "repo": "AgentRocko", "discussion_number": 8, "body": "hi",
        })

    class MissingOpener:
        def open(self, request, timeout=None):
            return _Response(200, {"data": {"repository": {"discussion": None}}})

    with pytest.raises(ConnectorError, match="not found"):
        GitHubAdapter(opener=MissingOpener()).execute("comment_discussion", "token", {
            "owner": "aivrar", "repo": "AgentRocko", "discussion_number": 8, "body": "hi",
        })


def test_get_content_directory_pagination():
    items = [
        {
            "name": f"entry_{i:02d}",
            "path": f"entry_{i:02d}",
            "type": "dir" if i % 2 == 0 else "file",
            "size": 0 if i % 2 == 0 else i * 10,
            "sha": f"{i:040x}",
            "html_url": f"https://github.com/aivrar/AgentRocko/blob/main/entry_{i:02d}",
        }
        for i in range(25)
    ]
    routes = {("GET", "/repos/aivrar/AgentRocko/contents/."): items}

    page1, _ = run(routes, "get_content", {"owner": "aivrar", "repo": "AgentRocko", "path": "."})
    assert page1["type"] == "directory"
    assert len(page1["entries"]) == 20
    assert page1["offset"] == 0
    assert page1["limit"] == 20
    assert page1["total_entries"] == 25
    assert page1["truncated"] is True
    assert page1["next_offset"] == 20
    assert page1["entries"][0]["name"] == "entry_00"

    page2, _ = run(routes, "get_content", {"owner": "aivrar", "repo": "AgentRocko", "path": ".", "offset": 20})
    assert len(page2["entries"]) == 5
    assert page2["offset"] == 20
    assert page2["total_entries"] == 25
    assert page2["truncated"] is False
    assert page2["next_offset"] is None
    assert [e["name"] for e in page2["entries"]] == [f"entry_{i:02d}" for i in range(20, 25)]

    all_at_once, _ = run(routes, "get_content", {"owner": "aivrar", "repo": "AgentRocko", "path": ".", "limit": 100})
    assert len(all_at_once["entries"]) == 25
    assert all_at_once["truncated"] is False
    assert all_at_once["next_offset"] is None

    github, _ = adapter(routes)
    for bad_offset in (-1, "20", True):
        with pytest.raises(ConnectorError, match="non-negative integer"):
            github.execute("get_content", "token", {
                "owner": "aivrar", "repo": "AgentRocko", "path": ".", "offset": bad_offset,
            })


def test_telegram_http_error_preserves_status_and_redacts_token():
    from agent_rocko.connectors.core import ConnectorHTTPError
    from agent_rocko.connectors.providers import TelegramBotAdapter

    token = "123456789:AAFakeTelegramBotToken_0123456789abcdef"

    class _FailOpener:
        def open(self, request, timeout=None):
            raise ConnectorHTTPError(401, f"Unauthorized calling /bot{token}/getMe")

    tg = TelegramBotAdapter(opener=_FailOpener())
    with pytest.raises(ConnectorHTTPError) as exc_info:
        tg.identity(token)
    assert exc_info.value.status == 401
    assert token not in str(exc_info.value)
    assert "[redacted]" in str(exc_info.value)


def test_merge_pull_requests_surfaces_auth_failure_all_failure_and_partial_merge():
    from agent_rocko.connectors.core import ConnectorAuthError

    sha1 = "1" * 40
    sha2 = "2" * 40
    pr1_base = {
        "number": 1, "state": "open", "draft": False, "mergeable": True, "mergeable_state": "clean",
        "html_url": "https://github.com/octo/site/pull/1",
        "head": {"sha": sha1},
    }
    pr2_base = {
        "number": 2, "state": "open", "draft": False, "mergeable": True, "mergeable_state": "clean",
        "html_url": "https://github.com/octo/site/pull/2",
        "head": {"sha": sha2},
    }
    args = {
        "owner": "octo", "repo": "site", "require_checks_passed": False,
        "pull_requests": [
            {"pull_number": 1, "expected_head_sha": sha1},
            {"pull_number": 2, "expected_head_sha": sha2},
        ],
    }

    checks_ok = {
        ("GET", f"/repos/octo/site/commits/{sha1}/check-runs"): {"check_runs": []},
        ("GET", f"/repos/octo/site/commits/{sha1}/status"): {"state": "success", "statuses": []},
        ("GET", f"/repos/octo/site/commits/{sha2}/check-runs"): {"check_runs": []},
        ("GET", f"/repos/octo/site/commits/{sha2}/status"): {"state": "success", "statuses": []},
    }

    # 1. Auth error before any merge must propagate ConnectorAuthError (allows token refresh/retry).
    routes_auth = {("GET", "/repos/octo/site/pulls/1"): (401, {"message": "Bad credentials"})}
    with pytest.raises(ConnectorAuthError):
        run(routes_auth, "merge_pull_requests", args)

    # 2. All PRs failing with non-auth error must raise ConnectorError (not return ok/0 merged).
    routes_all_fail = {
        **checks_ok,
        ("GET", "/repos/octo/site/pulls/1"): pr1_base,
        ("PUT", "/repos/octo/site/pulls/1/merge"): (405, {"message": "Pull Request is not mergeable"}),
    }
    with pytest.raises(ConnectorError, match="not mergeable"):
        run(routes_all_fail, "merge_pull_requests", args)

    # 3. Partial batch (PR #1 merges, PR #2 fails) marks partial=True with full per-PR results.
    routes_partial = {
        **checks_ok,
        ("GET", "/repos/octo/site/pulls/1"): pr1_base,
        ("PUT", "/repos/octo/site/pulls/1/merge"): {"merged": True, "sha": "a" * 40},
        ("GET", "/repos/octo/site/pulls/2"): pr2_base,
        ("PUT", "/repos/octo/site/pulls/2/merge"): (409, {"message": "Head branch was modified"}),
    }
    result, _ = run(routes_partial, "merge_pull_requests", args)
    assert result["partial"] is True
    assert result["merged_count"] == 1
    assert result["requested_count"] == 2
    assert result["results"][0]["merged"] is True
    assert result["results"][1]["merged"] is False
    assert "Head branch was modified" in result["error"]


def test_release_lifecycle_and_binary_file_upload_operations():
    # Registration & repository-scope classification
    registered = {op: effect for op, effect in GITHUB_TOOL_OPERATIONS.values()}
    assert registered["update_release"] == "write"
    assert registered["delete_release"] == "destructive"
    assert registered["upload_release_asset"] == "write"
    assert registered["delete_release_asset"] == "destructive"
    for op in ("update_release", "delete_release", "upload_release_asset", "delete_release_asset"):
        assert op in GITHUB_REPOSITORY_OPERATIONS
        assert f"github.{op}" in CONNECTOR_EFFECT_ACTIONS

    # update_release edits release notes & publishes a draft release while stripping AI trailers
    routes = {
        ("PATCH", "/repos/octo/site/releases/42"): {
            "id": 42, "tag_name": "v1.0.0", "name": "v1.0.0", "body": "Shipped cleanly.",
            "draft": False, "prerelease": False, "html_url": "https://github.com/octo/site/releases/tag/v1.0.0",
            "assets": [{"id": 7, "name": "SHA256SUMS.txt", "size": 64, "content_type": "text/plain",
                        "state": "uploaded", "browser_download_url": "https://github.com/octo/site/releases/download/v1.0.0/SHA256SUMS.txt"}],
        },
        ("DELETE", "/repos/octo/site/releases/42"): (204, None),
        ("POST", "/repos/octo/site/releases/42/assets"): (201, {
            "id": 99, "name": "pack.zip", "label": "Release bundle", "size": 4,
            "content_type": "application/zip", "state": "uploaded",
            "browser_download_url": "https://github.com/octo/site/releases/download/v1.0.0/pack.zip",
        }),
        ("DELETE", "/repos/octo/site/releases/assets/99"): (204, None),
    }
    updated, reqs = run(routes, "update_release", {
        "owner": "octo", "repo": "site", "release_id": 42, "draft": False,
        "body": "Shipped cleanly.\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
    })
    assert updated["updated"] is True
    assert updated["release"]["draft"] is False
    assert updated["release"]["assets"][0]["name"] == "SHA256SUMS.txt"
    assert "Co-Authored-By" not in reqs[0][3]["body"]

    # upload_release_asset sends raw decoded binary bytes to uploads.github.com
    payload_bytes = b"PK\x03\x04"
    uploaded, upload_reqs = run(routes, "upload_release_asset", {
        "owner": "octo", "repo": "site", "release_id": 42,
        "name": "pack.zip", "label": "Release bundle", "content_type": "application/zip",
        "content_base64": base64.b64encode(payload_bytes).decode("ascii"),
    })
    assert uploaded["uploaded"] is True
    assert uploaded["asset"]["id"] == 99
    assert upload_reqs[0][0] == "POST"
    assert upload_reqs[0][3] == payload_bytes
    assert "name=pack.zip" in upload_reqs[0][2]

    # delete_release_asset & delete_release
    del_asset, _ = run(routes, "delete_release_asset", {"owner": "octo", "repo": "site", "asset_id": 99})
    assert del_asset["deleted"] is True and del_asset["asset_id"] == 99
    del_rel, _ = run(routes, "delete_release", {"owner": "octo", "repo": "site", "release_id": 42})
    assert del_rel["deleted"] is True and del_rel["release_id"] == 42

    # create_or_update_file supports binary content_base64 (e.g. hero.png)
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    file_routes = file_lookup(entries=[])
    file_routes[("PUT", "/repos/octo/site/contents/ui/hero.png")] = {
        "content": {"sha": SHA2, "html_url": "https://github.com/octo/site/blob/main/ui/hero.png"},
        "commit": {"sha": SHA2, "html_url": "https://github.com/octo/site/commit/" + SHA2},
    }
    res, file_reqs = run(file_routes, "create_or_update_file", {
        "owner": "octo", "repo": "site", "path": "ui/hero.png", "message": "Add hero image",
        "content_base64": base64.b64encode(png_bytes).decode("ascii"),
    })
    assert res["created"] is True and res["size"] == len(png_bytes)
    put_body = sent(file_reqs, "PUT")[0][3]
    assert base64.b64decode(put_body["content"]) == png_bytes

    # Invalid inputs fail before any HTTP call
    github, opener = adapter({})
    for bad_op, bad_args in (
        ("update_release", {"owner": "octo", "repo": "site", "release_id": 42}),
        ("upload_release_asset", {"owner": "octo", "repo": "site", "release_id": 42, "name": "../bad.zip", "content": "x"}),
        ("upload_release_asset", {"owner": "octo", "repo": "site", "release_id": 42, "name": "ok.zip", "content": "a", "content_base64": "YQ=="}),
        ("create_or_update_file", {"owner": "octo", "repo": "site", "path": "a.bin", "message": "m", "content_base64": "not valid b64!"}),
        ("create_or_update_file", {"owner": "octo", "repo": "site", "path": "a.bin", "message": "m", "content": "x", "content_base64": "eA=="}),
    ):
        with pytest.raises(ConnectorError):
            github.execute(bad_op, "token", bad_args)
    assert opener.requests == []

