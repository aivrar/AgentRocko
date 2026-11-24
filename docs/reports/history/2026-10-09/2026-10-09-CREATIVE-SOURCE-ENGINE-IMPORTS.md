# C806: source engine launches use the same source library

Both C802 and C805 source restarts stopped before any model loading. The parent served new modules but its Speech gateway imported the installed runtime_limits, which lacks the new CPU envelope. Setting PYTHONPATH in the C805 operator launcher was insufficient: the engine supervisor intentionally removes inherited PYTHONPATH. This diagnosis was confirmed by the exact child traceback and launcher source; no installed components were replaced.

The TTS and MiniMax supervisors still strip inherited paths. For an engine in the same checkout as the actually imported src/agent_rocko package only, they now pass that exact source library directory to the child. Installed site-packages layouts and unrelated/external engine paths get no PYTHONPATH. No arbitrary environment/source-root value is used as an import path. The gateway's worker children inherit the same source choice.

Eight targeted source-import and existing supervisor tests pass on final bytes; Ruff clean. An initial collection failed because my new test guessed the supervisor class name; corrected to AgentRockoRuntimeSupervisor. This was a test setup mistake, not a product failure. No framework/model/GPU calls, build/install/activation. Live startup remains the next check. Unchanged lines preserved.

Resource fixes C803-C805 remain source-only pending successful coordinated launch. Speech lifetime reservation/late Whisper loads still need a complete sizing/ownership integration; no claim that the whole resource work or creative checklist is finished.

