# Exact native project evidence (C561)

Workflow review can now receive the complete saved result of a native project
load instead of relying on a worker's handwritten extraction. This addresses
the earlier robot-project extract that said eleven speech cues although the
project contains ten. The accepted video, project, render and earlier history
are unchanged.

The opt-in project_evidence selection names a project, revision and change
token. Only a successful application.vme.projects.observe load from the caller's
current admitted, owned task can supply it. The host resolves its canonical
prepared/succeeded pair and checks invocation, recorded tool version, owner,
operation, workload, attempt, lease, fence, event hashes and result descriptor.
The artifact is obtained from that verified receipt, never from a supplied path
or digest. Wrong, failed, newer-failed, missing and indeterminate reads refuse.

The full native JSON envelope is limited to 32 KiB, verified by exact UTF-8 size
and SHA-256, and bound into new context schema4. Both worker and reviewer receive
the same JSON values and provenance. Prompt JSON is canonicalized; its bytes are
not claimed to equal the original artifact serialization. Review must cite the
native digest and dependency-output digests. Native data is evidence, not tool
authority, and is a snapshot: existing current revision/review checks still
govern later effects.

The same assembler feeds preview and execution. It includes the native body in
budget checks and never truncates it. A future worker output is not available to
the initial reviewer preview; actual review input remains bounded at runtime.
Existing CLI previews still cannot promise a tokenizer-measured fit. The opt-in
is intentionally limited to a single admitted workflow, not campaigns, repeats
or inbox workflows. Exact creation replay reuses the saved reference after
verifying its sources and body; it does not reload a project or replay effects.

The existing generic application-service creation wrapper accepts this field.
Historical CREATION_ENVELOPE_CONTRACT, typed tool schemas, routing policy and
shared review instructions remain unchanged. The existing video-review example
now explains the native read, selection and exact-evidence checks; no additional
API example is introduced. Only OpenAPI and its manifest change on regeneration;
the four harness contract documents remain identical.

Verification is targeted. Twelve of thirteen new tests passed in the final main
run; the last failed because its legacy fixture selected the reviewer rather
than the worker. After fixing only that case, it passed separately (twelve
deselected). Do not describe this as one combined thirteen-test clean run.
Forty-seven related creation, task, revision and context cases pass. Three API
example/regeneration cases pass after the final example edit. Changed source
and test Ruff checks pass except an identical, pre-existing E731 in the service
module, which is left outside this change.

The new tests use canonical admitted tasks and actual prepared role inputs.
A worker's deliberate false eleven-caption claim is rejected against the native
ten-cue record. Foreign ownership, source/receipt/hash/size tampering, UTF-8 bounds,
old task fences, wrong actions, replay and source reopening are covered. A probe
also accepts C557's genuine native media type, correlation, event payloads and
17,579-byte result. That probe uses a represented historical authority graph;
it is not a claim of a new live capture. Four legacy contexts and both role
prompts are byte-identical to saved pre-change code. This is not a full catalog
rebuild claim.

Self-audit caught producer-contract assumptions during development: native
results use a vendor media type and tool/ correlation prefix; selected skills
must be tuples when reconstructing an invocation; a newest bounded event page
is ascending and must be scanned in reverse. These are fixed and tested. Failed
development runs and fixture corrections are retained. A Windows fixture once
hit a same-output artifact write collision; distinct fixture outputs removed
that distraction, but no unrelated artifact-store race fix is claimed.

The final seal check also caught 39 unchanged API-example lines whose endings
had changed during replacement. They are restored, JSON values are identical,
and the three generated-reference checks pass again on the corrected bytes.
The failed first seal wrote no ledger entry or manifest. Its tracking originals
are retained; a second seal cannot replace them with edited copies.

Live status: the source app restarted without building and uses this code. A
visible, governed Edge request named the new example and requested a helper and
independent reviewer; this is declared operator assistance. It loaded the robot
project successfully. Six model preparations include one rejected garbled reply
and one terminal Codex provider failure. Five tools succeeded, no workflow was
created and no project/media effect occurred. The failure happened before the
five-minute deadline; sanitized records contain turn.failed but no usable cause.
Do not label it a timeout. One bounded continuation is next. Live exports are in
creative-native-project-evidence-live-20261006 and are not sealed in this source
packet while its source and browser logs are growing.

C560's recognition limit remains: 26/28 strict words (7.14% WER), ten positional
ASR timing boundaries within 200 ms. Homophonic matches do not establish a full
listening/alignment pass. Perception, listening, skill reuse and remaining
creative coverage stay open. No package build, install, activation, download,
credential copying, local LLM load or unrelated runtime change occurred.
