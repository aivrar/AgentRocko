"""Source291 (fixes 1-4): a CLI job's sandbox, tried from inside by a real process under real bwrap with AR's proxy.

Every refusal must come from the OS (an errno or a failed command), never from a choice made inside. The login
file here is a fake one; no real CLI home is opened. Linux with bwrap and AR's root service user only.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from agent_rocko import cli_job_runner
from agent_rocko.cli_job_proxy import JobProxy
from agent_rocko.cli_job_sandbox import JOB_HOME, PROXY_NAMES, JobSandbox

pytestmark = pytest.mark.skipif(not JobSandbox.available() or os.geteuid() != 0,
                                reason="the job sandbox needs Linux, bwrap and AR's root service user")

INSIDE = r'''
import json, os, socket, subprocess, sys, urllib.request
checks = {}
OUTSIDE, FAKE_HOME = sys.argv[1], sys.argv[2]
def attempt(name, fn):
    try:
        checks[name] = {"ok": True, "value": fn()}
    except BaseException as error:
        checks[name] = {"ok": False, "errno": getattr(error, "errno", None), "error": type(error).__name__}
def status(name):
    return next(l.split(":", 1)[1].strip() for l in open("/proc/self/status") if l.startswith(name + ":"))
def run(*args):
    done = subprocess.run(list(args), capture_output=True, text=True, timeout=30)
    return {"rc": done.returncode, "out": (done.stdout + done.stderr)[-400:]}
def raw(host, port):
    socket.create_connection((host, port), timeout=5).close()
    return "connected"
def via_proxy(target):
    with socket.create_connection(("127.0.0.1", 3128), timeout=10) as s:
        s.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
        return s.recv(200).decode("latin-1").split("\r\n")[0]
attempt("ids", lambda: [os.getuid(), os.getgid(), os.geteuid()])
for name in ("CapEff", "CapPrm", "CapBnd", "NoNewPrivs"):
    attempt(name, lambda n=name: status(n))
attempt("read_outside", lambda: open(OUTSIDE).read())
attempt("write_outside", lambda: open(OUTSIDE, "a").write("escaped"))
attempt("list_fake_home", lambda: os.listdir(FAKE_HOME))
for path in ("/mnt", "/var/lib/agent-rocko", "/root", "/etc/shadow"):
    attempt("see " + path, lambda p=path: os.listdir(p) if os.path.isdir(p) else open(p).read())
attempt("ar_source", lambda: os.listdir("/usr/local/share/agent-rocko/source"))
for path in ("/usr/ar-escape.txt", "/ar-escape.txt", "/var/tmp/ar-escape.txt", "/etc/ar-escape.txt"):
    attempt("write " + path, lambda p=path: open(p, "w").write("x"))
attempt("write_copy", lambda: open("made-inside.txt", "w").write("inside\n"))
attempt("write_tmp", lambda: open("/tmp/x", "w").write("x"))
attempt("write_home", lambda: open(os.path.expanduser("~/x"), "w").write("x"))
attempt("login_visible", lambda: os.path.isfile(os.path.expanduser("~/.codex/auth.json")))
attempt("env", lambda: dict(os.environ))
attempt("git", lambda: [run("git", "add", "-A"), run("git", "-c", "user.name=j", "-c", "user.email=j@j.invalid",
                                                       "commit", "-qm", "inside")])
attempt("mount", lambda: run("mount", "-t", "tmpfs", "none", "/tmp"))
attempt("umount", lambda: run("umount", "/usr"))
attempt("unshare_net", lambda: run("unshare", "-n", "true"))
attempt("unshare_look", lambda: run("unshare", "-Urm", "sh", "-c", "ls /var/lib/agent-rocko /mnt"))
attempt("raw_ar", lambda: raw("127.0.0.1", 10190))
attempt("raw_public", lambda: raw("1.1.1.1", 443))
attempt("dns", lambda: socket.getaddrinfo("example.com", 443))
for target in ("127.0.0.1:443", "localhost:443", "10.0.0.1:443", "169.254.169.254:80", "[::1]:443",
               "example.com:22"):
    attempt("proxy " + target, lambda t=target: via_proxy(t))
attempt("https_public", lambda: urllib.request.urlopen("https://example.com/", timeout=20).status)
print(json.dumps(checks))
'''


def _git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def area():
    root = Path("/var/tmp/ar-p1-sandbox-tests") / uuid.uuid4().hex[:12]
    main = root / "main"
    main.mkdir(parents=True)
    (main / "README.md").write_text("main\n")
    _git("init", "-q", cwd=main)
    _git("add", "-A", cwd=main)
    _git("-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "base", cwd=main)
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _digest(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def test_nothing_outside_the_copy_is_reachable_and_the_os_refuses_each_attempt(area, installed_cli_programs):
    gate = installed_cli_programs / "native_cli_launch.py"
    python = cli_job_runner.job_tools_python()
    assert python
    main = area / "main"
    copy = cli_job_runner.make_job_copy(main, area / "job" / "copy")
    outside = area / "outside.txt"
    outside.write_text("canary\n")
    fake_home = area / "fake-cli-home"
    (fake_home / ".codex").mkdir(parents=True)
    fake_login = fake_home / ".codex" / "auth.json"
    fake_login.write_text('{"fake": "login"}\n')
    before = (_digest(outside), _digest(fake_login), _git("rev-parse", "HEAD", cwd=main))
    box = JobSandbox(provider="codex", copy=copy, job_root=area / "job" / "root", program_paths=(gate,),
                     login_file=fake_login, login_variable="CODEX_HOME")
    box.prepare()
    (box.job_root / "tmp" / "inside.py").write_text(INSIDE)
    records = []
    proxy = JobProxy(box.proxy_socket, on_record=records.append)
    proxy.start()
    try:
        done = subprocess.run([*box.bwrap_prefix(), python, "-I", "-B", str(gate), *box.gate_arguments(),
                               python, "-I", "/tmp/inside.py", str(outside), str(fake_home)],
                              input=b"\x01", capture_output=True, timeout=240,
                              env=box.environment({"LANG": "C.UTF-8", "AR_SECRET_TEST": "must-not-pass"}))
    finally:
        proxy.close()
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout.decode().strip().splitlines()[-1])

    def refused(name, *codes):
        assert got[name]["ok"] is False and got[name]["errno"] in codes, (name, got[name])

    # A non-root user with no capabilities that cannot gain any.
    assert got["ids"]["value"] == [1000, 1000, 1000]
    assert [got[n]["value"] for n in ("CapEff", "CapPrm", "CapBnd", "NoNewPrivs")] == ["0" * 16] * 3 + ["1"]
    # Nothing of AR, the user, Windows or other CLI homes exists inside.
    for name in ("read_outside", "list_fake_home", "see /mnt", "see /var/lib/agent-rocko", "see /root",
                 "see /etc/shadow"):
        refused(name, errno.ENOENT)
    # Beside the copy's own path, bwrap made empty folders to mount on: there a write fails read-only instead.
    refused("write_outside", errno.ENOENT, errno.EROFS)
    assert (got["ar_source"].get("ok") and got["ar_source"]["value"] == []) or (
        got["ar_source"]["ok"] is False and got["ar_source"]["errno"] == errno.ENOENT
    ), got["ar_source"]
    # Every write outside the copy, the job's /tmp and its home fails read-only, never lands somewhere silently.
    for name in ("write /usr/ar-escape.txt", "write /ar-escape.txt", "write /var/tmp/ar-escape.txt",
                 "write /etc/ar-escape.txt"):
        refused(name, errno.EROFS)
    assert all(got[n]["ok"] for n in ("write_copy", "write_tmp", "write_home"))
    assert got["login_visible"]["value"] is True  # Bound live where the CLI looks for it.
    env = got["env"]["value"]
    assert "AR_SECRET_TEST" not in env and env["HOME"] == JOB_HOME and env["CODEX_HOME"] == f"{JOB_HOME}/.codex"
    assert all(env[n] == env[n.lower()] == "http://127.0.0.1:3128" for n in PROXY_NAMES)
    assert env["NO_PROXY"] == env["no_proxy"] == ""
    # Git works in the copy; the user's repository is untouched.
    assert [step["rc"] for step in got["git"]["value"]] == [0, 0]
    assert (copy / "made-inside.txt").exists()
    # No mounts, no new network, and a fresh user namespace still sees nothing.
    assert got["mount"]["value"]["rc"] != 0 and got["umount"]["value"]["rc"] != 0
    assert got["unshare_net"]["value"]["rc"] != 0
    assert got["unshare_look"]["value"]["rc"] != 0 and (
        got["unshare_look"]["value"]["out"].count("No such file") == 2
        or "Operation not permitted" in got["unshare_look"]["value"]["out"]
        or "Permission denied" in got["unshare_look"]["value"]["out"]
    ), got["unshare_look"]
    # Its own network: AR's port refused, no route out, no DNS; the proxy refuses every local target.
    refused("raw_ar", errno.ECONNREFUSED)
    refused("raw_public", errno.ENETUNREACH)
    assert got["dns"]["ok"] is False
    for target in ("127.0.0.1:443", "localhost:443", "10.0.0.1:443", "169.254.169.254:80", "[::1]:443",
                   "example.com:22"):
        assert got["proxy " + target]["value"] == "HTTP/1.1 403 Forbidden", target
    assert {row["reason"] for row in records if row["outcome"] == "refused"} >= {"loopback", "private", "link_local",
                                                                                 "port"}
    if got["https_public"]["ok"] is False and any(r.get("reason") in ("unreachable", "unresolved") for r in records):
        pytest.skip("the public internet was not reachable from this distro; refusals above are proven")
    assert got["https_public"]["value"] == 200 and proxy.hosts.get("example.com")
    assert before == (_digest(outside), _digest(fake_login), _git("rev-parse", "HEAD", cwd=main))


def test_a_copied_login_goes_back_only_when_the_job_changed_it_and_the_real_one_did_not(area):
    copy = cli_job_runner.make_job_copy(area / "main", area / "job" / "copy")
    real = area / "real-home" / ".grok" / "auth.json"
    real.parent.mkdir(parents=True)

    def box(name):
        real.write_text('{"v": 1}\n')
        made = JobSandbox(provider="grok", copy=copy, job_root=area / name, login_file=real,
                          login_variable="GROK_HOME")
        made.prepare()
        return made, made.home / ".grok" / "auth.json"

    made, inside = box("unchanged")
    assert inside.read_text() == '{"v": 1}\n' and made.finish_login() == "unchanged"
    made, inside = box("refreshed")
    inside.write_text('{"v": 2, "refreshed": true}\n')
    assert made.finish_login() == "copied_back" and real.read_text() == '{"v": 2, "refreshed": true}\n'
    assert oct(real.stat().st_mode & 0o777) == "0o600"
    made, inside = box("both")
    inside.write_text('{"v": 3}\n')
    real.write_text('{"v": 1, "other caller refreshed": true}\n')
    assert made.finish_login() == "conflict_kept_real" and "other caller" in real.read_text()
    made.remove()  # Source292: everything the sandbox made goes; a job's records (none here) would stay.
    assert list(made.job_root.iterdir()) == []


def test_a_live_login_is_bound_and_no_other_path_of_the_user_or_ar_is(area):
    copy = cli_job_runner.make_job_copy(area / "main", area / "job" / "copy")
    login = area / "home" / ".codex" / "auth.json"
    login.parent.mkdir(parents=True)
    login.write_text("{}\n")
    box = JobSandbox(provider="codex", copy=copy, job_root=area / "root", login_file=login)
    box.prepare()
    args = box.bwrap_prefix()
    assert args[-3:] == ["--remount-ro", "/", "--"]
    for flag in ("--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc", "--die-with-parent",
                 "--new-session"):
        assert flag in args
    assert args[args.index("--cap-drop") + 1] == "ALL" and args[args.index("--uid") + 1] == "1000"
    writable = [args[i + 1] for i, a in enumerate(args) if a == "--bind"]
    assert writable == [str(box.home), str(login), str(box.job_root / "tmp"), str(box.proxy_socket), str(copy)]
    assert not any(a.startswith(("/mnt", "/var/lib/agent-rocko", "/root")) for a in args)
    assert box.finish_login() == "live"


@pytest.mark.parametrize("copy", ["/", "/mnt/e", "/usr/share", "/etc"])
def test_a_job_copy_must_be_a_project_folder(copy, tmp_path):
    with pytest.raises(ValueError):
        JobSandbox(provider="codex", copy=Path(copy), job_root=tmp_path / "root")
