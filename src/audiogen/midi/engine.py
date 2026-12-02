"""MIDI engine — turn a Recipe + composer output into a MIDI byte stream.

Mirrors ``audiogen.synth.engine.render_recipe_numpy`` but emits MIDI for
the FluidSynth subprocess instead of NumPy synthesis. Both engines share
the composer layer (``audiogen.compose.compose_events``) so a Recipe with
the same Form/harmony/patterns/motif/humanize behaves identically across
backends — only the timbre differs (NumPy voices vs GM programs).

Recipe.voices for MIDI backends:
  - ``int`` → just the GM program number (channel auto-assigned)
  - ``dict`` → ``{"program": int, "volume": int, "pan": int,
                   "reverb_send": int, "chorus_send": int}``  (CC values 0-127)

Drum events (``role="drums.*"``) all go on channel 9. The recipe may set
``drum_kit_name`` (one of DRUM_KITS) to switch the GM kit.
"""
from __future__ import annotations

import io

from ..compose import compose_events
from ..finish import midi_velocity_scale, normalize_finish


# ── GM drum-note map (channel 9) ────────────────────────────────────
DRUM_NOTES: dict[str, int] = {
    "kick":      36,
    "snare":     38,
    "rim":       37,
    "clap":      39,
    "hat":       42,    # closed
    "open_hat":  46,
    "tom":       47,
    "tom_low":   41,
    "tom_high":  50,
    "ride":      51,
    "crash":     49,
    "shaker":    70,
    "tambourine": 54,
    "cowbell":   56,
    "agogo":     67,
    "timpani":   47,    # falls back to mid-tom note in GM
}


# ── GM drum kits — program-change values on channel 9 ───────────────
DRUM_KITS: dict[str, int] = {
    "standard":   0,
    "room":       8,
    "power":      16,
    "electronic": 24,
    "tr808":      25,
    "jazz":       32,
    "brush":      40,
    "orchestra":  48,
}


def _voice_program(voice_spec) -> int:
    """Resolve a recipe voice spec to a GM program number (0-127)."""
    if isinstance(voice_spec, int):
        return max(0, min(127, voice_spec))
    if isinstance(voice_spec, dict):
        return max(0, min(127, int(voice_spec.get("program", 0))))
    return 0


def _voice_ccs(voice_spec) -> dict[int, int]:
    """Resolve a recipe voice spec to a dict of {cc_number: value}."""
    out: dict[int, int] = {}
    if not isinstance(voice_spec, dict):
        return out
    if "volume" in voice_spec:
        out[7] = max(0, min(127, int(voice_spec["volume"])))
    if "pan" in voice_spec:
        out[10] = max(0, min(127, int(voice_spec["pan"])))
    if "reverb_send" in voice_spec:
        out[91] = max(0, min(127, int(voice_spec["reverb_send"])))
    if "chorus_send" in voice_spec:
        out[93] = max(0, min(127, int(voice_spec["chorus_send"])))
    return out


def _allocate_channel(used: set[int]) -> int:
    """Pick the next free MIDI channel, skipping channel 9 (drums)."""
    for ch in range(16):
        if ch == 9:
            continue
        if ch not in used:
            used.add(ch)
            return ch
    # All channels in use — fall back to channel 0 (overlap)
    return 0


