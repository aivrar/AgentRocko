# Agent Rocko mediated repository and self-build report

Date: 2026-08-28

## Outcome

The next canonical TQ-to-AR harness slice is complete in source and in the
promoted portable Linux distro. Agent Rocko now owns bounded repository hash,
range-read, and search tools; explicit self-build status; and an exact-approval
single-file H4 candidate-preparation tool. All use AR's existing H1 routing,
H2 resource/fencing, H3 operation, immutable artifact, containment, logging,
and headless approval authorities.

The effectful tool does not edit live source. It accepts one exact bounded add,
replace, or delete action, checks the requested base and before/after hashes,
and delegates candidate assembly to the existing H4
`SelfBuildWorkspaceAssembler`. The result is an isolated, content-addressed,
sealed candidate with its manifest, plan, SBOM, and durable receipt. Candidate
qualification and guardian promotion remain separate phases.

One explicit `MediatedHarnessOperationComposition` now constructs the
operation-scoped registry, executor, provider-turn runner, and headless
approval control. It validates that their operation, owner, workspace, and
durable-store identities agree and introduces no second broker, scheduler,
lifecycle, global, Python, venv, or port.

No visual UI work was started.

## Bounded repository behavior

`repository.read_range` and `repository.search` accept only normalized relative
paths beneath the assigned repository. They reject absolute paths, traversal,
intermediate or final symlinks, escapes, unstable file identities, non-UTF-8
content, oversized files, excessive directories/files/bytes/lines, and
excessive search results. Search previews are bounded and deterministic.

The default registry remains read-only. Self-build tools appear only when the
caller explicitly injects a configured `MediatedSelfBuildCandidatePreparer`.
The self-build role and skill are separate from the ordinary repository-read
worker, so merely selecting read authority cannot reveal the write tool.

Durable provider results containing nested immutable mappings and tuples are
recursively converted to plain JSON values at the provider boundary. This
preserves immutable internal contracts while allowing exact provider tool
results to serialize.

## Live CPU-only Codex qualifications

The repository-read qualification used `codex-cli 0.150.1` for three provider
turns and exactly two mediated calls: search followed by range read. Every
lease, workload, process binding, activity, cleanup requirement, and contained
child reached zero. Evidence:
`docs/qualification/2026-08-28-mediated-repository-read-tools-codex-cli.json`.

The self-build qualification used the same CLI for four provider turns and
exactly three mediated calls:

1. `repository.self_build_status`
2. `repository.file_hash`
3. `repository.prepare_candidate_file`

The effect paused for exact approval and resumed from the already observed
provider turn, so inference and the effect were not replayed. It produced and
reloaded candidate
`candidate-tool-f35050d5f222e718a853aed19b4c20a7`, build
`build-8641becd0cc7f8bf524fb74f93023327`, with build SHA-256
`6e0a0877f63014fe8adb0cf0005e5f7ebf5fd5b731d9e43b3404bc6541ed7707`.
The running source was unchanged. Final broker and containment counts were all
zero, and the comprehensive stream contained 44 records.

That run prepared a candidate only. It did not claim model-authored
qualification, guardian approval, or promotion. Existing deterministic H4
tests separately prove qualification, independent review, promotion, restart,
rollback, and objective continuation. Evidence:
`docs/qualification/2026-08-28-mediated-self-build-codex-cli.json`.

Both live runs used no local model, GPU, product listener, UI, venv, or second
Python. Grok remains unqualified because no authenticated Grok CLI was
available.

## Durability and containment correction

The full gate exposed a short-lived-child observation race in whole-distro
containment. The native-process launcher had already observed the exact PID
incarnation, but containment independently observed it a second time. A child
could exit between those checks.

Containment registration now accepts the caller's exact typed
`ProcessIdentityObservation`, verifies its PID and timestamp, and consumes
that same observation. No permissive fallback or retry loop was added. A
regression test proves the second observation does not occur. The focused
containment/resource gate reports 31 passed.

## Verification

- Ruff: `python -m ruff check src tests packaging` passed.
- Full source gate: 1,487 passed, 6 skipped, 399 subtests passed in 106.74s.
- All mediated evidence JSON parsed successfully.
- Fresh wheel:
  `build/wheel-self-build-20260828-092001/agent_rocko-0.1.0-py3-none-any.whl`,
  744,854 bytes, SHA-256
  `C05B47270A4C82D73DC9DE32CCCD114223D7391B4C2899AFAFCD5BC580D3027F`.
- The isolated no-venv wheel target passed the updated public-export and data
  checks twice.

## Portable release closure

