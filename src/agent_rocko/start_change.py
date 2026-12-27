"""One call for the one-editor change (Source206): copy in, project owner, worker, reviewers, workflow, run.

P197F and P199F spent 7-8 dependent planning calls on one fixed order of steps. The host knows that order, so the model
supplies the facts once and the host runs the steps. Each step is a real tool call through the same executor a model's
own call takes (preparation, approval or task grant, receipt), so this module grants no authority of its own:
- before any step, a read-only check that this message is Full auto, the copy-in switch is on and an action is left,
  plus the project's own pure checks (paths, test command, limits);
- the steps run in order and the first refusal stops the chain; the result lists every step done with its receipt and
  gives the refused step's own reason unchanged;
- a step's id comes from the command_id and that step's exact arguments, so calling again with the same command_id in
  the same request replays the finished steps and runs only what is new or corrected. Nothing is deleted on a stop.
"""
import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping

from .workspace_experiments import MAX_WORKSPACE_PATTERN_MATCHES

START_CHANGE_TOOL_ID = 'application.orchestrators.start_change'
START_CHANGE_VERSION = '1.0.0'
START_CHANGE_DISCOVERY = 103
_CAPTURE, _CREATE = 'application.workspaces.manage', 'application.orchestrators.create'
_WORKFLOW, _RUN = 'application.orchestrators.create_workflow', 'application.orchestrators.run_workflow'
_NAME = re.compile(r'\A[a-z0-9][a-z0-9-]{0,47}\Z')
_COMMAND = re.compile(r'\A[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z')
_TEXT = {'type': 'string', 'minLength': 1}
_PATHS = {'type': 'array', 'minItems': 1, 'maxItems': 64, 'uniqueItems': True,
          'items': {'type': 'string', 'minLength': 1, 'maxLength': 4096}}

START_CHANGE_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'command_id': {**_TEXT, 'maxLength': 96,
                       'description': 'Your id for this change. Calling again with the same command_id replays the '
                                      'steps already done and runs only new or corrected ones.'},
        'project': {**_TEXT, 'maxLength': 48,
                    'description': 'Project name: lowercase letters, digits and hyphens. It names the workflow and '
                                   'the owner, worker and reviewer agents.'},
        'folder': {**_TEXT, 'maxLength': 4096,
                   'description': 'Full Windows path of a folder the person listed in Folders Rocko may copy from.'},
        'paths': {**_PATHS, 'description': 'Files or folders to copy in, relative to folder ("." for all of it). '
                  'The last part of a path may be a name pattern (*, ?, [...]) matched in that one folder, such as '
                  '"*_plan.md" or "docs/*TASKLIST*"; a pattern must match something and at most '
                  f'{MAX_WORKSPACE_PATTERN_MATCHES} entries.'},  # Source250: Source249's patterns, said where models read.
        'editable_paths': {**_PATHS, 'maxItems': 16,
                           'description': 'Files the worker may change or add, relative to the project.'},
        'goal': {**_TEXT, 'maxLength': 4000, 'description': "The worker's assignment, in full."},
        'worker_route': {**_TEXT, 'maxLength': 256,
                         'description': 'The worker connection, a route_ref from application.models.fleet routes.'},
        'test_command': {
            'type': 'object', 'additionalProperties': False,
            'description': 'Optional exact test the host runs on the copy after the worker; a failure goes back to '
                           'the worker as a finding.',
            'properties': {'runtime': {'type': 'string', 'enum': ['python', 'bash']},
                           'arguments': {'type': 'array', 'minItems': 1, 'maxItems': 32,
                                         'items': {'type': 'string', 'minLength': 1, 'maxLength': 4096}},
                           'timeout_seconds': {'type': 'integer', 'minimum': 1, 'maximum': 1800}},
            'required': ['runtime', 'arguments', 'timeout_seconds']},
        'reviewer_routes': {'type': 'array', 'minItems': 1, 'maxItems': 2, 'uniqueItems': True,
                            'items': {'type': 'string', 'minLength': 1, 'maxLength': 256},
                            'description': 'Optional independent reviewers, one connection each. Leave it out for a '
                                           'small change with a test; the host adds one reviewer on the default '
                                           'reviewer connection when there is no test_command or the change edits '
                                           'more files than the Settings limit (3 unless changed).'},
        'max_repair_rounds': {'type': 'integer', 'minimum': 1, 'maximum': 4,
                              'description': 'Optional; the workflow default applies when left out.'},
        'deadline_seconds': {'type': 'integer', 'minimum': 60, 'maximum': 3600,
                             'description': 'Optional; the workflow default applies when left out.'},
    },
    'required': ['command_id', 'project', 'folder', 'paths', 'editable_paths', 'goal', 'worker_route'],
}

START_CHANGE_DESCRIPTION = (
    'Start one file change in a new project in a single call, under a Full auto message: copy the files in from a '
    'folder the person listed, make the project owner, one worker and any reviewers, then create and run the '
    'workflow (the worker edits; the host runs test_command after it). Each step is an ordinary tool call with its '
    'own checks and receipt; the first refusal stops the chain, and the result lists the steps done and the '
    "refused step's reason. Use the separate tools for any other shape: several workers, an existing copy, or "
    'Agent Rocko\'s own files. The workflow runs in the background; its result comes back to you. It never writes '
    "into the person's folder.")

# Source217 (auditor 020437 F4): from discovery 105 the one-editor stage plan covers any work, not only a copy-in code
# change. The same handler serves both versions: a 1.0.0 call always has folder, paths and worker_route.
START_CHANGE_V2_DISCOVERY = 105
START_CHANGE_V2_VERSION = '1.1.0'
_EDIT_WORKLOAD = 'edit'


def _schema_v2():
    from .mediated_orchestrator_tools import workflow_revision_request
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA))
    properties = schema['properties']
    properties['folder']['description'] += ' Leave folder and paths out to start a blank project.'
    properties['paths']['description'] += ' Give it exactly when folder is given.'
    properties['editable_paths']['description'] = ('Files the editor may change or add, relative to the project: '
                                                   'code, or a document such as report.md.')
    properties['goal']['description'] = "The editor's assignment, in full."
    properties['worker_route']['description'] = ('Optional editor connection, a route_ref from '
                                                 'application.models.fleet routes; the default worker connection '
                                                 'when left out.')
    properties['default_reviewer'] = {
        'type': 'boolean', 'description': 'Optional: one independent reviewer on the default reviewer connection. '
                                          'Use reviewer_routes instead to name connections.'}
    source = workflow_revision_request(source_outputs=True)
    source['description'] = ('Optional: carry an earlier workflow\'s outputs and accepted suggestions into the editor\'s '
                             'assignment. Read application.orchestrators.read action workflow_draft for that workflow '
                             'first. target_workload_ids is ["edit"] and each accepted suggestion\'s workload_id is '
                             '"edit", the editor\'s workload here. ' + source['description'])
    properties['revision_source'] = source
    properties['max_output_tokens'] = {
        'type': 'integer', 'minimum': 1024, 'maximum': 49152,
        'description': "Optional limit on each of the editor's model replies; 4096 when left out. A long document "
                       'needs more.'}
    properties['task_budget_seconds'] = {
        'type': 'integer', 'minimum': 60, 'maximum': 900,
        'description': "Optional time budget for the editor's model work; the workflow default when left out."}
    schema['required'] = ['command_id', 'project', 'editable_paths', 'goal']
    return schema


