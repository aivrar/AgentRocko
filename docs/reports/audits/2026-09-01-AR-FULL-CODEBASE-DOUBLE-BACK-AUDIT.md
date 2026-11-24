# Agent Rocko full-codebase double-back audit

Date: 2026-09-01  
Scope: current `E:\AgentRocko` source, tests, UI assets, product/config
contracts, packaging scripts, native Windows guardian, retained compatibility
surfaces, and visible portable release envelope.  This was an audit, not a
runtime repair or portable rebuild.

## Executive result

The current AR tree remains a substantial, generally defensive product rather
than a collection of stubs.  Ruff, the complete 219-test browser-module unit
suite, all 32 shipped JavaScript syntax checks, 239 active config/contract JSON
documents, five native guardian tests, PowerShell parsing, dependency
consistency, and the tested latter half of the Python suite pass.  The audit
found no unbounded shell execution, dynamic code evaluation, unsafe HTML sink,
owned surviving test process, or AR listener left open.

The tree is **not currently entitled to an all-green or current-portable
claim**.  Three integration-truth/test contracts have drifted, the broad suite
has a severe repeated source-refresh cost, the retained portable predates the
current UI/source, and several explicit cleanup/compatibility boundaries still
need hardening or retirement.  No P0 data-loss or credential-exposure defect
was found in this pass.

## Confirmed current defects

### 1. Four-donor production-basis ledger is stale and fails closed

Severity: high for build/self-awareness evidence; not a live request-path
outage in the current composition.

`config/product/four-donor-behavior-dispositions.json` retains
`specialist_read_projection_sha256` as
`44a3fb076db65864b4bc41bd17ec8f0e3c00ed58346d891c4593cffbc905b29c`.
The current canonical projection hashes to
`5d98b4ece71cb7ad483a246b4ba6f674abb2fbea3ab22dfc0874ab4e874cedf8`.
`FourDonorBehaviorIndex` therefore rejects the reviewed production basis at
`src/agent_rocko/four_donor_behavior_index.py:735`.

Evidence: all six tests in
`tests/foundation/test_four_donor_behavior_index.py` fail from this single
drift.  The validator is currently instantiated by tests only; normal product
composition does not import it.  That limits runtime blast radius but exposes
a second design question: either this 1,320-line validator is a real
build/self-awareness gate and needs an explicit supported entry point, or it
is shipped dead weight that belongs outside the runtime package.  It should
not remain both stale and ambiguous.

### 2. Application-service catalog test retains the old Comfy summary

Severity: medium release-gate defect; runtime catalog truth is current.

The catalog at `config/product/application-services.json:183` correctly
includes bounded live node and installed-model search in `comfy.manage`.
`tests/foundation/test_application_services.py:333` still demands the earlier
summary without those transferred behaviors.  One test fails.  Generated
catalog/OpenAPI truth follows the new summary, so this is a stale exact
expectation rather than a missing Comfy implementation.

### 3. Portable-contract test demands obsolete 10-pixel UI typography

Severity: medium release-gate defect; current rendered UI is the newer side.

`tests/packaging/test_portable_contract.py:414` requires the literal
`font-size: 10px;`, but the completed UI intentionally removed that old tiny
size.  The current CSS uses 11 pixels or larger for these compact labels, and
the authoritative Playwright pass already found the three desktop viewports
readable and overflow-free.  One packaging test fails.  The test should assert
the durable responsive/accessibility contract rather than pinning an obsolete
presentation literal.

## Performance and resource findings

### 4. Repeated implementation refresh makes the broad suite impractically slow

Severity: high for developer/CI speed; medium for the explicit live refresh
action.

`tests/foundation/test_orchestrator_fabric.py::_mediated_chat_fabric` defaults
`refresh_source=True`, so many otherwise unrelated harness tests rescan and
rebuild source truth.  A focused measurement showed
`test_self_model_reports_exact_live_harness_routing_and_unified_tools` taking
**102.80 seconds**, while adjacent tests took about 2.4 seconds.  The broad
suite reached only about 50 percent after 20 bounded minutes and was stopped;
it had already reported the catalog and donor-ledger failures above.

