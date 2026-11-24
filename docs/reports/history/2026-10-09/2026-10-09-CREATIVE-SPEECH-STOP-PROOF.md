# C809: Speech cleanup requires final process/group evidence

Registered Speech worker cleanup now observes the saved PID birth token before signalling, never signals a known recycled PID/group, and confirms both the original process exit and empty saved session group after signalling. Inaccessible observations or survivors retain registry, port, process identity/handle and bounded log monitor for retry. A leader exiting does not hide children. The wait thread itself has a timeout; async cancellation no longer leaves an unbounded process.wait thread. A failed log-monitor stop also retains ownership.

Twenty distinct focused cases pass on their final relevant source/test semantics: initial11 existing passes, corrected POSIX stand-in fixture and14 selected passes, final5 new cases after fixture-import lint cleanup (overlap, not additive). Initial9 failures were the Windows stand-in missing signal.SIGKILL after the production code switched from literal9 to the named POSIX signal; the existing simulated killpg/getpgid fixture now supplies that POSIX constant and reports its fake process lifetime. Ruff clean. No actual worker/framework/model, GPU, build or install. The engine runtime is Linux; this does not claim native Windows Speech support.

New cases cover surviving child group, unknown group observation, recycled PID, inaccessible exact identity, subsequent safe cleanup and registry/port release. Original process-start-before-binding failure paths and gateway-restart orphan adoption are not newly qualified here. Resource residency still needs integration; this is its verified-stop prerequisite, not a declaration of complete resource adaptation.

C807-C809 are source-only after C806's successful startup/UI. Original host spike remains unattributed. Heavy creative/model tests still paused, existing normalization203 must be recovered without duplicate submission, and the creative quality/full26-row plan remains active.

