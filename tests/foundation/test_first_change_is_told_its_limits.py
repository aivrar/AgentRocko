"""Source329a (fix 2, baby step 5): the lead's first start_change is told the limits it is held to.

AR's log of the step-5 proofs: the lead's first start_change was refused in every run (Runs 1, 2, 3, 6A, 7B) by
start_change._check: "generate and test_command timeouts together must fit in 1800 seconds". It had asked the most each
field allowed (test_command timeout_seconds "maximum": 1800) beside a generate step; nothing said the two share one
host test stage, and the refusal named only the total. In Runs 1 and 7B the next call was refused for a keep path
("keep path docs/LINEKIT.txt is a file the test or generate command runs"): the generate command named it as the file it
writes (... > docs/LINEKIT.txt). That check ran only in the workflow step, after the agents were made, so the next try
found the project name taken and the work went on under vme-linekit-1-2 and vme-linekit-12-2.

The stage's limit is real: generate and the test run under one stage lease (stage_lease_seconds), so they share its
run time. It now comes from one function (stage_run_seconds) for the checks, the lease and the words; from discovery 121
both timeouts say they share it and generate says how a keep path is named; a refusal names the accepted value; the
keep-path rule is held to what it says (the test, or a file the generate command runs) and runs before anything is made.
"""
from __future__ import annotations

import pytest

from agent_rocko import start_change as sc
from agent_rocko import workflow_test_stage as stage
from agent_rocko.start_change import _check
from .test_start_change import ARGS, _registry

UNITTEST = {'runtime': 'python', 'arguments': ['-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*.py'],
            'timeout_seconds': 1800}
REPORT = 'docs/LINEKIT.txt'
# Run 7B's accepted generate command, with the keep path written out (Rocko hid it in "$out.txt" to get past the rule).
WRITES_REPORT = {'runtime': 'bash', 'arguments': [
    '-c', f'python tools/long_lines.py docs > {REPORT} && python tools/blank_runs.py docs >> {REPORT}'],
    'timeout_seconds': 120, 'keep_paths': [REPORT]}
LINEKIT = {**ARGS, 'paths': ['.'], 'editable_paths': ['tools/long_lines.py', 'tools/blank_runs.py', REPORT],
           'test_command': UNITTEST, 'generate': WRITES_REPORT}


def _change(test_seconds=1800, **generate):
    return {**LINEKIT, 'test_command': {**UNITTEST, 'timeout_seconds': test_seconds},
            'generate': {**WRITES_REPORT, **generate}}


def _stage(change):
    """The same change's test stage, as its create_workflow step gives it to the plan's own check."""
    return dict(workload_id='test', capsule_id='worker', role='worker', routing_phase='operation.workspace-edit.worker',
                prompt='Run.', depends_on=['edit'], max_output_tokens=100, test_command=change['test_command'],
                generate=change['generate'])


# --- The time the two commands share -----------------------------------------------------------------------------------

def test_the_first_call_s_times_are_refused_with_the_value_that_would_be_accepted():
    with pytest.raises(ValueError) as refused:
        _check(_change(1800))
    # Before: "generate and test_command timeouts together must fit in 1800 seconds", and nothing more.
    assert str(refused.value) == ('generate and test_command timeouts together must fit in 1800 seconds: with '
                                  'generate at 120, test_command timeout_seconds may be at most 1680')
    with pytest.raises(ValueError) as again:
        stage.validate_test_stage(_stage(_change(1800)))
    assert str(again.value) == str(refused.value), "create_workflow's own check says the same"
    _check(_change(1680))  # The value it named is accepted.
    stage.validate_test_stage(_stage(_change(1680)))


@pytest.mark.parametrize('generate_seconds, test_seconds, said', [
    (1800, 60, 'with test_command at 60, generate timeout_seconds may be at most 1740'),
    (1800, 1800, 'lower them so the two add up to at most 1800'),
])
def test_when_generate_takes_it_all_the_refusal_says_what_to_lower(generate_seconds, test_seconds, said):
    with pytest.raises(ValueError, match=said):
        _check(_change(test_seconds, timeout_seconds=generate_seconds))


def test_the_limit_has_one_source_the_stage_s_own():
    from agent_rocko import workspace_commands as commands
    assert stage.stage_run_seconds() == commands.MAX_RUN_SECONDS == 1800
    assert stage.stage_lease_seconds() == stage.stage_run_seconds() + 2 * commands.RUN_LEASE_MARGIN_SECONDS


