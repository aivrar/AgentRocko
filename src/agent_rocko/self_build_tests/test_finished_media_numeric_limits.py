"""Public media-plan numeric validation regressions."""

import json
import unittest

from agent_rocko.finished_media_contracts import (
    FINISHED_MEDIA_PLAN_SCHEMA_VERSION,
    FinishedMediaPlan,
)


def plan_data(audio=None, trim=None):
    return {
        "schema_version": FINISHED_MEDIA_PLAN_SCHEMA_VERSION,
        "mode": "audio_finish",
        "input_artifact_id": "sha256:" + "a" * 64,
        "secondary_audio_artifact_id": None,
        "trim": {} if trim is None else trim,
        "audio": {} if audio is None else audio,
        "video": {},
        "output": {"container": "wav", "audio_codec": "pcm_s16le"},
        "execution": {},
    }


def audio_cases(value):
    return (
        ("audio.gain_db", {"gain_db": value}),
        ("gain_db", {"equalizer": [
            {"frequency_hz": 1000, "width_q": 1, "gain_db": value}
        ]}),
    )


class FinishedMediaNumericLimitsTests(unittest.TestCase):
    def test_huge_integers_raise_field_specific_value_error(self):
        for sign in (1, -1):
            for field, audio in audio_cases(sign * 10**1000):
                with self.subTest(sign=sign, field=field):
                    with self.assertRaises(ValueError) as caught:
                        FinishedMediaPlan.from_dict(plan_data(audio))
                    self.assertEqual(
                        str(caught.exception),
                        f"{field} is outside its allowed range",
                    )

    def test_bool_and_non_numbers_keep_type_error(self):
        for value in (True, False, "1", None, [], {}):
            for field, audio in audio_cases(value):
                with self.subTest(value=value, field=field):
                    with self.assertRaises(TypeError) as caught:
                        FinishedMediaPlan.from_dict(plan_data(audio))
                    self.assertEqual(str(caught.exception), f"{field} must be numeric")

    def test_nonfinite_numbers_keep_finite_error(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            for field, audio in audio_cases(value):
                with self.subTest(value=value, field=field):
                    with self.assertRaises(ValueError) as caught:
                        FinishedMediaPlan.from_dict(plan_data(audio))
                    self.assertEqual(str(caught.exception), f"{field} must be finite")

    def test_finite_out_of_range_values(self):
        for value in (-61, 31, -61.5, 31.5):
            for field, audio in audio_cases(value):
                with self.subTest(value=value, field=field):
                    with self.assertRaises(ValueError) as caught:
                        FinishedMediaPlan.from_dict(plan_data(audio))
                    self.assertEqual(
                        str(caught.exception),
                        f"{field} is outside its allowed range",
                    )

    def test_inclusive_boundaries_normalize_and_round_trip(self):
        for gain in (-60, 30, -60.0, 30.0, 1.25):
            for nested_gain in (-24, 24):
                with self.subTest(gain=gain, nested_gain=nested_gain):
                    plan = FinishedMediaPlan.from_dict(plan_data({
                        "gain_db": gain,
                        "equalizer": [{
                            "frequency_hz": 1000,
                            "width_q": 1,
                            "gain_db": nested_gain,
                        }],
                    }, {"start_seconds": 0, "duration_seconds": 604800}))
                    self.assertIs(type(plan.audio["gain_db"]), float)
                    self.assertEqual(plan.audio["gain_db"], float(gain))
                    band = plan.audio["equalizer"][0]
                    self.assertIs(type(band["gain_db"]), float)
                    self.assertEqual(band["gain_db"], float(nested_gain))
                    self.assertIs(type(plan.trim["start_seconds"]), float)
                    self.assertEqual(plan.trim["duration_seconds"], 604800.0)
                    restored = FinishedMediaPlan.from_dict(json.loads(plan.to_json()))
                    self.assertEqual(restored.as_dict(), plan.as_dict())
                    self.assertEqual(restored.to_json(), plan.to_json())

    def test_exclusive_lower_and_inclusive_upper_bounds(self):
        for duration in (0, 0.0, -1, 604801):
            with self.subTest(duration=duration):
                with self.assertRaisesRegex(ValueError, r"^trim\.duration_seconds is outside its allowed range$"):
                    FinishedMediaPlan.from_dict(plan_data(trim={"duration_seconds": duration}))
        for duration in (0.001, 604800):
            with self.subTest(duration=duration):
                plan = FinishedMediaPlan.from_dict(plan_data(trim={"duration_seconds": duration}))
                self.assertEqual(plan.trim["duration_seconds"], float(duration))
        for fade in (0, 0.0, -1, 601):
            with self.subTest(fade=fade):
                with self.assertRaisesRegex(ValueError, r"^audio\.fade_in_seconds is outside its allowed range$"):
                    FinishedMediaPlan.from_dict(plan_data({"fade_in_seconds": fade}))
        for fade in (0.001, 600):
            plan = FinishedMediaPlan.from_dict(plan_data({"fade_in_seconds": fade}))
            self.assertEqual(plan.audio["fade_in_seconds"], float(fade))

    def test_nested_settings_remain_immutable_and_detached(self):
        source = plan_data({
            "equalizer": [{"frequency_hz": 1000, "width_q": 1, "gain_db": 0}],
            "compressor": {
                "threshold_db": -20, "ratio": 2, "attack_ms": 10,
                "release_ms": 100, "makeup_db": 0,
            },
        })
        plan = FinishedMediaPlan.from_dict(source)
        before = plan.to_json()
        source["audio"]["equalizer"][0]["gain_db"] = 12
        source["audio"]["compressor"]["ratio"] = 3
        exported = plan.as_dict()
        exported["audio"]["equalizer"][0]["gain_db"] = -12
        exported["audio"]["compressor"]["ratio"] = 4
        self.assertEqual(plan.to_json(), before)
        self.assertIsInstance(plan.audio["equalizer"], tuple)
        with self.assertRaises(TypeError):
            plan.audio["equalizer"][0]["gain_db"] = 1
        with self.assertRaises(TypeError):
            plan.audio["compressor"]["ratio"] = 5
        with self.assertRaises(TypeError):
            plan.audio["gain_db"] = 1


if __name__ == "__main__":
    unittest.main()