Fresh generation `AgentRocko-0.1.0-20260828-092152` built its own
profile-guided direct CPython 3.14.7. Python's 43-file PGO workload ran 9,910
tests with 273 skips and returned `SUCCESS`; all 114 compiled modules imported.
The build then installed AR and its lean lock into that one Python, passed
`pip check`, and removed 93 build/development packages before export.

The exported rootfs is 1,241,180,160 bytes with SHA-256
`A23556EC463B478A2016974A1152809FC5CD057E01DFD0A607525F629BC53518`.
An independent fresh WSL relocation passed on its first attempt. It proved the
direct `/usr/local/bin/python3.14` runtime, no venv/user site/build toolchain,
required native modules and installed data, clean H2 resources, exact native
component plan, and passing product doctor. It started no product listener or
UI and used no model, GPU, network, optional component, or donor runtime.

The exact qualified generation is promoted at `linux/rootfs.tar.gz` through
an NTFS hard link. The prior qualified generation is retained as a recoverable
rollback record. Release evidence:

- `docs/qualification/2026-08-28-mediated-self-build-relocated-portable-backend.json`
- `docs/qualification/2026-08-28-mediated-self-build-portable-release.json`

The host command guard rejected recursive removal of the confined wheel target
and rejected removal of the qualifier's now-empty Windows temporary directory.
Neither is packaged or executable product state, and no bypass was used. This
cleanup limitation is recorded in the release JSON.

## Doctrine applied

"No fancy precarious voodoo code" is enforced through ordinary dataclasses,
closed schemas, explicit injection and composition, finite bounds, durable
state transitions, immutable artifacts, typed identity observations, and
fail-closed ambiguity. There is no decorator discovery, ambient singleton,
dynamic import, `eval`, generic shell tool, task-text authority inference, or
second resource scheduler.

"Speed is King; Quality is God" is enforced by role-visible catalogs, bounded
reads/searches, operation-scoped composition, H2 concurrency, immutable-turn
reuse across approval, and exact observation reuse for process registration.
None bypasses approval, hashes, fencing, logs, qualification, or guardian
separation.

## Honest completeness after this slice

- TQ harness behavior transferred into AR: **93%**.
- Competitive behavior built: **71%**.
- Neutrally proven superior to the named competitors: **0%**.
- Complete planned AR harness: **82% (8.2/10)**.
- H4 transactional self-building: **88%**.
- H6 backend ecosystem and execution surfaces: **83%**.

These estimates retain a five-point uncertainty band. This is not 10/10.
Remaining material work includes multi-file candidate plans, model-authored
qualification specifications, one live candidate-to-independent-
qualification-to-guardian-promotion journey, installed whole-product
self-replacement, compiled Windows survival/safe mode, safe command/test and
browser/web/creator tools, broader recursive supervisor/repair/schedule
journeys, semantic learning evidence, and neutral competitor benchmarks.
Product-wide TTS, Omni/ComfyUI, VME, optional inference-engine, and unified UI
journeys also remain. Tell the user before any visual UI work begins.

## Superseding multi-file plan and independent-promotion checkpoint

The previously listed multi-file/qualification/promotion gap is now closed for
one real bounded CPU-only journey. The canonical tool schema supports bounded
nested arrays and closed objects, with recursive validation, a maximum nesting
depth of four, and no more than 64 array items. Candidate planning permits no
more than eight unique file changes, 32 KiB of aggregate file content, sixteen
checks, and 32 KiB of reviewed template data. Exact approval seals the complete
plan; drift in the candidate, plan, template, resource, or executable identity
fails closed.

"Model-authored qualification specification" has a deliberately narrow safe
meaning: the provider chooses bounded reviewed check IDs and dependency edges.
The independent host compiler owns executable paths, argument vectors,
resources, timeouts, scheduling, evaluation, review, and guardian handoff.
The resulting dependency graph must be acyclic. The provider receives no
generic shell and cannot claim qualification, review, or promotion authority.

Live `codex-cli 0.150.1` evidence records four turns and three calls: status,
file hash, and multi-file plan preparation. Candidate
`candidate-plan-147340f3887fb29777057a739177ca8e` changed two paths. Two exact
H2 checks passed, the independent reviewer approved the result-bound outcome,
the guardian completed promotion with three health checks, the original
objective resumed, and runtime shutdown left zero active resource leases or
contained processes. The operation/resource/debug streams contain 25, 26, and
75 records respectively. Evidence:
`docs/qualification/2026-08-28-mediated-self-build-plan-codex-cli.json`.