START_CHANGE_SCHEMA_V2 = _schema_v2()
START_CHANGE_DESCRIPTION_V2 = (
    'Start one editor\'s work, code or a document, in a new project in a single call, under a Full auto message. The '
    'project starts from files copied in from a folder the person listed (folder and paths), or blank (leave both '
    'out); revision_source carries an earlier workflow\'s outputs in. It makes the project owner, the editor and any '
    'reviewers, then creates and runs the workflow: the editor works, the host runs test_command after it as the '
    'acceptance check, then the reviewers. Each step is an ordinary tool call with its own checks and receipt; the '
    'first refusal stops the chain, and the result lists the steps done and the refused step\'s reason. Use the '
    'separate tools for any other shape: several editors, an existing copy, or Agent Rocko\'s own files. The workflow '
    'runs in the background; its result comes back to you. It never writes into the person\'s folder.')


# Source232 (auditor 065128 F3): from discovery 107 a change can name files it must delete; it is accepted only when
# they are gone. 105-106 keep 1.1.0.
REMOVE_PATHS_DISCOVERY = START_CHANGE_V3_DISCOVERY = 107
START_CHANGE_V3_VERSION = '1.2.0'
REMOVE_PATHS_DESCRIPTION = ('Optional: files this work must delete, such as a duplicate it replaces. The work is '
                            'accepted only when they no longer exist; a file emptied or stubbed out is not deleted.')


def _schema_v3():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V2))
    schema['properties']['remove_paths'] = {**_PATHS, 'maxItems': 16,
                                            'description': REMOVE_PATHS_DESCRIPTION + ' Each is in editable_paths.'}
    return schema


START_CHANGE_SCHEMA_V3 = _schema_v3()


# Source258: from discovery 108 a change can name a host generate step whose output files are kept. 107 keeps 1.2.0.
GENERATE_DISCOVERY = START_CHANGE_V4_DISCOVERY = 108
START_CHANGE_V4_VERSION = '1.3.0'
GENERATE_DESCRIPTION = ('Optional, with test_command: a granted command the host runs on the copy after the edits and '
    'before the test. The host writes each keep_paths file into the copy from that command\'s output (UTF-8 text, at '
    'most 32 KiB each and 128 KiB together), then runs the test on the result. Use it to run a tool and keep what it '
    'writes, such as a generated page. Editors cannot write keep_paths; a failed generate goes back to them as a '
    'finding.')
_KEEP_PATHS = {'type': 'array', 'minItems': 1, 'maxItems': 16, 'uniqueItems': True,
               'items': {'type': 'string', 'minLength': 1, 'maxLength': 512}}


def generate_schema(command, note):
    """The generate object: the test command's own fields plus keep_paths."""
    return {'type': 'object', 'additionalProperties': False, 'description': GENERATE_DESCRIPTION + note,
            'properties': {**json.loads(json.dumps(command['properties'])), 'keep_paths': dict(_KEEP_PATHS)},
            'required': ['runtime', 'arguments', 'timeout_seconds', 'keep_paths']}


def _schema_v4():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V3))
    schema['properties']['generate'] = generate_schema(schema['properties']['test_command'],
                                                       ' Each keep path is in editable_paths.')
    return schema


START_CHANGE_SCHEMA_V4 = _schema_v4()


# Source259 (PR5H): 108's start_change offered generate, but its own workflow step is a create_workflow call, whose
# schema had no generate (Source258 kept it off that page), so the step was refused. From discovery 109 create_workflow
# takes it in the smallest closed form: the fields only. start_change's schema describes it, and the fabric's
# validate_test_stage checks every bound.
WORKFLOW_GENERATE_DISCOVERY = 109


def workflow_generate_schema(command, *, truthful=False):
    # Source314a: from discovery 118 this tool carries the words itself; a follow-up turn may not show start_change.
    return {'type': 'object', 'additionalProperties': False,
            'description': GENERATE_DESCRIPTION_V2 if truthful else 'Optional; as start_change generate.',
            'properties': {**json.loads(json.dumps(command['properties'])), 'keep_paths': dict(_KEEP_PATHS)},
            'required': ['runtime', 'arguments', 'timeout_seconds', 'keep_paths']}


# Source263 (PR5I): research the person asked for before a change had no place here, so the owner ran the change first
# and the research never happened. From discovery 110 a change can name one public question; a research worker answers
# it before the editor, and the editor and reviewers get its findings as dependency outputs.
RESEARCH_DISCOVERY = START_CHANGE_V5_DISCOVERY = 110
START_CHANGE_V5_VERSION = '1.4.0'
_RESEARCH_WORKLOAD = 'research'
RESEARCH_DESCRIPTION = ('Optional public question to answer before the editor starts, when this message allows public '
    'web research: what to look up and where, such as an official docs page. A research worker reads public sources '
    'first; the editor and reviewers get its cited findings. The workflow step is refused if the message does not '
    'allow research. With research and no reviewer named, one reviewer on the default connection is added: running '
    'with no reviewer is only for one editor and its tests.')


# Source264 (PR5I): asked for "the code as a patch file", the owner listed plan_status.patch as an editable file, so the
# editor wrote a patch into the project and the host's own changes.patch carried a patch inside it. The host already
# saves every change as one patch when a workflow ends (mediated_model_tools project_patch); say so where the owner
# chooses the files.
PATCH_NOTE = (' The host saves all the changes as one patch file (changes.patch) when the work ends and links it in '
              'the result, so never list a patch or diff of these changes here.')
# Source264 (auditor 123542): the reviewer judged the owner's goal, which still asked for "the code as a patch file", and
# rejected the work for lacking one. The host makes those deliverables, so every reviewer this tool builds is told so.
REVIEW_HOST_NOTE = (' The host makes the patch file of these changes, the links and the final note when the work ends, '
                    'so judge the project files and test evidence only; a goal that asks for a patch or diff is met by '
                    'the host, not by a file here.')
REVIEW_RESEARCH_NOTE = ' Check the change against the cited findings in the research dependency output.'  # Source263


def _schema_v5():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V4))
    schema['properties']['research'] = {'type': 'string', 'minLength': 1, 'maxLength': 2000,
                                        'description': RESEARCH_DESCRIPTION}
    schema['properties']['editable_paths']['description'] += PATCH_NOTE  # Source264
    return schema


START_CHANGE_SCHEMA_V5 = _schema_v5()

