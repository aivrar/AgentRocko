# Agent Rocko 19-hour code audit

Date: 2026-08-28

Status: source audit passed after bounded repairs. This report does not claim a
new portable release or a finished four-distro product.

## Audit instruction and boundary

The request was to audit all Agent Rocko code produced during the long harness
work session, repair defects established by the audit, and stop expanding the
build. No persistent goal was created. No UI, GPU, local model, donor-source
mutation, external provider call, optional-component install, or portable
rootfs build was performed.

The audit covered the implementation represented by ADRs 0013 through 0026:

- comprehensive operation logging;
- optional component planning, state, transactions, and native lifecycle;
- canonical model, routing, role, skill, and CLI harness paths;
- H2 resource admission, scheduling, process and activity attribution;
- H3 durable recursive agents, operations, context, implementation, and
  history authorities;
- H4 isolated self-building, qualification, containment, guardian promotion,
  installed replacement, rollback, recovery, and shutdown;
- H5 benchmarked learning and reversible policy promotion;
- H6 skill/protocol/remote/product-operation foundations;
- canonical mediated tools and reviewed candidate command execution;
- the newest reviewed web, browser/computer/creator connector, and Git
  publication source tranche;
- contracts, root exports, wheel data checks, Linux/Windows packaging, tests,
  and the native Rust guardian.

## Defects found and repaired

1. Reviewed Git publication failed on normal Windows CRLF files because
   `git diff --check` treated the carriage return as trailing whitespace.
   The check now explicitly recognizes CRLF without disabling whitespace
   validation.

2. A failed Git publication could leave the runner's exact files staged.
   The runner now preflights identity and whitespace before staging and
   performs exact path-limited index cleanup after post-staging failure. It
   never uses broad staging or rewrites history.

3. Mediated Git could inherit repository hooks or content filters. Hooks are
   disabled for the reviewed Git execution path, literal pathspecs are forced,
   and reviewed files with content filters are rejected before staging.

4. A host-injected backend could return `NaN` or finish after cancellation and
   miss its backend-level failure boundary. Backend result hashing is now
   strict JSON and cancellation is rechecked before completion.

5. A reviewed browser/computer/creator handler could return after its declared
   timeout or return a non-JSON result. Both now fail before success, and the
   exact H2 activity is closed on those failures.

6. Windows PowerShell 5.1 wrote the generated `artifact-manifest.json` with a
   UTF-8 BOM. Future portable builds now write explicit UTF-8 without BOM. The
   already-qualified immutable portable was not altered.

7. The newest Git publication module and schema were absent from package-root
   exports and the installed-wheel qualifier. Both are now included.

8. Runtime operation logs were not ignored by Git. `/logs/` is now ignored;
   the logs remain on disk and were not deleted.

Regression tests were added for CRLF publication, post-staging cleanup,
content-filter rejection, cancelled/non-JSON backend completion, late/non-JSON
external operation completion, and BOM-free manifest generation policy.

## Verification results

- Final clean Python gate: **1,539 passed, 6 expected skips, 399 subtests
  passed** in 134.88 seconds.
- Focused repaired backend/packaging gate: **36 passed**.
- Broad configured Ruff gate over `src`, `tests`, and `packaging`: clean.
- Python compilation: clean.
- Package import audit: **161 of 161 discovered submodules imported**.
- Public export audit: **1,198 exports, zero missing, zero duplicates**.
- Product/source JSON audit: **175 files parsed**, with no invalid JSON. The
  ignored root artifact manifest from an earlier build retains the old BOM;
  it was not mutated because it belongs to prior artifact evidence.
- Tracked diff whitespace check: clean. The many CRLF-conversion messages are
  Git working-copy warnings, not whitespace errors.
- PowerShell packaging parse: **2 of 2 scripts passed**.
- Native guardian: `cargo fmt --check` passed, Clippy passed with warnings
  denied, and **4 of 4 Rust tests passed**.
- Manual unsafe-pattern audit found no product `shell=True`, `os.system`,
  runtime `eval`/`exec`, unsafe pickle load, or unsafe YAML load. Explicit
  argv-based native process calls remain where the ADRs require them.
- The three tracked deletions are intentional migration cleanup:
  `config/foundation/service-registry.json`, its old schema, and its old test
  were replaced by the migration registry and product-registry test, which
  explicitly requires the old registry to be absent.

## What is actually complete

The 19-hour work produced a substantial, coherent backend harness foundation.
The canonical event, routing, resources, durable agent/operation, context,
self-build, containment, learning, ecosystem, mediated-tool, optional
component, native guardian, and reviewed command authorities exist and pass the
repository regression gate. They use one intended public ingress, one direct
product Python policy, no routine venv, one H2 scheduler/resource authority,
and one distro lifecycle/containment boundary.

The last independently qualified portable remains:

- generation: `AgentRocko-0.1.0-20260828-153013`;
- rootfs SHA-256:
  `1EEB680D75B6DDD049D57F9E2803B7F74E2E6768B6EA048399E07B875798A94B`;
- direct AR-owned CPython 3.14.7;
- no venv, user site, build toolchain, or donor runtime dependency;
- one intended loopback public ingress at `127.0.0.1:10190`;
- qualified native guardian and controlled whole-product shutdown.

That immutable portable predates the newest web/external/Git backend tranche
and the repairs in this report. Source tests do not place those changes into
the portable artifact.

## What is not complete

- The newest web, browser/computer/creator, and Git publication code is
  source-tested only. It has not received a new wheel, relocated portable, or
  live service qualification.
- Browser, computer, and creator currently have the reviewed injected backend
  contract and H2 ownership wrapper, not final product connector
  implementations.
- Live remote Git authentication/credential-helper behavior and real remote
  publication have not been qualified.
- The web transport rejects private DNS and pins public addresses, but OS DNS
  resolution and blocking socket cancellation still depend on bounded system
  calls; no live hostile-network qualification was run.
- Full TQ, TTS, Omni/ComfyUI, and VME product-function integration is not done.
  The Windows-specific VME donor remains excluded.
- The unified product UI has not started. The user must be told before any UI
  implementation.
- Representative semantic learning, neutral competitor benchmarking, live
  remote federation, broader protocol transports, and stable-guardian
  bootstrap update remain open boundaries already recorded in the ADRs.
- The result is not honestly 10/10 and should not be described that way.

## Repository-state warning

The source is test-clean but the Git worktree is not version-control clean.
The 19-hour tranche largely exists as modified and untracked working files.
At audit close, Git reported 85 modified paths, 3 intentional deleted paths,
and 509 untracked files (including this audit report).
Nothing was committed because the user did not authorize a commit. This is the
largest immediate preservation risk: a reviewed checkpoint/commit is needed
before another large build tranche, but it must be a deliberate user-approved
source-control action.

## Concise conclusion

The long session did build real AR harness foundation; it was not empty work.
The audited source now passes all configured gates and the reproducible defects
found here are repaired. The qualified portable remains a valid earlier
checkpoint. The newest backend breadth is not yet inside that portable and is
not live-qualified. The next action should be discussion and a deliberate
source checkpoint decision, not another open-ended expansion.
