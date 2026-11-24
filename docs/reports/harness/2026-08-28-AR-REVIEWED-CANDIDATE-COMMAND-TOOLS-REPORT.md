# Agent Rocko reviewed candidate command/test tools report

Date: 2026-08-28

Status: source, wheel, fresh portable, and installed command path qualified

## Outcome

Agent Rocko now has a closed candidate-only command/test surface under its
existing H1 routing, H2 global resource, H3 durable operation, and H4 isolated
self-build authorities. This is an AR implementation of the useful TQ command
behavior, not a copy of TQ's parallel scheduler or tool registries.

The model may inspect a reviewed catalog and request one command by exact
`candidate_id`, expected build SHA-256, and `command_id`. It cannot supply a
shell string, executable, argv, cwd, timeout, resources, environment,
evaluator, reviewer, guardian, or promotion action. Every execution requires
the exact repository-self-build role and command-test skill, a live
operation/workload/attempt and lease/fence, and an exact durable approval.

## Implemented boundary

- `ReviewedCandidateCommandCatalog` seals at most 64 exact reviewed templates
  into a 32 KiB content-addressed catalog.
- `MediatedCandidateCommandRunner` rechecks the sealed H4 candidate, required
  check identity, H4 effect policy, exact installed executable bytes, parent H2
  lease identity/resources/time, candidate cwd, source tree, candidate tree,
  and native log.
- `ResourceGovernedNativeProcessRunner.run_borrowed` executes within an
  already-admitted workload without double reservation or premature release.
  It retains no-shell argv execution, minimal environment, exact PID/start
  token, bounded logs, cancellation/timeout/output-limit handling, process-tree
  cleanup, and broker confirmation.
- Cancellation now propagates through `MediatedToolContext`, including provider
  tool turns.
- Completed, non-zero, cancelled, timeout, and output-limit outcomes are
  explicit evidence. Only a clean completed result passes preflight.
- Terminal replay cannot launch another process. A simulated crash after the
  native command but before terminal tool evidence reconstructs as
  indeterminate and is not re-executed.
- Every attempt emits correlated comprehensive operation events and immutable
  native log identity.

The tool explicitly reports that it did not perform authoritative
qualification, evaluation/review, or promotion. Existing H4 authorities retain
those decisions.

## Trust boundary

Candidate-only is enforced through exact reviewed templates, cwd confinement,
candidate/source pre/post verification, and authority policy. It is not claimed
to be an operating-system sandbox for hostile executables. A reviewed program
could technically address other paths; only independently reviewed
observational commands may enter this catalog. Mutation detection is fail
closed and is not described as rollback. Stronger service-specific isolation
belongs to later browser/computer/external-service backends.

## Verification completed

- Focused candidate/native/mediator/routing/self-build gate: **58 passed**.
- Broad source gate: **1,509 passed, 6 expected skips, 399 subtests** in
  **123.14 seconds**.
- Full Ruff gate: clean before the fresh installed build; final rerun follows
  portable qualification.
- Packaging-focused gate: **20 passed**.
- Fresh wheel:
  `build/wheel-reviewed-command-20260828-143323/agent_rocko-0.1.0-py3-none-any.whl`
  is **768,998 bytes**, SHA-256
  `96366D5805D382C9F737147E506D5DF84E47CBAE8B06709E3F1111E5C4DCF14F`.
- The wheel passed an isolated plain-target, no-venv qualification with the new
  public exports and `reviewed-candidate-command.schema.json` installed.

## Preserved failed wheel attempts

1. `build/wheel-reviewed-command-20260828-143253` produced no wheel because the
   repository's `build/` directory shadowed `python -m build`.
2. `build/wheel-reviewed-command-20260828-143309` produced no wheel because the
   optional `build` frontend is not installed in the host Python.
3. The direct installed `pip wheel --no-deps --no-build-isolation` route then
   succeeded. Corresponding empty target directories remain under
   `build/qualification/`; the host command guard rejected deletion and no
   bypass was used.

These ordinary failures are retained and do not become first-attempt success
claims.

