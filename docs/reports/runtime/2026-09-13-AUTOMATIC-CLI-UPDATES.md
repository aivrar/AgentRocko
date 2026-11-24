# Automatic portable CLI updates

The user's September 13 instruction supersedes the earlier 12-hour release-check
cache and explicit-only CLI installation policy. Each AR startup must resolve the
official current stable CLI releases and automatically install newer ones.

## Implementation

- Startup launches an owned background update service after binding the listener.
  A resource-governed Linux subprocess checks each CLI, one at a time. Its total
  180-second deadline includes stalled DNS, download, extraction and probing.
  Shutdown cancels it and verifies process/resource cleanup. Other component
  installation policies are unchanged.
- Targets come from the official Codex latest-stable GitHub release and Grok's
  stable channel on each startup. There is no freshness interval in this path.
  Exact version/hash receipts describe a particular installation; they do not pin
  future startup targets. Unchanged versions skip downloading and whole-tree hashing.
- Codex downloads must match the release's published SHA-256 and size. Grok uses
  its official HTTPS gzip artifact, gzip integrity and a locally recorded SHA-256;
  this is **not** claimed to be an independently published Grok digest.
- Extraction rejects links, traversal, duplicate files and unsupported members.
  Downloads are capped at 256 MiB, unpacked releases at 512 MiB, with bounded file
  inventories. Isolated, unauthenticated version probes precede activation.
- Runtimes live inside the portable AR distro under
  `component-updates/runtimes/<component>`. An atomic, fsynced record switches the
  current release. The previous managed release and original base package remain
  available. Only unreferenced update-owned trees are removed. A complete verified
  download from a failed attempt can be reused after checking its bytes again.
- Each CLI dispatch selects the active release under a shared execution lock.
  Concurrent calls coexist; activation/cleanup require exclusive access. A busy
  update defers visibly without replacing a running call's files. Explicit user
  executable overrides retain their configured route. Missing managed runtimes do
  not fall through to an unrelated executable on PATH.
- Settings > System shows installed/latest versions, phase, failure detail and
  check time. It refreshes only during active updates, with cancellation on tab
  suspension/disposal. Models > Install identifies the original catalog entry as
  the base package and points to the active runtime status. No toast was added.
- Updater process diagnostics retain at most four finished logs per CLI, each using
  the existing 64 KiB capture bound. This rotation does not delete session history.

The official [Codex CLI documentation](https://learn.chatgpt.com/docs/codex/cli)
documents installation and updating with the standalone installer. AR resolves the
corresponding official package directly so it can preserve its own process,
integrity, storage and activation controls. Grok's
[official installer](https://x.ai/cli/install.sh) identifies the stable channel
and Linux artifact naming used here; AR does not execute a downloaded shell script.

## Verification and corrections

Source241 passed 118 focused Python and 24 UI checks, without leftover threads.
Its real startup automatically installed Grok1.0.30. Codex0.154.0 downloaded and
passed its published digest check, but the probe emitted a warning because its
isolated CODEX_HOME directory did not exist. Activation correctly stopped and the
working Codex0.153.2 remained selected. Native acceptance therefore failed, rather
than recording a false success.

Source242 creates the isolated configuration directories, preserves the useful
failure detail, reuses verified failed-attempt downloads, closes the first-install
PATH fallback and clarifies base-package labels. Its 33 affected checks passed.
The corrected probe also passed against the actual already-downloaded Codex0.154.0
binary without authentication or inference.

Focused cases cover fresh checks on repeated startups, skipping unchanged
downloads, corrupt/published digests, unsafe archives, failed probes, failed atomic
publication, subsequent recovery, concurrent readers, busy activation, dispatch
version selection, missing managed executables, bounded diagnostics, shutdown
cancellation and UI polling disposal. No paid model call was needed for this slice.

Source242 is installed and all 1,166 installed source files plus the 35-file native
source receipt were verified. Installation/verification took 32.129 seconds.
The changed app.js passed syntax validation; the earlier 24 UI checks remain valid
for the unchanged update-status/polling modules.

The second real startup rechecked both sources and activated Codex0.154.0. Grok1.0.30
was already current. **The automatic native startup acceptance did not pass:**
the initial Settings reads timed out and the UI stayed at Settings unavailable
through the 240-second acceptance bound. A single native **Retry Settings** click
restored Ready in 1.46 seconds; the subsequent native check passed in 10.362 seconds,
showing both current versions, no page errors, an empty Chat draft and all four
resource/cleanup counts zero. That recovery is not an unattended-startup success.
A242-01 tracks this separately with the existing startup/storage latency work.

Evidence is under `artifacts/qa/harness-readiness-20260907`: batch241/242,
linux-preflight241/242, install-preflight241/242, native241/242-acceptance (both
original failures retained), native242-recovery-acceptance (passed),
native242-settings-unavailable.png, native242-cli-updated.png and native242-chat.png.
Source242 manifest SHA-256:
`c84cb1ee7bd9f12b1efb4b6068f611f75576388f7b8cb1a34b2f069aee868750`.

The first upgrade startup reached Ready after 107.097 seconds while two packages
were processed, and included substantial synchronous storage/audit waits. That is
not a cache-controlled cold measurement or a faster-startup claim. The second
launch also had substantial delay before the updater started. These observations
do not isolate the origin of all I/O pressure. The separately tracked
storage/startup latency issue remains open. Automatic package qualification
also does not claim universal model reliability or a 10/10 harness.
