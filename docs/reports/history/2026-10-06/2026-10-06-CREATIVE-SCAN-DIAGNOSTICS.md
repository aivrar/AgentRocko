# C621: safe classification of workflow scan failures

Historical C618 OperationalError messages remain unknown; they are not retroactively diagnosed as SQLite contention. New scan failures now record the actual native SQLite integer/primary symbol, phase and decision. Raw error text, SQL, paths and caller-supplied sqlite_errorname are excluded. Native busy enumeration still retries after the same five seconds with the same cursor; nonbusy enumeration still halts; row projection still skips only the damaged row and advances its bounded cursor. Existing failure strings remain compatible.

Nine meaningful new cases pass, including extended SQLITE_BUSY at an already advanced cursor and real corrupt-row/sibling behavior; five existing contention cases pass. The combined relevant authorization/production-budget run has76 passing cases and Ruff is clean. No model, journal-mode change, broader retry behavior or production effects. Source line bytes are preserved. The failed helper import and failed mixed-newline anchor from recording C620 are disclosed in recording-helper-failure.txt; no model request was repeated and baseline pins were retained.

C618 additive correction is included, without changing its sealed files: its requested peak was-1dB, so measured-1.3 passes that request; the prior hard-coded-1.5 boolean was wrong. Its container is50.194s (50.2 at one decimal), not50.1. It used finish.observe and is not causal qualification of the mixed Full auto finishing reads. Broader quality/learning/CR01-CR10 remains open.

Evidence: artifacts/maintenance/creative-scan-failure-diagnostics-20261006/manifest.json.