# --- The keep path --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('arguments', [
    WRITES_REPORT['arguments'],
    ['-c', f'out={REPORT}; python tools/long_lines.py docs > "$out"'],
    ['-c', f'python tools/long_lines.py --out {REPORT} docs'],
    ['-c', f"python -c \"open('{REPORT}', 'w').write('x')\""],
    # R2: a here-document's body line that begins with the keep path is text, not a program.
    ['-c', f'cat > {REPORT} <<EOF\n{REPORT} is generated\nEOF'],
], ids=['redirected', 'redirected_by_a_variable', 'an_output_argument', 'inline_python', 'a_here_document'])
def test_a_keep_path_named_where_the_generate_command_writes_it_is_accepted(arguments):
    change = _change(1500, arguments=arguments)
    _check(change)  # Before: refused by create_workflow's step, after the agents were made (Runs 1 and 7B).
    stage.validate_test_stage(_stage(change))


# R2: refused only where it is certain: the file the runtime is handed to run, or the test. Nothing in a -c text.
@pytest.mark.parametrize('generate, test_arguments', [
    ({'runtime': 'python', 'arguments': ['tools/long_lines.py'], 'keep_paths': ['tools/long_lines.py']}, None),
    ({'runtime': 'bash', 'arguments': ['tools/make.sh', REPORT], 'keep_paths': ['tools/make.sh']}, None),
    ({'runtime': 'python', 'arguments': ['-m', 'tools.long_lines'], 'keep_paths': ['tools/long_lines.py']}, None),
    ({'keep_paths': ['tests/test_linekit.py']}, None),
    ({'keep_paths': [REPORT]}, ['tests/check_report.py', REPORT]),
], ids=['its_script', 'its_bash_script', 'its_module', 'a_test_the_test_discovers', 'a_file_the_test_names'])
def test_a_keep_path_the_test_or_the_generate_command_runs_is_refused_before_anything_is_made(generate,
                                                                                               test_arguments):
    keep = generate['keep_paths']
    change = {**_change(1500, **generate), 'editable_paths': sorted({*LINEKIT['editable_paths'], *keep, 'app.py'})}
    if test_arguments is not None:
        change['test_command'] = {'runtime': 'python', 'arguments': test_arguments, 'timeout_seconds': 300}
    with pytest.raises(ValueError) as refused:
        _check(change)  # Before Source329a only the workflow step refused it, after the agents were made.
    said = str(refused.value)
    assert said.startswith(f'keep path {keep[0]} is a file the test or generate command runs'), said
    assert f'such as "> {keep[0]}" in a bash command' in said, "it says how a keep path is named"
    with pytest.raises(ValueError, match='is a file the test or generate command runs'):
        stage.validate_test_stage(_stage(change))


def test_what_the_generate_command_runs():
    def runs(runtime, *arguments):
        return stage.generate_programs({'runtime': runtime, 'arguments': list(arguments)})
    assert runs('python', 'tools/gen.py', '--out', REPORT) == {'tools/gen.py'}
    assert runs('python', '-u', './tools/gen.py') == {'tools/gen.py'}
    assert runs('python', '-W', 'ignore', 'tools/gen.py') == {'tools/gen.py'}  # An option's value is not the script.
    assert runs('python', '-m', 'tools.gen', REPORT) == {'tools/gen.py', 'tools/gen/__main__.py'}
    assert runs('python', '-c', f"open('{REPORT}','w')") == set()
    assert runs('bash', 'tools/gen.sh', REPORT) == {'tools/gen.sh'}
    assert runs('bash', '-o', 'pipefail', '--', 'tools/gen.sh') == {'tools/gen.sh'}
    # R2: nothing inside a -c text is read.
    assert runs('bash', '-c', f'python3 tools/a.py > {REPORT}; tools/b') == set()
    assert runs('bash', '-ec', f'cat > {REPORT} <<EOF\n{REPORT} is generated\nEOF') == set()


