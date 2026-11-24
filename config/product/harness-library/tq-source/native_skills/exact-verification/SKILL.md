---
name: exact-verification
description: Run one bounded read-only acceptance check from TQ's disposable verification root and return observed evidence. Use for verification-runner assignments, including tests, builds, process readiness, HTTP smoke checks, and owned-process cleanup.
---

# Exact Verification

Run the supplied acceptance check once. Do not inspect broadly, edit source,
install dependencies, substitute unrelated checks, or retry.

1. Treat the current working directory as the project root. It is a disposable
   writable mirror with read-only source and dependency links. Never `cd` or
   use `npm --prefix` to enter the absolute managed source workspace. TQ may
   expose an existing project virtualenv through ordinary `python`, `ruff`,
   `pytest`, and `pip-audit` command names. Never install or update packages
   unless TQ's runtime explicitly states that the operator granted
   `package_install` for this exact task and created a disposable project
   virtualenv. Under that exception, run only the supplied install-class
   acceptance command once; never touch a persistent environment.
2. For a normal build, test, lint, or type check, run the exact supplied
   command and preserve its integer exit code and concise output.
   When the parent selects a focused TypeScript Node test, it should supply
   `node --import tsx --test ...`, not the `tsx --test ...` CLI: the latter
   opens an internal IPC listener that a network-denied verifier may reject
   before tests begin. Do not rewrite the command yourself.
3. For a long-running readiness check, keep launch, probes, and cleanup in one
   shell invocation. Start directly with `setsid command ... &`, assign
   `owned_pid=$!` in that same shell, and treat the session leader as the owned
   process-group id. Do not background inside a subshell.
4. Prefer the expected loopback URL supplied by the task; update it only when
   startup output proves a different bound URL. Probe readiness until the
   bounded deadline, checking that the owned process remains alive. Capture a
   short startup-log excerpt whenever launch or readiness fails. Local-server
   checks require the assignment's explicit `verification_network_access`
   opt-in; ordinary checks leave verifier networking disabled.
5. Install a trap immediately after launch. Terminate only
   `-- -$owned_pid`, wait briefly, escalate only that group when necessary,
   wait for the child, and report whether cleanup succeeded. Reject empty,
   non-numeric, or PID-1 ownership before signaling.
6. Return only the structured receipt: exact command, exit code, pass/fail,
   observed URL/status/markers or test counts, cleanup result, limitations,
   and `changed_paths: []`. Never convert missing evidence into a pass.