Production startup correctly uses the deferred path.  However,
`implementation.read?action=refresh` still performs the full refresh
synchronously and does not thread request cancellation/deadline checkpoints
through the scan.  The smallest repair is to make test helpers request a real
refresh only in tests that prove refresh behavior.  The live explicit refresh
should then gain bounded incremental/cancellation behavior without creating a
second implementation authority.

### 5. Two daemon-thread stop contracts can return without proving termination

Severity: medium hardening gap.

- `BoundedSubprocessLogFile.stop()` sets its event and joins for a bounded
  time, but does not reject a surviving thread or clear the exact handle.
- `PrivateWorkerHeartbeat.stop()` has the same behavior.  Its injected
  readiness probe/callback can block longer than the join bound.

Most present probes and loops are bounded, so the audit did not reproduce a
survivor.  Nevertheless, these two methods can report normal return while
`running` remains true.  That is weaker than the shutdown doctrine used by the
schedule, browser, resource monitor, VME render, and whole-product owners.
They need explicit survivor failure plus focused blocked-probe/filesystem tests.

### 6. Browser DNS timeouts retain untracked daemon resolver threads

Severity: medium availability/resource risk.

`_BoundedDnsResolver` correctly caps concurrent resolver calls, but a libc/OS
`getaddrinfo` that never returns leaves one daemon thread and one semaphore
slot indefinitely.  After the finite slot count hangs, browser navigation is
permanently capacity-exhausted for that process.  This is bounded rather than
an unlimited thread explosion, but the threads are not owned by the browser
shutdown receipt and cannot be reaped.  The portable browser worker boundary
should isolate DNS/browser work in an exact killable process before the
browser pack is qualified.

## Release and optional-runtime gaps

### 7. The visible portable distro is a valid old baseline, not current AR

Severity: high product-delivery gap; explicitly documented, not newly caused
by this audit.

The visible `linux/rootfs.tar.gz` and `artifact-manifest.json` are the
2026-08-29 `90452810...7092772` baseline.  The full unified UI and later source
were qualified on 2026-09-01 but were deliberately not rebuilt/promoted into
that rootfs.  Running the present visible portable therefore does not run the
current source tree or completed UI.  The next release boundary needs the
usual clean direct-CPython 3.14.7 build, relocated lifecycle, exact shutdown,
and guardian promotion after the source gate is repaired.  This audit did not
start that expensive build.

### 8. Browser optional dependency truth contradicts the Playwright-only target

Severity: medium bloat/qualification gap.

`docs/foundation/bounded-product-browser-control.md` correctly recommends
stock `playwright==1.60.0` plus only its Chromium headless shell.  Yet the
public `browser` extra in `pyproject.toml` still installs BrowserForge,
Camoufox, and Playwright, the optional-component description still advertises
Playwright/Camoufox, and the candidate foundation lock contains the same broad
stack.  The lean base does not install that group, so default distro bloat was
not found.  But a user selecting the advertised extra would receive the
unwanted stack.  Align the extra/catalog/lock and remove Camoufox-first and
host-cache executable discovery before portable browser qualification.

## Archaic and maintainability debt

### 9. Optimized-away production assertions remain

Severity: low-to-medium hardening debt.

Eleven `assert` statements remain under `src/agent_rocko` in application
readiness, required-tool source validation, inference contracts/team planning,
repository local-reference auditing, and OpenAI streaming.  Each currently
follows a validation branch and mostly serves type narrowing, so this audit did
not prove an exploitable failure.  They still violate AR's rule that production
guards remain active under `python -O`.  Replace them with explicit fail-closed
runtime checks.

### 10. Legacy compatibility surface is still large and still has consumers

Severity: medium long-term debt; do not delete blindly.

- `src/agent_rocko/legacy_api.py` is 3,465 lines.  Current product modules do
  not depend on it, but many foundation tests and installed qualification
  scripts still import it.
- `served_ui.py` still owns `LEGACY_LOOPBACK_REQUEST_HEADER` and the old
  `_ProjectionStore` compatibility path.
- Source-checkout package shims remain at the repository root; these are
  intentional identity-preserving shims, not duplicate runtimes.

The legacy layer is therefore not an abandoned stub, but its retirement has
not happened.  Migrate qualification scripts/tests to owning modules, retire
the old loopback projection after its clients move to typed v1 services, and
only then remove the aggregate module.  Removing it now would break verified
installed checks.

### 11. Several modules are too large for safe continued growth

