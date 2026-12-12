from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys
import unittest
import uuid

import pytest

from agent_rocko import self_build_baseline_checks, self_build_regression_checks
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.implementation_graph import ImplementationGraphIndex
from agent_rocko.production_self_build import ProductionSelfBuildAuthority, _hash
from agent_rocko.self_build_workspace import (
    SelfBuildAssessmentRefused, assess_capability_gap, publish_self_build_reconciliation,
)


@pytest.fixture
def authority(tmp_path):
    source = tmp_path / 'source'
    for relative in ('src/agent_rocko', 'config', 'contracts', 'engines', 'packaging', 'native/windows_guardian/src'):
        (source / relative).mkdir(parents=True)
    for relative in ('pyproject.toml', 'native/windows_guardian/Cargo.toml', 'native/windows_guardian/Cargo.lock',
                     'native/windows_guardian/build.rs', 'native/windows_guardian/resources/startup.rc',
                     'src/agent_rocko/self_build_static_qualification.py',
                     'packaging/linux/requirements/qualified-core-cp314.lock',
                     'packaging/linux/requirements/qualified-foundation-cp314.lock'):
        path = source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# fixture\n')
    state = tmp_path / 'state'
    graph = ImplementationGraphIndex(source, state / 'implementation.sqlite3')
    publish_fixture_revision(graph)
    result = ProductionSelfBuildAuthority(
        source_root=source, state_root=state, build_id='build-fixture',
        event_store=HarnessEventStore(state / 'events.sqlite3'),
        artifact_store=ImmutableHarnessArtifactStore(state / 'artifacts'),
        event_session=SessionIdentity(1, 'agent_rocko', 'build-fixture', 'instance', 'session'),
        resource_broker=None, qualification_resources=None, operation_log=OperationDebugLog(state / 'logs'),
        implementation_graph=graph)
    return result, record_fixture_gap(result)


def publish_fixture_revision(graph, revision='build-fixture'):
    refresh = graph.refresh(revision=revision)
    publish_self_build_reconciliation(
        graph, generation=refresh.generation, source_revision=revision, capability_ids=(),
        index_state=lambda generation: (
            f'current for revision {revision}' if generation == refresh.generation else 'behind.'
        ),
    )


def record_fixture_gap(owner):
    assessment = assess_capability_gap(
        owner.implementation_graph, assessment_id='regression-assessment',
        requested_capability_id='harness.regression-fixture', requirement_ids=('fixture-works',),
        evidence_sha256=(), assessed_at_ns=1,
    )
    assert assessment.gap_present
    owner.record_assessment(assessment.as_dict(), assessment_sha256=assessment.sha256())
    return assessment.sha256()


def change(path, content='VALUE = 1\n'):
    return {'path': path, 'action': 'add', 'after_content': content,
            'expected_after_sha256': hashlib.sha256(content.encode()).hexdigest()}


def propose(authority, changes):
    owner, digest = authority
    return owner.propose(operation_id='operation-fixture', proposer_capsule_id='rocko',
                         gap_assessment_sha256=digest, changes=changes, proposed_at_ns=1)


def test_unknown_schema_and_gate_reject_malformed_receipts_while_legacy_loads(authority):
    from jsonschema import Draft202012Validator

    owner, digest = authority
    schema_path = Path(__file__).resolve().parents[2] / 'contracts/product/self-build.schema.json'
    schema = json.loads(schema_path.read_bytes())
    schema['$ref'] = '#/$defs/gap_assessment'
    validator = Draft202012Validator(schema)
    current = owner.assessment(digest)
    legacy = {key: value for key, value in current.items()
              if key not in {'source_revision', 'unknown_reason', 'guidance', 'requirements_verified'}}
    legacy_digest = _hash(legacy)
    validator.validate(legacy)
    owner.record_assessment(legacy, assessment_sha256=legacy_digest)
    assert owner.assessment(legacy_digest) == legacy
    with pytest.raises(SelfBuildAssessmentRefused, match='predates source revision'):
        owner.require_current_gap(legacy_digest)

    unknown = {**current, 'observed_status': 'unknown', 'gap_present': False,
               'source_revision': None, 'unknown_reason': 'index_behind', 'guidance': 'Refresh first.'}
    validator.validate(unknown)
    for malformed in (
        {**unknown, 'gap_present': True},
        {**unknown, 'unknown_reason': None},
        {**unknown, 'guidance': ' '},
        {key: value for key, value in unknown.items() if key != 'unknown_reason'},
        {key: value for key, value in unknown.items() if key != 'guidance'},
        {key: value for key, value in unknown.items() if key != 'source_revision'},
    ):
        assert not validator.is_valid(malformed)
        malformed_digest = _hash(malformed)
        owner.record_assessment(malformed, assessment_sha256=malformed_digest)
        with pytest.raises(SelfBuildAssessmentRefused, match='invalid shape'):
            owner.require_current_gap(malformed_digest)