# Source304 (item 2 part 2b, auditor design): the host test runs the project's own declared test command when the
# project declares one, and the workflow records where the command came from. From discovery 112 start_change takes
# test_command_source; its sentence goes into the test stage's assignment, which the plan, the reads and every reviewer
# already carry. Without the field the assignment is unchanged, so exact replays of older calls stay exact.
START_CHANGE_V6_DISCOVERY = 112
START_CHANGE_V6_VERSION = '1.5.0'
TEST_SOURCE_DESCRIPTION = (
    'Where test_command comes from; give it with test_command. First look for the test command the project declares '
    'itself: AGENTS.md, CONTRIBUTING, README, CI config such as .github/workflows, pyproject.toml, package.json '
    'scripts or a Makefile. When one exists and runs here, use it as test_command, with kind "declared" and that '
    "file's path. Only when the project declares none that runs here, write your own: kind \"written\" and the "
    'reason. The source is recorded with the test and shown to the reviewers.')


def _schema_v6():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V5))
    schema['properties']['test_command_source'] = {
        'type': 'object', 'additionalProperties': False, 'required': ['kind'], 'description': TEST_SOURCE_DESCRIPTION,
        'properties': {'kind': {'type': 'string', 'enum': ['declared', 'written']},
                       'path': {'type': 'string', 'minLength': 1, 'maxLength': 512,
                                'description': 'declared: the project file that declares the command.'},
                       'reason': {'type': 'string', 'minLength': 1, 'maxLength': 500,
                                  'description': 'written: why the project declares no test command that runs here.'}}}
    return schema


START_CHANGE_SCHEMA_V6 = _schema_v6()


def _test_source_note(source):
    """Source304: the test stage's record of where its command came from; empty when the call didn't say."""
    if source is None:
        return ''
    if source['kind'] == 'declared':
        return f" The project declares this test command in {source['path']}."
    return f" The project declares no test command that runs here, so the lead wrote this one: {source['reason']}"


# Source309a (auditor item 1 part A): from discovery 115 start_change and create_workflow take reason, for follow-up
# work Rocko starts by itself from a finished workflow's result. The host requires it then and ignores it otherwise.
# start_change passes it to its create_workflow step only when given, so exact replays of older calls stay exact.
START_CHANGE_V7_DISCOVERY = 115
START_CHANGE_V7_VERSION = '1.6.0'
REASON_SCHEMA = {'type': 'string', 'minLength': 1, 'maxLength': 200, 'description': (
    'Only when you start follow-up work by yourself: this call answers a finished workflow\'s result, not a new '
    'message from the person. Say why, in plain words; the person sees it in the chat as "Follow-up: <reason>". '
    'Required then; ignored when the person\'s message asked for this work.')}


def _schema_v7():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V6))
    schema['properties']['reason'] = dict(REASON_SCHEMA)
    return schema


START_CHANGE_SCHEMA_V7 = _schema_v7()
# Source311a (road line 1): from discovery 117 start_change takes brief and passes it to its create_workflow step
# only when given, so exact replays of older calls stay exact.
START_CHANGE_V8_DISCOVERY = 117
START_CHANGE_V8_VERSION = '1.7.0'


def _schema_v8():
    from .task_brief import BRIEF_SCHEMA
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V7))
    schema['properties']['brief'] = dict(BRIEF_SCHEMA)
    return schema


START_CHANGE_SCHEMA_V8 = _schema_v8()
# Source314a (TRIAL12, 15, 16): the generate description said the host writes each keep_paths file "from that
# command's output", which reads as "the host saves what the command prints". It never did: the command must create
# each file itself (workspace_run_command._kept). From discovery 118 both tools say so, and say what really happens
# when the command exits 0 without the file. Older generations keep their exact text.
GENERATE_TRUTH_DISCOVERY = START_CHANGE_V9_DISCOVERY = 118
START_CHANGE_V9_VERSION = '1.8.0'
GENERATE_DESCRIPTION_V2 = (
    'Optional, with test_command: a granted command the host runs on the copy after the edits and before the test. '
    'The command itself must create each keep_paths file in the copy (UTF-8 text, at most 32 KiB each and 128 KiB '
    'together). What the command prints is not saved: to keep a printed report, have the command write it to the '
    'file. The host keeps those files and then runs the test on the result. Editors cannot write keep_paths. A '
    'generate command that fails goes back to the editors as a finding. One that exits 0 without creating a keep '
    'path is a fault in this setup, not in the edits: it blocks the workflow before review.')


def _schema_v9():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V8))
    schema['properties']['generate']['description'] = GENERATE_DESCRIPTION_V2 + ' Each keep path is in editable_paths.'
    return schema


START_CHANGE_SCHEMA_V9 = _schema_v9()
# Source315a (TRIAL17B): the lead's route list showed grok47-high with reasoning_effort "high" and the lead took it
# for a small edit. Each of the two worker jobs then spent 87% and 91% of its output on reasoning, 864 s and 1,146 s,
# in single turns of minutes before a line was written. Nothing told the lead what a level costs or which to take.
# From discovery 119 the two fields that name a connection say so. Older generations keep their exact text.
START_CHANGE_V10_DISCOVERY = 119
START_CHANGE_V10_VERSION = '1.9.0'
ROUTE_LEVEL_GUIDANCE = (
    ' Each connection in application.models.fleet routes has a reasoning_effort: the level it runs at. A higher '
    'level makes the model think much longer on every step. Take a connection at medium unless the task is hard or '
    'the person asked for more.')


def _schema_v10():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V9))
    for name in ('worker_route', 'reviewer_routes'):
        schema['properties'][name]['description'] += ROUTE_LEVEL_GUIDANCE
    return schema


START_CHANGE_SCHEMA_V10 = _schema_v10()
# Source317a (TRIAL17B): the lead sent deadline_seconds 1800 with a worker that needed 15 to 19 minutes an edit, and
# the limit cut the repair round while its watch saw it working. The field said only "the workflow default applies
# when left out", and task_budget_seconds read as a budget every editor has, though an editor on a connection that
# uses its own tools never reads it. From discovery 120 both fields say what they do.
START_CHANGE_V11_DISCOVERY = 120
START_CHANGE_V11_VERSION = '1.10.0'
DEADLINE_TRUTH = ("Optional, and best left out. Where the workflow's time starts, in seconds: it grows while the "
                  "work is getting somewhere, so it is not a hard stop. Left out, the time follows the work.")
TASK_BUDGET_TRUTH = ("Optional time budget for the editor's model work when its connection uses AR's tools. A "
                     "connection that uses its own tools does not use it; its time follows the work.")


def _schema_v11():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V10))
    schema['properties']['deadline_seconds']['description'] = DEADLINE_TRUTH
    schema['properties']['task_budget_seconds']['description'] = TASK_BUDGET_TRUTH
    return schema


