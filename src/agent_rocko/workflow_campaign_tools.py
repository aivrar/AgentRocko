"""Versioned campaign controls; legacy tool definitions remain unchanged."""


DECISIONS = {
    'type': 'array', 'maxItems': 64, 'items': {
        'type': 'object', 'additionalProperties': False,
        'required': ['suggestion_id', 'disposition', 'rationale'],
        'properties': {
            'suggestion_id': {'type': 'string', 'minLength': 64, 'maxLength': 64},
            'disposition': {'type': 'string', 'enum': ['accept', 'reject']},
            'rationale': {'type': 'string', 'minLength': 1, 'maxLength': 4096},
            'workload_id': {'type': 'string', 'minLength': 1, 'maxLength': 128,
                            'description': 'Required only for accept; existing task reopens its owner.'},
        },
    },
}


def extend_campaign_request(tool_id, request):
    if tool_id == 'application.orchestrators.create_workflow':
        request['schema']['properties']['campaign'] = {
            'type': 'object', 'additionalProperties': False,
            'required': ['campaign_id', 'expected_version'],
            'properties': {
                'campaign_id': {'type': 'string', 'minLength': 1, 'maxLength': 128},
                'expected_version': {'type': 'integer', 'minimum': 0, 'maximum': 15},
                'max_versions': {'type': 'integer', 'minimum': 1, 'maximum': 16},
                'decisions': DECISIONS,
                'rationale': {'type': 'string', 'minLength': 1, 'maxLength': 4096},
            },
            'description': 'Optional continuing campaign: expected_version=0 creates its plan, '
                'max_versions defaults to8. After each reviewed workflow, read application.orchestrators.read '
                'with payload_json={"action":"campaign","workflow_id":"<current ID>"}. '
                'Decide EVERY exact suggestion with a scope rationale. To accept required work, create '
                'a fresh workflow ID, pass the current expected_version, full updated workloads and unchanged '
                'policy. Retain existing worker IDs; assign accepted tasks to an existing owner or new worker. '
                'Unchanged workers reuse verified outputs; all reviewers inspect the current full plan. '
                'Then run_workflow. No new time/continuation budget. Cannot combine with repeat or revision_source.',
        }
        request['description'] += (' For an evolving task, use campaign to continue the same bounded plan. '
            'An accepted child workflow does not complete its campaign: decide suggestions, run required '
            'next work, then explicitly finish_campaign only after current review and clear resources.')
    elif tool_id == 'application.orchestrators.control_workflow':
        props = request['schema']['properties']
        props['control']['enum'].append('finish_campaign')
        props.update({
            'expected_version': {'type': 'integer', 'minimum': 1, 'maximum': 16},
            'decisions': DECISIONS,
            'rationale': {'type': 'string', 'minLength': 1, 'maxLength': 4096},
        })
        request['description'] += (' finish_campaign requires the exact current workflow_id, expected_version, '
            'rationale and decisions for every current suggestion (reject only). Accepting a required '
            'suggestion requires create_workflow with the next campaign version and fresh independent review '
            'before finishing. Read campaign first; never complete based only on a worker claim.')
    return request


# Source302 (item 2 part 2): the lead decides each suggestion a review made, and the person sees each decision and its
# reason. A campaign decides its suggestions with finish_campaign instead.
SUGGESTION_DECISIONS_DISCOVERY = 111
SUGGESTION_DISPOSITIONS = ('take', 'follow_up', 'leave')
SUGGESTION_DECISIONS = {
    'type': 'array', 'minItems': 1, 'maxItems': 64, 'items': {
        'type': 'object', 'additionalProperties': False,
        'required': ['suggestion_id', 'disposition', 'rationale'],
        'properties': {
            'suggestion_id': {'type': 'string', 'minLength': 64, 'maxLength': 64},
            'disposition': {'type': 'string', 'enum': list(SUGGESTION_DISPOSITIONS),
                            'description': 'take: start it now as a new change; follow_up: worth doing later; '
                                           'leave: not worth doing.'},
            'rationale': {'type': 'string', 'minLength': 1, 'maxLength': 1024},
        },
    },
}