@pytest.mark.parametrize('state', ['new-revision', 'new-generation', 'not-reconciled'])
def test_old_assessment_is_refused_for_new_proposals_and_preparation(authority, state):
    owner, digest = authority
    changes = [
        change('src/agent_rocko/value.py'),
        change('src/agent_rocko/self_build_tests/test_value.py', 'def test_value():\n    assert True\n'),
    ]
    arguments = dict(operation_id='candidate-operation', proposer_capsule_id='rocko',
                     gap_assessment_sha256=digest, changes=changes)
    original = owner.propose(**arguments)
    graph = owner.implementation_graph
    if state == 'not-reconciled':
        graph.refresh()
    else:
        if state == 'new-revision':
            (owner.source_root / 'src/agent_rocko/existing.py').write_text('# revised code\n')
        publish_fixture_revision(graph, 'new-revision' if state == 'new-revision' else owner.build_id)

    with pytest.raises(SelfBuildAssessmentRefused, match='Refresh the implementation index'):
        owner.propose(**arguments)
    class NoAdmission:
        def admit(self, *args, **kwargs):
            pytest.fail('Stale preparation reached the resource broker')

    owner.resource_broker = NoAdmission()
    with pytest.raises(SelfBuildAssessmentRefused, match='Refresh the implementation index'):
        owner.prepare(
            original['proposal'], expected_request_sha256=original['request_sha256'],
            approval_id='exact-approval', approved_by='owner',
        )


def test_the_sealed_source_holds_every_file_the_updater_compares():
    # Source146, from P135M: an approved candidate without build.rs and resources/startup.rc could not install.
    # The updater's plan() compares these files with the installed ones, so each must be sealed into a candidate.
    import os
    from agent_rocko.production_self_build import _SOURCE_PATH_CANDIDATES
    from agent_rocko.self_build_workspace import _normalized_path
    root = Path(__file__).resolve().parents[2]
    skipped = {'target', 'build', '.git', '.pytest_cache', '__pycache__'}  # The updater's inventory skips these.
    compared = ['pyproject.toml', 'config/product/optional-components.json', 'config/product/shared-python-graph.json']
    for directory in ('packaging/linux', 'packaging/windows', 'native'):
        for folder, directories, files in os.walk(root / directory):
            directories[:] = sorted(name for name in directories if name not in skipped and not name.endswith('.egg-info'))
            relative = Path(folder).relative_to(root).as_posix()
            if relative in {'native/windows_host', 'native/bootstrap'} or relative.startswith(('native/windows_host/', 'native/bootstrap/')):
                directories[:] = []  # A candidate leaves standalone host/setup C sources out, and the updater keeps the installed copy.
                continue
            compared += [f'{relative}/{name}' for name in files if not name.endswith(('.pyc', '.pyo'))]
    assert 'native/windows_guardian/build.rs' in compared and 'native/windows_guardian/resources/startup.rc' in compared

    def sealed(name):
        try:
            _normalized_path(name, 'path')  # The workspace's own rules: excluded folders, names and secrets.
        except ValueError:
            return False
        return any(name == path or name.startswith(path + '/') for path in _SOURCE_PATH_CANDIDATES)
    assert [name for name in compared if not sealed(name)] == []


