# C1088: saved-output reviewer cost check

Sol 6.1 with an operator-selected low reasoning setting correctly rejected the
exact C1086 parallel answer in **55.62 seconds**. It independently read both full
source files, identified the string-iteration error and confirmed the other ten
cases. This is a narrow quality pass for a cheaper requested reasoning setting,
**not a demonstrated speed or monetary saving**. No default was changed.

The original worker outputs were passed with their exact hashes and the same
neutral review assignment. The expected verdict stayed in host-only criteria.
Only the reviewer ran through AR's ordinary operation engine, mediated tools and
resource broker. The operator constructed the review-only operation; this is not
automatic fallback, UI autonomy or a worker rerun. The old blocked workflow stays
blocked and the old accepted serial workflow stays unchanged.

Two calls used 48.60 seconds of model time and reported 80,221 input tokens in
total. Their serialized AR requests were 37,882 and 42,596 bytes. Provider usage
includes the CLI's own request preparation: these figures do not attribute all
reported tokens to AR's serialized text or establish billed cost.

For context, C1086's medium-reasoning reviews used 50.58 seconds of model time for
serial output and 30.40 seconds for parallel output, with 80,328 and 78,370 input
tokens respectively. Four exact saved cache events reported zero cached input.
The new operation has different identifiers and setup; it is not a byte-identical
paired comparison. Lowering reasoning did not establish an efficiency gain, so
there is no justification to change the app's reviewer default or repeat this
same experiment.

Integrity and cleanup: all 10,883 earlier events across 676 streams remain exact;
28 new events and eight blobs validate. Both original workflow records, fixture
files, selected production sources and resource configuration remain unchanged.
No local model was loaded; no worker, lead, test command or file edit ran. The
source port is closed and all owned resource/process/quota counts are zero.

The launch had a cold WSL/pre-admission delay, inspected separately from the
55.62-second operation. The helper bounds the model calls at 120 seconds and the
operation at 180 seconds; it does not bound WSL startup. No startup speed claim is
made. One Windows inline-command quoting error failed before Python or WSL could
start; a stdin-fed launcher corrected it. The offline qualifier initially confused
the `workspaces.read` capability with the actual `application.workspaces.file`
tool ID. Its assertion was corrected and rerun on the same saved evidence; no
model retry occurred.

C148's entire shadow letter and report were read, hashed and the exact letter
archived. Its query-transport caveats are reflected in C1087; its separate
self-build inventory-cost candidate is not a reason for speculative caching.

Packet: `artifacts/maintenance/harness-review-cost-check-20261013/`.
Next: inspect the CLI prompt overhead without a new model call. Keep known-quality
failures visible and avoid repeating cold model exercises to improve a score.
