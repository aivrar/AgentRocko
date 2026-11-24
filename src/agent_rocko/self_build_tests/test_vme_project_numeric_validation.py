import copy
import unittest
from tempfile import TemporaryDirectory

from agent_rocko.vme_project_store import (
    AgentRockoVmeProjectStore,
    VmeProjectConflictError,
)


class ProjectNumericValidationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = AgentRockoVmeProjectStore(temporary.name)
        self.initial = self.store.load_current()

    def project_with_timeline(self):
        project = copy.deepcopy(self.initial['project'])
        project['timeline'].update({
            'tracks': [{'track': 0, 'type': 'text'}],
            'clips': [{
                'id': 'text-1', 'type': 'text', 'track': 0,
                'timeline_start': 0, 'in_time': 0, 'out_time': 2,
                'duration': 2, 'text': 'Numeric validation',
            }],
            'transitions': [{'duration': 1}],
            'transition_pairs': [{'duration': 1}],
        })
        return project

    def assert_rejected(self, project, message):
        before = self.store.load_current()
        caught = None
        try:
            self.store.save_current(
                project, expected_change_token=before['change_token']
            )
        except Exception as exc:
            caught = exc
        after = self.store.load_current()
        self.assertEqual(after['project'], before['project'])
        self.assertEqual(after['change_token'], before['change_token'])
        # Turn a leaked OverflowError into a baseline assertion failure,
        # rather than an execution error that cannot prove the regression.
        self.assertIs(type(caught), ValueError, repr(caught))
        self.assertEqual(str(caught), message)

    def test_huge_positive_output_fps_public_save(self):
        project = copy.deepcopy(self.initial['project'])
        project['output']['fps'] = 10 ** 400
        self.assert_rejected(
            project, 'project output.fps is outside its allowed range'
        )

    def test_huge_negative_output_fps_public_save(self):
        project = copy.deepcopy(self.initial['project'])
        project['output']['fps'] = -(10 ** 400)
        self.assert_rejected(
            project, 'project output.fps is outside its allowed range'
        )

    def test_huge_signed_clip_numbers(self):
        for field in ('timeline_start', 'in_time', 'out_time', 'duration'):
            for sign in (1, -1):
                with self.subTest(field=field, sign=sign):
                    project = self.project_with_timeline()
                    project['timeline']['clips'][0][field] = sign * 10 ** 400
                    self.assert_rejected(
                        project,
                        f'timeline.clips[0].{field} is outside its allowed range',
                    )

    def test_huge_signed_transition_numbers(self):
        for collection in ('transitions', 'transition_pairs'):
            for sign in (1, -1):
                with self.subTest(collection=collection, sign=sign):
                    project = self.project_with_timeline()
                    project['timeline'][collection][0]['duration'] = sign * 10 ** 400
                    self.assert_rejected(
                        project,
                        f'timeline.{collection}[0].duration is outside its allowed range',
                    )

    def test_nonfinite_values_preserve_bounded_json_rejection(self):
        for value in (float('inf'), float('-inf'), float('nan')):
            for location in ('output', 'clip', 'transition'):
                with self.subTest(value=value, location=location):
                    project = self.project_with_timeline()
                    if location == 'output':
                        project['output']['fps'] = value
                    elif location == 'clip':
                        project['timeline']['clips'][0]['duration'] = value
                    else:
                        project['timeline']['transitions'][0]['duration'] = value
                    self.assert_rejected(
                        project, 'project must contain bounded JSON values'
                    )

    def test_existing_type_and_range_rejections(self):
        cases = (
            (True, 'must be a number'),
            (False, 'must be a number'),
            ('30', 'must be a number'),
            (None, 'must be a number'),
            ([], 'must be a number'),
            (0, 'is outside its allowed range'),
            (-1, 'is outside its allowed range'),
            (0.099, 'is outside its allowed range'),
            (240.001, 'is outside its allowed range'),
        )
        for value, suffix in cases:
            with self.subTest(value=value):
                project = copy.deepcopy(self.initial['project'])
                project['output']['fps'] = value
                self.assert_rejected(project, f'project output.fps {suffix}')
        for field, value, suffix in (
            ('timeline_start', -1, 'is outside its allowed range'),
            ('in_time', True, 'must be a number'),
            ('duration', 0, 'is outside its allowed range'),
            ('out_time', 0, 'must exceed in_time'),
        ):
            with self.subTest(field=field, value=value):
                project = self.project_with_timeline()
                project['timeline']['clips'][0][field] = value
                self.assert_rejected(project, f'timeline.clips[0].{field} {suffix}')

    def test_valid_finite_values_round_trip(self):
        for fps in (0.1, 24, 29.97, 240):
            with self.subTest(fps=fps):
                before = self.store.load_current()
                project = self.project_with_timeline()
                project['output']['fps'] = fps
                saved = self.store.save_current(
                    project, expected_change_token=before['change_token']
                )
                loaded = self.store.load_current()
                self.assertEqual(loaded['project'], saved['project'])
                self.assertEqual(loaded['change_token'], saved['change_token'])
                self.assertEqual(loaded['project']['output']['fps'], fps)
                self.assertEqual(loaded['project']['timeline'], project['timeline'])
        project = self.project_with_timeline()
        project['timeline']['clips'][0]['out_time'] = None
        before = self.store.load_current()
        saved = self.store.save_current(
            project, expected_change_token=before['change_token']
        )
        self.assertIsNone(saved['project']['timeline']['clips'][0]['out_time'])
        self.assertEqual(self.store.load_current()['project'], saved['project'])

    def test_stale_token_conflict_preserves_saved_project(self):
        original = self.store.load_current()
        project = copy.deepcopy(original['project'])
        project['output']['fps'] = 31.25
        saved = self.store.save_current(
            project, expected_change_token=original['change_token']
        )
        self.assertNotEqual(saved['change_token'], original['change_token'])
        for fps in (48, 10 ** 400):
            with self.subTest(fps=fps):
                stale = copy.deepcopy(original['project'])
                stale['output']['fps'] = fps
                with self.assertRaises(VmeProjectConflictError):
                    self.store.save_current(
                        stale, expected_change_token=original['change_token']
                    )
                loaded = self.store.load_current()
                self.assertEqual(loaded['project'], saved['project'])
                self.assertEqual(loaded['change_token'], saved['change_token'])
