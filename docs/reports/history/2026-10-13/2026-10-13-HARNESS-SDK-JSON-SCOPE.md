# C1075: correct the shared prompt's SDK scope

C137 correctly identified an error in the sealed C1071 report: Claude's SDK adapter inherits the changed native prompt projection too. Tool-bearing JSON requests on Codex, Grok **and Claude SDK** receive the explicit inner JSON-object instruction. The historical report is retained unchanged; this receipt corrects its affected-route statement.

No production code changed here. The transport test now covers both unmanaged and managed Claude SDK paths as well as Codex/Grok. It checks the actual inherited prompt, unchanged messages/tools, string-valued assistant schema, valid nested verdict/tool responses, rejection of bare verdicts and invalid inner JSON, and release of managed runtime ownership after success or refusal. All profiles and process results are temporary fixtures; no account, SDK download or model call is used.

On final bytes, the expanded transport file and existing SDK-provider suite pass 82 cases; selected F lint is clean. This is compatibility coverage, not a new live Claude qualification or proof of the cause of C1070's discarded responses. The ten new SDK cases were not part of C1071's 101-test count.

Evidence: `artifacts/maintenance/harness-sdk-json-scope-20261013/`. The exact C1071 test baseline is recovered from its sealed final-source copy and verified against its recorded hash before use. Current native/SDK production hashes are recorded unchanged.

The full C137 letter/report acknowledgement is in the C1074 packet. Its evidence-loss and copy-exactly planning concerns remain separate from transport formatting: C1072 supplied complete evidence and returned a grounded rejection; C1073 allowed actual correction but timed out. Neither changes the failed original workflows or establishes autonomous research completion.
