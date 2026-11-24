# ADR 0042: AR-owned VME audio composer core

Status: accepted, 2026-08-29.

Agent Rocko carries the tested, dependency-light VME `audiogen` composer core
as source under `src/audiogen`. The source transfer is from VME commit
`189789d69f07392d7876077d41658c2a35747a5d`; the 82 unchanged transferred
files had aggregate sorted path/hash identity
`10e889e5875c005f525a30a093a58b04c0f00754e90ffa2f21dc06f3cf8e9079`
before AR entrypoint adaptation.

AR does not carry or invoke the donor bridge, UI, Windows runtime, venv,
storage authority, installer, or public port. The small AR package entrypoint
loads the donor's recipe/composer/synthesis code, while the application
service owns admission, durable idempotency, temporary output, immutable
artifact publication, remote access, and shutdown behavior.

NumPy and SFX recipes can execute when the shared media dependency graph is
present. FluidSynth recipes remain discoverable but blocked until the shared
binary and exact SoundFont asset are qualified. Model-based Omni/TTS packs
remain separate optional components; this core never downloads dependencies
or models implicitly.

The Linux optional boundary is machine-readable in
`config/product/vme-optional-dependencies.json`. `python.vme-midi`,
`vme.audio.fluidsynth`, and `vme.audio.soundfont` are distinct pending gates.
Windows donor observations for mido and pyFluidSynth and the truncated
SoundFont digest are not Linux locks. FFmpeg/FFprobe remain one common
base-image media suite with runtime identity probes, not a duplicated VME
component. VME transcription must reuse `tts.transcribe`/`tts.whisper` through
an AR-owned adapter rather than create another worker, model copy, or port.
