// Person-only skill lifecycle controls. Every form sends one exact request for the signed-in owner; nothing
// here qualifies, activates or publishes by itself, and a result counts only when the saved answer confirms it.
const ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const RUN_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const LOWER_ID = /^[a-z0-9][a-z0-9._-]{0,127}$/;
const TOOL = /^[A-Za-z0-9_.-]{1,128}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const ROUTE_PREFIX = 'model-route:';
const NOT_CONFIRMED = 'Result was not confirmed. Retry the exact request.';

const isRoute = value => ID.test(value) && value.startsWith(ROUTE_PREFIX) && ID.test(value.slice(ROUTE_PREFIX.length));
const same = (left, right) => Array.isArray(left) && left.length === right.length &&
  [...left].sort().every((value, index) => value === [...right].sort()[index]);
const quiet = result => result.activation_performed === false && result.publication_performed === false;

// Field names, bounds and confirmation keys mirror the backend request and result contracts exactly.
const ACTIONS = [
  {
    action: 'admit_failure_case', title: 'Admit a blocked task as a failure case',
    note: 'Saves one blocked, clear task with a rejecting review as replay evidence. No training is performed.',
    fields: [
      { name: 'workflow_id', label: 'Blocked task ID', kind: 'id', pattern: ID },
      { name: 'expected_revision', label: 'Task revision', kind: 'revision' },
      { name: 'split', label: 'Curriculum split', kind: 'choice', options: [['development', 'Development'], ['held_out', 'Held out']] },
    ],
    confirmed: (result, request) => result.training_performed === false && typeof result.case_sha256 === 'string' &&
      SHA256.test(result.case_sha256) && result.case?.case_id === 'workflow/' + request.workflow_id && result.case.split === request.split,
    ids: result => [['Failure case ID', result.case.case_id], ['Split', result.case.split], ['Case SHA-256', result.case_sha256]],
  },
  {
    action: 'evaluate_skill_candidate', title: 'Run the paired suite on one model route',
    note: 'Calls the chosen model route and saves the results as evidence only. It does not qualify the candidate. Name the independent reviewer agent that will sign the review; it cannot be you, Rocko, or the skill\'s proposer or importer. To approve qualifying, that reviewer writes the exact token shown in the result in its review summary.',
    fields: [
      { name: 'artifact_id', label: 'Learned artifact ID', kind: 'id', pattern: ID },
      { name: 'model_route_ref', label: 'Model route reference', kind: 'route' },
      { name: 'run_id', label: 'New run ID', kind: 'id', pattern: RUN_ID },
      { name: 'reviewer_capsule_id', label: 'Independent reviewer agent ID (required when signed in through the local UI)', kind: 'id', pattern: LOWER_ID, optional: true },
    ],
    confirmed: (result, request) => result.artifact_id === request.artifact_id && result.run_id === request.run_id &&
      result.model_route_ref === request.model_route_ref && result.qualified === false &&
      result.qualification_performed === false && result.activation_performed === false,
    ids: result => [['Run ID', result.run_id], ['Artifact ID', result.artifact_id], ['Gate ID', result.gate_id],
      ['Reviewer', result.reviewer_id], ['Run SHA-256', result.run_sha256], ['Reviewer must write exactly', typeof result.run_sha256 === 'string' ? `approve-qualify:${result.run_sha256}` : undefined], ['Cases', result.case_count], ['Baseline accepted', result.baseline_accepted],
      ['Candidate accepted', result.candidate_accepted], ['Wins', result.wins], ['Losses', result.losses]],
  },
  {
    action: 'qualify_skill_candidate', title: 'Qualify from a saved suite run',
    note: 'Qualifies from one saved run and admitted failure cases, in the name of the run\'s reviewer. Give that reviewer\'s saved, approved review whose summary contains exactly approve-qualify:<run SHA-256>; the SHA-256 alone, or an approve-publish token, is refused. It never starts a canary, activates or publishes.',
    fields: [
      { name: 'artifact_id', label: 'Learned artifact ID', kind: 'id', pattern: ID },
      { name: 'run_id', label: 'Saved run ID', kind: 'id', pattern: RUN_ID },
      { name: 'failure_case_ids', label: 'Failure case IDs (comma-separated, 1 to 32)', kind: 'list', pattern: ID, minimum: 1, maximum: 32 },
      { name: 'review_operation_id', label: "Reviewer's saved review: operation ID (required when signed in through the local UI)", kind: 'id', pattern: ID, optional: true },
      { name: 'review_workload_id', label: "Reviewer's saved review: task ID (with the operation ID; required when signed in through the local UI)", kind: 'id', pattern: ID, optional: true },
    ],
    confirmed: (result, request) => result.artifact_id === request.artifact_id && result.run_id === request.run_id &&
      result.qualified === true && result.status === 'qualified' && result.canary_started === false && quiet(result) &&
      same(result.failure_case_ids, request.failure_case_ids),
    ids: result => [['Artifact ID', result.artifact_id], ['Run ID', result.run_id], ['Gate ID', result.gate_id],
      ['Reviewer', result.reviewer_id], ['Failure case IDs', result.failure_case_ids.join(', ')],
      ['Replay IDs', Array.isArray(result.replay_ids) ? result.replay_ids.join(', ') : undefined]],
  },
  {
    action: 'begin_skill_canary', title: 'Begin a canary',
    note: 'Only the listed assignments observe the qualified candidate. It never activates or publishes.',
    fields: [
      { name: 'artifact_id', label: 'Learned artifact ID', kind: 'id', pattern: ID },
      { name: 'assignment_ids', label: 'Assignment IDs (comma-separated, 3 to 256)', kind: 'list', pattern: ID, minimum: 3, maximum: 256 },
    ],
    confirmed: (result, request) => result.artifact_id === request.artifact_id && result.status === 'canary' &&
      quiet(result) && same(result.assignment_ids, request.assignment_ids),
    ids: result => [['Artifact ID', result.artifact_id], ['Assignment IDs', result.assignment_ids.join(', ')],
      ['Pending assignments', result.pending_assignments]],
  },
  {
    action: 'record_skill_canary_result', title: 'Record one canary result',
    note: 'Reports one assignment. A failing result rejects the candidate. It never activates or publishes.',
    fields: [
      { name: 'artifact_id', label: 'Learned artifact ID', kind: 'id', pattern: ID },
      { name: 'assignment_id', label: 'Assignment ID', kind: 'id', pattern: ID },
      { name: 'passed', label: 'Canary result', kind: 'passed', options: [['', 'Choose a result'], ['pass', 'Pass'], ['fail', 'Fail']] },
      { name: 'evidence_sha256', label: 'Evidence SHA-256', kind: 'sha256' },
    ],
    confirmed: (result, request) => result.artifact_id === request.artifact_id && result.assignment_id === request.assignment_id &&
      result.passed === request.passed && result.evidence_sha256 === request.evidence_sha256 && quiet(result),
    ids: result => [['Artifact ID', result.artifact_id], ['Assignment ID', result.assignment_id],
      ['Recorded result', result.passed ? 'pass' : 'fail'], ['Pending assignments', result.pending_assignments],
      ['Passed assignments', result.passed_assignments], ['Failed assignments', result.failed_assignments],
      ['Ready to activate', result.ready_to_activate]],
  },
  {
    action: 'activate_skill', title: 'Activate a skill',
    note: 'Activates a canary whose every assignment passed. It never publishes the skill.',
    fields: [{ name: 'artifact_id', label: 'Learned artifact ID', kind: 'id', pattern: ID }],
    confirmed: (result, request) => result.artifact_id === request.artifact_id && result.status === 'active' &&
      result.activation_performed === true && result.publication_performed === false,
    ids: result => [['Artifact ID', result.artifact_id], ['Passed assignments', result.passed_assignments],
      ['Assignments', result.assignment_count]],
  },
  {
    action: 'publish_active_skill', title: 'Publish an active skill',
    note: 'Publishes one active skill for exact roles, authorities and tools. The gate reviewer is recorded as reviewer, through its saved, approved review whose summary contains exactly approve-publish:<publication SHA-256>; the SHA-256 alone, or an approve-qualify token, is refused. A refusal shows the exact token to give the reviewer.',
    fields: [
      { name: 'package_id', label: 'Package ID', kind: 'id', pattern: LOWER_ID },
      { name: 'artifact_id', label: 'Learned artifact ID', kind: 'id', pattern: ID },
      { name: 'allowed_roles', label: 'Allowed roles (comma-separated, 1 to 16)', kind: 'list', pattern: LOWER_ID, minimum: 1, maximum: 16 },
      { name: 'required_authorities', label: 'Required authorities (comma-separated, 1 to 16)', kind: 'list', pattern: LOWER_ID, minimum: 1, maximum: 16 },
      { name: 'approved_tools', label: 'Approved tools (comma-separated, up to 16, may be empty)', kind: 'list', pattern: TOOL, minimum: 0, maximum: 16 },
      { name: 'review_operation_id', label: "Reviewer's saved review: operation ID (required when signed in through the local UI)", kind: 'id', pattern: ID, optional: true },
      { name: 'review_workload_id', label: "Reviewer's saved review: task ID (with the operation ID; required when signed in through the local UI)", kind: 'id', pattern: ID, optional: true },
    ],
    confirmed: (result, request) => result.artifact_id === request.artifact_id && result.package_id === request.package_id &&
      result.status === 'active' && result.publication_performed === true && result.activation_performed === false &&
      same(result.allowed_roles, request.allowed_roles) && same(result.required_authorities, request.required_authorities) &&
      same(result.approved_tools, request.approved_tools),
    ids: result => [['Artifact ID', result.artifact_id], ['Package ID', result.package_id], ['Skill', result.skill_name],
      ['Skill version', result.skill_version], ['Reviewer', result.reviewer_id], ['Review SHA-256', result.review_sha256],
      ['Publication SHA-256', result.publication_sha256]],
  },
];