START_CHANGE_SCHEMA_V11 = _schema_v11()
# Source329a (fix 2): the lead's first change was refused in every run of the step-5 proofs: it asked a test of 1800
# seconds, the most its field allowed, with a generate step of 120, and the two share one stage. Nothing said so. In
# two runs a keep path was also refused for being named where the generate command writes it. From discovery 121
# both timeouts say the time they share (from the stage's own number, workflow_test_stage.stage_run_seconds), and
# generate says how a keep path is named. create_workflow's test_command and generate say the same from 121. Older
# generations keep their exact text.
START_CHANGE_V12_DISCOVERY = 121
START_CHANGE_V12_VERSION = '1.11.0'
KEEP_PATH_FORM = (' Name a keep path in the command only where the command writes it, such as "> docs/report.txt" '
                  'in a bash command or an output argument of its script; never as the program it runs or a file '
                  'the test runs.')


def stage_time_description(other):
    from .workflow_test_stage import stage_run_seconds
    limit = stage_run_seconds()
    return (f'Seconds it may run, at most {limit}. With generate, generate and the test run in one host stage of '
            f'{limit} seconds, so this and {other} timeout_seconds together must be at most {limit}.')


def stage_words(test, generate):
    """Source329a (fix 2): a test_command schema and a generate schema (each a fresh copy, changed in place) say
    the time they share and how a keep path is named."""
    from .workflow_test_stage import stage_run_seconds
    limit = stage_run_seconds()
    for schema, other in ((test, "generate's"), (generate, "test_command's")):
        schema['properties']['timeout_seconds'] = {'type': 'integer', 'minimum': 1, 'maximum': limit,
                                                   'description': stage_time_description(other)}
    generate['description'] += KEEP_PATH_FORM


def _schema_v12():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V11))
    stage_words(schema['properties']['test_command'], schema['properties']['generate'])
    return schema


START_CHANGE_SCHEMA_V12 = _schema_v12()
# sw26 (auditor): asked for two workers on a task with a shared file, the lead twice started nothing, told the person
# application.workspaces.manage was in the catalog but not callable and asked them to enable it; it never loaded that
# tool. This description sent every other shape to "the separate tools" and named none. From discovery 124 it names
# them by their exact ids, the ones the Full auto text and the project-recipes guide name. The schema is 121's;
# older generations keep their exact text.
START_CHANGE_V13_DISCOVERY = 124
START_CHANGE_V13_VERSION = '1.12.0'
START_CHANGE_DESCRIPTION_V3 = (
    'Start one editor\'s work, code or a document, in a new project in a single call, under a Full auto message. The '
    'project starts from files copied in from a folder the person listed (folder and paths), or blank (leave both '
    'out); revision_source carries an earlier workflow\'s outputs in. It makes the project owner, the editor and any '
    'reviewers, then creates and runs the workflow: the editor works, the host runs test_command after it as the '
    'acceptance check, then the reviewers. Each step is an ordinary tool call with its own checks and receipt; the '
    'first refusal stops the chain, and the result lists the steps done and the refused step\'s reason. '
    'For any other shape (several editors, an existing copy, or Agent Rocko\'s own files), make the same steps '
    'yourself with these tools, each yours to call: application.workspaces.manage, application.orchestrators.create, '
    'application.orchestrators.create_workflow and application.orchestrators.run_workflow '
    '(application.contracts.read {"action":"guide","guide_id":"project-recipes"} says how). The workflow runs '
    'in the background; its result comes back to you. It never writes into the person\'s folder.')
# merge1 (the auditor's decision C, 11-17): a lead declined a reviewer's real bug because "a follow-up would need a
# fresh project without the accepted code". That is true of start_change (a NEW project from the person's folder) and
# false of a follow-up on the same project copy, which since sw24 holds the accepted work. From discovery 125 the
# words say so; the schema is 124's, with revision_source's words of 125.
START_CHANGE_V14_DISCOVERY = 125
START_CHANGE_V14_VERSION = '1.13.0'
START_CHANGE_DESCRIPTION_V4 = START_CHANGE_DESCRIPTION_V3.replace(
    'For any other shape (several editors, an existing copy, or Agent Rocko\'s own files), make the same steps ',
    'It never holds an earlier result\'s changes: a follow-up on an accepted result is work on an existing copy, the '
    'project that result was accepted in. For that and any other shape (several editors, an existing copy, or Agent '
    'Rocko\'s own files), make the same steps ', 1)
assert START_CHANGE_DESCRIPTION_V4 != START_CHANGE_DESCRIPTION_V3


def _schema_v13():
    from .mediated_orchestrator_tools import workflow_revision_request
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V12))
    source = schema['properties']['revision_source']
    source['description'] = source['description'].replace(
        workflow_revision_request(source_outputs=True)['description'],
        workflow_revision_request(source_outputs=True, same_copy=True)['description'])
    assert source['description'] != START_CHANGE_SCHEMA_V12['properties']['revision_source']['description']
    return schema


START_CHANGE_SCHEMA_V13 = _schema_v13()

# planfix1 (the auditor, 11-18): from discovery 126 editable_paths may name a picture, only for a worker on a route
# marked worker_images in the routes list. 125 keeps 1.13.0's words.
START_CHANGE_V15_DISCOVERY = 126
START_CHANGE_V15_VERSION = '1.14.0'
_PICTURE_WORDS = ('code, a document such as report.md, or a picture such as images/hero.png (a picture only for a '
                  'worker on a route marked worker_images in application.models.fleet routes)')


def _schema_v15():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V13))
    paths = schema['properties']['editable_paths']
    paths['description'] = paths['description'].replace('code, or a document such as report.md', _PICTURE_WORDS, 1)
    assert _PICTURE_WORDS in paths['description']
    return schema


START_CHANGE_SCHEMA_V15 = _schema_v15()

# Discovery 144: first-class Node runtime alongside Python and Bash in offline sandbox tests/generate stages.
# Discovery <= 143 keeps 1.14.0 byte-for-byte.
START_CHANGE_V16_DISCOVERY = 144
START_CHANGE_V16_VERSION = '1.15.0'


def _schema_v16():
    schema = json.loads(json.dumps(START_CHANGE_SCHEMA_V15))
    for key in ('test_command', 'generate'):
        schema['properties'][key]['properties']['runtime']['enum'] = ['python', 'bash', 'node']
    return schema


START_CHANGE_SCHEMA_V16 = _schema_v16()
_FOLLOW_UP_STARTERS = frozenset({START_CHANGE_TOOL_ID, _WORKFLOW, 'application.orchestrators.manage',
                                 'application.orchestrators.start_suggested'})  # +Source309b


def clean_reason(value):
    """Source309a: a reason as it is saved and shown: no control or invisible characters, whitespace collapsed, at most
    200 characters. None when nothing is left."""
    if not isinstance(value, str):
        return None
    text = ' '.join(''.join(char if char.isprintable() else ' ' for char in value).split())[:200].strip()
    # A reason needs a letter or a digit. Unicode's filler letters (the Hangul fillers) render blank, so they
    # don't count.
    return text if any(char.isalnum() and 'FILLER' not in unicodedata.name(char, '') for char in text) else None