## Fresh portable and installed qualification complete

The first fresh generation, `AgentRocko-0.1.0-20260828-143345`, successfully
built and passed the baseline relocated-backend gate, but its shipped command
qualifier exposed the first cancellation-order assumption. It is retained as a
failed command-qualification attempt and was not patched in place.

Corrected generation `AgentRocko-0.1.0-20260828-153013` was built from the
exact corrected source. Its rootfs is **1,241,784,320 bytes**, SHA-256
`1EEB680D75B6DDD049D57F9E2803B7F74E2E6768B6EA048399E07B875798A94B`.
The build used CPython 3.14.7 PGO/LTO, passed 43/43 PGO files with 9,910 tests
run and 273 skipped in 5m44s, checked 114 modules twice with zero missing or
failed imports, installed AR directly into the one distro Python, and purged
93 build/development packages.

Independent relocation then passed from the scripts shipped inside the exact
rootfs. The baseline gate proved direct `/usr/local/bin/python3.14`, no venv,
user site disabled, required native modules/data, absent build packages, clean
resources, passing doctor, and exact artifact identity. The command gate
proved:

- `completed`, `failed`, `timeout`, and `cancelled` native outcomes;
- exact approval plus role/skill/authority filtering;
- terminal replay without re-execution;
- crash after native execution becoming indeterminate without re-execution;
- bad-build rejection before a candidate command;
- unchanged source and sealed candidate trees;
- five stopped native process bindings and zero active H2 lease/process/
  activity residue; and
- 68 comprehensive JSONL lines, 71,071 bytes, SHA-256
  `CD8932F6F97E9E37A66A456FB331A8FFF3C32300492561556FFB9658C58F19D0`.

No UI, product listener, network operation, model, GPU, venv, second Python,
public port, second scheduler, review, qualification, or promotion authority
was exercised by the command tool.

Canonical evidence hashes are:

- baseline JSON: 5,139 bytes, SHA-256
  `16CA22B2371ABCE1558035181EFDD77590D804A269B2F0E05F956F89A2F5B63E`;
- command JSON: 5,687 bytes, SHA-256
  `6806833BFABBBA1FE43F09C6420D2E01FBC8B0B8844B782A5FC73F1237F15679`;
  and
- command JSONL: 71,071 bytes, SHA-256
  `CD8932F6F97E9E37A66A456FB331A8FFF3C32300492561556FFB9658C58F19D0`.

The final focused packaging/routing/mediator/native gate passed **62 tests in
13.56 seconds**. Ruff is clean over `src`, `tests`, and `packaging`. The
whole-repository Ruff audit separately reports 43 existing `E402` findings in
`engines/tts_server/server/tts_api_server.py` and `tts_worker.py`; this harness
slice did not rewrite those large donor-derived runtime files.

## Preserved qualification failures and fixes

1. The first shipped qualifier started its cancellation timer before exact
   approval. The native runner correctly refused pre-admission cancellation.
2. The first corrected host preflight started its timer after approval but
   could still cancel before slow WSL process binding. Cancellation now waits
   for the exact active H2 process binding.
3. The second host preflight assumed H3 completion released the parent H2
   lease. The qualifier now performs the explicit broker release required by
   the existing contract before verifying cleanup.
4. The first corrected-rootfs invocation omitted `source/` from the installed
   script path. The artifact had the files; the driver path was corrected.
5. The second invocation omitted `PYTHONNOUSERSITE=1`; the installed gate
   correctly rejected it. The third invocation used the required isolated
   environment and passed the same unchanged rootfs.

Every temporary qualification distro was unregistered. Their host import
directories remain under `build/qualification` because the host command guard
does not authorize direct recursive deletion; no bypass was used.

## Current implication

The former safe bounded command/test gap is closed in source and in the fresh
installed product. Do not broaden this into a generic shell. The next
non-UI execution breadth is closed web/browser/computer/creator/publication
backends under the same mediated chain, followed by broader recursive
supervisor/repair/schedule evidence. Tell the user before visual UI work.