# Source314a (TRIAL16; the user's rule: a recommendation is added or rejected). Before this, all three words only
# wrote a record: "take" started nothing and "follow_up" left the person two lines of text. From discovery 118 there
# are two outcomes. take = added, accepted only together with work that does it, named in work and checked by the
# host. leave = rejected, with its reason. follow_up is not offered; SUGGESTION_DISPOSITIONS keeps it only because
# records saved before this hold it.
SUGGESTION_ADDED_DISCOVERY = 118
SUGGESTION_CHOICES = ('take', 'leave')
SUGGESTION_DECISIONS_V2 = {
    'type': 'array', 'minItems': 1, 'maxItems': 64, 'items': {
        'type': 'object', 'additionalProperties': False,
        'required': ['suggestion_id', 'disposition', 'rationale'],
        'properties': {
            'suggestion_id': {'type': 'string', 'minLength': 64, 'maxLength': 64},
            'disposition': {'type': 'string', 'enum': list(SUGGESTION_CHOICES),
                            'description': 'take: added; needs work. leave: rejected, with the reason.'},
            'rationale': {'type': 'string', 'minLength': 1, 'maxLength': 1024},
            'work': {'type': 'string', 'minLength': 1, 'maxLength': 128,
                     'description': 'With take: the workflow_id of the job you started for it, or the suggestion_id '
                                    'the host returned when it saved your call for the person to start.'},
        },
    },
}
ADDED_HOW = ('Either start the work now (start_change or create_workflow with reason) and decide again with take and '
             'work naming it, or reject the recommendation: leave, with the reason.')
ADDED_NEEDS_WORK = ('take means added, and added is accepted only with work that does it. Nothing was recorded. '
                    + ADDED_HOW)
FOLLOW_UP_GONE = ('follow_up is no longer a choice: a recommendation is added or rejected. Nothing was recorded. '
                  + ADDED_HOW)


def extend_suggestion_decisions(tool_id, request, *, added=True, same_copy=False):
    if tool_id == 'application.orchestrators.control_workflow' and added:
        props = request['schema']['properties']
        props['control']['enum'].append('decide_suggestions')
        props['suggestion_decisions'] = SUGGESTION_DECISIONS_V2
        request['description'] += (
            ' When a workflow that is not a campaign has finished, read it: suggestion_decisions.to_decide lists '
            "its reviews' recommendations. Decide EVERY one in one call with control decide_suggestions. Each ends "
            'one of two ways, with a one-line reason the person sees. take = added: first start the work that does '
            + ('it (create_workflow under the same project owner with reason, for a fix to the files this job '
               'accepted: its jobs start from the project copy, which holds them; start_change only for new work in a '
               'NEW project, which does not hold them), then give work: the new job\'s workflow_id, or the '
               if same_copy else  # merge1: from discovery 125
               'it (start_change or create_workflow with reason), then give work: the new job\'s workflow_id, or the ')
            +
            'suggestion_id the host returned if it saved your call for the person to start. The host checks that '
            'work exists; without it the decision is refused. leave = rejected. There is no "later": a '
            'recommendation worth doing is added now, anything else is rejected with its reason.')
    elif tool_id == 'application.orchestrators.control_workflow':
        props = request['schema']['properties']
        props['control']['enum'].append('decide_suggestions')
        props['suggestion_decisions'] = SUGGESTION_DECISIONS
        request['description'] += (
            ' When a workflow that is not a campaign has finished, read it: suggestion_decisions.to_decide lists '
            "its reviews' suggestions. Decide EVERY one in one call with control decide_suggestions: take (start "
            'it now as a new change), follow_up (worth doing later) or leave, each with a one-line reason the '
            'person sees. Suggestions left undecided are shown to the person as not decided.')
    return request