def test_missing_assessment_identifies_prerequisite_before_source_inspection(authority, monkeypatch):
    owner, _ = authority
    def forbidden():
        raise AssertionError('A missing assessment must fail before preparing any candidate')
    monkeypatch.setattr(owner.assembler, 'inspect_base', forbidden)
    with pytest.raises(ValueError, match=r'application.self_build.assess first.*assessment_sha256'):
        owner.propose(operation_id='missing', proposer_capsule_id='rocko',
                      gap_assessment_sha256='0' * 64, changes=[])


@pytest.mark.parametrize('regression', [None, 'src/agent_rocko/self_build_tests/__init__.py',
                                      'src/agent_rocko/self_build_tests/nested/test_hidden.py'])
def test_python_repair_rejects_missing_or_undiscoverable_regression(authority, regression):
    changes = [change('src/agent_rocko/new_feature.py')]
    if regression is not None:
        changes.append(change(regression))
    with pytest.raises(ValueError, match='executable test change'):
        propose(authority, changes)


def test_python_repair_carries_mandatory_host_behavior_gate(authority):
    result = propose(authority, [change('src/agent_rocko/new_feature.py'),
                               change('src/agent_rocko/self_build_tests/test_new_feature.py',
                                      'import unittest\nclass Regression(unittest.TestCase):\n'
                                      '    def test_value(self):\n'
                                      '        from agent_rocko.new_feature import VALUE\n'
                                      '        self.assertEqual(VALUE, 1)\n')])
    proposal = result['proposal']
    checks = proposal['arguments']['qualification_checks']
    behavior = next(check for check in checks if check['check_id'] == 'check-harness-behavior')
    assert set(behavior['depends_on_check_ids']) == {'check-product-contract', 'check-python-static'}
    tampered = dict(proposal['arguments'], qualification_checks=checks[:2])
    owner, digest = authority
    with pytest.raises(ValueError):
        owner._preparer(proposer_capsule_id='rocko', gap_assessment_sha256=digest).validate_plan_arguments(tampered)
    spec = owner.qualification_templates['template-harness-behavior']
    from agent_rocko.self_build_behavioral_qualification import QUALIFICATION_SECONDS
    assert spec.timeout_seconds == 270 > QUALIFICATION_SECONDS and spec.executable_id == 'python'
    assert Path(spec.arguments[0]).resolve().parent != owner.source_root / 'src/agent_rocko'


@pytest.mark.parametrize('extension', ['js', 'mjs', 'css', 'html'])
def test_ui_source_cannot_bypass_executable_regression(authority, extension):
    with pytest.raises(ValueError, match='executable test change'):
        propose(authority, [change(f'src/agent_rocko/ui/new_view.{extension}', 'fixture')])


def test_ui_regression_recipe_preserves_visual_evidence_requirement(authority):
    owner, _ = authority
    recipe = owner.status()['regression_requirement']['javascript_tests']
    assert recipe['command_factory'] == 'agent_rocko.javascript_runtime.javascript_test_command'
    assert recipe['visual_evidence_required'] is True
    result = propose(authority, [change('src/agent_rocko/ui/new_view.js', 'export const value = 1;'),
        change('src/agent_rocko/self_build_tests/test_ui.py',
               'import unittest\nclass Ui(unittest.TestCase):\n    def test_view(self):\n        self.assertEqual(1,1)\n')])
    assert 'check-harness-behavior' in {c['check_id'] for c in result['proposal']['arguments']['qualification_checks']}


def test_misplaced_executable_test_names_exact_path_and_accepts_corrected_location(authority):
    test_source = 'def test_value():\n    assert 2 + 2 == 4\n'
    changes = [change('src/agent_rocko/new_feature.py'), change('test_new_feature.py', test_source)]
    with pytest.raises(ValueError, match=r'Provided test paths.*test_new_feature.py.*repository root'):
        propose(authority, changes)
    changes[1]['path'] = 'src/agent_rocko/self_build_tests/test_new_feature.py'
    result = propose(authority, changes)
    assert result['proposal']['arguments']['changes'][1]['path'] == changes[1]['path']
    assert not (authority[0].source_root / changes[1]['path']).exists()


