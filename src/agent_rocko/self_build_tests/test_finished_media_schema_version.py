import hashlib
import json
import unittest
from dataclasses import FrozenInstanceError

from agent_rocko.finished_media_contracts import (
    FinishedMediaPlan,
    compile_finished_media_arguments,
)


def payload(version=1):
    return {
        "schema_version": version,
        "mode": "audio_finish",
        "input_artifact_id": "sha256:" + "a" * 64,
        "secondary_audio_artifact_id": None,
        "trim": {},
        "audio": {},
        "video": {},
        "output": {
            "container": "wav",
            "audio_codec": "pcm_s16le",
            "video_codec": None,
            "sample_rate_hz": None,
            "channels": None,
            "pixel_format": None,
        },
        "execution": {
            "threads": 1,
            "timeout_seconds": 3600,
            "overwrite_audio_duration_policy": "shortest",
        },
    }


def direct(value):
    return FinishedMediaPlan(**value)


class FinishedMediaSchemaVersionTests(unittest.TestCase):
    def test_from_dict_rejects_boolean_versions(self):
        for version in (True, False):
            with self.subTest(version=version):
                with self.assertRaisesRegex(ValueError, "schema_version"):
                    FinishedMediaPlan.from_dict(payload(version))

    def test_direct_construction_rejects_boolean_versions(self):
        for version in (True, False):
            with self.subTest(version=version):
                with self.assertRaisesRegex(ValueError, "schema_version"):
                    direct(payload(version))

    def test_unsupported_versions_remain_rejected(self):
        for constructor in (FinishedMediaPlan.from_dict, direct):
            for version in (0, 2, -1, 1.5, "1", None):
                with self.subTest(constructor=constructor, version=version):
                    with self.assertRaisesRegex(ValueError, "schema_version.*unsupported"):
                        constructor(payload(version))

    def test_numeric_one_preserves_json_hash_and_round_trip(self):
        for constructor in (FinishedMediaPlan.from_dict, direct):
            for version in (1, 1.0):
                with self.subTest(constructor=constructor, version=version):
                    value = payload(version)
                    plan = constructor(value)
                    expected_json = json.dumps(
                        value, ensure_ascii=False, allow_nan=False,
                        sort_keys=True, separators=(",", ":"),
                    ).encode("utf-8")
                    self.assertIs(type(plan.schema_version), type(version))
                    self.assertEqual(plan.as_dict(), value)
                    self.assertEqual(plan.to_json(), expected_json)
                    self.assertEqual(plan.plan_sha256, hashlib.sha256(expected_json).hexdigest())
                    restored = FinishedMediaPlan.from_dict(json.loads(plan.to_json()))
                    self.assertEqual(restored.to_json(), expected_json)

    def test_numeric_versions_compile_identically(self):
        arguments = {
            "ffmpeg_executable": "ffmpeg",
            "input_path": "input.wav",
            "output_path": "output.wav",
            "input_duration_seconds": 10.0,
            "input_has_audio": True,
            "input_has_video": False,
        }
        expected = compile_finished_media_arguments(
            FinishedMediaPlan.from_dict(payload(1)), **arguments
        )
        self.assertIsInstance(expected, tuple)
        self.assertEqual(expected[0], "ffmpeg")
        self.assertIn("pcm_s16le", expected)
        for constructor in (FinishedMediaPlan.from_dict, direct):
            for version in (1, 1.0):
                with self.subTest(constructor=constructor, version=version):
                    self.assertEqual(
                        compile_finished_media_arguments(constructor(payload(version)), **arguments),
                        expected,
                    )

    def test_numeric_bounds_remain_enforced(self):
        cases = (
            ("trim", "start_seconds", -1),
            ("trim", "duration_seconds", 0),
            ("trim", "duration_seconds", 604801),
            ("audio", "gain_db", 31),
            ("execution", "threads", 0),
            ("execution", "threads", 33),
            ("execution", "threads", True),
        )
        for constructor in (FinishedMediaPlan.from_dict, direct):
            for group, field, invalid in cases:
                with self.subTest(constructor=constructor, group=group, field=field, value=invalid):
                    value = payload()
                    value[group][field] = invalid
                    with self.assertRaises((ValueError, TypeError)):
                        constructor(value)

    def test_plan_remains_immutable_and_detached(self):
        for constructor in (FinishedMediaPlan.from_dict, direct):
            with self.subTest(constructor=constructor):
                value = payload()
                value["audio"]["gain_db"] = 0
                plan = constructor(value)
                original_json = plan.to_json()
                value["audio"]["gain_db"] = 10
                self.assertEqual(plan.to_json(), original_json)
                with self.assertRaises(FrozenInstanceError):
                    plan.schema_version = 2
                with self.assertRaises(TypeError):
                    plan.audio["gain_db"] = 10
                exported = plan.as_dict()
                exported["audio"]["gain_db"] = 20
                self.assertEqual(plan.to_json(), original_json)


if __name__ == "__main__":
    unittest.main()
