# Startup and retained-state repairs

September 13. Source245 is installed, source-verified and accepted in the native UI.
Codex authored the harness
changes directly. No model call or creative installation was needed for this slice.

## Startup findings and repair

The complete saved source242 trace records Settings reads rejected with
`capability.deadline_exceeded` after 7.33s and 7.19s. Supplemental status reads
also expired. Start-audit writes alone could consume a request's deadline; failure
records then queued additional durable writes. Individual audit deliveries took
up to 27.5s. SQLite's actual query plan already uses both identity indexes: there
is no evidence for replacing the duplicate-lookup query or dropping an index.

The existing collection policy for local product-state/directory reads now also
covers `settings.read` and `product.state.supplemental`. Started/completed local
HTTP observations remain in the rotating operation log; failures, rejections,
remote callers, operation-owned reads and mutations retain both independent sinks.
A failed operation-log write still falls back to durable telemetry. No queue,
weakened SQLite synchronization, history deletion, or longer request deadline was
introduced.

Initial Settings timeouts can recover through at most three serial read-only
attempts. Existing Product State pulses drive retries, at least ten seconds after
a failed attempt. Hidden/disposed views do not initiate retries. Cancellation,
authorization and schema errors do not cause automatic retries. Migration and
settings writes are never replayed; revision/epoch fences still protect edits.
Inline status explains pending recovery, and manual retry remains available.

## Retained graph and immutable evidence

The supported graph remains bounded at 1,000,000 stream events and 2,048 capsules.
Archived capsules count toward that limit. New graph mutations are rejected before
their commit would cross the stream bound; idempotent commands and existing reads
remain available. Optional checkpoints do not append beyond that bound. Capacity
warnings begin at 80%, and Settings > System shows actual counts and limits.
Other authorities can append to the shared session stream: this change is not a
global journal-segmentation or unlimited-lifetime claim.

Graph archives now offer verified, paged capsule search by identity, name,
objective or status, including Unicode. Offline `agent_rocko.agent_graph_archive
search` returns the capsule's session identity so canonical conversation history
can be found separately. It verifies the complete archive before returning results,
never starts work, and uses a genuinely read-only artifact store. This search is
not a replacement for canonical transcript/history search.

Immutable harness blobs now reserve capacity durably before publication. The
default per-store budget is 2 GiB and 100,000 blobs, with separately bounded 32 MiB
accounting metadata and a 1 MiB retained journal. Existing legacy blobs are inventoried
once; normal writes use indexed reservations and constant-size totals. Interrupted
reservations remain charged and are reusable for the same content, preventing an
interruption from causing under-accounting. Existing evidence remains readable at
capacity. No published blob is automatically deleted or guessed unreferenced.

This accounting covers the immutable harness store, not every candidate workspace,
creative output, model download or product-artifact store. Complete cross-authority
reference-safe reclamation and aggregate application disk management remain open.
A first-write/fsync temporary-file cleanup hole was also repaired and tested.

## Offline runtime recovery

`packaging/windows/runtime_backup.ps1` provides Backup, Verify and StageRestore.
It uses Windows PowerShell and the installed WSL command, preserving portability
without a new Python dependency. Backup checks the registered AR installation and
stopped distro, holds the native guardian mutex, exports the full Linux runtime,
and records SHA-256/size receipts for the image and required native boot files.
The image includes retained databases, all telemetry segments and Linux-owned
runtime dependencies. External mounted projects/models and browser cache are
explicitly outside this snapshot. Export is bounded to ten minutes; incomplete
output never receives a completion manifest. No unrelated distro is stopped.