Severity: medium maintainability risk, not a present functional failure.

Representative current sizes are `ui/app.js` 8,209 lines,
`orchestrator_fabric.py` 4,956 lines, `model_harness_runtime.py` 3,869 lines,
`product_artifacts.py` 3,369 lines, `vme_application_services.py` 3,176 lines,
`omni_application_services.py` 3,164 lines, and `served_ui.py` 2,788 lines.
The code remains explicit and Ruff-clean, but further unrelated behavior in
these files raises review and regression cost.  Split by existing authority
boundaries when touching them; do not perform a cosmetic bulk refactor.

## Honest feature gaps that are not regressions

The current UI correctly exposes unavailable states rather than fabricating
these capabilities:

- the exact portable Playwright 1.60 browser wheel/payload/worker lifecycle;
- many optional TTS, Omni, Comfy, inference, model, and content packs plus
  weighted/GPU/perceptual qualification;
- remote Hugging Face search/download jobs in the unified model contract;
- a raw/native Comfy canvas;
- unsupported advanced VME commands/effects outside the typed backend;
- browser-safe schedule mutations with exact nanosecond semantics;
- Python-side installed-product promotion (the native guardian deliberately
  retains that authority);
- broader OpenAI resources such as `/v1/responses`; and
- whole-donor `mount_ready` parity for preserved or unqualified controls.

These are real remaining product breadth/release gates, but they are not
evidence that the already-mounted 53 routes are fake.

## Verification evidence from this audit

- `python -m ruff check src tests agent_rocko`: pass.
- `node --test tests/ui/*.test.mjs`: **219 passed**.
- All 32 shipped UI JavaScript modules pass `node --check`.
- 239 config/contract JSON files parse successfully.
- All inspected PowerShell scripts parse with zero errors.
- Native Windows guardian: **5 passed**.
- `python -m pip check`: no broken requirements.
- `git diff --check`: no whitespace error; only expected LF/CRLF notices.
- First broad Python run: stopped at the explicit 20-minute bound around 50
  percent, after exposing the catalog and donor-ledger failures.  It created
  no child process, listener, WSL distro, or model/GPU workload and stayed
  roughly within 270-338 MiB working set.
- Exact first failure: 1 failed, 369 passed, 1 skipped, 315 subtests.
- Donor-index/adjacent focus: 6 failed, 53 passed.
- Latter-half Python gate: 1 stale packaging failure, **1,551 passed**, 1
  skipped, 84 subtests in 212.40 seconds.
- Focused CEO/self-awareness gate: **3 passed**; the slowest case was 102.80
  seconds and establishes the refresh bottleneck above.
- Final audit cleanup check: no matching test process and no listener on
  10190, 18190, 18291, or private Comfy ports 18388-18399.

At the initial audit checkpoint, the full Python suite was **not passing and
was not completed**.  Do not combine those overlapping focused counts into a
false full-suite total.  The repair checkpoint below supersedes this initial
state with one real full-suite result.

## Generated debris observed, not removed

The verification commands regenerated 29 `.pytest_cache`, `.ruff_cache`, and
`__pycache__` directories.  They are regenerable development debris, not
product source or live processes.  This audit did not delete them because the
request was to audit, not to perform filesystem cleanup.

## Smallest rational repair order

1. Update the two stale test expectations and refresh the exact specialist-read
   projection digest through its canonical generator/check.
2. Run only the three repaired failure families plus API/ledger generation
   consistency; do not rerun the 20-minute broad gate yet.
3. Remove repeated full refresh from unrelated orchestrator test setup and add
   a bounded explicit refresh performance/cancellation contract.
4. Harden the two thread-stop contracts and browser resolver process boundary.
5. Align the optional browser extra/catalog/lock with the Playwright-only
   target.
6. Run one complete source gate after those repairs.
7. At the next deliberate release boundary, rebuild and relocate-qualify one
   current CPython 3.14.7 portable and promote it through the guardian.

This order repairs current truth first, then resource behavior, then the
expensive release artifact.  It does not reopen donor porting, UI redesign,
GPU/model qualification, or a speculative architecture campaign.

## Repair checkpoint: 2026-09-01

The authorized bounded repair pass completed the current source fixes without
removing the legacy compatibility layer, donor evidence, UI behavior, or any
declared product capability.