@pytest.mark.parametrize('test_source, named', [
    ('def test_value(tmp_path):\n    assert tmp_path\n', 'test_value takes arguments \\(tmp_path\\)'),
    ('def test_value(a, b=1, *, c):\n    assert a\n', 'test_value takes arguments \\(a, c\\)'),
    ('async def test_value():\n    assert True\n', 'test_value is async'),
    ('def test_value():\n    yield 1\n', 'test_value is a generator'),
    ('class TestThing:\n    def test_value(self):\n        assert True\n',
     'TestThing.test_value is in a class that is not a unittest.TestCase')])
def test_a_test_that_unittest_cannot_run_is_refused_at_propose(authority, test_source, named):
    # Source143: qualification runs module-level test_ functions with unittest; say so before qualification.
    changes = [change('src/agent_rocko/new_feature.py'),
               change('src/agent_rocko/self_build_tests/test_new_feature.py', test_source)]
    with pytest.raises(ValueError, match=named + r'\. Qualification runs tests with unittest'):
        propose(authority, changes)
    changes[1] = change(changes[1]['path'], 'def test_value(scale=2):\n    assert 2 * scale == 4\n')
    assert propose(authority, changes)['proposal']['arguments']['changes'][1]['path'] == changes[1]['path']


def test_new_gate_keeps_the_legacy_source_boundary(authority):
    owner, _ = authority
    # A legacy tree has all original roots, but no dedicated test directory.
    snapshot = owner.assembler.inspect_base()
    assert snapshot.file_count > 0
    assert not (owner.source_root / 'tests').exists()
    assert not (owner.source_root / 'src/agent_rocko/self_build_tests').exists()
    status = owner.status()
    assert status['regression_requirement']['directory'] == 'src/agent_rocko/self_build_tests'
    assert 'check-harness-behavior' in status['required_check_ids']


def test_invalid_serialized_source_reports_location_without_rewriting_or_echoing(authority):
    path = 'src/agent_rocko/self_build_tests/test_source_text.py'
    invalid = r'def test_value():\n    assert "PRIVATE_SOURCE_SENTINEL" == "PRIVATE_SOURCE_SENTINEL"\n'
    with pytest.raises(ValueError) as caught:
        propose(authority, [change('src/agent_rocko/new_feature.py'), change(path, invalid)])
    message = str(caught.value)
    assert path in message and 'line 1, column' in message
    assert 'unexpected character after line continuation character' in message
    assert 'actual line breaks' in message and 'JSON-encode the source only once' in message
    assert 'PRIVATE_SOURCE_SENTINEL' not in message
    assert not (authority[0].source_root / path).exists()

    # Real newlines and an intentional literal backslash-n inside a string are
    # both preserved exactly. The harness must not repair source by unescaping.
    valid = 'def test_value():\n    assert r"\\n" == "\\\\n"\n'
    result = propose(authority, [change('src/agent_rocko/new_feature.py'), change(path, valid)])
    assert result['proposal']['arguments']['changes'][1]['after_content'] == valid


@pytest.mark.parametrize('cosmetic', ['# New comment\n', '"""New explanation."""\n', '\n\n'])
def test_python_repair_rejects_cosmetic_regression_changes(authority, cosmetic):
    owner, _ = authority
    relative = 'src/agent_rocko/self_build_tests/test_existing.py'
    path = owner.source_root / relative
    path.parent.mkdir()
    before = ('import unittest\nclass Existing(unittest.TestCase):\n'
              '    def test_existing(self):\n        self.assertEqual(2 + 2, 4)\n')
    path.write_text(before)
    after = cosmetic + before
    altered = {'path':relative, 'action':'replace', 'after_content':after,
               'expected_before_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
               'expected_after_sha256':hashlib.sha256(after.encode()).hexdigest()}
    with pytest.raises(ValueError, match='regression|executable'):
        propose(authority, [change('src/agent_rocko/new_feature.py'), altered])