def follow_up_label(tool_id, result):
    """Source309a: the chat row of a finished call that started follow-up work says why. The host's result says so
    (start_change's own result, or create_workflow's, which may sit under result); None keeps the tool's name."""
    if tool_id not in _FOLLOW_UP_STARTERS or not isinstance(result, Mapping):
        return None
    for value in (result, result.get('result')):
        follow_up = value.get('follow_up') if isinstance(value, Mapping) else None
        reason = clean_reason(follow_up.get('reason')) if isinstance(follow_up, Mapping) else None
        if reason is not None:
            return 'Follow-up: ' + reason
    return None


# Source305 (item 4): left out, the workflow has no fixed round cap, so the grant covers the storage guard.
from .orchestration_workflow_journal import MAX_ROUND_INDEX  # noqa: E402
_WRITES_PER_PATH_PER_ROUND = 4
_CREATE_COMMAND_LIMIT = 128  # Source267: orchestrator_fabric.create_capsule's command_id bound, the tightest step's.
_LONGEST_ROLE = '-researcher'  # The longest suffix a step adds to the scope (-reviewer2, -workflow are shorter).


def _scope(command, project):
    """Source267 (cx17): the start of every create and workflow command_id of this change. The digest covers the
    command_id and the project together, so ('a-b', 'c') and ('a', 'b-c') differ, and it has a fixed length, so the
    longest id stays within the create bound."""
    digest = hashlib.sha256(json.dumps([command, project]).encode()).hexdigest()[:12]
    return f'{command}-{digest}'


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _check(arguments):
    """Pure checks a step would otherwise fail later, after earlier steps were made."""
    from .task_workspace_authorization import validate_workspace_task
    _require(_NAME.match(arguments['project']), 'project must be lowercase letters, digits and hyphens, at most 48')
    _require(_COMMAND.match(arguments['command_id']),
             'command_id must be letters, digits, ".", "_" or "-", at most 96, starting with a letter or digit')
    _require(len(_scope(arguments['command_id'], arguments['project']) + _LONGEST_ROLE) <= _CREATE_COMMAND_LIMIT,
             f'command_id is too long: the ids of its steps must fit in {_CREATE_COMMAND_LIMIT} characters')
    rounds = arguments.get('max_repair_rounds', MAX_ROUND_INDEX)
    test = arguments.get('test_command')
    generate = arguments.get('generate')  # Source258
    _require(generate is None or test, 'generate needs test_command: the host runs the test on what generate writes')
    test_source = arguments.get('test_command_source')  # Source304
    _require(test_source is None or test, 'test_command_source needs test_command')
    _require(arguments.get('reason') is None or clean_reason(arguments['reason']),
             'reason must say why in words, not only spaces')  # Source309a
    from .task_brief import clean_brief
    _require(arguments.get('brief') is None or clean_brief(arguments['brief']),
             'brief must say something in words')  # Source311a
    if test_source is not None:
        _require(test_source['kind'] != 'declared' or test_source.get('path'),
                 'a declared test_command_source names the project file that declares the command (path)')
        _require(test_source['kind'] != 'written' or test_source.get('reason'),
                 'a written test_command_source gives the reason the project declares none that runs here')
    commands = [dict(test)] if test else []
    if generate is not None:
        keep = list(generate['keep_paths'])
        _require(set(keep) <= set(arguments['editable_paths']), 'generate keep_paths must be files from editable_paths')
        _require(set(arguments['editable_paths']) - set(keep),
                 'editable_paths must include a file the editor writes besides the generate keep_paths')
        command = {key: _plain(generate[key]) for key in ('runtime', 'arguments', 'timeout_seconds')}
        if command != _plain(test):
            commands.append(command)
    if test:
        # Source263: refused here, before anything is made. Source329a (fix 2, R3): by the test stage's own
        # validation, on the stage exactly as the workflow step gets it, so whatever that step would refuse (the
        # shared time, with the value that would be accepted; the keep paths and their bounds) is refused here.
        # Before, the keep paths were refused only by the workflow step, after the agents were made.
        from .workflow_test_stage import validate_test_stage
        validate_test_stage(_plain(_test_workload(arguments, arguments['project'] + '-worker')))
    task = {'commands': commands, 'editable_paths': list(arguments['editable_paths']),
            'max_runs': (rounds + 1) * (2 if generate else 1) if test else 0,
            'max_writes': min(1024, _WRITES_PER_PATH_PER_ROUND * len(arguments['editable_paths']) * (rounds + 1))}
    validate_workspace_task({'experiment_id': 'start-change-check', **task})
    _require(('folder' in arguments) == ('paths' in arguments),
             'Give folder and paths together, or leave both out for a blank project')
    _require(not (arguments.get('default_reviewer') and arguments.get('reviewer_routes')),
             'Use default_reviewer or reviewer_routes, not both')
    _require(arguments.get('worker_route') is None
             or arguments['worker_route'] not in arguments.get('reviewer_routes', ()),
             'A reviewer must use a different connection from the worker')
    _require(set(arguments.get('remove_paths', ())) <= set(arguments['editable_paths']),
             'remove_paths must be files from editable_paths, so the editor may delete them')  # Source232
    if generate is not None:
        _require(not (set(arguments.get('remove_paths', ())) & set(generate['keep_paths'])),
                 'remove_paths cannot include generate keep_paths')
    source = arguments.get('revision_source')
    if source is not None:  # Source217: the editor's workload is the only one that can take them.
        _require(all(list(item['target_workload_ids']) == [_EDIT_WORKLOAD] for item in  # Frozen: a tuple.
                      source.get('source_outputs', ())),
                 'revision_source source_outputs must target ["edit"], the editor\'s workload')
        _require(all(item['workload_id'] == _EDIT_WORKLOAD for item in source['accepted_suggestions']),
                 'Each accepted suggestion\'s workload_id must be "edit", the editor\'s workload')
    if (arguments.get('default_reviewer') or arguments.get('reviewer_routes') or arguments.get('research') is not None
            or host_adds_review(arguments)):
        # Source263: create_workflow's own bound on an assignment, measured on the exact text, before anything is made.
        from .mediated_orchestrator_tools import _WORKLOAD
        limit, size = _WORKLOAD['prompt']['maxLength'], len(_review_prompt(arguments))
        _require(size <= limit, f'The reviewer assignment would be {size} characters and a workflow assignment '
                                f'takes at most {limit}: shorten the goal (reviewers get it with the file list and '
                                'the notes from the host) or list fewer editable_paths')
    return task


def host_review_files_over():
    """Phase 2 (auditor 183000 item 6, A): the Settings limit, read at each use (harness_settings_live); 3 unless
    saved."""
    from .harness_settings import HOST_REVIEW_FILES_OVER_DEFAULT, HOST_REVIEW_FILES_OVER_ENV
    from .harness_settings_live import live_env
    value = live_env(HOST_REVIEW_FILES_OVER_ENV, "host_review_files_over") or ""
    return int(value) if value.isdigit() and int(value) <= 64 else HOST_REVIEW_FILES_OVER_DEFAULT