The superseding source gate is Ruff clean with 1,496 passed, 6 expected skips,
and 399 subtests in 420.32 seconds. The focused H4/mediated, new-plan, and
packaging gates passed 57, 8, and 16 tests. Fresh wheel
`build/wheel-self-build-plan-20260828-1145/agent_rocko-0.1.0-py3-none-any.whl`
is 751,759 bytes, SHA-256
`FCFA258BEE51D9E56A0EBFF9CC188FB859764661BD54F114A5CE78C82B57D9A4`,
and passed an isolated direct-target qualification without a venv.

Fresh portable generation `AgentRocko-0.1.0-20260828-104735` built direct
CPython 3.14.7 with the 43-file PGO suite: 9,910 tests, 273 skips, `SUCCESS`.
All 114 compiled modules imported, `pip check` passed, and 93 build/development
packages were purged before export. The rootfs is 1,241,384,960 bytes,
SHA-256
`4B3E25E311A314F976BD586308EE875C3142B5854CC2CB7E578A944CC5CC5890`.
The first direct relocated qualifier attempt ran before normal first-start H2
resource configuration and failed on that missing prerequisite. The standard
non-UI initializer was then run explicitly; the same artifact passed its
second qualifier attempt with direct `/usr/local/bin/python3.14`, no venv or
user site, no build toolchain, clean resources, exact component planning, and
a passing doctor. The temporary WSL distro was unregistered. The now-empty
Windows import directory and isolated wheel target remain only because the
host command guard rejected removal; neither is product state and no bypass
was used.

The qualified generation is promoted at `linux/rootfs.tar.gz`; all six visible
envelope hashes match it, and the previous generation remains as an explicit
rollback hard link. Full release evidence is
`docs/qualification/2026-08-28-mediated-self-build-plan-portable-release.json`.
No UI, product listener, GPU, local model, Grok, optional component, donor
runtime, second Python, or venv was used.

Current honest estimates are TQ behavior transferred **94%**, competitive
behavior built **74%**, neutrally proven superiority **0%**, whole planned AR
harness **84% (8.4/10)**, H4 **94%**, and H6/backend **85%**, with a five-point
uncertainty band. This is not 10/10. Remaining material work includes installed
whole-product self-replacement, compiled Windows guardian/safe mode, bounded
command/test and browser/web/creator tools, broader recursive supervisor/
repair/schedule journeys, semantic learning evidence, neutral competitor
benchmarks, and integrated TTS/Omni/ComfyUI/VME/optional-engine/UI journeys.

## Superseding native guardian addendum

The installed whole-product replacement and compiled Windows guardian/safe-
mode items immediately above are now complete under ADR 0025. The proposing
provider still has no review or guardian authority. Python preparation binds
an exact request/approval/manifest/handoff; the native guardian independently
rehashes and switches only the six declared installed paths.

Native fixture evidence passed success, handoff, automatic rollback, tamper
rejection, and bounded safe mode. Real-envelope evidence switched the prior
1.24 GB portable generation to fresh generation
`AgentRocko-0.1.0-20260828-124856`, verified the new active identity, then
explicitly restored the prior bytes without launching the runtime. Independent
relocation and visible promotion passed. Current estimates are TQ **95%**,
competitive built **77%**, proven superior **0%**, whole harness **87%**, H4
**98%**, and H6/backend **88%**. The next non-UI gap is safe bounded command/
test and browser/web/computer/creator/publication breadth.

## Superseding reviewed command/test addendum

The safe bounded command/test item immediately above is complete under ADR
0026. AR now has a closed candidate-only reviewed catalog and execution tool.
The provider supplies only exact candidate/build/command identity; host code
retains executable, argv, cwd, environment, timeout, resources, qualification,
review, guardian, and promotion authority. Native execution borrows the exact
parent H2 lease, remains no-shell and process-bound, and propagates the
mediator's cancellation signal.

The final installed gate covers completed, non-zero, timeout, cancellation,
exact approval/routing, terminal replay, bad-build rejection, post-native crash
ambiguity, immutable source/candidate trees, and zero active resource residue.
Fresh generation `AgentRocko-0.1.0-20260828-153013` has a
1,241,784,320-byte rootfs with SHA-256
`1EEB680D75B6DDD049D57F9E2803B7F74E2E6768B6EA048399E07B875798A94B`.
The final command log contains 68 lines and 71,071 bytes with SHA-256
`CD8932F6F97E9E37A66A456FB331A8FFF3C32300492561556FFB9658C58F19D0`.

The current estimates are TQ **96%**, competitive built **80%**, proven
superior **0%**, whole harness **89%**, H4 **99%**, and H6/backend **89%**.
The next non-UI gap is closed web/browser/computer/creator/publication tooling
under the same mediator, not a generic shell or parallel tool authority.
