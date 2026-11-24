# Planning cost and a bounded Grok comparison

C1092, 2026-10-13. Packet: `artifacts/maintenance/harness-planning-cli-overhead-20261013/`. No production change.

The sealed C1077 pre-Run trace accounts for 587.849 seconds: seven completed model calls report 571.043 seconds, while 33 tool calls total 8.291 seconds. All ten schema queries are distinct. Two example lookups used typed-tool names instead of service action names and received valid alternatives. Current discovery already ranks partial keywords. These facts do not justify another discovery rewrite or permission change. Provider latency is not an isolated measure of thinking, inference or network time.

Grok documents headless built-in tool filtering. A possible reduction of duplicate native instructions was investigated using current installed help and hashed upstream source. Empty `--tools` was ruled out because the upstream parser treats it as no override. The prepared filtered variant instead denies six documented native built-ins, keeping AR payloads, sandbox, mediated isolation and JSON validation unchanged. This was helper-only and was never executed.

One fresh baseline review of the exact saved C1086 answers completed its first Grok call and both independent full source reads, then the verdict call hit its 120-second limit. The operation ended after 166.256 seconds with no review output. Those 120/180-second call/operation limits were operator-selected and inherited from the Sol comparison helper; they are not a demonstrated maximum capability of Grok. The failed call retained no diagnostic output, and its cause beyond timeout is unknown. Per the frozen stop rule, no filtered trial or baseline retry was run. There is no token-saving, latency or quality claim from this comparison, and no Grok setting was changed.

Original workflows, source files and resource configuration remain unchanged. All 10,980 earlier events in 684 streams remain exact; 27 new events and seven referenced artifacts validate. Owned resources/activities, processes and provider reservations are clear; the source listener is closed. No local model, app build, installed activation or global WSL shutdown occurred.

During this work C151 identified a more concrete issue: a mediated answer-only turn has no advertised tools and can therefore select the native CLI path. That is the next targeted source correction, with fake-process regressions and historical replay checks; it needs no further model comparison. C1091's grant wording will also be qualified as a broad normal lead that chose read-only actions, not a host-enforced read-only role. Frozen evidence stays unchanged.

References: [official headless tool filtering](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/14-headless-mode.md#tool-filtering). Upstream-main source inspection does not establish byte identity with the installed CLI.