def render_recipe_midi(recipe, dur: float, key_pc: int, mode: str,
                        tempo: float, seed: int, finish=None) -> bytes:
    """Render a Recipe to a MIDI byte stream (Type 1 SMF, ticks_per_beat=480).
    The bytes are rendered to audio by AR's native FluidSynth renderer
    (``agent_rocko.vme_fluidsynth``)."""
    import mido

    finish_cfg = normalize_finish(finish)
    form, ctx, all_events, bpm, rng = compose_events(
        recipe, dur, key_pc, mode, tempo, seed)

    tpb = 480
    midi = mido.MidiFile(type=1, ticks_per_beat=tpb)

    # Track 0: meta — tempo + time signature
    meta = mido.MidiTrack()
    midi.tracks.append(meta)
    meta.append(mido.MetaMessage("set_tempo", tempo=int(60_000_000 / bpm), time=0))
    meta.append(mido.MetaMessage("time_signature",
                                   numerator=4, denominator=4, time=0))

    # Discover roles present in the events
    tonal_roles = sorted({ev.role for ev in all_events
                           if not ev.role.startswith("drums.")})
    has_drums = any(ev.role.startswith("drums.") for ev in all_events)

    # Per-role tracks (one per tonal role) + one shared drum track
    used_channels: set[int] = set()
    role_tracks: dict[str, tuple] = {}     # role → (MidiTrack, channel)
    for role in tonal_roles:
        ch = _allocate_channel(used_channels)
        tr = mido.MidiTrack()
        midi.tracks.append(tr)
        spec = recipe.voices.get(role)
        program = _voice_program(spec)
        tr.append(mido.Message("program_change",
                                channel=ch, program=program, time=0))
        # Initial CC values (volume / pan / sends)
        for cc, val in _voice_ccs(spec).items():
            tr.append(mido.Message("control_change",
                                    channel=ch, control=cc, value=val, time=0))
        role_tracks[role] = (tr, ch)

    drum_track = None
    if has_drums:
        drum_track = mido.MidiTrack()
        midi.tracks.append(drum_track)
        voices = getattr(recipe, "voices", None)
        drums_spec = voices.get("drums") if isinstance(voices, dict) else None
        kit_name = getattr(recipe, "drum_kit_name", None) or (
            drums_spec.get("kit") if isinstance(drums_spec, dict) else None
        )
        if isinstance(kit_name, str) and kit_name:
            kit_program = DRUM_KITS.get(kit_name, 0)
            drum_track.append(mido.Message("program_change",
                                            channel=9, program=kit_program, time=0))

    # Identify roles whose voice is a piano-family GM program (0..7) so we
    # can drive the sustain pedal for natural legato. Without CC64, every
    # chord change releases the previous chord — solo piano sounds like a
    # typing exercise. With CC64, notes ring through chord changes the way
    # a real pianist holds them.
    PIANO_PROGRAMS = set(range(0, 8))   # GM 0..7 — pianos and electric pianos
    pedal_roles: set[str] = set()
    for role, (_, ch) in role_tracks.items():
        spec = recipe.voices.get(role)
        if _voice_program(spec) in PIANO_PROGRAMS:
            pedal_roles.add(role)

    # Convert each AbstractEvent into a (abs_tick, mido.Message) pair on the
    # appropriate track. Per-track lists get sorted + delta-converted at the end.
    track_events: dict[int, list[tuple[int, "mido.Message"]]] = {}

    # Per-pedal-track tracking of last chord-change tick so we can clear
    # then re-press the pedal at each new chord (musically correct legato).
    # Key: track id; value: last_pedal_change_tick.
    pedal_state: dict[int, int] = {}

    # Pre-compute next-pitch lookup for events flagged glide_to_next so we
    # can emit a pitch-bend ramp at the end of each glided note.
    next_pitch_by_id: dict[int, int] = {}
    by_role: dict[str, list] = {}
    for ev in all_events:
        if ev.pitch is not None:
            by_role.setdefault(ev.role, []).append(ev)
    for role_evs in by_role.values():
        role_evs.sort(key=lambda e: e.start_beat)
        for i, e in enumerate(role_evs):
            if e.glide_to_next and i + 1 < len(role_evs):
                nxt = role_evs[i + 1]
                if nxt.pitch is not None:
                    next_pitch_by_id[id(e)] = nxt.pitch

    for ev in all_events:
        on_tick = max(0, int(ev.start_beat * tpb))
        off_tick = on_tick + max(1, int(ev.duration_beats * tpb))
        velocity = max(1, min(127, int(ev.velocity * midi_velocity_scale(
            recipe, ev.role, finish_cfg))))

        if ev.role.startswith("drums.") or ev.drum_kind is not None:
            if drum_track is None:
                continue
            kind = ev.drum_kind or ev.role.split(".", 1)[1]
            note = DRUM_NOTES.get(kind, 36)
            tid = id(drum_track)
            evs = track_events.setdefault(tid, [])
            evs.append((on_tick, mido.Message(
                "note_on", channel=9, note=note, velocity=velocity, time=0)))
            evs.append((off_tick, mido.Message(
                "note_off", channel=9, note=note, velocity=0, time=0)))
        else:
            spec = role_tracks.get(ev.role)
            if spec is None or ev.pitch is None:
                continue
            tr, ch = spec
            note = max(0, min(127, int(ev.pitch)))
            tid = id(tr)
            evs = track_events.setdefault(tid, [])
            # Pedal: when a piano-family role hits a beat that's a bar
            # boundary (likely a chord change), release+repress the pedal.
            if ev.role in pedal_roles:
                # Detect bar boundary as start_beat being an integer
                # multiple of 4 beats. A short pedal-up just before, then
                # pedal-down at the new chord.
                bar_boundary = abs(ev.start_beat - round(ev.start_beat / 4.0) * 4.0) < 1e-3
                last = pedal_state.get(tid, -1)
                if bar_boundary and last != on_tick:
                    # release pedal 1 tick before the new chord, press at the chord
                    if on_tick > 0:
                        evs.append((max(0, on_tick - 1), mido.Message(
                            "control_change", channel=ch, control=64, value=0, time=0)))
                    evs.append((on_tick, mido.Message(
                        "control_change", channel=ch, control=64, value=127, time=0)))
                    pedal_state[tid] = on_tick
                elif last < 0:
                    # First note: just press pedal
                    evs.append((on_tick, mido.Message(
                        "control_change", channel=ch, control=64, value=127, time=0)))
                    pedal_state[tid] = on_tick
            evs.append((on_tick, mido.Message(
                "note_on", channel=ch, note=note, velocity=velocity, time=0)))
            evs.append((off_tick, mido.Message(
                "note_off", channel=ch, note=note, velocity=0, time=0)))
            # Glide tail: emit a pitch-bend ramp over the last 0.1 beats
            # toward the next note's pitch. MIDI pitch bend default range
            # is ±2 semitones (mido's pitch is in [-8192, +8191] where 0 =
            # no bend, +8191 ≈ +2 semis, -8192 = -2 semis). Bends of more
            # than ±2 semis won't fully reach without a CC101/100/6
            # bend-range setup — that's the synth's call. Bend resets to 0
            # one tick after note_off so the next note starts at exact pitch.
            if id(ev) in next_pitch_by_id:
                target_pitch = next_pitch_by_id[id(ev)]
                semitones = max(-2.0, min(2.0, float(target_pitch - ev.pitch)))
                target_bend = max(-8192, min(8191,
                                             int(semitones * 8192 / 2.0)))
                # Glide spans 0.1 beats (= 0.1 * tpb ticks). 8 steps for a
                # smooth ramp without flooding the MIDI stream.
                glide_ticks = max(8, int(0.1 * tpb))
                n_steps = 8
                step = max(1, glide_ticks // n_steps)
                for k in range(1, n_steps + 1):
                    t_tick = max(0, off_tick - glide_ticks + k * step)
                    bend = int(target_bend * k / n_steps)
                    evs.append((t_tick, mido.Message(
                        "pitchwheel", channel=ch, pitch=bend, time=0)))
                evs.append((off_tick + 1, mido.Message(
                    "pitchwheel", channel=ch, pitch=0, time=0)))

    # Convert abs_tick → delta-time per track
    track_lookup: dict[int, "mido.MidiTrack"] = {}
    for role, (tr, _) in role_tracks.items():
        track_lookup[id(tr)] = tr
    if drum_track is not None:
        track_lookup[id(drum_track)] = drum_track

    for tid, evs in track_events.items():
        tr = track_lookup.get(tid)
        if tr is None:
            continue
        evs.sort(key=lambda e: e[0])
        last_tick = 0
        for abs_tick, msg in evs:
            msg.time = max(0, abs_tick - last_tick)
            tr.append(msg)
            last_tick = abs_tick

    buf = io.BytesIO()
    midi.save(file=buf)
    return buf.getvalue()
