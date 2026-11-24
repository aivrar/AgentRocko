import unittest

from agent_rocko.vme_subtitles import (
    VmeSubtitleError,
    normalize_subtitle_cues,
    normalize_subtitle_offset,
    normalize_subtitle_style,
    parse_srt_subtitles,
)


class SubtitleOverflowTests(unittest.TestCase):
    def assert_validation(self, callback, expected):
        try:
            callback()
        except Exception as exc:
            self.assertIsInstance(exc, VmeSubtitleError)
            self.assertEqual(str(exc), expected)
        else:
            self.fail('Expected VmeSubtitleError')

    def test_cue_integer_overflow(self):
        for field in ('start', 'end'):
            for value in (10**400, -(10**400)):
                with self.subTest(field=field, sign=value > 0):
                    cue = {'start': 0, 'end': 2, 'text': 'Bounded cue'}
                    cue[field] = value
                    self.assert_validation(
                        lambda: normalize_subtitle_cues([cue]),
                        f'cues[0].{field} must be a finite number',
                    )

    def test_style_integer_overflow(self):
        messages = {
            'font_size': 'text_style.font_size must be an integer from 12 to 240',
            'stroke_width': 'text_style.stroke_width must be an integer from 1 to 16',
            'box_opacity': 'text_style.box_opacity must be a finite number',
        }
        for field, message in messages.items():
            for value in (10**400, -(10**400)):
                with self.subTest(field=field, sign=value > 0):
                    self.assert_validation(
                        lambda: normalize_subtitle_style({field: value}), message
                    )

    def test_offset_integer_overflow(self):
        for value in (10**400, -(10**400)):
            with self.subTest(sign=value > 0):
                self.assert_validation(
                    lambda: normalize_subtitle_offset(value),
                    'start_offset_seconds must be a finite number',
                )

    def test_invalid_numeric_values(self):
        invalid = (True, False, None, '1', [], {}, float('nan'), float('inf'), -float('inf'))
        for value in invalid:
            for field in ('start', 'end'):
                with self.subTest(field=field, value=value):
                    cue = {'start': 0, 'end': 2, 'text': 'Bounded cue'}
                    cue[field] = value
                    self.assert_validation(
                        lambda: normalize_subtitle_cues([cue]),
                        f'cues[0].{field} must be a finite number',
                    )
            for field, message in (
                ('font_size', 'must be an integer from 12 to 240'),
                ('stroke_width', 'must be an integer from 1 to 16'),
                ('box_opacity', 'must be a finite number'),
            ):
                with self.subTest(field=field, value=value):
                    self.assert_validation(
                        lambda: normalize_subtitle_style({field: value}),
                        f'text_style.{field} {message}',
                    )
            with self.subTest(field='offset', value=value):
                self.assert_validation(
                    lambda: normalize_subtitle_offset(value),
                    'start_offset_seconds must be a finite number',
                )

    def test_finite_valid_values_and_boundaries(self):
        for start, end in ((0, 0.001), (1.25, 2.5), (86399, 86400)):
            with self.subTest(start=start, end=end):
                cue, = normalize_subtitle_cues([
                    {'start': start, 'end': end, 'text': '  Bounded\n cue  '}
                ])
                self.assertEqual((cue.start_seconds, cue.end_seconds, cue.text),
                                 (float(start), float(end), 'Bounded cue'))
                self.assertIsInstance(cue.start_seconds, float)
                self.assertEqual(cue.duration_seconds, end - start)
        for size, width, opacity in ((12, 1, 0), (240, 16, 1), (38, 2, 0.35)):
            style = normalize_subtitle_style({
                'font_size': size, 'stroke_width': width, 'box_opacity': opacity,
            })
            self.assertEqual((style['font_size'], style['stroke_width'], style['box_opacity']),
                             (size, width, float(opacity)))
            self.assertIsInstance(style['box_opacity'], float)
        self.assertEqual(normalize_subtitle_style()['font_size'], 38)
        for offset in (-86400, 0, 0.5, 86400):
            self.assertEqual(normalize_subtitle_offset(offset), float(offset))

    def test_time_limits_and_minimum_duration(self):
        for start, end, message in (
            (-1, 2, 'start is outside the 24-hour timeline'),
            (86401, 86402, 'start is outside the 24-hour timeline'),
            (0, 0, 'end is outside the 24-hour timeline'),
            (0, -1, 'end is outside the 24-hour timeline'),
            (0, 86401, 'end is outside the 24-hour timeline'),
            (0, 0.0005, 'end must be at least 1 ms after start'),
            (2, 1, 'end must be at least 1 ms after start'),
        ):
            with self.subTest(start=start, end=end):
                self.assert_validation(
                    lambda: normalize_subtitle_cues([
                        {'start': start, 'end': end, 'text': 'Bounded cue'}
                    ]), 'cues[0].' + message,
                )
        for offset in (-86401, 86401):
            self.assert_validation(
                lambda: normalize_subtitle_offset(offset),
                'start_offset_seconds is outside the 24-hour timeline',
            )

    def test_style_limits_and_integer_requirements(self):
        for field, values, message in (
            ('font_size', (11, 241, 38.0), 'must be an integer from 12 to 240'),
            ('stroke_width', (0, 17, 2.0), 'must be an integer from 1 to 16'),
            ('box_opacity', (-0.01, 1.01), 'must be between 0 and 1'),
        ):
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assert_validation(
                        lambda: normalize_subtitle_style({field: value}),
                        f'text_style.{field} {message}',
                    )

    def test_srt_parsing_preserved(self):
        cues = parse_srt_subtitles(
            '\ufeff1\r\n00:00:01,250 --> 00:00:02,500\r\nBounded\r\ncue\r\n'
            '\r\n2\r\n00:00:03.000 --> 00:00:04.000\r\nSecond cue\r\n'
        )
        self.assertEqual(
            [(cue.start_seconds, cue.end_seconds, cue.text) for cue in cues],
            [(1.25, 2.5, 'Bounded cue'), (3.0, 4.0, 'Second cue')],
        )
        self.assert_validation(
            lambda: parse_srt_subtitles('1\n00:60:00,000 --> 00:60:01,000\nCue'),
            'srt cue 1 has an invalid timestamp',
        )
        self.assert_validation(
            lambda: parse_srt_subtitles('1\n24:00:00,000 --> 24:00:01,000\nCue'),
            'srt cue 1.end is outside the 24-hour timeline',
        )


if __name__ == '__main__':
    unittest.main()
