# C870: replace a stale lifecycle warning when a new worker action begins

During the C869 UI qualification, the previous admission warning remained visible while an explicitly retried load had reached native weight allocation. Fresh parent hardware evidence and native logs distinguish that progress from the old warning. An earlier attempted click omitted the renewed typed confirmation and ran no action; that was operator error, not a backend retry defect.

Starting a new explicit Omni worker action now clears the retained old worker failure and displays current progress. A new failure is still retained after the single catalog reconciliation. No action is automatically replayed, no confirmation is removed, and generation identities are unaffected. The focused UI file passes with a regression covering refusal, manual re-confirmation, pending retry and a distinct second failure. Unchanged line bytes are preserved.

The active weighted load is left alone. The updated JavaScript will be qualified after it settles, through a normal source-page reload; it is not claimed active in the existing browser yet. No app build or native/Python source restart is required for this UI-only correction.