export function createSkillLifecyclePanel({ governanceClient, owner, visible = () => true }) {
  const node = (tag, text = '') => {
    const value = document.createElement(tag); value.textContent = text; return value;
  };
  const field = (label, input) => {
    if (input.type === 'checkbox') {
      const wrap = node('label'); wrap.className = 'creator-check';
      input.className = 'creator-checkbox'; input.setAttribute('aria-label', label);
      wrap.append(input, node('span', label)); return wrap;
    }
    const wrap = node('label', label); wrap.className = 'work-stack';
    input.className = 'creator-input'; input.setAttribute('aria-label', label); wrap.append(input); return wrap;
  };
  const element = node('details'); element.className = 'panel work-stack';
  element.append(node('summary', 'Qualify and publish a skill (you only)'));
  element.append(node('p', 'Each step is your own action for this agent and is never taken by a model. Enter the exact IDs returned by earlier steps. A step counts only when its saved result is shown here.'));
  let disposed = false;
  // One request at a time for the whole panel: all seven forms share this in-flight state.
  let busy = false, controller = null, epoch = 0, active = null;
  const forms = [];
  const syncAll = () => { for (const item of forms) item.sync(); };

  const readField = (spec, input) => {
    const raw = input.value.trim();
    if (spec.kind === 'list') {
      // Comma-separated, trimmed, empties dropped.
      const items = raw.split(',').map(item => item.trim()).filter(item => item.length > 0);
      if (items.length < spec.minimum || items.length > spec.maximum) throw new Error(`${spec.label}: enter ${spec.minimum} to ${spec.maximum} entries.`);
      if (items.some(item => !spec.pattern.test(item))) throw new Error(`${spec.label}: an entry is not a valid identifier.`);
      if (new Set(items).size !== items.length) throw new Error(`${spec.label}: remove the repeated entry.`);
      return items;
    }
    if (spec.kind === 'revision') {
      const value = /^[1-9][0-9]{0,15}$/.test(raw) ? Number(raw) : 0;
      if (!Number.isSafeInteger(value) || value < 1) throw new Error(`${spec.label}: enter a whole number of 1 or more.`);
      return value;
    }
    if (spec.kind === 'passed') {
      if (raw !== 'pass' && raw !== 'fail') throw new Error(`${spec.label}: choose pass or fail.`);
      return raw === 'pass';
    }
    if (spec.kind === 'choice') {
      if (!spec.options.some(([value]) => value === raw)) throw new Error(`${spec.label}: choose one of the listed values.`);
      return raw;
    }
    if (spec.kind === 'sha256') {
      if (!SHA256.test(raw)) throw new Error(`${spec.label}: enter 64 lowercase hexadecimal characters.`);
      return raw;
    }
    if (spec.kind === 'route') {
      if (!isRoute(raw)) throw new Error(`${spec.label}: enter an exact route reference starting with ${ROUTE_PREFIX}`);
      return raw;
    }
    if (!spec.pattern.test(raw)) throw new Error(`${spec.label}: enter a valid identifier.`);
    return raw;
  };

  for (const spec of ACTIONS) {
    const section = node('section'); section.className = 'work-stack';
    section.append(node('strong', spec.title), node('p', spec.note));
    const form = node('form'); form.className = 'work-stack';
    const inputs = [];
    for (const item of spec.fields) {
      let input;
      if (item.options) {
        input = node('select');
        for (const [value, label] of item.options) { const option = node('option', label); option.value = value; input.append(option); }
      } else {
        input = node('input'); input.type = 'text'; input.autocomplete = 'off'; input.spellcheck = false;
        if (item.kind === 'revision') { input.inputMode = 'numeric'; input.maxLength = 16; }
        else if (item.kind === 'sha256') input.maxLength = 64;
        else if (item.kind === 'route') input.placeholder = ROUTE_PREFIX + '...';
      }
      inputs.push(input); form.append(field(item.label, input));
    }
    const ok = node('input'); ok.type = 'checkbox';
    const submit = node('button', spec.title); submit.type = 'submit'; submit.className = 'button secondary'; submit.disabled = true;
    const discard = node('button', 'New draft'); discard.type = 'button'; discard.className = 'button secondary'; discard.hidden = true;
    const actions = node('div'); actions.className = 'creator-actions'; actions.append(submit, discard);
    const status = node('p'); status.className = 'inline-notice'; status.setAttribute('aria-live', 'polite');
    const error = node('p'); error.className = 'inline-error'; error.setAttribute('role', 'alert'); error.hidden = true;
    const outcome = node('div'); outcome.className = 'work-stack'; outcome.hidden = true;
    form.append(field('I confirm: ' + spec.title, ok), actions, status, error, outcome);
    section.append(form); element.append(section);
    let pending = null;
    const sync = () => {
      for (const input of inputs) input.disabled = busy || !!pending;
      ok.disabled = busy;
      submit.disabled = busy || !ok.checked || disposed;
      submit.textContent = busy ? (active === form ? 'Sending...' : 'Another step is sending...') : pending ? 'Retry exact request' : spec.title;
      discard.hidden = !pending; discard.disabled = busy;
      form.setAttribute('aria-busy', String(busy && active === form));
    };
    const fail = message => { error.textContent = message; error.hidden = false; };
    ok.addEventListener('change', sync);
    discard.addEventListener('click', () => {
      if (busy) return;
      pending = null; ok.checked = false; error.textContent = ''; error.hidden = true; status.textContent = '';
      outcome.replaceChildren(); outcome.hidden = true; sync();
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (busy || !ok.checked || disposed) return;
      error.textContent = ''; error.hidden = true;
      if (!visible()) { fail('Open this view before sending.'); return; }
      let version = null;
      try {
        if (!pending) {
          const draft = { action: spec.action, capsule_id: owner };
          // An optional field left blank is not sent at all.
          spec.fields.forEach((item, index) => { if (!item.optional || inputs[index].value.trim()) draft[item.name] = readField(item, inputs[index]); });
          if (('review_operation_id' in draft) !== ('review_workload_id' in draft)) throw new Error('Enter both saved review IDs, or leave both blank.');
          pending = draft;
        }
        version = ++epoch; const request = structuredClone(pending);
        controller = new AbortController(); busy = true; active = form; outcome.replaceChildren(); outcome.hidden = true;
        status.textContent = 'Sending the exact request...'; syncAll();
        const result = await governanceClient.manageOrchestrator(request, { signal: controller.signal });
        if (version !== epoch || disposed) return;
        let confirmed = false;
        try { confirmed = typeof result.replayed === 'boolean' && spec.confirmed(result, request) === true; } catch { confirmed = false; }
        if (!confirmed) throw new Error(NOT_CONFIRMED);
        pending = null; ok.checked = false;
        const rows = [['Status', result.status], ['Replayed', result.replayed ? 'yes (already saved; nothing new was done)' : 'no'],
          ...spec.ids(result), ['Next step', result.next_step]];
        for (const [label, value] of rows) {
          if (value === undefined || value === null || value === '') continue;
          outcome.append(node('p', `${label}: ${String(value)}`));
        }
        outcome.hidden = false;
        status.textContent = (result.replayed ? 'Already saved: ' : 'Confirmed: ') + spec.title + '.';
      } catch (failure) {
        if (version === null || version === epoch) {
          if (version !== null) status.textContent = 'Not confirmed. Retry the exact request, or start a new draft.';
          fail(failure?.name === 'AbortError' ? NOT_CONFIRMED : failure?.message || String(failure));
        }
      } finally {
        // Only the request that took the panel-wide slot releases it.
        if (version === epoch) { busy = false; controller = null; active = null; }
        if (version === null || version === epoch) syncAll();
      }
    });
    forms.push({
      sync,
      suspend() {
        if (pending) status.textContent = 'Not confirmed. Retry the exact request when ready.';
        sync();
      },
    });
    sync();
  }
  return {
    element,
    suspend() {
      epoch++; controller?.abort(); controller = null; busy = false; active = null;
      for (const form of forms) form.suspend();
    },
    dispose() { disposed = true; this.suspend(); },
  };
}
