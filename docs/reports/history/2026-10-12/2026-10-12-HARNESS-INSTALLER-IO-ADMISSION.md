# C997: installer I/O admission for harness responsiveness

This source change addresses C81's two accounting gaps. It does not build,
install, activate or download anything, and it does not claim a disk-speed cap.

The isolated Python assembler now reserves both disk read and write capacity.
Each is the smaller of 64 MiB/s and half the configured batch partition after
interactive and recovery reserves. These are accounting shares, not measured
disk throughput. Less than 2 MiB/s available in either direction leaves the
assembler unavailable rather than submitting a zero-capacity request. CPU,
memory, process containment, offline installation, integrity and ownership
checks are retained.

Separate synchronous reservations cover parent preparation, prepared checks,
commit and verification, and successful cleanup verification. The child retains
its own existing process lease. Its release no longer leaves the following
parent tree verification uncharged. Nested driver checks reuse the parent scope;
the assembler's own post-child verification has a separate scoped receipt.
Reservations are attributed to the exact transaction/component. Repeated file
phases get distinct execution identities and do not revive the child's request.

A new installation checks actual active provider-request bindings before review
rehashing or transaction creation, and again before preparation. It refuses
temporarily with a retry message; it does not sleep while holding a component
lock or silently queue an installation. A model reservation without a running
provider request does not block it. This protects the start boundary only:
chat can begin afterward, and already-running uv work is not preempted. Existing
fresh pressure checks still apply. No unrelated process/model is stopped.

Cancellation is checked before a file phase, after admission and after the
bounded phase; runtime verification also checks during reads. Rollback cleanup
remains possible after caller cancellation. Failed verification releases its
own reservation and preserves the existing transaction's recovery behavior.
The existing pack copier is not a hard per-chunk throughput/deadline controller.
Standalone inspection and rollback file removal are not claimed as covered by
these installation/verification reservations.

## Verification

25 distinct targeted Python cases pass across two focused runs; one FIFO case
is skipped on Windows. The real broker tests cover positive read/write claims,
protected reserves, competing I/O refusal, zero-capacity composition, an active
provider refusing before expensive review, idle reservation allowance, parent
phases, integrity failure/release, and cancellation between child completion and
parent verification. Child process execution is stood in for in the last check;
no uv process or actual install was run. Linux pytest is unavailable, and no
test-runner download was performed for the unchanged FIFO case.

The positive-I/O test fails against the original zero-I/O code. The busy-start
test also fails against the old source after two fixture errors were corrected
(missing temporary directory, then a platform override affecting unrelated
Windows locks). Those draft failures are preserved and are not product defects.
After the main tests, only added-line endings in one production file were
matched to their surrounding original lines; AST equality was checked. The two
child/parent cases ran before that mechanical adjustment. No unchanged line
ending was altered. This is qualified behavior with an AST-identical newline
adjustment, not a claim that every test ran after the last byte change.

Files: `src/agent_rocko/isolated_python_runtime.py`,
`src/agent_rocko/component_packs.py`,
`tests/foundation/test_isolated_python_runtime.py`, and
`tests/foundation/test_python_assembly_io_admission.py`.
Preimages, diffs and checks are under
`artifacts/maintenance/harness-swarms-20261012/installer-io/`.
Logs are `installer-io-before.txt`, `installer-io-before-busy*.txt`,
`installer-io-after.txt`, and `installer-io-child.txt` in that packet root.

The larger harness operation continues. C996 remains an honest failed autonomous
extension with useful saved implementation; this resource change does not
relabel it. Live active-campaign steering, local role calibration, efficient
research review and held-out skill reuse remain qualification work.
