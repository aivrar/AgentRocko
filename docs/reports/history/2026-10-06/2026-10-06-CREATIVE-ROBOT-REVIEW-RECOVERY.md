# Saved story review recovery (C554)

Two setup attempts are preserved together. First, a reviewer-only300s setting still hit
the shared120s ceiling. I caught the min(shared,role) mistake before a workflow/reviewer
started and canceled only that chat. Five model calls were prepared/four observed;
six tools, five successful, one correct saved-output-target refusal. No project/media changed.
The shadow auditor independently flagged the same ceiling. Settings revision9 then set
shared300s, worker120s, reviewer300s in isolated state via the normal UI API. Clean source
restart and loaded hash/key/no-override checks confirm the configuration. Native startup
min semantics were traced; no app limit implementation was changed.

The corrected natural UI continuation used65 prior inputs, Fullauto32, six model calls
and seven successful tools. It created/ran tiny-robot-review-rev3-2 using exact host-copied
inspection d4d60e01... from the blocked predecessor. The evidence worker did not reload
the project or regenerate media. Grok returned provider_cancelled in34.39s with exit0;
the bounded native log proves stopReason:cancelled. It provides no deeper cause. This
is not a300s timeout, caller cancellation, or proof Grok cannot review. No verdict exists.

Automatic completion reached Rocko, which made two calls/one read and honestly reported
both the reviewer failure and inadequate evidence: the relay received a summary, not
actual project data. That is a model planning failure, not independent qualification.
The saved inspection's eleven-caption claim remains unsupported (actual count ten).
The next continuation must supply the actual project record and use a different cheap
reviewer; the same failed Grok call will not simply be repeated. Production14/project3,
media, and previous blocked workflows remain unchanged. No render/final video exists.

Helper mistakes are preserved: an API body field was ignored (metadata-only read), and
the first compose used unsupported select instead of select_option. Fill succeeded,
mode selection was corrected separately, and Send occurred once per declared attempt.
No model/effect duplication followed those helper corrections. No unchanged tests rerun,
build/install/activation, credential copy, guardian start or global WSL shutdown occurred.
UI screenshots show the real responding state/spinner; they do not prove creative quality.
This partial checkpoint continues the operation; independent verdict, render/mix/player
acceptance are still open.
