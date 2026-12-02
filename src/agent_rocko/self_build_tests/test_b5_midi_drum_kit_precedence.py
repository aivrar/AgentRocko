"""Check drum-kit program changes emitted by the MIDI renderer."""
import importlib
from importlib.machinery import PathFinder
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class DrumKitPrograms(unittest.TestCase):
    def test_drum_programs(self):
        # Load the real engine without running audiogen's synth imports.
        package = ModuleType("audiogen")
        package.__path__ = PathFinder.find_spec("audiogen").submodule_search_locations
        composer = ModuleType("audiogen.compose")
        composer.compose_events = None
        midi_file = SimpleNamespace(tracks=[], save=Mock())
        fake_mido = ModuleType("mido")
        fake_mido.MidiFile = Mock(return_value=midi_file)
        fake_mido.MidiTrack = list
        fake_mido.Message = fake_mido.MetaMessage = (
            lambda kind, **fields: SimpleNamespace(type=kind, **fields)
        )
        event = SimpleNamespace(role="drums.kick", drum_kind="kick", pitch=None,
                                start_beat=0, duration_beats=1, velocity=90)
        cases = [
            ("brush", {}, [40]),
            ("brush", {"drums": 0}, [40]),
            ("orchestra", {}, [48]),
            ("orchestra", {"drums": 0}, [48]),
            (None, {"drums": {"kit": "jazz"}}, [32]),
            ("", {"drums": {"kit": "jazz"}}, [32]),
            ("tr808", {"drums": {"kit": "jazz"}}, [25]),
            (None, {}, []),
            (None, {"drums": {"kit": ""}}, []),
            ("unknown", {}, [0]),
        ]
        modules = {"audiogen": package, "audiogen.compose": composer, "mido": fake_mido}
        with patch.dict(sys.modules, modules):
            engine = importlib.import_module("audiogen.midi.engine")
            with patch.object(engine, "compose_events", return_value=(None, None, [event], 120, None)):
                for kit, voices, expected in cases:
                    with self.subTest(kit=kit, voices=voices):
                        midi_file.tracks.clear()
                        recipe = SimpleNamespace(drum_kit_name=kit, voices=voices)
                        engine.render_recipe_midi(recipe, 1, 0, "major", 120, 0)
                        programs = [msg.program for track in midi_file.tracks for msg in track
                                    if msg.type == "program_change" and msg.channel == 9]
                        self.assertEqual(programs, expected)