def test_start_change_refuses_whatever_the_stage_s_own_check_refuses():
    """R3: _check runs the stage's own validation on the stage as the workflow step gets it, not two of its rules: a
    change the stage refuses for another reason (17 keep paths, one more than a stage takes) is refused before
    anything is made, in the stage's own words."""
    keep = [f'docs/r{index}.txt' for index in range(17)]
    change = {**_change(1500, arguments=['-c', 'true'], keep_paths=keep),
              'editable_paths': sorted({*LINEKIT['editable_paths'], *keep})}
    with pytest.raises(ValueError) as stage_said:
        stage.validate_test_stage(_stage(change))
    with pytest.raises(ValueError) as refused:
        _check(change)  # Before: not refused here; the workflow step refused it after the agents were made.
    assert str(refused.value) == str(stage_said.value), refused.value
    assert str(refused.value).startswith(f'keep_paths takes 1 to {stage.MAX_KEEP_PATHS} unique')


# --- The words, from discovery 121 ----------------------------------------------------------------------------------------

def _same(left, right):
    """The registry keeps a schema's content and sorts each required list."""
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            sorted(left[key]) == sorted(right[key]) if key == 'required' else _same(left[key], right[key])
            for key in left)
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


def _start_change(generation):
    return _registry([], discovery=generation)._entries[sc.START_CHANGE_TOOL_ID].definition.as_dict()


def test_from_generation_121_both_timeouts_say_the_time_they_share_and_generate_how_a_keep_path_is_named():
    new, old = _start_change(121), _start_change(120)
    assert (new['version'], old['version']) == ('1.11.0', '1.10.0')
    assert _same(old['argument_schema'], sc.START_CHANGE_SCHEMA_V11), "120 keeps its exact text"
    shown = new['argument_schema']['properties']
    test, generate = shown['test_command'], shown['generate']
    for field, other in ((test, "generate's"), (generate, "test_command's")):
        seconds = field['properties']['timeout_seconds']
        assert seconds['maximum'] == stage.stage_run_seconds()
        assert seconds['description'] == (
            'Seconds it may run, at most 1800. With generate, generate and the test run in one host stage of 1800 '
            f'seconds, so this and {other} timeout_seconds together must be at most 1800.')
    assert generate['description'].endswith(sc.KEEP_PATH_FORM)
    assert '"> docs/report.txt"' in sc.KEEP_PATH_FORM and 'never as the program it runs' in sc.KEEP_PATH_FORM
    # Nothing else of the schema changed.
    for schema in (new['argument_schema'], old['argument_schema']):
        for name in ('test_command', 'generate'):
            schema['properties'][name]['properties'].pop('timeout_seconds')
        schema['properties']['generate']['description'] = ''
    assert _same(new['argument_schema'], old['argument_schema'])


def test_create_workflow_says_the_same_from_121():
    from agent_rocko.mediated_application_services import _typed_request

    def items(generation):
        request = _typed_request('application.orchestrators.create_workflow', discovery_version=generation)
        return request['schema']['properties']['workloads']['items']['properties']
    new, old = items(121), items(120)
    assert new['test_command']['properties']['timeout_seconds']['description'].startswith('Seconds it may run, at most')
    assert 'description' not in old['test_command']['properties']['timeout_seconds'] or 'host stage' not in \
        old['test_command']['properties']['timeout_seconds']['description']
    assert new['generate']['description'].endswith(sc.KEEP_PATH_FORM)
    assert not old['generate']['description'].endswith(sc.KEEP_PATH_FORM)


def test_generation_121_is_policy_2_146_and_120_still_resolves():
    from dataclasses import replace
    from agent_rocko.harness_routing import default_harness_routing_policy
    from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
    from agent_rocko.mediated_tool_contracts import TOOL_DISCOVERY_SCHEMA_VERSIONS
    from agent_rocko.model_provider import ModelRoute
    policy = default_harness_routing_policy()
    assert policy.version == '2.170.0' and TOOL_DISCOVERY_SCHEMA_VERSIONS[122] == TOOL_DISCOVERY_SCHEMA_VERSIONS[121]
    binding = policy.bind('chat', ModelRoute('test', 'http://127.0.0.1:8000/v1', 'model'), core_system_prompt='core')
    assert tool_discovery_version_for_binding(binding) == 145  # Scoped creative-effect delegation and discovery 145.
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.169.0")) == 144
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.168.0")) == 143
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.158.0")) == 133
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.153.0')) == 128
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.150.0')) == 125
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.148.0')) == 123
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.147.0')) == 122
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.146.0')) == 121
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.145.0')) == 120