def test_prepare_cannot_bypass_executable_regression_requirement(authority):
    owner, _ = authority
    relative = 'src/agent_rocko/self_build_tests/test_new_feature.py'
    valid = 'import unittest\nclass Regression(unittest.TestCase):\n    def test_value(self):\n        self.assertEqual(2+2,4)\n'
    accepted = propose(authority, [change('src/agent_rocko/new_feature.py'), change(relative, valid)])
    forged = json.loads(json.dumps(accepted['proposal']))
    forged['arguments']['changes'][1] = change(relative, '# Empty regression\n')
    digest = hashlib.sha256(json.dumps(forged, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    # Preparation must reject before resource admission or candidate writes.
    class NoAdmission:
        def admit(self, *args, **kwargs):
            raise AssertionError('Invalid regression reached resource admission')
    owner.resource_broker = NoAdmission()
    with pytest.raises(ValueError, match='executable test change'):
        owner.prepare(forged, expected_request_sha256=digest,
                      approval_id='exact-fixture-approval', approved_by='fixture-reviewer')


def test_production_proposal_preserves_large_executable_regression(authority):
    content = ('import unittest\nVALUES = ' + repr(list(range(1200))) + '\n'
               'class Regression(unittest.TestCase):\n'
               '    def test_value(self):\n'
               '        from agent_rocko.new_feature import total\n'
               '        self.assertEqual(total(VALUES), 719400)\n')
    assert 4096 < len(content.encode()) < 32768
    changes = [change('src/agent_rocko/new_feature.py', 'def total(values):\n    return sum(values)\n'),
               change('src/agent_rocko/self_build_tests/test_new_feature.py', content)]
    result = propose(authority, changes)
    owner, assessment = authority
    assert result['proposal']['arguments']['changes'] == changes
    # This is the second validation performed by the real prepare path.
    owner._preparer(proposer_capsule_id='rocko', gap_assessment_sha256=assessment).validate_plan_arguments(
        result['proposal']['arguments'])
    assert {r['check_id'] for r in result['proposal']['arguments']['qualification_checks']} == {
        'check-product-contract', 'check-python-static', 'check-harness-behavior'}
    assert not (owner.source_root / changes[1]['path']).exists()


def test_production_proposal_retains_aggregate_content_budget(authority):
    source = 'VALUE = ' + repr('x' * 17000) + '\n'
    regression = ('FIXTURE = ' + repr('y' * 17000) + '\n'
                  'def test_value():\n    assert len(FIXTURE) == 17000\n')
    with pytest.raises(ValueError, match='combined input content exceeds'):
        propose(authority, [change('src/agent_rocko/new_feature.py', source),
                            change('src/agent_rocko/self_build_tests/test_new_feature.py', regression)])


# Source143: the qualification and baseline loaders run the plain test functions that propose accepts.
@pytest.fixture
def tests_root(tmp_path, monkeypatch):
    root = tmp_path / "candidate/src/agent_rocko/self_build_tests"
    root.mkdir(parents=True)
    monkeypatch.setattr(sys, "path", list(sys.path))  # discovery adds the folder; put sys.path back after.
    return root


def _module(root, source):
    name = f"test_loader_{uuid.uuid4().hex}"  # unique, so discovery never meets a cached module of the same name
    (root / f"{name}.py").write_text(source, encoding="utf-8")
    return f"{name}.py"


def _outcome(suite):
    result = unittest.TestResult()
    suite.run(result)
    return result.testsRun, len(result.failures), len(result.errors)


@pytest.mark.parametrize("load", ["regression", "baseline"])
def test_plain_test_functions_run_beside_test_case_methods(tests_root, load):
    plain = _module(tests_root, "def test_sum():\n    assert 2 + 2 == 4\n\n\ndef helper():\n    raise AssertionError\n")
    failing = _module(tests_root, "def test_wrong():\n    assert 2 + 2 == 5\n")
    classic = _module(tests_root, "import unittest\n\n\nclass Classic(unittest.TestCase):\n"
                                  "    def test_value(self):\n        self.assertEqual(1, 1)\n")
    if load == "regression":
        suite = self_build_regression_checks._candidate_suite(tests_root)
    else:
        suite, missing = self_build_baseline_checks._suite(tests_root, [plain, failing, classic])
        assert missing == 0
    # Three tests ran; the plain failing one really ran and failed; helper() is not a test.
    assert _outcome(suite) == (3, 1, 0)


@pytest.mark.parametrize("load", ["regression", "baseline"])
@pytest.mark.parametrize("source, named", [
    ("def test_value(tmp_path):\n    assert tmp_path\n", "test_value takes arguments \\(tmp_path\\)"),
    ("async def test_value():\n    assert False\n", "test_value is async"),
    ("def test_value():\n    assert False\n    yield 1\n", "test_value is a generator"),
    ("class TestThing:\n    def test_value(self):\n        assert False\n",
     "TestThing.test_value is in a class that is not a unittest.TestCase"),
])
def test_a_test_function_unittest_cannot_run_is_refused_by_name(tests_root, load, source, named):
    name = _module(tests_root, source)
    with pytest.raises(ValueError, match=name + ": " + named):
        if load == "regression":
            self_build_regression_checks._candidate_suite(tests_root)
        else:
            self_build_baseline_checks._suite(tests_root, [name])


def test_a_module_with_no_tests_is_still_refused(tests_root):
    _module(tests_root, "def helper():\n    return 1\n")
    with pytest.raises(ValueError, match="contributes no tests"):
        self_build_regression_checks._candidate_suite(tests_root)


def test_a_new_test_file_runs_alone_so_it_cant_patch_the_unchanged_ones(tests_root):
    # Source164 (auditor 212459): a new file that patches an unchanged one at import fails it when loaded together;
    # run alone in a real child interpreter, both pass.
    tag = uuid.uuid4().hex
    unchanged = f"test_alone_a_{tag}.py"
    (tests_root / unchanged).write_text("EXPECTED = 'real'\n\n\ndef test_value():\n    assert EXPECTED == 'real'\n",
                                        encoding="utf-8")
    new = f"test_alone_b_{tag}.py"
    (tests_root / new).write_text(f"import test_alone_a_{tag} as a\na.EXPECTED = 'patched'\n\n\n"
                                  "def test_new():\n    assert True\n", encoding="utf-8")
    alone = self_build_regression_checks._run_alone([new], root=tests_root)
    assert alone == {"tests": 1, "failures": 0, "errors": 0, "skipped": 0, "unexpected_successes": 0,
                     "expected_failures": 0}
    assert _outcome(self_build_regression_checks._candidate_suite(tests_root, exclude={new})) == (1, 0, 0)
    shutil.rmtree(tests_root / "__pycache__", ignore_errors=True)
    sys.modules.pop(f"test_alone_a_{tag}", None)
    assert _outcome(self_build_regression_checks._candidate_suite(tests_root)) == (2, 1, 0)  # Together: patched.
    sys.modules.pop(f"test_alone_a_{tag}", None)
    sys.modules.pop(f"test_alone_b_{tag}", None)


def test_a_test_file_that_fails_or_cant_report_alone_fails_the_gate(tests_root):
    failing = _module(tests_root, "def test_wrong():\n    assert 2 + 2 == 5\n")
    empty = _module(tests_root, "def helper():\n    return 1\n")
    ran = []
    counts = self_build_regression_checks._run_alone([failing, empty], root=tests_root, ran=ran)
    assert (counts["tests"], counts["failures"], counts["errors"]) == (1, 1, 1)
    assert not self_build_regression_checks._passed(counts, 1)
    assert ran == [[failing, 1], [empty, None]]  # Source166: the record names each child, real interpreters.


def _behavior_line(alone, errors=0, used=0.4):
    counts = {"tests": 6, "failures": 0, "errors": 0, "skipped": 0, "unexpected_successes": 0, "expected_failures": 0}
    from agent_rocko import self_build_behavioral_qualification as qualification
    host = {**counts, "tests": qualification.EXPECTED_HOST_TESTS}
    candidate = {**counts, "tests": 3, "errors": errors}
    return qualification.PREFIX + json.dumps({"schema_version": 1, "host": host, "candidate": candidate,
                                              "alone": alone, "alone_seconds_used": used,
                                              "outcome": "failed" if errors else "passed"})


@pytest.mark.parametrize("used, accepted", [(0, True), (12.3, True), (-0.1, False), (True, False), ("1", False)])
def test_the_record_says_how_much_of_the_alone_budget_was_used(used, accepted):
    from agent_rocko import self_build_behavioral_qualification as qualification
    child = qualification._completion(_behavior_line([["test_a.py", 2]], used=used), alone=("test_a.py",))
    assert (child is not None) is accepted


@pytest.mark.parametrize("alone, passed, errors, accepted", [
    ([["test_a.py", 2]], ("test_a.py",), 0, True),
    ([], (), 0, True),
    ([], ("test_a.py",), 0, False),                       # the host passed a name the record doesn't show
    ([["test_b.py", 2]], ("test_a.py",), 0, False),       # a different name
    ([["test_a.py", None]], ("test_a.py",), 0, False),    # did not finish, yet no error counted
    ([["test_a.py", None]], ("test_a.py",), 1, True),
    ([["test_a.py", -1]], ("test_a.py",), 0, False),
    ([["test_a.py", 0]], ("test_a.py",), 0, False),       # Source168: ran nothing, yet no error counted
    ([["test_a.py", 0]], ("test_a.py",), 1, True),
    ("test_a.py", ("test_a.py",), 0, False),
])
def test_the_record_names_exactly_the_tests_the_host_ran_alone(alone, passed, errors, accepted):
    from agent_rocko import self_build_behavioral_qualification as qualification
    child = qualification._completion(_behavior_line(alone, errors), alone=passed)
    assert (child is not None) is accepted
    if accepted:
        assert child["alone"] == alone


def test_a_changed_test_file_that_runs_nothing_alone_is_an_error(tests_root, capsys):
    # Source168 (auditor 005908): a real child that reports zero tests (here it prints a forged zero record at import
    # and exits) fails the gate and is named.
    line = self_build_regression_checks.ROCKO_ALONE + json.dumps(dict.fromkeys(self_build_regression_checks._COUNT_KEYS, 0))
    forged = _module(tests_root, f"import os, sys\nsys.stdout.write({line!r} + chr(10))\nsys.stdout.flush()\nos._exit(0)\n")
    ran = []
    counts = self_build_regression_checks._run_alone([forged], root=tests_root, ran=ran)
    assert counts["errors"] == 1 and counts["tests"] == 0 and ran == [[forged, 0]]
    assert f"candidate test {forged} ran no tests alone" in capsys.readouterr().err


def test_changed_tests_share_one_budget_and_each_late_one_is_named(tests_root, monkeypatch, capsys):
    # Auditor 215525: a slow new file fails as "this file timed out", inside qualification's own deadline.
    monkeypatch.setattr(self_build_regression_checks, "ALONE_SECONDS", 2)
    slow = _module(tests_root, "import time\n\n\ndef test_slow():\n    time.sleep(10)\n")
    late = _module(tests_root, "def test_quick():\n    assert True\n")
    counts = self_build_regression_checks._run_alone([slow, late], root=tests_root)
    assert counts["errors"] == 2 and counts["tests"] == 0
    said = capsys.readouterr().err
    assert f"candidate test {slow} did not finish alone (timed out after 2 s)" in said
    assert f"candidate test {late} was not run alone: the 2 s for changed tests is spent" in said


def test_more_than_32_changed_test_files_fail_closed():
    names = [f"test_change_{index}.py" for index in range(33)]
    with pytest.raises(ValueError, match="changes 33 self_build_tests files.*split the change"):
        self_build_regression_checks._alone_names(names)
    assert self_build_regression_checks._alone_names(names[:32]) == names[:32]
    with pytest.raises(ValueError, match="distinct direct test_"):
        self_build_regression_checks._alone_names(["test_a.py", "test_a.py"])


def test_only_new_or_changed_candidate_tests_are_named_to_run_alone(tmp_path):
    from agent_rocko import self_build_behavioral_qualification as qualification
    installed = Path(qualification.__file__).resolve().with_name("self_build_tests")
    kept, edited = sorted(path.name for path in installed.glob("test_*.py"))[:2]
    root = tmp_path / "candidate/src/agent_rocko/self_build_tests"
    root.mkdir(parents=True)
    (root / kept).write_bytes((installed / kept).read_bytes())
    (root / edited).write_bytes((installed / edited).read_bytes() + b"\n")
    (root / "test_brand_new.py").write_text("def test_new():\n    assert True\n", encoding="utf-8")
    assert qualification.changed_candidate_tests(tmp_path / "candidate") == sorted([edited, "test_brand_new.py"])
    assert qualification.changed_candidate_tests(tmp_path / "missing") == []
