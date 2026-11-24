# C824: carry admitted CPU limits into CLI launches

The resource broker already admits CLI work. Its exact CPU allowance and operation identity now reach the final Codex, Grok and Claude SDK launch, including each managed runtime wrapper. The existing native CPU helper bounds thread pools and, on Linux, starts the CLI under nice 10 and a claim-derived CPU affinity before the model executable runs. The ownership-gated namespace launch, exact-child cleanup, cancellation, deadlines and resource settlement are preserved.

Limits are dispatch-local: concurrent calls cannot overwrite the shared adapter's environment or one another's CPU allocation. The current source app is still the earlier C823 process; this source change does not silently modify it. No app build, install, model call or credential access was needed.

## Verification and self-review

- 148 distinct targeted Python cases passed, one Linux-only case was skipped on Windows. The broad run had 142 passes, 3 new-test failures and one skip; those three failures were caused by a test stub intercepting executable resolution as well as taskset/nice lookup. Correcting that test stub yielded all 10 final new cases passing, including managed and unmanaged versions of all three providers. The 138 other passing cases cover native providers, Claude parsing and resource accounting. They were not needlessly repeated.
- A tiny real Linux CLI fixture traversed the resource governor, ownership-gated namespace, CPU wrapper and cleanup. Its 1000-millicore booking produced one CPU, nice 10 and pool limit 1; no lease or exact child remained. It made no model request.
- Ruff passed. Unchanged line bytes are checked by the receipt. No policy, tool catalog, settings format or dependency changed.
- Reviewed propagation through both runtime wrappers, borrowed-lease entry into the common dispatch, pre-launch refusal, prompt-file cleanup, shared environment isolation and unsupported managed Windows interop refusal.

This is an affinity/pool ceiling, **not fractional CPU throttling**. An existing sub-core booking still gets a minimum one-core ceiling. Nice is scheduling preference, not a desktop responsiveness guarantee; children can change affinity. No cause of the reported earlier desktop freeze is established. Actual provider performance under this new fence remains unmeasured.

## Shadow audit and continuing operation

Fully read and archived `for_main_coder_20261009_092832.md`; its full audit and hashes are retained here. CL95's source propagation gap is addressed within the qualifications above. CL96 (Speech gateway post-processing concurrency versus its existing outer CPU booking) remains the next resource correction. Do not constrain the entire gateway to one CPU, which would constrain its worker children's available CPU set.

The creative operation continues. Orbit Radio's retained review succeeded after using Grok low reasoning; Rocko autonomously reviewed a changed revision, rendered and measured it. Its -24.3 LUFS output still needs the predeclared loudness correction; no final acceptance is claimed in this receipt. The original CR01-CR10 checklist remains authoritative.

