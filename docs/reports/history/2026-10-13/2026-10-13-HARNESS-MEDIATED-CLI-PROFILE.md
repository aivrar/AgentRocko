# C1090: avoid duplicate CLI facilities during AR tool execution

Host-mediated Codex requests now disable Codex-native shell, apps, plugins and
goals. AR still supplies and executes its own disclosed tools under the same
permissions, approvals, resource limits and task loop. Native/no-tools CLI calls
retain their existing command and MCP behavior. The request payload, instructions,
sandbox, provider identity, parsing and other providers are unchanged.

This is one six-line conditional command change, justified by C1089's bounded
comparison: the same saved defect was correctly rejected after independent full
source reads, with 29,202 versus 80,221 reported input tokens. Its live run used a
helper-only command wrapper. Final-source commands were then compared offline
against that wrapper's exact argument sequence, with and without MCP and tools.
This is not a new live run against final production source, nor a universal speed
or billing claim. The source change keeps existing reasoning defaults.

Verification on final bytes: **76 targeted tests pass** in the native CLI and
bootstrap files. Two strengthened mediated-request regressions fail on old source;
the two native text/JSON controls pass before and after. Checks retain exact tool
protocol parsing, rejection of undisclosed tool names, caller isolation and MCP
behavior. Lint passes. Removing the added conditional makes the complete production
AST identical to its saved original. Unchanged line endings remain exact.

No tool-catalog/routing/API contract version or permission changes, new dependency,
app build, installation or activation. Current portable CLI 0.153.2 supports the
selected flags; arbitrary older/future CLI releases are not newly qualified.

Automatic approval review rejected deletion of the two exact test-scratch folders
with `blocked by policy`, without more detail. They remain inventoried; no alternate
deletion was attempted. This is separate from AR-owned execution cleanup, which
was clear after C1089.

Packet: `artifacts/maintenance/harness-mediated-cli-profile-20261013/`.
Next: observe the new profile on an ordinary small request through the source UI,
without reloading local models or repeating the coding campaign. Keep broader
local-model quality, held-out learning and installed-delivery limits explicit.