def host_adds_review(arguments):
    """The promise in reviewer_routes: with no reviewer named, the host adds one when there is no test command or the
    change edits more files than the limit. Research already adds one when none is named (Source263)."""
    if arguments.get('reviewer_routes') or arguments.get('default_reviewer'):
        return False
    return not arguments.get('test_command') or len(arguments['editable_paths']) > host_review_files_over()


class NothingChecksTheChange(ValueError):
    """Phase 2 (start_change :53): a change with no test command and no reviewer, where no default reviewer connection
    exists for the host to add, so nothing would check the work. Refused before any step runs; nothing was made."""

    def __init__(self):
        self.next_step = {'tool_id': START_CHANGE_TOOL_ID, 'action': 'start_change', 'covered': False}
        super().__init__(
            'Nothing would check this change: it has no test_command, no reviewer_routes, and no default reviewer '
            'connection is set for the host to add one. Nothing was created. Call start_change again with a '
            'test_command, or with reviewer_routes naming a connection from application.models.fleet routes that '
            'differs from the worker\'s; or ask the person to set a reviewer connection in Connections.')


def _review_prompt(arguments):
    # Each reviewer's assignment: the files, the host's deliverables (Source264), the research to check (Source263).
    return ('Independently inspect the changed files (' + ', '.join(arguments['editable_paths'])
            + ') and any saved test result against this goal, then give your verdict and any required corrections.'
            + REVIEW_HOST_NOTE + ('' if arguments.get('research') is None else REVIEW_RESEARCH_NOTE)
            + ' Goal: ' + arguments['goal'])


def plan(arguments, seed_checkpoint_id):
    """The exact tool calls, in order, after the capture. P197F's and P199F's own calls are the template."""
    project, command = arguments['project'], arguments['command_id']
    owner, worker = project + '-owner', project + '-worker'
    # Source267: scoped by project, so the same command_id with a free project name (the retry ProjectNameTaken and a
    # stopped change name) makes new agents instead of reusing a creation command_id with other input.
    scoped = _scope(command, project)
    test = arguments.get('test_command')
    task = _check(arguments)
    steps = [('owner', _CREATE, {
        'capsule_id': owner, 'capsule_kind': 'sub_orchestrator', 'name': project + ' owner',
        'objective': 'Own the project copy for this change.', 'command_id': scoped + '-owner',
        'capability_ids': ['workspaces.read', 'workspaces.manage'], 'can_create_children': True,
        'max_descendant_depth': 1,
        'conversation': {'mode': 'new_project', 'project_task': task,
                         **({} if seed_checkpoint_id is None else {'seed_checkpoint_id': seed_checkpoint_id})}}),
        ('worker', _CREATE, {
            'capsule_id': worker, 'capsule_kind': 'worker', 'parent_capsule_id': owner, 'name': project + ' worker',
            'objective': 'Make the requested change in the project copy.', 'command_id': scoped + '-worker',
            'capability_ids': ['workspaces.read', 'workspaces.manage'],
            **_route(arguments.get('worker_route'))})]
    reviewers = []
    routes = arguments.get('reviewer_routes', ())
    if (arguments.get('default_reviewer') or (arguments.get('research') is not None and not routes)
            or host_adds_review(arguments)):  # Phase 2: the host-added review (start_change :60).
        # Source263 (cx11): the no-reviewer path (workflow_test_stage.fast_path_shape) is one editor and its tests;
        # research findings the editor acts on get an independent reviewer, so research adds one when none is named.
        routes = [None]
    for index, route in enumerate(routes, 1):
        reviewer = f'{project}-reviewer{index}'
        reviewers.append(reviewer)
        steps.append((f'reviewer{index}', _CREATE, {
            'capsule_id': reviewer, 'capsule_kind': 'reviewer', 'parent_capsule_id': owner,
            'name': f'{project} reviewer {index}', 'command_id': f'{scoped}-reviewer{index}',
            'objective': 'Independently review the change and its test evidence in the project copy.',
            'capability_ids': ['workspaces.read'], **_route(route)}))
    research = arguments.get('research')  # Source263
    first = [] if research is None else [_RESEARCH_WORKLOAD]
    workloads = []
    if research is not None:
        researcher = project + '-researcher'
        # Created before the reviewers, so each reviewer's login spread avoids it as it avoids the editor
        # (cli_route_spread: a reviewer passes over its sibling workers' logins); research is a reviewed author.
        steps.insert(2, ('researcher', _CREATE, {
            'capsule_id': researcher, 'capsule_kind': 'worker', 'parent_capsule_id': owner,
            'name': project + ' researcher', 'command_id': scoped + '-researcher',
            'objective': 'Answer the public question from cited public sources.',
            'capability_ids': ['workspaces.read']}))
        workloads.append({'workload_id': _RESEARCH_WORKLOAD, 'capsule_id': researcher, 'role': 'worker',
                          'routing_phase': 'operation.public-research.worker', 'depends_on': [],
                          'prompt': research, 'max_output_tokens': 4096})
    edit = {'workload_id': _EDIT_WORKLOAD, 'capsule_id': worker, 'role': 'worker',
            'routing_phase': 'operation.workspace-edit.worker', 'depends_on': list(first),
            'prompt': arguments['goal'], 'max_output_tokens': arguments.get('max_output_tokens', 4096)}
    if 'task_budget_seconds' in arguments:
        edit['task_budget_seconds'] = arguments['task_budget_seconds']
    workloads.append(edit)
    if test:
        workloads.append(_test_workload(arguments, worker))
    for index, reviewer in enumerate(reviewers, 1):
        workloads.append({
            'workload_id': f'review{index}', 'capsule_id': reviewer, 'role': 'reviewer',
            'routing_phase': 'operation.repository-analysis.reviewer',
            'depends_on': first + (['edit', 'test'] if test else ['edit']), 'max_output_tokens': 4096,
            'prompt': _review_prompt(arguments)})
    keep = set(arguments['generate']['keep_paths']) if arguments.get('generate') else set()
    policy = {'file_scopes': {'edit': [path for path in arguments['editable_paths'] if path not in keep]},
              'max_workers': 1}
    if 'max_repair_rounds' in arguments:  # Source305: left out, repairs go on while they make progress.
        policy['max_repair_rounds'] = arguments['max_repair_rounds']
    if 'deadline_seconds' in arguments:
        policy['deadline_seconds'] = arguments['deadline_seconds']
    if arguments.get('remove_paths'):
        policy['remove_paths'] = list(arguments['remove_paths'])  # Source232
    workflow = {'workflow_id': project, 'command_id': scoped + '-workflow', 'policy': policy, 'workloads': workloads}
    if arguments.get('reason'):
        workflow['reason'] = arguments['reason']  # Source309a: the workflow joins its root under the follow-up rule.
    if arguments.get('brief') is not None:
        workflow['brief'] = arguments['brief']  # Source311a: saved on the request's root as the workflow joins it.
    if 'revision_source' in arguments:
        # Source217: checked by create_workflow itself; plain JSON, since a model call's arguments arrive frozen.
        workflow['revision_source'] = _plain(arguments['revision_source'])
    steps.append(('workflow', _WORKFLOW, workflow))
    steps.append(('run', _RUN, {'workflow_id': project, 'run_id': project + '-run'}))
    return steps