- Refreshed the exact specialist-read projection digest in the four-donor
  disposition ledger.
- Synchronized the Comfy catalog test with its implemented live-node and
  installed-model search contract.
- Replaced the obsolete UI `10px` packaging expectation with the current
  readability floor (`10px` absent and `11px` present).
- Changed the mediated-chat test fixture to defer whole-source refresh by
  default.  Explicit refresh coverage remains intact, while the formerly
  102.80-second unrelated self-model case now completes inside a 17-test group
  that took 6.83 seconds.
- Hardened `BoundedSubprocessLogFile.stop()` and
  `PrivateWorkerHeartbeat.stop()` with serialized lifecycle ownership,
  explicit self-join rejection, explicit survivor failure, and exact stopped
  thread-handle clearing.  Survivor regression tests cover both owners.
- Replaced optimization-sensitive production `assert` statements with explicit
  fail-closed validation in readiness, required-tool provenance, inference
  launch/team planning, repository-reference audit, and OpenAI-compatible
  streaming.
- Kept browser choices and fallback behavior.  `browser` installs the standard
  Playwright backend; `browser-camoufox` separately installs
  Camoufox/BrowserForge plus Playwright.  Runtime `auto` selection continues to
  try Camoufox first and fall back to Playwright, while either backend can be
  selected explicitly.  Neither optional pack belongs to the lean base.
- The bounded DNS resolver-thread limitation was not replaced with a new
  process-isolation subsystem.  For this trusted local application it is an
  accepted OS-resolver boundary, already concurrency-capped, and did not
  justify an architectural security expansion.

Repair verification:

- affected Ruff gate: pass;
- focused browser/contracts/assertion gate: **139 passed**;
- donor/catalog/portable-contract gate: **43 passed**;
- lifecycle plus formerly slow orchestrator gate: **17 passed in 6.83s**;
- complete Python gate: **3,246 passed, 11 skipped, 399 subtests passed in
  720.60 seconds**; and
- no model load, GPU workload, browser download, portable rebuild, or donor
  source mutation was performed.

The repaired source gate is clean.  The retained portable artifact still
predates the current UI and this repair pass; rebuilding and relocated
qualification remain a separate deliberate release operation.

## Portable release and visible-launch closure: 2026-09-01

The separate deliberate release operation is now complete and supersedes the
preceding retained-artifact warning. Current source was built into
`build/portable/AgentRocko-0.1.0-20260901-084735`. Its direct-Python Linux
rootfs is 1,282,662,400 bytes with SHA-256
`3658C0F45C104AC3754CEB3BA78FBC1DCF8197230EC99D54F7A1DE685904D003`.
Relocated qualification passed, and atomic visible promotion retained the
prior envelope for rollback before switching the stable guardian last.

One normal visible-launch check then found a real Linbox integration bug:
`setup.sh` deleted `/tmp/linux_template`, including the host's completion log,
so the backend never started even though setup itself succeeded. The same
check showed that legacy non-`t64` package names caused an unnecessary apt
metadata refresh and build-toolchain install/purge on a rootfs that already
owned CPython 3.14.7. The repair is deliberately small and explicit:

- no broad `/tmp/*` or `/var/tmp/*` deletion;
- build packages and source compilation only when exact Python 3.14.7 is
  absent;
- exact `libdb5.3t64`, `libgdbm6t64`, and `libreadline8t64` runtime providers;
- offline, no-build-isolation retained-distro pip reconciliation; and
- focused static contracts preventing regression.

The final visible launch completed its host marker, used no external network,
performed no compiler/model/GPU/optional-pack work, served HTTP 200 on the one
public port 10190 with the exact promoted build identity, and kept guardian
safe mode, pending recovery, and crash count clear. Coordinated shutdown was
clean across 11 participants with no process or cgroup survivors. Focused
closure is 20 tests passed, Ruff passed, and Bash syntax passed. No AR process,
reserved listener, running distro, temporary WSL registration, or `vmmem`
remained after cleanup; donor distros were untouched. Machine-readable records:

- `docs/qualification/2026-09-01-post-ui-repaired-portable-relocated.json`
- `docs/qualification/2026-09-01-post-ui-repaired-portable-promotion.json`
- `docs/qualification/2026-09-01-post-ui-visible-portable-launch-stop.json`