def added_work(named, workflow_id, *, root, card, made, started):
    """Source314a: the work a take names, checked. `root` is the request's record (None for a job no request
    owns), `card` the saved suggestion of that id or None, `made` whether a workflow of that id exists, `started`
    whether it was asked to run. Accepted: the card this job's own result turn saved for the person, or another job
    of the same request, made after this one and started. Returns the fields the decision keeps; refuses in plain
    words with what to do instead."""
    refusal = ValueError(f'work names {named!r}, which is not a job or a saved suggestion made for this request '
                         f'after {workflow_id} finished. Nothing was recorded. ' + ADDED_HOW)
    if named.startswith('fu-'):
        if (card is None or root is None or card['root_id'] != root['root_id'] or card['state'] == 'expired'
                or card['request_id'] != root['turns'].get(workflow_id)):
            raise refusal
        return {'work': named, 'work_kind': 'card'}
    if not made or named == workflow_id:
        raise refusal
    if root is not None:
        order = list(root['workflows'])
        if (named not in order or workflow_id not in order or order.index(named) < order.index(workflow_id)
                or 'parent' in root['workflows'][named]):
            raise refusal
    if not started:
        raise ValueError(f'work names {named!r}, a job that was made but never asked to run, so nothing is being '
                         'done yet. Nothing was recorded. Start it (run_workflow), then decide again with take and '
                         'work naming it; or reject the recommendation: leave, with the reason.')
    return {'work': named, 'work_kind': 'job'}


def extend_brief(tool_id, request):
    """Source311a: from discovery 117 create_workflow takes brief, and control_workflow takes control brief with
    brief and/or wrap_up."""
    from .task_brief import BRIEF_CONTROL_NOTE, BRIEF_SCHEMA, WRAP_UP_SCHEMA
    props = request['schema']['properties']
    if tool_id == 'application.orchestrators.create_workflow':
        props['brief'] = dict(BRIEF_SCHEMA)
    if tool_id == 'application.orchestrators.control_workflow':
        props['control']['enum'].append('brief')
        props['brief'] = dict(BRIEF_SCHEMA)
        props['wrap_up'] = dict(WRAP_UP_SCHEMA)
        request['description'] += BRIEF_CONTROL_NOTE
    return request


def validate_suggestion_decisions(values, suggestions, *, work=None):
    """Every suggestion decided exactly once, with a known disposition and a short reason. Returns
    [{suggestion_id, title, disposition, rationale}] in the suggestions' order.
    Source314a: `work` is the host's check of the work a take names: it returns {'work', 'work_kind'} for the row
    or refuses. With it, the choices are take (with work) and leave. Without it the call is being compared with
    decisions already saved: every word a saved record can hold is read, and nothing is checked again."""
    from .workflow_revisions import suggestion_id
    available = {suggestion_id(task): task for task in suggestions}
    if type(values) is not list or not 0 < len(values) <= 64:
        raise ValueError('suggestion_decisions must list 1 to 64 decisions')
    chosen = {}
    for value in values:
        if type(value) is not dict or set(value) - {'work'} != {'suggestion_id', 'disposition', 'rationale'}:
            raise ValueError('each suggestion decision has suggestion_id, disposition and rationale, and work '
                             'with take')
        digest = value['suggestion_id']
        if not isinstance(digest, str) or digest not in available or digest in chosen:
            raise ValueError('a suggestion decision names an unknown or repeated suggestion')
        if work is not None and value['disposition'] == 'follow_up':
            raise ValueError(FOLLOW_UP_GONE)
        if value['disposition'] not in (SUGGESTION_DISPOSITIONS if work is None else SUGGESTION_CHOICES):
            raise ValueError('disposition must be take or leave')
        reason = value['rationale']
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1024:
            raise ValueError('each suggestion decision needs a reason of at most 1024 characters')
        named = value.get('work')
        if named is not None and (not isinstance(named, str) or not 0 < len(named) <= 128):
            raise ValueError('work is the id of a job or of a saved suggestion, at most 128 characters')
        chosen[digest] = value
    missing = [digest for digest in available if digest not in chosen]
    if missing:
        raise ValueError(f'decide every suggestion in one call: {len(missing)} of {len(available)} not decided')
    rows = []
    for digest in available:  # Checked only once the whole call is well formed, so a refusal names one thing.
        value = chosen[digest]
        row = {'suggestion_id': digest, 'title': str(available[digest].get('title', ''))[:160],
               'disposition': value['disposition'], 'rationale': value['rationale']}
        if value['disposition'] == 'take' and work is not None:
            if value.get('work') is None:
                raise ValueError(ADDED_NEEDS_WORK)
            row.update(work(value['work']))
        elif value['disposition'] == 'take' and value.get('work') is not None:
            row['work'] = value['work']
        rows.append(row)  # work beside leave is ignored, not refused: a refusal costs a whole turn for nothing.
    return rows