def _test_workload(arguments, worker):
    """The editor's test stage, as the workflow step gets it. Source329a (R3): _check validates this same stage."""
    return {'workload_id': 'test', 'capsule_id': worker, 'role': 'worker',
            'routing_phase': 'operation.workspace-edit.worker', 'depends_on': ['edit'],
            'prompt': ('Run the exact authorized test and report its result.'
                       + _test_source_note(arguments.get('test_command_source'))),
            'max_output_tokens': 1024, 'test_command': dict(arguments['test_command']),
            **({'generate': _plain(arguments['generate'])} if arguments.get('generate') else {})}


def _picture_worker_route(runner, arguments):
    """markfix1 (A): a change whose editable_paths name a picture gets a worker on a route marked worker_images (the
    marks the routes list shows, read now). A named worker_route must be marked; with none named, the spread chooses
    among the marked routes (a reviewer's named route left out); none: refused here, before anything is made, in the
    words of what kept each route out. Any other change: its arguments as they are."""
    from .cli_job_fabric import names_a_picture, picture_route_words, picture_routes
    if not names_a_picture(arguments.get('editable_paths')):
        return arguments
    execution = getattr(getattr(getattr(runner, 'executor', None), 'task_approval_authority', None), 'execution', None)
    fabric = getattr(execution, 'fabric', None)
    if fabric is None:
        return arguments  # This runner can't tell (as default_reviewer_available): the step's start still checks.
    project = arguments['project']
    try:  # Fix round (3): a replay keeps its create exactly as it was made; the marks apply to new creates only.
        existing = next((c for c in fabric.agent_graph.snapshot().capsules if c.capsule_id == project + '-worker'),
                        None)
    except Exception:
        existing = None
    if existing is not None:
        if arguments.get('worker_route') is None and existing.model_route_ref is not None:
            return {**arguments, 'worker_route': existing.model_route_ref}
        return arguments
    why = {}
    marked, _rows = picture_routes(fabric, why)
    named = arguments.get('worker_route')
    if named is not None:
        _require(named in marked, picture_route_words(why, named, marked))
        return arguments
    usable = marked - set(arguments.get('reviewer_routes', ()))
    _require(usable, picture_route_words(why) if not marked else (
        'A picture needs a worker on a route marked worker_images, and each of them is named as a reviewer here ('
        + ', '.join(sorted(marked)) + '). Name another reviewer, or leave the picture out.'))
    from .cli_route_spread import route_for_new_agent
    chosen = route_for_new_agent(fabric, {'capsule_kind': 'worker', 'capsule_id': project + '-worker',
                                          'parent_capsule_id': project + '-owner'}, among=frozenset(usable))
    _require(chosen is not None, 'A picture needs a worker on a route marked worker_images, and none of them can take '
                                 'a worker now (' + ', '.join(sorted(usable)) + ': busy, cooling or below the context '
                                 'floor). Try again later, or leave the picture out.')
    return {**arguments, 'worker_route': chosen}


def _route(route):
    """A named connection, or none: the role's default connection (Source217)."""
    return {} if route is None else {'model_route_ref': route}