Microsoft documents [WSL export/import](https://learn.microsoft.com/en-us/windows/wsl/basic-commands)
as the supported mechanism. Direct read-locked image capture and then WSL VHD
export both encountered Windows `ERROR_SHARING_VIOLATION` while AR itself was
stopped. Those failures are preserved; the default now uses WSL's TAR export.
No shared-write raw-image copy or global WSL shutdown was used.

Verify checks the complete bounded inventory and hashes. StageRestore writes a
fresh directory, rejects traversal/links/duplicates/corruption, preserves the
backup and active installation, and marks completion only after all files match.
Staging does **not** register or activate a recovered distro. Operational restore
into a live installation still needs explicit recovery coordination and acceptance;
do not call byte-verified staging a successful application restart from backup.

## Qualification evidence and remaining acceptance

Source243 passed all 74 affected Python checks. Its integrated UI run caught a
new capacity-validation error-type mismatch and one incomplete lifecycle fixture.
Source244 corrected both and passed all 16 affected UI checks; the 55 other UI
checks remain valid and unchanged. Five small offline backup fixtures passed,
covering verify, staged copy, refusal to overwrite, corrupt bytes and path escape.
The first PowerShell fixture caught a parameter-default path bug before live use.

Qualification receipts record exact source hashes for the Windows-only checks;
the generic qualifier verifies those hashes instead of rerunning unrelated Linux
tests after a PowerShell-only change. Frozen failed receipts remain immutable.

The TAR export reached its 600-second bound after producing 4,753,111,040 bytes.
Both export clients exited. An exclusive handle verified that the partial output
had no remaining writer before that incomplete generated copy was removed. Export
logs and the failure receipt remain; **there is no completed runtime backup**.
The real backup/operational-restore requirement remains open. No longer deadline,
global WSL shutdown, live volume replacement or guessed process kill was used.

Final source245 passed 32 affected Python and 50 startup-recovery UI checks after
review corrections for monotonic retry timing, the archive-search byte budget and
prefix-link rejection. Earlier unaffected checks are reused. The final backup
helper's five offline fixtures also pass; they qualify validation/staging behavior,
not capture of the real runtime. Source245's installed source manifest is
`f485f7b3afb84271165777065eb0c0d52ed35e6ee5806eddd17746559c257558`.
All 1,168 installed source files and 35 native files match their receipts.
Installation and verification took 34.310 seconds. A read-only pre-install
inventory found 4,704 existing harness blobs, 25,987,546 bytes, no invalid entries.

Native startup/storage acceptance passed in72.917s. Ready was observed60.975s
after launch without any retry click. The first Settings read took250.6ms and the
supplemental read316.7ms. Settings/System displayed258 capsules,2,022 graph stream
events and4,704 artifacts reserving25,987,546bytes. Both CLI startup checks completed
with Codex0.154.0 and Grok1.0.30 current. Chat was restored with an empty draft,
no page errors, and all four resource/cleanup counts zero. The System/storage and
final Chat screenshots were inspected; no blank/white or obscured storage state.

Saved stage diagnostics still show17.451s in model-harness initialization and the
listener at27.202s of measured service startup. That phase includes first-time
artifact accounting adoption; the trace does not isolate its exact contribution.
The60.975s total includes native/WSL launch before service milestones. Installation
and the attempted export affected cache state: this is not a controlled cold-start
benchmark. The Settings timeout path is repaired; all startup latency is not closed.

The historical Python SIGSEGV remains unreproduced. The current fault log is empty;
no speculative interpreter workaround is included. Bounded fault logging and
existing ownership recovery remain in place. Code-only rollback to a pre-quota
artifact writer would not preserve the new quota policy; retained-state recovery
must preserve matching writer/metadata expectations.

Evidence: `artifacts/qa/harness-readiness-20260907`, startup242-complete-trace,
startup-storage-probe243, batch243/244/245, linux-preflight243/244, and
runtime-backup243-fixtures-r1/r2/r3/r4, runtime-backup245-failure,
install-preflight245, native245-acceptance, startup245-saved-trace,
native245-harness-storage.png and native245-chat.png. Ratings are retained because
long-term storage/reclamation, full runtime recovery and remaining startup latency
are still open. No10/10 or four-distro-completion claim is made.
