# C1066: shadow audit recorded and review-test resource profile restored

The whole C129 letter and linked report were read. They confirm the narrow C1062 coding, repair, independent review and delivery result, the C1063 preview guards, and the benefit of keeping review plans coherent. Their selected-evidence scope is retained; this is not a new full-history or runtime qualification.

The auditor correctly identified an omission in C1064's one-time helper: it replaced the isolated source-test resource profile and did not restore it. The review itself finished with zero active resources and processes, and all preservation receipts were written; no cleanup exception happened. However, the exact profile should also have been restored. That is now done, separately from the sealed C1064 evidence.

The restoration checked that the source app was stopped, no owned review helper/SDK bridge remained, the current profile exactly matched C1064's temporary profile, and all workload/process/activity/quota reservations were inactive. AR's existing transactional resource reconciler restored the prior budget while retaining lease history, quota history and fencing counters. The configuration file was replaced atomically with the exact saved prior bytes, SHA-256 `5c68922a44de1a312cdc6ab9ca561ee1553589d1414db890acafef3ba7e0ccf5`. The database budget also matches that prior configuration. Installed state, credentials, models and Omni were untouched.

This does not qualify exception handling in the historical helper: it remains a sealed one-time record, never to rerun. Future finite helpers that temporarily alter profiles must put setup inside an outer restoration boundary and independently record resource cleanup, preservation and configuration restoration even if one step fails. No production exception was observed or production change required here.

C1065 separately corrects the whole-workflow serialization wording. Its first seal attempt stopped because the auditor had archived the one-way note after it was read; no ledger update happened in that attempt. The successful seal uses that exact archived note. No evidence was deleted or modified to conceal the failed attempt.

Evidence: `artifacts/maintenance/harness-review-config-restoration-20261013/`. The C129 letter is archived unchanged under `shadow_auditor/mail_archive/2026-10-13/`. No model calls, app build or repeated suite.