def step_id(parent, command_id, name, arguments):
    """Same request, same command_id and same step arguments: the same id, so a finished step replays exactly."""
    material = json.dumps([parent.operation_id, parent.workload_id, parent.workload_attempt, command_id, name,
                           arguments], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return 'start-change-' + hashlib.sha256(material.encode()).hexdigest()[:40]


def _plain(value):
    """A result read back from a receipt is frozen; the tool's own result is plain JSON."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


class ProjectNameTaken(ValueError):
    """Source259 (PR5H): earlier work holds this project's agent ids, so its create steps would be refused. Nothing
    was created. The free name is in the text; the typed next step lets the host's one continue (Source243) take it."""

    def __init__(self, project, taken, free):
        self.next_step = {'tool_id': START_CHANGE_TOOL_ID, 'action': 'start_change', 'covered': free is not None}
        super().__init__(
            f"Project name {project!r} is already used by earlier work: {', '.join(taken)} already exist with other "
            "settings, so this change can't make them. Nothing was created. "
            + (f"Call start_change again with the same arguments and project {free!r}; the copy-in replays."
               if free is not None else "Call start_change again with a new project name."))


def _creates(steps):
    return [(name, tool_id, step_arguments) for name, tool_id, step_arguments in steps if tool_id == _CREATE]


def _taken(runner, steps):
    """The agent ids and the workflow id this change would create that earlier work holds. A create this request
    already ran with these exact arguments is this change's own, and replays."""
    return list(runner.in_use([step_arguments['capsule_id'] for name, tool_id, step_arguments in _creates(steps)
                               if not runner.ran(name, tool_id, step_arguments)])) + _workflow_held(runner, steps)


def _workflow_held(runner, steps, *, replay=True):
    """Source303: the project name is also the workflow id, so a workflow earlier work made under it holds the name.
    Without this check the create was refused only after this request had reserved that other workflow."""
    return ['workflow ' + workflow_id for name, tool_id, step_arguments in steps if name == 'workflow'
            and not (replay and runner.ran(name, tool_id, step_arguments))
            for workflow_id in runner.workflows_in_use([step_arguments['workflow_id']])]


def _free_project(runner, arguments, seed):
    """The first project-N (N = 2..99) none of whose agent ids is held, within the 48-character name bound."""
    for number in range(2, 100):
        suffix = f'-{number}'
        candidate = arguments['project'][:48 - len(suffix)].rstrip('-') + suffix
        steps = plan({**arguments, 'project': candidate}, seed)
        if (not runner.in_use([step_arguments['capsule_id'] for _name, _tool, step_arguments in _creates(steps)])
                and not _workflow_held(runner, steps, replay=False)):
            return candidate
    return None


_NEXT_AFTER_REFUSAL = ('Nothing after the refused step ran and nothing was undone. Fix what the reason says and call '
                       'start_change again with the same command_id: finished steps replay, the corrected step runs. '
                       'A step refused with unchanged arguments is refused again.')


def _given_route(outcome):
    """Source267: the connection a create saved on the agent, read from that create's own result."""
    result = _plain(outcome.result)
    result = result.get('result', result) if isinstance(result, Mapping) else None
    capsule = result.get('capsule') if isinstance(result, Mapping) else None
    if not isinstance(capsule, Mapping):
        return 'connection not shown'
    return capsule.get('model_route_ref') or "its role's default connection"


def _stopped_next(runner, arguments, seed, made, refused):
    """Source267: after agents were made, a fix that changes an agent needs a free project name (the same name would
    be refused as taken); review independence is fixed with reviewer_routes. Read-only."""
    if not made:
        return _NEXT_AFTER_REFUSAL
    free = _free_project(runner, arguments, seed)
    agents = ', '.join(f'{capsule_id} ({route})' for capsule_id, route in made)
    retry = (f'call start_change again with the corrected arguments, the same command_id and project {free!r}.'
             if free is not None else 'call start_change again with a new project name.')
    text = (f'Nothing after the refused step ran and nothing was undone. This change already made {agents}. To fix '
            'only the refused step, call start_change again with the same command_id and project: finished steps '
            'replay. A step refused with unchanged arguments is refused again, so when the fix is not in that '
            "step's own arguments, or changes an agent's settings (a connection, the reviewers or the research), it "
            'needs new agents: ' + retry)
    if 'reviewer_not_independent' in json.dumps(refused.get('reason'), default=str):
        tried = [route for capsule_id, route in made if capsule_id.startswith(arguments['project'] + '-reviewer')]
        text += (' A reviewer must use a different model from the work it reviews: give reviewer_routes (instead of '
                 'default_reviewer), a route_ref from application.models.fleet routes whose model differs from each '
                 'connection above. The reviewer '
                 'connection tried was ' + (', '.join(tried) or 'none') + '; any other is checked only when the '
                 'workflow step runs.')
    return text


def handle(context, arguments):
    """The tool handler. `context.start_change` is the executor's host-only step runner; arguments never reach it.
    Source338a (B1, B10): the rows its steps leave (agents made, their routes) carry the chat's tool call and the
    project's workflow name, and a started workflow leaves one row tying it to that call."""
    from .model_call_watch import app_log
    from .operation_debug_log import link_ids, task_ids
    project = arguments.get('project') if isinstance(arguments, Mapping) else None
    # L8: the model's project name enters the rows only once it passes the tool's own name check (_check's _NAME).
    project = project if isinstance(project, str) and _NAME.match(project) else None
    ids = {'workflow_id': project, **{key: getattr(context, key, None)
                                      for key in ('operation_id', 'workload_id', 'invocation_id', 'lease_id')}}
    with task_ids(**ids):
        outcome = _handle(context, arguments)
        if isinstance(outcome, Mapping) and outcome.get('status') == 'started':
            link_ids(app_log(), link='workflow_started_by_tool_call', component='harness.start-change', ids=ids,
                     parent={key: ids[key] for key in ('operation_id', 'invocation_id') if ids.get(key)},
                     child={'workflow_id': outcome.get('workflow_id'), 'run_id': outcome.get('run_id')})
        return outcome


def _handle(context, arguments):
    from .mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
    runner = getattr(context, 'start_change', None)
    if runner is None:
        raise PermissionError('start_change runs only as a model tool call')
    _check(arguments)
    # Read-only: Full auto, copy-in switch (with a folder), an action left, the follow-up rule. Plain words.
    try:
        check = runner.preflight()
    except PermissionError as off:
        # Source309b: follow-up work by itself is switched off. Nothing is made; the call is saved as a suggestion
        # the person can start with one press. When it can't be saved, the plain refusal stands.
        root_id = getattr(off, 'follow_up_root_id', None)
        suggest = getattr(runner, 'suggest', None)
        saved = suggest(root_id, arguments.get('reason')) if root_id and suggest is not None else None
        if saved is None:
            raise
        return saved
    # Source309a: the cleaned reason of follow-up work started by itself, when this turn's tool offers the field.
    follow_up = check.get('follow_up_reason') if isinstance(check, Mapping) else None
    ignored = {}
    if arguments.get('reason') and not (isinstance(check, Mapping) and check.get('follow_up') is True):
        from .task_execution_authorization import REASON_IGNORED
        ignored = {'reason_ignored': REASON_IGNORED}
    if (not arguments.get('test_command') and host_adds_review(arguments)
            and getattr(runner, 'default_reviewer_available', lambda: True)() is False):
        raise NothingChecksTheChange()  # Phase 2 (start_change :53): before any agent is made.
    arguments = _picture_worker_route(runner, arguments)  # markfix1: before any agent is made.
    done, made = [], []  # Source267: made lists the agents this call made or replayed, with their connections.

    def run(name, tool_id, step_arguments):
        try:
            outcome = runner.run(name, tool_id, step_arguments)
        except MediatedToolExecutionError as error:
            refused = {'step': name, 'tool_id': tool_id, 'arguments': step_arguments,
                       'reason': _plain(error.failure_detail) or str(error),
                       'receipt': None if error.receipt is None else error.receipt.terminal_event_hash}
            return None, refused
        except MediatedToolApprovalRequired:
            return None, {'step': name, 'tool_id': tool_id, 'arguments': step_arguments,
                          'reason': 'This step needs the person\'s approval; the grant for this message does not '
                                    'cover it. The steps above are done; nothing after this ran.'}
        done.append({'step': name, 'tool_id': tool_id, 'receipt': outcome.receipt.terminal_event_hash,
                     'replayed': outcome.receipt.replayed})
        if tool_id == _CREATE:
            made.append((step_arguments['capsule_id'], _given_route(outcome)))
        return outcome, None

    seed, refused = None, None
    if 'folder' in arguments:  # Source217: a blank project has nothing to copy in.
        capture, refused = run('capture', _CAPTURE, {'payload': {
            'action': 'checkpoint_capture', 'root': arguments['folder'], 'selected_paths': list(arguments['paths'])}})
        if refused is None:
            result = capture.result.get('result', capture.result)
            seed = result.get('snapshot_id') if isinstance(result, Mapping) else None
            if not isinstance(seed, str):
                raise RuntimeError('The capture returned no checkpoint id')
    if refused is None:
        steps = plan(arguments, seed)
        taken = _taken(runner, steps)  # Source259: before any create, so a held name makes nothing.
        if taken:
            raise ProjectNameTaken(arguments['project'], taken, _free_project(runner, arguments, seed))
        last = None
        for name, tool_id, step_arguments in steps:
            last, refused = run(name, tool_id, step_arguments)
            if refused is not None:
                break
    if refused is not None:
        return {'status': 'stopped', 'steps_done': done, 'refused': refused, **ignored,
                'next': _stopped_next(runner, arguments, seed, made, refused)}
    project = arguments['project']
    return {'status': 'started', 'steps_done': done, 'workflow_id': project, 'run_id': project + '-run',
            'project_owner': project + '-owner', 'run': _plain(last.result), **ignored,
            **({'follow_up': {'reason': follow_up}} if follow_up else {}),
            'next': 'The workflow runs in the background; its result comes back to you when it finishes.'}
