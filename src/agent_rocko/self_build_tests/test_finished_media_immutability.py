import hashlib
import json
import unittest

from agent_rocko.finished_media_contracts import (
    FinishedMediaPlan,
    compile_finished_media_arguments,
)


def plan_input():
    return {
        "schema_version": 1,
        "mode": "audio_finish",
        "input_artifact_id": "sha256:" + "a" * 64,
        "secondary_audio_artifact_id": None,
        "trim": {},
        "audio": {
            "compressor": {
                "threshold_db": -18,
                "ratio": 4,
                "attack_ms": 10,
                "release_ms": 100,
                "makeup_db": 2,
            },
            "equalizer": [
                {"frequency_hz": 1000, "width_q": 1, "gain_db": 3},
                {"frequency_hz": 4000, "width_q": 2, "gain_db": -2},
            ],
        },
        "video": {},
        "output": {"container": "flac", "audio_codec": "flac"},
        "execution": {},
    }


def compile_plan(plan):
    return compile_finished_media_arguments(
        plan,
        ffmpeg_executable="ffmpeg",
        input_path="input.wav",
        output_path="output.flac",
        input_duration_seconds=30,
        input_has_audio=True,
        input_has_video=False,
    )


class FinishedMediaImmutabilityTests(unittest.TestCase):
    def setUp(self):
        self.source = plan_input()
        self.plan = FinishedMediaPlan.from_dict(self.source)
        self.wire = self.plan.to_json()
        self.digest = self.plan.plan_sha256
        self.args = compile_plan(self.plan)

    def assert_unchanged(self):
        self.assertEqual(self.plan.to_json(), self.wire)
        self.assertEqual(self.plan.plan_sha256, self.digest)
        self.assertEqual(compile_plan(self.plan), self.args)

    def test_compressor_mutation_is_rejected(self):
        with self.assertRaises(TypeError):
            self.plan.audio["compressor"]["ratio"] = 1000000
        self.assertEqual(self.plan.audio["compressor"]["ratio"], 4.0)
        self.assert_unchanged()

    def test_equalizer_band_mutation_is_rejected(self):
        for band in self.plan.audio["equalizer"]:
            with self.assertRaises(TypeError):
                band["gain_db"] = 1000000
        self.assertEqual(
            [band["gain_db"] for band in self.plan.audio["equalizer"]],
            [3.0, -2.0],
        )
        self.assert_unchanged()

    def test_equalizer_sequence_mutation_is_rejected(self):
        bands = self.plan.audio["equalizer"]
        with self.assertRaises(AttributeError):
            bands.append({"frequency_hz": 1000, "width_q": 1, "gain_db": 1000000})
        with self.assertRaises(TypeError):
            bands[0] = {}
        with self.assertRaises(TypeError):
            self.plan.audio["equalizer"] += ({},)
        self.assertEqual(len(bands), 2)
        self.assert_unchanged()

    def test_original_input_remains_mutable_and_independent(self):
        self.assertEqual(self.source, plan_input())
        self.source["audio"]["compressor"]["ratio"] = 1000000
        self.source["audio"]["equalizer"][0]["gain_db"] = 1000000
        self.source["audio"]["equalizer"].append({})
        self.source["output"]["container"] = "wav"
        self.assert_unchanged()

    def test_as_dict_returns_independent_json_containers(self):
        exported = self.plan.as_dict()
        other = self.plan.as_dict()

        def assert_json(value):
            if type(value) is dict:
                for key, item in value.items():
                    self.assertIs(type(key), str)
                    assert_json(item)
            elif type(value) is list:
                for item in value:
                    assert_json(item)
            else:
                self.assertIn(type(value), (str, int, float, bool, type(None)))

        assert_json(exported)
        exported["audio"]["compressor"]["ratio"] = 1000000
        exported["audio"]["equalizer"][0]["gain_db"] = 1000000
        exported["audio"]["equalizer"].append({})
        for field in ("trim", "video", "output", "execution"):
            exported[field].clear()
            exported[field]["changed"] = True
        self.assertEqual(other, json.loads(self.wire))
        self.assert_unchanged()

    def test_json_round_trip_and_hash_stability(self):
        expected = plan_input()
        expected["audio"]["compressor"] = {
            key: float(value) for key, value in expected["audio"]["compressor"].items()
        }
        expected["audio"]["equalizer"] = [
            {key: float(value) for key, value in band.items()}
            for band in expected["audio"]["equalizer"]
        ]
        expected["output"].update(
            video_codec=None, sample_rate_hz=None, channels=None, pixel_format=None
        )
        expected["execution"] = {
            "threads": 1,
            "timeout_seconds": 3600,
            "overwrite_audio_duration_policy": "shortest",
        }
        expected_wire = json.dumps(
            expected, ensure_ascii=False, allow_nan=False,
            sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        self.assertEqual(self.wire, expected_wire)
        self.assertEqual(self.digest, hashlib.sha256(expected_wire).hexdigest())
        restored = FinishedMediaPlan.from_dict(json.loads(self.wire))
        self.assertEqual(restored.to_json(), self.wire)
        self.assertEqual(restored.plan_sha256, self.digest)
        self.assertEqual(compile_plan(restored), self.args)
        with self.assertRaises(TypeError):
            restored.audio["compressor"]["ratio"] = 1000000

    def test_valid_compiler_output_is_unchanged(self):
        self.assertEqual(self.args, (
            "ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
            "-i", "input.wav", "-map", "0:a:0", "-vn", "-af",
            "acompressor=threshold=-18dB:ratio=4:attack=10:release=100:makeup=2dB,"
            "equalizer=f=1000:width_type=q:width=1:g=3,"
            "equalizer=f=4000:width_type=q:width=2:g=-2",
            "-c:a", "flac", "-threads", "1", "-map_metadata", "-1",
            "-max_muxing_queue_size", "1024", "output.flac",
        ))


if __name__ == "__main__":
    unittest.main()
