# C1169: faster fresh Windows resource checks for the WSL harness

C1167 refused browser and local-model work because resource observations were stale. The refusal was correct; repeatedly starting PowerShell left little room inside the unchanged three-second freshness limit. This slice reuses one owned Windows counter process while measuring the machine anew on every request. It does not reuse a previous healthy reading.

On this idle machine the complete guard took 2.381 seconds cold, then 0.219 and 0.217 seconds warm. Three earlier one-shot observations took 2.073–2.187 seconds. This is a bounded counter measurement, not an end-to-end task speedup or reproduction under live inference load. Cold startup remains.

## Change and boundaries

- WSL uses a fixed PowerShell/.NET query over numbered pipe messages. The original one-shot query bytes and strict counter validators are unchanged; Windows-native, ordinary Linux and injected observers retain their existing paths.
- Responses must match the outstanding numeric request and remain within 16 KiB. No arbitrary commands, caller expressions, cached healthy samples or hidden retries. stderr is discarded rather than piped into an unbounded buffer.
- A query keeps a four-second deadline, including its normal startup/write/read waits. Cleanup has separate bounded waits totaling at most 2.5 seconds. A cleanup failure retains ownership and prevents an unfenced replacement.
- The real distro shutdown coordinator closes the counter. Queries after shutdown are refused. Forked children cannot query or signal their parent's counter; idle input expires after 120 seconds and EOF ends the process.
- Earliest collection timestamps, three-second admission freshness, 85% CPU threshold, RAM/commit/VRAM margins, broker lease checks, grants and model/context limits are unchanged. No tool/catalog/routing version change or new dependency.

## Verification on the final changes

62 Windows tests passed in 17.91 seconds across resource admission, diagnostics, speech/native counter boundaries and distro shutdown. These tests preceded the transport driver's last atexit-unregister cleanup edit; that exact final driver then passed its nine Linux transport cases in 1.600 seconds and the finite native checks. Do not describe all 71 as one suite run after every edit.

Final native checks identify actual Windows children by PID plus process start time. Normal close, stdin EOF, abrupt Linux-parent death and a hung query all removed their Windows child, while an unrelated owned control counter survived. All launcher processes were reaped; no emergency cleanup was needed. The recorded normal-close duration includes a subsequent identity-check process and is not pure close latency.

The idle check exercised the same raw byte-stream asynchronous input with a test-only 350 ms expiry; it did not wait 120 seconds. A first prototype using Console.In.ReadLineAsync failed idle expiry on PowerShell 5.1, was corrected, and its failure is retained. Invalid framing/identity/size, partial replies, EOF, timeout, concurrent access, terminal close and fork isolation are covered by the Linux transport tests. The fork test reports a ResourceWarning while disposing its inherited Popen object; the parent's process remains usable and is then closed by its owner.

The full guard used one process for three numbered, differing fresh observations, accepted each against real headroom, then closed through the production shutdown participant. Final pre/post hashes match all seven source/test files. Unchanged lines retain their exact endings; new lines use each file's consistent style. One recording-helper assertion initially assumed all new files used LF; it was corrected to accept consistent CRLF without changing source.

Initial test failures are preserved: one new shutdown test expected a return rather than the coordinator's existing saved-failure exception; three invalid-executable tests had stale error-text expectations and also fail on the saved original production source. They now assert the existing typed refusal. No executable-validation safeguard was loosened.

## Audit and next qualification

C196's full shadow report and mail054434 were read and the message archived byte-exact. Its two C1168 guidance findings are source/saved-test closures only. C1167 remains unaccepted; the last standalone answer also contained factual errors. Completing the answer is not proof of correctness. Ratings remain unchanged.

Next: one changed-source UI research run with C1168 complete-repair guidance and this sampler. Measure accepted output, review, delivery and normal cleanup; do not claim live reliability from these isolated checks. No app, model, browser, build, install or activation ran during C1169.

Evidence: `artifacts/maintenance/harness-resource-sampling-diagnosis-20261014/`, especially `native-final-v2.json`, `native-lifecycle-final.json`, `native-idle-final.json`, the two final test logs, `source-spot-audit.json` and `shadow-c196-full-intake.json`.
