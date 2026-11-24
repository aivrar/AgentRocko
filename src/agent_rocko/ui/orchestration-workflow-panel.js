import { createWorkflowDirectoryPanel, workflowDisplayName } from './workflow-directory-panel.js';
import { workloadEditor } from './governance-workspaces.js';
import { RecursivePollScheduler } from './poll-scheduler.js';
import { parseReviewCandidateIds } from './isolated-build-options.js';
import { validateWorkflowMessageTrigger } from './orchestrator-client.js';
import { subscribeWorkflowChanges } from './application-client.js';
import { createWorkflowRecoveryControls } from './workflow-recovery-controls.js';
import { createSkillCandidatePanel } from './skill-candidate-panel.js';
import { HARNESS_LIMIT_EXPLANATIONS, jobReportLines } from './saved-chat-activity.js';

export function createWorkflowPanel({ orchestratorClient, governanceClient, projection, graph, makeIdentity,
  initialWorkflowId = '', initialViewState = null, onSelectionChange = () => {}, onInspect = () => {}, onOpenWorkflow = () => {} }) {
  const node = (tag, css = '', text = '') => {
    const result = document.createElement(tag);
    result.className = css; result.textContent = text; return result;
  };
  const button = (title, action) => {
    const result = node('button', 'button secondary', title);
    result.type = 'button'; result.addEventListener('click', action); return result;
  };
  const details = (title) => {
    const result = node('details', 'work-stack');
    result.append(node('summary', '', title)); return result;
  };
  const element = node('section', 'panel workflow-panel work-stack');
  element.append(node('h3', '', 'Workflows'));
  if (typeof orchestratorClient?.listWorkflows !== 'function' || typeof orchestratorClient?.readWorkflow !== 'function' || typeof governanceClient?.manageOrchestrator !== 'function') {
    element.append(node('p', 'inline-notice', 'Workflows are unavailable in this client.'));
    return {
      element, refresh: async () => {}, suspend() {}, resume() {}, dispose() {}, exportState: () => null,
      updateContext(nextProjection) {
        if (nextProjection?.capsule?.capsule_id !== projection.capsule.capsule_id) {
          throw new Error('Workflow context cannot change to another owner.');
        }
      }
    };
  }
  const owner = projection.capsule.capsule_id;
  const saved = initialViewState?.schema_version === 1 && initialViewState.owner === owner ? initialViewState : null;
  let fileScopes = saved?.fileScopes ? structuredClone(saved.fileScopes) : null;
  let disposed = false, suspended = false, started = false, generation = 0;
  let selected = '', data = null, cursor = null, page = null;
  let pageNumber = 1;
  let readVersion = 0, listVersion = 0, readFlight = null, listFlight = null;
  let readController = null, listController = null, postController = null;
  let reading = false, listing = false, sending = false, pending = null;
  let buildPermissionState = null;
  let polling = false, schedulerStarted = false;
  let revisionController = null, revisionLoading = false;
  let revisionSource = saved?.revisionSource ? structuredClone(saved.revisionSource) : null;
  let revisionSuggestions = saved?.revisionSuggestions ? structuredClone(saved.revisionSuggestions) : [];
  const forbiddenReuse = new Set(), retained = [], evidenceStates = new Map();
  const taskDisclosures = new Map();
  const visible = () => !disposed && !suspended && document.visibilityState !== 'hidden';
  const identifier = (value) => {
    if (!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(value)) throw new Error('Use 1–128 ASCII letters, digits, dots, underscores, colons or hyphens; start with a letter or digit.');
    return value;
  };
  if (initialWorkflowId || saved?.selected) selected = identifier(initialWorkflowId || saved.selected);
  if (saved) {
    cursor = saved.cursor; pageNumber = saved.pageNumber;
    pending = saved.pending ? JSON.parse(JSON.stringify(saved.pending)) : null;
    retained.push(...JSON.parse(JSON.stringify(saved.retained)));
    for (const id of saved.forbiddenReuse) forbiddenReuse.add(id);
    for (const [id, value] of saved.evidence) evidenceStates.set(id, { outer: value.outer, tasks: new Set(value.tasks) });
  }
  const labels = { waiting_children: 'Waiting for team', waiting_parent: 'Waiting for parent', accepted: 'Reviewed', blocked: 'Needs attention', cancelled: 'Cancelled', stopping: 'Stopping', cleanup_required: 'Cleanup needed', active: 'Running', busy: 'Waiting for capacity', paused: 'Paused', ready: 'Ready', completed: 'Complete', failed: 'Failed' };
  const label = (value) => labels[value] || String(value ?? 'Not reported').replaceAll('_', ' ');
  const terminal = (w) => ['accepted', 'blocked', 'cancelled'].includes(w.status);
  const active = () => data?.dispatch.active === true;
  const queued = () => data?.workflow.status === 'ready' && data.workflow.has_run_request && !active();
  const paused = (w) => w.status === 'paused' || w.desired_control === 'paused';
  const cancelling = (w) => w.status === 'stopping' || w.desired_control === 'cancelled';
  function shouldPoll() {
    if (!data) return false;
    const w = data.workflow;
    if (w.resource_status !== 'clear' || active()) return true;
    if (terminal(w)) return data.completion == null || (data.delivery != null &&
      (data.delivery.service?.state !== 'failed' || data.delivery.service.active === true) &&
      ['waiting_workflow', 'waiting_parent', 'pending', 'delivering', 'deferred', 'resume_requested'].includes(data.delivery.state));
    if (w.status === 'paused' && w.resource_status === 'clear') return false;
    return queued() || cancelling(w) || ['busy', 'waiting_resources', 'waiting_children', 'active', 'reviewing', 'repair_pending', 'pausing'].includes(w.status);
  }
  const skillCandidate = createSkillCandidatePanel({ governanceClient, owner, visible });
  const notice = node('p', 'inline-notice'), requestError = node('p', 'inline-error');
  const readError = node('p', 'inline-error'), listError = node('p', 'inline-error');
  notice.setAttribute('aria-live', 'polite');
  for (const error of [requestError, readError, listError]) error.setAttribute('role', 'alert');
  const directory = node('div', 'work-stack'), summary = node('div', 'work-stack');
  summary.setAttribute('aria-live', 'polite');
  const evidence = node('div', 'work-stack'), controls = node('div', 'creator-actions');
  const history = details('Unconfirmed requests'), create = details('New workflow');
  const form = node('form', 'work-stack'), fieldset = node('fieldset', 'work-stack');
  form.noValidate = true;
  fieldset.append(node('legend', '', 'Save a workflow; run it separately.'));
  const field = (title, input) => {
    input.setAttribute('aria-label', title);
    if (input.type === 'checkbox') {
      const result = node('label', 'creator-check'); result.append(input, node('span', '', title)); return result;
    }
    const result = node('label', 'work-stack', title); result.append(input); return result;
  };
  const input = (value, type = 'text', min, max) => {
    const result = node('input', type === 'checkbox' ? 'creator-checkbox' : 'creator-input'); result.type = type; result.value = String(value);
    if (min !== undefined) { result.min = String(min); result.max = String(max); result.step = '1'; result.required = true; }
    return result;
  };
  const timing = node('select', 'creator-input');
  for (const [value, title] of [['now', 'Run now'], ['later', 'Start later'], ['message', 'On inbox message']]) {
    const option = node('option', '', title); option.value = value; timing.append(option);
  }
  timing.value = 'now';
  const startAt = input('', 'datetime-local'); startAt.step = '60';
  const startField = field('Start time (your local time)', startAt);
  const triggerId = input(''), triggerSender = input('');
  triggerId.maxLength = triggerSender.maxLength = 128;
  const messageFields = node('div', 'creator-form-grid two');
  messageFields.append(field('Message ID', triggerId), field('Sender agent ID', triggerSender));
  const messageHint = node('p', 'muted', 'Waits for this exact message in the workflow owner inbox. The saved tasks stay unchanged. No model is held while waiting; pause and cancel remain available.');
  messageFields.append(messageHint);
  const startOptions = node('div', 'work-stack');
  const timingHint = node('p', 'muted', 'The app must be running when work is due. Restart retains this request. The original task deadline still applies.');
  timingHint.setAttribute('aria-live', 'polite');
  startOptions.append(field('Start', timing), startField, messageFields, timingHint);
  timing.addEventListener('change', () => draw());
  startAt.addEventListener('change', () => {
    const value = new Date(startAt.value);
    timingHint.textContent = Number.isFinite(value.getTime())
      ? `Starts at or after ${value.toLocaleString()} (${Intl.DateTimeFormat().resolvedOptions().timeZone}). The app must be running; the original task deadline still applies.`
      : 'Choose a valid local date and time.';
  });
  const workflowId = input(makeIdentity('workflow')); workflowId.required = true; workflowId.maxLength = 128;
  const editor = workloadEditor(projection, graph, { compact: true, initialDraft: saved?.workloads, allowHostTests: true });
  const policy = details('Policy'), policyGrid = node('div', 'creator-form-grid two');
  const repairs = input('', 'number', 0, 4), workers = input(4, 'number', 1, 16);
  repairs.required = false; repairs.placeholder = 'while progress'; // Source305: blank means no fixed cap.
  const deadline = input('', 'number', 30, 7200), taskList = input('', 'checkbox');
  deadline.required = false; deadline.placeholder = 'Auto'; // Source307a: blank means the catch-all decides.
  const notifyOwner = input('', 'checkbox'); notifyOwner.checked = true;
  policyGrid.append(field('Repair rounds', repairs), field('Parallel workers', workers), field('Time limit (seconds)', deadline), field('Show task list', taskList));
  policyGrid.append(field('Return results to agent', notifyOwner));
  const campaignEnabled = input('', 'checkbox'), campaignLimit = input(8, 'number', 1, 16);
  const campaignOptions = details('Continuing campaign');
  campaignOptions.append(field('Continue the same plan', campaignEnabled), field('Version limit', campaignLimit),
    node('p', 'muted', 'After review, decide which suggestions belong in the task. Updated versions reuse completed work and receive fresh review. The original time and task budgets apply to the whole campaign.'));
  policy.append(policyGrid, campaignOptions);
  const repeatOptions = details('Repeat'), repeatCount = input(1, 'number', 1, 8);
  const repeatInterval = input(60, 'number', 1, 21600);
  const inboxEnabled = input('', 'checkbox'), inboxFields = node('fieldset', 'work-stack workflow-inbox-options');
  inboxFields.append(node('legend', '', 'Inbox filters'));
  const inboxSender = node('select', 'creator-input'), inboxAfter = input(0, 'number', 0, 1000000);
  for (const capsule of graph.capsules ?? []) {
    const option = node('option', '', `${capsule.name || capsule.capsule_id} (${capsule.capsule_id})`);
    option.value = capsule.capsule_id; inboxSender.append(option);
  }
  inboxSender.required = true;
  const inboxKinds = ['assignment', 'question', 'status', 'artifact', 'evidence', 'blocker', 'proposal', 'completion'].map(kind => {
    const control = input('', 'checkbox'); control.checked = kind === 'assignment'; return { kind, control };
  });
  const inboxTypes = node('div', 'creator-form-grid two');
  for (const { kind, control } of inboxKinds) inboxTypes.append(field(`Accept ${kind}`, control));
  inboxFields.append(field('Inbox sender', inboxSender), field('After sequence', inboxAfter), inboxTypes,
    node('p', 'muted', '0 includes queued messages. The sender needs permission to message this agent. Each matching message becomes input to one reviewed run within the saved assignment and shared limits. Acknowledged means received; review confirms completion. Waiting holds no model.'));
  const syncInbox = () => { inboxFields.hidden = inboxFields.disabled = !inboxEnabled.checked; };
  inboxEnabled.addEventListener('change', syncInbox); syncInbox();
  const repeatGrid = node('div', 'creator-form-grid two');
  repeatGrid.append(field('Number of runs', repeatCount), field('Delay between runs (seconds)', repeatInterval));
  repeatOptions.append(repeatGrid,
    node('p', 'muted', '1 runs once. Repeated runs wait for the previous review and release resources between runs. The same task budget and time limit apply to the whole series. Pause or cancel the series to stop further dispatch.'),
    field('Process inbox messages', inboxEnabled), inboxFields);
  const save = node('button', 'button secondary', 'Save workflow'); save.type = 'submit';
  const revisionPanel = node('section', 'work-stack');
  const recoveryControls = createWorkflowRecoveryControls({getWorkloads:()=>editor.value(),getCapsules:()=>graph.capsules??[]});
  const revise = button('Revise selected workflow', async () => {
    if (!selected || sending || pending || revisionLoading || !visible()) return;
    const id = selected, epoch = generation;
    const controller = new AbortController(); revisionController = controller; revisionLoading = true; flags();
    try {
      const campaign = data?.workflow?.campaign
        ? await orchestratorClient.readCampaign(owner, id, {signal:controller.signal}) : null;
      const draft = campaign ? { ...campaign, workflow_id: campaign.current_workflow_id,
        revision: campaign.version, can_revise: campaign.status === 'awaiting_owner_decision' }
        : await orchestratorClient.readWorkflowDraft(owner, id, {signal:controller.signal});
      if (!visible() || epoch !== generation || selected !== id) return;
      if (!draft.can_revise) throw new Error('Finish or cancel this workflow and release its resources before revising.');
      editor.loadWorkloads(draft.workloads);
      workflowId.value = makeIdentity('workflow');
      repairs.value = draft.policy.max_repair_rounds == null ? '' : String(draft.policy.max_repair_rounds); workers.value = String(draft.policy.max_workers);
      deadline.value = draft.catch_all?.basis === 'start' ? '' : String(draft.policy.deadline_seconds); taskList.checked = draft.policy.task_list_requested;
      recoveryControls.load(draft.policy.failure_recovery);
      fileScopes = draft.policy.file_scopes ? structuredClone(draft.policy.file_scopes) : null;
      repeatCount.value = '1'; inboxEnabled.checked = false; syncInbox();
      revisionSource = {workflow_id:draft.workflow_id, revision:draft.revision, rationale:'', accepted_suggestions:[],
        ...(campaign ? {campaign: {campaign_id:campaign.campaign_id, expected_version:campaign.version,
                                  max_versions:campaign.max_versions}} : {})};
      campaignEnabled.checked = !!campaign;
      if (campaign) { campaignLimit.value = String(campaign.max_versions); notifyOwner.checked = campaign.notify_owner; }
      revisionSuggestions = draft.suggestions.map(task => ({...task,
        target:draft.workloads.find(row=>row.role==='worker' && task.workload_ids?.includes(row.workload_id))?.workload_id
          || draft.workloads.find(row=>row.role==='worker')?.workload_id || ''}));
      drawRevision(); create.open = true;
      notice.textContent = 'Revision loaded as a new draft. Edit assignments and policy, select suggestions if useful, then save. Nothing has run.';
    } catch (failure) {
      if (visible() && epoch === generation) requestError.textContent = failure.message || String(failure);
    } finally {
      if (revisionController === controller) { revisionController = null; revisionLoading = false; flags(); }
    }
  });
  function drawRevision() {
    revisionPanel.replaceChildren(); revisionPanel.hidden = !revisionSource;
    for (const control of [repairs, workers, deadline, taskList, notifyOwner, campaignEnabled, campaignLimit]) control.disabled = !!revisionSource?.campaign;
    recoveryControls.lock(!!revisionSource?.campaign);
    if (!revisionSource) return;
    revisionPanel.append(node('p', 'inline-notice', `Revision of ${revisionSource.workflow_id} · recorded revision ${revisionSource.revision}. Prior work and approvals are unchanged.`));
    const rationale = node('textarea', 'creator-input'); rationale.rows = 2; rationale.maxLength = 4096;
    rationale.value = revisionSource.rationale;
    rationale.addEventListener('input', () => { revisionSource.rationale = rationale.value; });
    revisionPanel.append(field('Revision scope', rationale));
    for (const task of revisionSuggestions) {
      const row = node('div', 'work-stack'), accept = input('', 'checkbox');
      accept.checked = revisionSource.accepted_suggestions.some(item => item.suggestion_id === task.suggestion_id);
      const target = input(task.target); target.maxLength = 256;
      const update = () => {
        task.target = target.value;
        revisionSource.accepted_suggestions = revisionSource.accepted_suggestions.filter(item=>item.suggestion_id !== task.suggestion_id);
        if (accept.checked) revisionSource.accepted_suggestions.push({suggestion_id:task.suggestion_id,workload_id:target.value});
      };
      accept.addEventListener('change', update); target.addEventListener('input', update);
      row.append(field(`Accept: ${task.title}`, accept), node('p', 'muted', task.reason));
      if (Array.isArray(task.workload_ids) && task.workload_ids.length) {
        row.append(node('p', 'muted', `Reviewed tasks: ${task.workload_ids.join(', ')}`));
      }
      row.append(field(`Assign suggestion to task (${task.title})`, target));
      revisionPanel.append(row);
    }
    if (revisionSource.campaign) {
      revisionPanel.append(node('p', 'inline-notice', 'Campaign: checked suggestions are accepted; unchecked suggestions are declined using your scope rationale. Save a new version for accepted work, or finish after declining all remaining suggestions.'),
        button('Finish campaign', () => {
          if (pending || sending || !visible()) return;
          if (!revisionSource.rationale.trim() || revisionSource.accepted_suggestions.length) {
            requestError.textContent = 'Explain completion and decline remaining suggestions. Accepted work needs a new reviewed version first.'; return;
          }
          prepare({ action:'control_workflow', control:'finish_campaign', workflow_id:revisionSource.workflow_id,
            expected_version:revisionSource.campaign.expected_version, command_id:identifier(makeIdentity('command')),
            rationale:revisionSource.rationale, decisions:campaignDecisions() });
        }));
    }
    revisionPanel.append(button('Remove revision link', () => { revisionSource = null; revisionSuggestions = []; drawRevision(); }));
  }
  function campaignDecisions() {
    return revisionSuggestions.map(task => {
      const accepted = revisionSource.accepted_suggestions.find(row => row.suggestion_id === task.suggestion_id);
      return { suggestion_id:task.suggestion_id, disposition:accepted ? 'accept' : 'reject',
        rationale:revisionSource.rationale, ...(accepted ? {workload_id:accepted.workload_id} : {}) };
    });
  }
  drawRevision();
  fieldset.append(field('Workflow ID', workflowId), revisionPanel, editor.root, policy, recoveryControls.root, repeatOptions, save);
  form.append(fieldset); create.append(revise, form);
  const buildPermission = details('Build permission');
  const candidateLimit = input(1, 'number', 0, 8), buildMessage = node('p', 'inline-notice');
  const savedReviewIds = node('textarea', 'creator-input');
  savedReviewIds.rows = 2; savedReviewIds.maxLength = 2048;
  savedReviewIds.placeholder = 'Candidate IDs from an earlier task, one per line (up to 8)';
  const savedReview = details('Review saved work');
  const qualifySaved = input('', 'checkbox');
  savedReview.append(field('Saved candidate IDs to review', savedReviewIds),
    field('Allow qualification of saved candidates', qualifySaved),
    node('p', 'inline-notice', 'Review only unless checks are enabled. Checks run fixed qualification and baseline tests. Set the candidate limit to 0 for saved work only. No rebuilding or installation of saved candidates.'));
  const checkBuilds = button('Check permission', () => { void readSelected({ includeBuilds: true }).catch(() => {}); });
  const allowBuilds = button('Allow builds', () => {
    if (!visible() || reading || pending || sending || buildPermissionState?.state !== 'available') return;
    if (!candidateLimit.checkValidity()) { candidateLimit.reportValidity(); candidateLimit.focus(); return; }
    let reviewIds;
    try { reviewIds = parseReviewCandidateIds(savedReviewIds.value); }
    catch (error) { requestError.textContent = error.message; savedReviewIds.focus(); return; }
    if (qualifySaved.checked && !reviewIds.length) {
      requestError.textContent = 'Enter the saved candidate IDs before allowing qualification.'; savedReviewIds.focus(); return;
    }
    prepare({ action: 'authorize_workflow_builds', workflow_id: selected,
      isolated_builds: { max_candidates: Number(candidateLimit.value),
        ...(reviewIds.length ? { review_candidate_ids: reviewIds } : {}),
        ...(qualifySaved.checked ? { qualify_candidate_ids: reviewIds } : {}) } });
  });
  buildPermission.append(node('p', 'inline-notice', 'Allow isolated code changes, fixed tests and independent review for this workflow and its child workflows. The candidate limit is shared. Installed updates require separate approval.'),
    field('Candidate limit', candidateLimit), savedReview, checkBuilds, allowBuilds, buildMessage);
  buildPermission.addEventListener('toggle', () => {
    if (buildPermission.open && visible() && selected && !reading && !buildPermissionState) {
      void readSelected({ includeBuilds: true }).catch(() => {});
    }
  });
  const retry = button('Retry request', () => { void send(); });
  const aside = button('Set aside request', () => {
    if (!pending || sending || retained.length >= 16) return;
    retained.push(pending); pending = null; requestError.textContent = '';
    notice.textContent = 'Request set aside. Nothing was cancelled or retried. Use a fresh workflow ID for another plan.'; draw();
  });
  const refreshButton = button('Refresh workflows', () => { void refresh(); });
  const header = node('div', 'creator-actions'); header.append(refreshButton, retry, aside);
  element.append(header, create, notice, requestError, readError, listError, history, directory, summary, controls, buildPermission, evidence, skillCandidate.element);
  // poll1: the timer's reads carry the page's poll marker; a click's readSelected() does not.
  const scheduler = new RecursivePollScheduler(() => readSelected({ poll: true }), { intervalMs: 5000, maximumBackoffMs: 30000, jitterRatio: 0 });
  function syncPoll() {
    const needed = started && visible() && !!selected && shouldPoll();
    if (needed && !polling) {
      polling = true;
      if (schedulerStarted) scheduler.resume({ immediate: false });
      else { schedulerStarted = true; scheduler.start({ immediate: false }); }
    } else if (!needed && polling) { polling = false; scheduler.suspend(); }
  }
  function flags() {
    revise.disabled = revisionLoading || reading || sending || !!pending || !selected || typeof orchestratorClient.readWorkflowDraft !== 'function';
    fieldset.disabled = !!pending || sending || revisionLoading;
    retry.hidden = !pending || sending || pending.acknowledged;
    aside.hidden = !pending || sending; aside.disabled = retained.length >= 16;
    aside.title = retained.length >= 16 ? 'Resolve an existing unconfirmed request first; 16 are retained.' : '';
    refreshButton.disabled = reading || listing;
    element.setAttribute('aria-busy', String(reading || listing || sending || revisionLoading));
    save.textContent = sending && pending?.payload.action === 'create_workflow' ? 'Saving…' : 'Save workflow';
    directoryControls();
    buildPermission.hidden = !data || typeof orchestratorClient.readWorkflowBuilds !== 'function';
    checkBuilds.disabled = reading || sending;
    allowBuilds.hidden = buildPermissionState?.state !== 'available';
    allowBuilds.disabled = reading || sending || !!pending;
    candidateLimit.disabled = reading || sending || !!pending || buildPermissionState?.state !== 'available';
    savedReviewIds.disabled = candidateLimit.disabled;
    qualifySaved.disabled = candidateLimit.disabled;
    const permission = buildPermissionState;
    buildMessage.textContent = !permission ? 'Check permission before enabling builds.'
      : permission.state === 'granted' ? `Builds allowed · ${permission.reserved_candidates} of ${permission.max_candidates} candidates reserved. Check permission to refresh.`
      : permission.state === 'expired' ? 'Permission expired. Save a new workflow to authorize new work.'
      : permission.state === 'available' ? 'Set a candidate limit, then allow builds before Run.'
      : 'Available before the first run of a new manual workflow saved with Return results to agent enabled.';
    if (permission?.review_candidate_ids?.length) {
      buildMessage.textContent += ` Saved reviews: ${permission.review_candidate_ids.join(', ')}.`;
    }
    if (permission?.qualify_candidate_ids?.length) {
      buildMessage.textContent += ` Saved checks: ${permission.qualify_candidate_ids.join(', ')}.`;
    }
  }
  const directForm = node('form', 'creator-actions process-run-picker');
  directForm.noValidate = true;
  const directId = input(initialWorkflowId);
  directId.maxLength = 128;
  directId.setAttribute('aria-label', 'Workflow ID');
  const openButton = node('button', 'button secondary', 'Open');
  openButton.type = 'submit';
  const openError = node('p', 'inline-error');
  openError.setAttribute('role', 'alert');
  directForm.append(node('span', '', 'Workflow ID'), directId, openButton);
  const recentViews = [], recent = node('div', 'work-stack');
  const recentActions = node('div', 'creator-actions');
  recent.append(node('p', 'muted', 'Recent views'), recentActions);
  recent.hidden = true;
  function openWorkflow(value) {
    if (pending || sending || !visible()) return;
    let id;
    try { id = identifier(value); }
    catch (failure) {
      openError.textContent = failure.message || String(failure);
      directId.setAttribute('aria-invalid', 'true'); directId.focus(); return;
    }
    openError.textContent = ''; directId.removeAttribute('aria-invalid');
    selectWorkflow(id); void readSelected().catch(() => {});
  }
  directForm.addEventListener('submit', (event) => {
    event.preventDefault(); openWorkflow(directId.value);
  });
  function rememberView(id) {
    if (recentViews[0] === id) return; // Keep focused controls during status refreshes.
    const index = recentViews.indexOf(id);
    if (index >= 0) recentViews.splice(index, 1);
    recentViews.unshift(id); recentViews.length = Math.min(recentViews.length, 8);
    // Reordering a focused button detaches it in Chromium. Restore only the
    // control focused at this synchronous update; never steal focus after a read.
    const focused = [...recentActions.children].includes(document.activeElement)
      ? document.activeElement : null;
    const previous = new Map([...recentActions.children].map(control => [control.textContent, control]));
    recentActions.replaceChildren(...recentViews.map((workflow) => {
      const control = previous.get(workflow) || button(workflow, () => openWorkflow(workflow));
      control.style.maxWidth = '100%'; control.style.whiteSpace = 'normal';
      control.style.overflowWrap = 'anywhere';
      return control;
    }));
    if (focused && [...recentActions.children].includes(focused)) focused.focus({ preventScroll: true });
    recent.hidden = false;
    directoryControls();
  }
  const picker = node('select', 'creator-input');
  picker.setAttribute('aria-label', 'Workflow to view');
  const choiceNotice = node('p', 'inline-notice');
  choiceNotice.setAttribute('aria-live', 'polite');
  picker.addEventListener('change', () => { choiceNotice.textContent = ''; });
  const viewButton = button('View', () => {
    if (!picker.value || pending || sending || !visible()) return;
    openWorkflow(picker.value);
  });
  const nextPage = button('Next page', () => {
    if (listing || !visible() || !page?.hasMore) return;
    void list(page.nextCursor, pageNumber + 1).catch(() => {});
  });
  const firstPage = button('First page', () => {
    if (listing || !visible() || cursor === null) return;
    void list(null, 1).catch(() => {});
  });
  const directoryActions = node('div', 'creator-actions process-run-picker');
  const pageStatus = node('p', 'inline-notice workflow-page-status');
  pageStatus.setAttribute('role', 'status');
  const emptyDirectory = node('p', 'inline-notice'), incompleteDirectory = node('p', 'inline-notice');
  directoryActions.append(picker, viewButton, nextPage, firstPage);
  const directDetails=node('details','creator-advanced');directDetails.append(node('summary','','Open by ID'),directForm,openError);
  directory.append(directoryActions,pageStatus,choiceNotice,emptyDirectory,incompleteDirectory,recent,directDetails);
  function directoryControls() {
    const navigationBlocked = !!pending || sending || !visible();
    directId.disabled = openButton.disabled = navigationBlocked;
    for (const control of recentActions.children) control.disabled = navigationBlocked;
    directory.setAttribute('aria-busy', String(listing));
    picker.disabled = listing;
    viewButton.disabled = listing || !picker.options.length || !!pending || sending;
    nextPage.disabled = listing;
    firstPage.disabled = listing;
    const count = page?.workflows.length ?? 0;
    pageStatus.textContent = listing ? 'Loading workflows…' : page
      ? `Page ${pageNumber} · ${count} ${count === 1 ? 'workflow' : 'workflows'}` : '';
  }
  let restoredPicker = saved?.picker ?? '';
  function drawDirectory() {
    const rows = page?.workflows ?? [];
    const options = rows.map((row) => [row.workflow_id, workflowDisplayName(row)]);
    if (selected && !rows.some((row) => row.workflow_id === selected)) {
      options.unshift([selected, `${selected} · viewed (not on this page)`]);
    }
    const existing = [...picker.options];
    if (existing.length !== options.length || options.some(([id, title], index) => existing[index]?.value !== id || existing[index]?.textContent !== title)) {
      const choice = restoredPicker || picker.value;
      picker.replaceChildren(...options.map(([id, title]) => {
        const option = node('option', '', title); option.value = id; option.title=id; return option;
      }));
      picker.value = options.some(([id]) => id === choice) ? choice
        : options.some(([id]) => id === selected) ? selected : options[0]?.[0] ?? '';
      if (page) restoredPicker = '';
      if (choice && !options.some(([id]) => id === choice)) {
        choiceNotice.textContent = `${choice} is no longer on this page. ${picker.value ? `Picker now shows ${picker.value}; click View to inspect it.` : 'No choice is available.'} The viewed workflow has not changed.`;
      }
    }
    nextPage.hidden = !page?.hasMore;
    firstPage.hidden = cursor === null;
    emptyDirectory.textContent = rows.length || !page ? '' : page.hasMore
      ? 'No workflows on this page. More pages are available.' : 'No workflows on this page.';
    incompleteDirectory.textContent = page?.incomplete ? `${page.failedCount} workflow records could not be read.` : '';
    directoryControls();
  }
  const globalDirectory = typeof orchestratorClient.listWorkflowDirectory === 'function'
    ? createWorkflowDirectoryPanel({ orchestratorClient,
      canOpen: () => visible() && !pending && !sending,
      onOpen: ({ ownerCapsuleId, workflowId }) => {
        if (!visible() || pending || sending) return;
        if (ownerCapsuleId === owner) openWorkflow(workflowId);
        else onOpenWorkflow(ownerCapsuleId, workflowId);
      } }) : null;
  if (globalDirectory) { directory.append(globalDirectory.element); globalDirectory.restoreState(saved?.globalDirectory); }
  function drawHistory() {
    history.replaceChildren(node('summary', '', 'Unconfirmed requests')); history.hidden = !retained.length;
    for (const request of retained) {
      const row = node('div', 'work-stack');
      row.append(node('p', 'inline-notice', `${request.payload.workflow_id} · ${request.payload.action}: outcome remains unconfirmed. Setting aside did not cancel the request.`));
      const restore = button('Resolve request', () => {
        if (pending || sending) return;
        retained.splice(retained.indexOf(request), 1); pending = request;
        selectWorkflow(request.payload.workflow_id); requestError.textContent = request.error || '';
        notice.textContent = 'Read status, or explicitly retry the retained request.'; draw(); void refresh();
      });
      restore.disabled = !!pending || sending; row.append(restore); history.append(row);
    }
    if (retained.length >= 16) history.append(node('p', 'inline-notice', '16 requests retained. Resolve an existing outcome before setting another aside.'));
  }
  function draw() {
    skillCandidate.update(data?.workflow ?? null);
    if (!visible()) return;
    flags(); drawDirectory(); drawHistory(); summary.replaceChildren(); controls.replaceChildren();
    if (!data) { summary.append(node('p', 'inline-notice', reading ? 'Reading workflow…' : 'Select a workflow to view its status.')); return; }
    const w = data.workflow, done = terminal(w), clear = w.resource_status === 'clear';
    if (w.policy.file_scopes) {
      const boundaries = details('Editing file boundaries');
      for (const [id, paths] of Object.entries(w.policy.file_scopes)) {
        boundaries.append(node('p', 'muted', id + ': ' + paths.join(', ')));
      }
      summary.append(boundaries);
    }
    const settled = clear && !active();
    let state = label(w.status);
    if (w.resource_status === 'cleanup_required' || data.dispatch.recovery_required === true) state = 'Cleanup needed';
    else if ((cancelling(w) || w.status === 'cancelled') && (!done || !settled)) state = 'Stopping';
    else if (!done && (paused(w) || w.status === 'pausing')) {
      state = w.status === 'paused' && settled ? 'Paused' : 'Pausing';
    } else if (queued()) {
      state = ['running', 'queued', 'scheduled', 'waiting_message'].includes(data.dispatch.state) ? 'Queued' : 'Awaiting restart';
      if (state === 'Queued' && w.not_before_at_ms > Date.now()) state = 'Scheduled';
      else if (w.wait_for_message && !w.message_received) state = 'Waiting for message';
    }
    if (!done && w.repeat?.runs?.length && w.desired_control === 'active'
        && !data.dispatch.recovery_required) state = w.repeat.next_at_ms > Date.now() ? 'Between runs' : 'Running series';
    if (!done && w.has_run_request && w.repeat?.inbox && w.desired_control === 'active' && !data.dispatch.active &&
        !data.dispatch.recovery_required && (!w.repeat.runs.length || w.repeat.runs.at(-1).status === 'accepted') &&
        w.repeat.completed < w.repeat.count && !(w.repeat.next_at_ms > Date.now())) state = 'Waiting for inbox';
    if (!done && !w.rounds.length && w.not_before_at_ms) {
      summary.append(node('p', 'inline-notice', `Starts at or after ${new Date(w.not_before_at_ms).toLocaleString()}. Pause and cancel remain available. The original task deadline is unchanged.`));
    }
    if (!done && w.wait_for_message) summary.append(node('p', 'inline-notice',
      `${w.message_received ? 'Received' : 'Waiting for'} message ${w.wait_for_message.message_id} from ${w.wait_for_message.sender_capsule_id}. Saved tasks and limits remain unchanged.`));
    const tone = state === 'Cleanup needed' || state === 'Needs attention' ? 'danger'
      : ['Pausing', 'Stopping', 'Paused', 'Awaiting restart', 'Waiting for capacity', 'Cancelled'].includes(state) ? 'warning'
      : settled && ['Ready', 'Reviewed'].includes(state) ? 'ready' : 'info';
    const statusRow = node('div', 'creator-actions workflow-status');
    const chip = node('span', `status-chip ${tone}`, state);
    chip.setAttribute('aria-label', `Status: ${state}`);
    statusRow.append(chip, node('span', 'workflow-facts', `${w.status === 'waiting_children' ? 'Parent resources' : 'Resources'}: ${label(w.resource_status)} · ${w.rounds.length} ${w.rounds.length === 1 ? 'round' : 'rounds'}`));
    summary.append(statusRow);
    if (w.campaign) summary.append(node('p', 'inline-notice',
      `Campaign ${w.campaign.campaign_id} · version ${w.campaign.version}. ${data.campaign?.status === 'completed'
        ? 'Campaign completed after independent review.' : 'A reviewed version is not the end of the campaign. Use Revise selected workflow to decide suggestions and continue or finish.'} Reused tasks: ${w.campaign.reused_workload_ids.join(', ') || 'none'}.`));
    if (w.revision_source) summary.append(node('p', 'muted',
      `Follow-up to ${w.revision_source.request.workflow_id}: ${w.revision_source.request.rationale}`),
      button('View original workflow', () => { selectWorkflow(w.revision_source.request.workflow_id); void readSelected(); }));
    if (w.repeat) {
      summary.append(node('p', 'inline-notice', `${w.repeat.completed} of ${w.repeat.count} runs reviewed. Delay: ${w.repeat.interval_seconds}s.`));
      if (w.repeat.inbox) {
        summary.append(node('p', 'muted', `Inbox from ${w.repeat.inbox.sender_capsule_id}: ${w.repeat.inbox.message_types.join(', ')} after sequence ${w.repeat.inbox.after_sequence}.`));
        for (const item of w.repeat.inputs ?? []) summary.append(node('p', 'muted',
          `Run ${item.index}: received ${item.message_id} (sequence ${item.sequence}). See the run for its review result.`));
      }
      if (!done && w.repeat.next_at_ms != null) summary.append(node('p', 'muted',
        `Next run at or after ${new Date(w.repeat.next_at_ms).toLocaleString()}${w.desired_control === 'paused' ? ' (paused)' : ''}.`));
      const runs = node('div', 'creator-actions');
      for (const run of w.repeat.runs ?? []) runs.append(button(`Run ${run.index} · ${label(run.status)}`,
        () => { selectWorkflow(run.workflow_id); void readSelected(); }));
      summary.append(runs);
    }
    if (w.repeat_parent) summary.append(node('p', 'muted', 'Pause or resume the series to control all its runs.'),
      button('Back to series', () => { selectWorkflow(w.repeat_parent.workflow_id); void readSelected(); }));
    if (w.follow_up) summary.append(node('p', 'inline-notice', `Follow-up: ${w.follow_up.reason}`));  // Source309b
    if (w.request_limits) summary.append(node('p', 'muted',  // Source309c
      `This request: ${w.request_limits.workflows} of ${w.request_limits.max_workflows} workflows, `
      + `${w.request_limits.automatic_turns} of ${w.request_limits.max_automatic_turns} automatic turns, `
      + `${w.request_limits.agents} of ${w.request_limits.max_agents} agents, `
      + `until ${new Date(w.request_limits.expires_at_ms).toLocaleString()}. The limits grow as work makes progress.`));
    // Source318a: the workflow's own time limit as it stands, and whether a running job moved it.
    const moves = w.limit_moves && Number.isInteger(w.limit_moves.count) && w.limit_moves.count > 0 ? w.limit_moves : null;
    const moved = moves ? `A job that was still getting somewhere moved it ${moves.count} time${moves.count === 1 ? '' : 's'}`
      + ` (${Math.round(moves.seconds / 60)} minutes in all), so the work was not cut.` : '';
    if (['accepted', 'blocked', 'cancelled'].includes(w.status)) {
      if (moved) summary.append(node('p', 'muted', `This workflow's time limit: ${moved}`));
    } else if (w.catch_all && Number.isFinite(w.catch_all.ends_at_ns)) {
      summary.append(node('p', 'muted', `This workflow's time limit ends ${new Date(w.catch_all.ends_at_ns / 1e6).toLocaleString()}`
        + `${w.catch_all.basis === 'start' ? ' and grows as rounds are added' : ''}. ${moved}`.trimEnd()));
    }
    if (w.reason) summary.append(node('p', 'inline-notice',
      w.reason === 'reviews_accepted' ? 'All required reviews passed.'
        : w.reason === 'reviews_accepted_untested' ? 'All required reviews passed. This workflow ran no test stage of its own: it was accepted on reviewer approval.'
        : w.reason === 'host_test_accepted_unreviewed' ? 'Its test passed on the final files. This small change had no separate reviewer (the fast path; you can turn it off in Connections).'
        : w.reason === 'user_cancelled' ? 'Cancelled by you.'
        : w.reason.startsWith('round_guard_handover') ? `Stopped after ${w.rounds.length} rounds while its repairs were still improving. It was handed back to the lead with what is left: the open findings, the last test result and the changed files.`
          : w.reason.startsWith('workload_task_timeout:')
            ? `Task ${w.reason.slice('workload_task_timeout:'.length)} reached its time limit. Inspect its saved activity and results before starting new work.`
            : w.reason === 'steering_requires_review'
              ? 'The latest direction has not been reviewed. Create a revised plan to continue.'
              : w.reason.startsWith('review_or_output_invalid:')
                ? 'The work or review response could not be verified. Saved work is kept. Inspect the round before asking for another review.'
                : Object.hasOwn(HARNESS_LIMIT_EXPLANATIONS, w.reason.split(':')[0])
                  ? HARNESS_LIMIT_EXPLANATIONS[w.reason.split(':')[0]]
                  : w.reason));
    // Source323a (A5): each stopped job of a finished workflow, in AR's own words from its job report (which job, why
    // it stopped, what was kept), or the one line that the report is not available. The lead's notice has the same.
    for (const line of jobReportLines(w.job_report)) summary.append(node('p', 'inline-notice', line));
    if (w.reason?.startsWith('review_or_output_invalid:')) {
      const diagnostic = details('Technical reason');
      diagnostic.append(node('pre', '', w.reason)); summary.append(diagnostic);
    }
    if (state === 'Awaiting restart') summary.append(node('p', 'inline-notice', 'Run requested; waiting for the dispatch service to restart.'));
    if (w.status === 'waiting_children') summary.append(node('p', 'inline-notice', 'Waiting for the child team to return its reviewed result. Child resources are tracked separately.'));
    if (w.status === 'reviewing') summary.append(node('p', 'inline-notice', 'Checking the saved work and review evidence.'));
    if (done && clear && data.completion == null) summary.append(node('p', 'inline-notice', 'Result saved; completion confirmation pending.'));
    if (data.delivery) {
      const deliveryLabels = { waiting_workflow: 'Results will return to the agent.',
        waiting_parent: 'Result saved; waiting for the parent task.',
        pending: 'Result queued for the agent.', delivering: 'Agent is reviewing the team result…',
        delivered: 'Agent response saved in Chat.', deferred: 'Result saved; waiting for the agent or capacity.',
        waiting_approval: 'Agent needs your approval in Chat.', resume_requested: 'Agent resume requested.',
        failed: `${data.delivery.reason === 'provider_timeout' ? 'Agent response timed out.' : 'Agent response failed.'} Saved workflow results remain available. Open Chat and send a new request to summarize them without rerunning the workflow. This failed reply cannot be replayed.`,
        cancelled: 'Agent response cancelled.', indeterminate: data.delivery.reason === 'host_interrupted'
          ? 'Rocko stopped while reporting the team result. Saved workflow results remain available; the interrupted reply was not retried. Open Chat to ask for a summary without rerunning the workflow.'
          : 'Agent outcome needs inspection; no automatic retry.',
        blocked: 'Automatic continuation stopped. A decision is needed.',
        cleanup_required: 'Agent result is saved; resource cleanup needs attention.' };
      const deadlineReached = ['failed', 'blocked'].includes(data.delivery.state)
        && ['workflow_deadline', 'application_deadline'].includes(data.delivery.reason);
      const unusedPlan = data.delivery.state === 'cancelled' && data.delivery.reason === 'unused_manual_workflow';
      const service = data.delivery.service;
      const serviceWaiting = service?.active !== true && ['waiting_workflow', 'waiting_parent', 'pending', 'delivering', 'deferred', 'resume_requested'].includes(data.delivery.state);
      const serviceFailed = serviceWaiting && service?.state === 'failed';
      const serviceRetrying = serviceWaiting && service?.state === 'retrying';
      summary.append(node('p', serviceFailed ? 'inline-error' : 'inline-notice', serviceFailed
        ? 'Result delivery stopped. Resolve the error below, then restart Rocko. Saved results are retained.'
        : serviceRetrying ? `Retrying result delivery (${service.retry_attempt} of 3)…`
        : deadlineReached
        ? 'Time limit reached. Saved results remain available.'
        : unusedPlan ? 'Unused plan cancelled. No agent response needed.' : deliveryLabels[data.delivery.state]));
      if (serviceFailed || serviceRetrying) summary.append(node('p', 'muted',
        `Delivery: ${label(service.reason)}${service.error_type ? ` · ${service.error_type}` : ''}`));
      if (service?.skipped_record_count > 0) summary.append(node('p', 'inline-error',
        `${service.skipped_record_count} result record(s) or background check(s) need attention. Other results continue to arrive. Saved results are retained; inspect the details below.`));
      if (service?.skipped_records?.length) {
        const skipped = details('Result check details');
        for (const record of service.skipped_records) skipped.append(node('p', 'muted',
          `${record.kind}: ${record.id} · ${record.error_type}`));
        summary.append(skipped);
      }
      if (data.delivery.reason && !deadlineReached && !unusedPlan) summary.append(node('p', 'muted', label(data.delivery.reason)));
    }
    const canRun = w.status === 'ready' && !w.rounds.length && !w.has_run_request && !active() && clear && !paused(w) && !cancelling(w);
    if (canRun) {
      startField.hidden = timing.value !== 'later'; timingHint.hidden = timing.value !== 'later';
      messageFields.hidden = timing.value !== 'message';
      timing.disabled = startAt.disabled = triggerId.disabled = triggerSender.disabled = !!pending || sending || reading;
      controls.append(startOptions);
    }
    for (const [title, allowed, action] of [
      [timing.value === 'later' ? 'Schedule' : timing.value === 'message' ? 'Wait for message' : 'Run', canRun, 'run'],
      ['Pause', !w.repeat_parent && !done && (w.has_run_request || active()) && !paused(w) && !cancelling(w), 'pause'],
      ['Resume', !w.repeat_parent && !done && w.has_run_request && paused(w) && !cancelling(w), 'resume'],
      ['Cancel', !done && !cancelling(w), 'cancel']
    ]) {
      const control = button(title, () => mutate(action));
      if (action === 'run') control.className = 'button primary';
      if (action === 'pause') control.title = 'Pauses after the current round.';
      if (action === 'cancel') control.title = 'Requests stopping; cleanup may take time.';
      control.hidden = done && settled && !pending && !sending;
      control.disabled = !allowed || !!pending || sending || reading; controls.append(control);
    }
    if (!done && (w.has_run_request || active())) {
      controls.append(node('span', 'workflow-facts', 'Pause stops new tasks; running tasks finish.'));
    }
    if (data.dispatch.recovery_required === true) {
      summary.append(node('p', 'inline-notice', 'Workflow execution stopped after a cleanup failure. Verify that ownership and resources are clear to resume the service. This does not rerun this workflow.'));
      const recover = button('Verify cleanup', () => mutate('recover'));
      recover.disabled = (!done && w.status !== 'cleanup_required') || active() || !!pending || sending || reading;
      controls.append(recover);
    }
  }
  function captureEvidence() {
    if (!selected || !evidence.children.length) return;
    evidenceStates.delete(selected);
    // Retain at most 256 opened tasks per workflow and 16 workflows.
    const tasks = new Set();
    for (const [id, disclosure] of taskDisclosures) {
      if (disclosure.open && tasks.size < 256) tasks.add(id);
    }
    evidenceStates.set(selected, {
      outer: [...evidence.children].map((child) => child.open), tasks
    });
    if (evidenceStates.size > 16) evidenceStates.delete(evidenceStates.keys().next().value);
  }
  function drawEvidence() {
    captureEvidence(); evidence.replaceChildren(); taskDisclosures.clear(); if (!data) return;
    const w = data.workflow, rounds = details('Rounds and reviews');
    for (const round of w.rounds) {
      const row = node('div', 'creator-actions');
      const repaired = round.operation_status === 'failed'
        && w.rounds.some((later) => later.round_index > round.round_index);
      row.append(node('span', '', `Round ${round.round_index + 1}: ${repaired ? 'Follow-up required' : label(round.operation_status)}`));
      row.append(button('Inspect', () => onInspect(round.operation_id))); rounds.append(row);
      for (const decision of round.recovery?.decisions??[]) rounds.append(node('p','inline-notice',
        `${decision.workload_id}: ${label(decision.code)}. ${decision.action==='retry'?'Retrying':'Backup agent'}: ${decision.from_capsule_id}${decision.action==='fallback'?` → ${decision.to_capsule_id}`:''}. Uses the shared round budget.`));
    }
    const outputCount = Object.keys(w.outputs).length;
    rounds.hidden = !w.rounds.length && !outputCount;
    if (outputCount) rounds.append(node('p', 'inline-notice', `${outputCount} output references. Inspect rounds for review evidence.`));
    const suggestions = details('Advisory suggestions');
    suggestions.hidden = !w.suggested_tasks.length;
    for (const task of w.suggested_tasks) suggestions.append(node('p', '', `${task.title}${task.reason ? ` — ${task.reason}` : ''}`));
    evidence.hidden = rounds.hidden && suggestions.hidden && w.task_list === null;
    evidence.append(rounds, suggestions);
    if (w.task_list !== null) {
      const tasks = details('Task list');
      const openedTasks = evidenceStates.get(selected)?.tasks;
      for (const task of w.task_list) {
        const row = node('div', 'work-stack');
        const prompt = String(task.prompt ?? '');
        const points = Array.from(prompt.replace(/\s+/gu, ' ').trim());
        const preview = points.length > 160 ? points.slice(0, 159).join('') + '…' : points.join('');
        row.append(node('p', '', `${task.workload_id} · ${task.role} · ${label(task.status)}${task.depends_on?.length ? ` · Depends on: ${task.depends_on.join(', ')}` : ''}`),
          node('p', '', preview));
        if (task.execution_kind === 'workspace_test') row.append(node('p', 'inline-notice',
          'Host test: exact granted command, no model call. The result still needs independent review.'));
        const instructions = details('Full instructions');
        instructions.append(node('pre', '', prompt));
        instructions.open = openedTasks?.has(task.workload_id) ?? false;
        taskDisclosures.set(task.workload_id, instructions);
        row.append(instructions); tasks.append(row);
      }
      evidence.append(tasks);
    }
    const open = evidenceStates.get(selected)?.outer ?? [];
    [...evidence.children].forEach((child, index) => { child.open = open[index] ?? false; });
  }
  function selectWorkflow(id) {
    captureEvidence(); readVersion++; readController?.abort(); reading = false;
    selected = id; data = null; buildPermissionState = null; buildPermission.open = false;
    candidateLimit.value = '1'; qualifySaved.checked = false; savedReviewIds.value = '';
    readError.textContent = ''; evidence.replaceChildren(); taskDisclosures.clear(); syncPoll(); draw();
    picker.value = id; choiceNotice.textContent = '';
    onSelectionChange(id);
  }
  async function readSelected({ includeBuilds = false, poll = false } = {}) {
    if (!visible() || !selected) return;
    const version = ++readVersion, epoch = generation, id = selected, previous = readFlight;
    readController?.abort();
    const current = () => visible() && version === readVersion && epoch === generation && selected === id;
    const flight = (async () => {
      await previous?.catch(() => {}); if (!current()) return;
      const controller = new AbortController(); readController = controller; reading = true; draw();
      try {
        const result = await orchestratorClient.readWorkflow(owner, id, { signal: controller.signal, poll });
        if (!current()) return;
        if (result.workflow.schema_version !== 1 || result.workflow.owner_capsule_id !== owner || result.workflow.workflow_id !== id || typeof result.workflow.has_run_request !== 'boolean') throw new Error('Workflow projection did not match this agent or schema.');
        data = result; readError.textContent = '';
        if (result.workflow.campaign && typeof orchestratorClient.readCampaign === 'function') {
          const campaign = await orchestratorClient.readCampaign(owner, id, { signal: controller.signal, poll });
          if (!current()) return;
          data = { ...result, campaign };
        }
        rememberView(id);
        if (includeBuilds || pending?.payload.action === 'authorize_workflow_builds') {
          const permission = await orchestratorClient.readWorkflowBuilds(owner, id, { signal: controller.signal,
            poll });
          if (!current()) return;
          buildPermissionState = permission;
        }
        if (pending?.payload.workflow_id === id && pending.acknowledged && !sending) {
          if (pending.payload.action === 'create_workflow') create.open = false;
          pending = null; requestError.textContent = ''; notice.textContent = 'Request confirmed; status refreshed.';
        }
        drawEvidence();
      } catch (failure) {
        if (!current()) return;
        readError.textContent = failure.message || String(failure); throw failure;
      } finally { if (current()) { reading = false; draw(); syncPoll(); } }
    })();
    readFlight = flight; return flight;
  }
  async function list(requestedCursor = cursor, requestedPage = pageNumber) {
    if (!visible()) return;
    const version = ++listVersion, epoch = generation, previous = listFlight;
    listController?.abort();
    listing = true; flags();
    const current = () => visible() && version === listVersion && epoch === generation;
    const flight = (async () => {
      await previous?.catch(() => {}); if (!current()) return;
      const controller = new AbortController(); listController = controller; listing = true; flags();
      try {
        const result = await orchestratorClient.listWorkflows(owner, { cursor: requestedCursor, limit: 16, signal: controller.signal });
        if (!current()) return;
        page = result; cursor = requestedCursor; pageNumber = requestedPage;
        listError.textContent = ''; drawDirectory();
      } catch (failure) {
        if (!current()) return;
        listError.textContent = failure.message || String(failure); throw failure;
      } finally { if (current()) { listing = false; flags(); } }
    })();
    listFlight = flight; return flight;
  }
  async function refresh() {
    if (!visible()) return;
    started = true; await Promise.allSettled([list(), readSelected()]); syncPoll();
  }
  function prepare(payload) {
    const bytes = JSON.stringify(payload);
    pending = { payload: JSON.parse(bytes), bytes, acknowledged: false, error: '' }; void send();
  }
  function mutate(action) {
    if (pending || sending || !visible() || !data || reading) return;
    try {
      if (action === 'recover') {
        prepare({ action: 'recover_workflow', workflow_id: selected });
        return;
      }
      let scheduled = {};
      if (action === 'run' && timing.value === 'later') {
        const when = new Date(startAt.value).getTime();
        if (!Number.isSafeInteger(when) || when <= Date.now() || when > 253402300799999) throw new Error('Choose a valid future start time.');
        scheduled = { not_before_at_ms: when };
      }
      if (action === 'run' && timing.value === 'message') {
        scheduled = { wait_for_message: validateWorkflowMessageTrigger({ message_id: triggerId.value.trim(),
          sender_capsule_id: triggerSender.value.trim() }) };
      }
      prepare(action === 'run' ? { action: 'run_workflow', workflow_id: selected, run_id: identifier(makeIdentity('run')), ...scheduled } : { action: 'control_workflow', workflow_id: selected, control: action, command_id: identifier(makeIdentity('command')) });
    } catch (failure) { requestError.textContent = failure.message || String(failure); }
  }
  async function send() {
    if (!pending || sending || !visible() || pending.acknowledged) return;
    const request = pending, epoch = generation, controller = new AbortController();
    postController = controller; sending = true; request.error = ''; requestError.textContent = ''; notice.textContent = 'Sending request…'; draw();
    try {
      await governanceClient.manageOrchestrator(JSON.parse(request.bytes), { signal: controller.signal });
      if (disposed || epoch !== generation || controller.signal.aborted || pending !== request) return;
      request.acknowledged = true; notice.textContent = 'Request received. Reading status…';
    } catch (failure) {
      if (disposed || epoch !== generation || pending !== request) return;
      request.error = failure.message || String(failure); requestError.textContent = request.error;
      notice.textContent = 'Result not confirmed. Refresh status before trying again.';
    } finally {
      sending = false; if (postController === controller) postController = null;
      if (visible() && pending === request) draw();
    }
    if (visible() && pending === request && request.acknowledged) await refresh();
  }
  form.addEventListener('submit', (event) => {
    event.preventDefault(); if (pending || sending || revisionLoading || !visible()) return;
    try {
      const id = identifier(workflowId.value);
      if (forbiddenReuse.has(id)) throw new Error('This immutable plan requires a fresh workflow ID before saving again.');
      const invalidPolicy = [repairs, workers, deadline].find((control) => !control.checkValidity());
      if (invalidPolicy) {
        policy.open = true;
        requestError.textContent = 'Check Policy: repair rounds must be 0–4, parallel workers 1–16, and time limit blank (automatic) or 30–7200 seconds. Use whole numbers.';
        invalidPolicy.reportValidity();
        invalidPolicy.focus();
        return;
      }
      const invalidField = [...form.elements].find((control) => control.willValidate && !control.checkValidity());
      if (invalidField) {
        for (let parent = invalidField.parentElement; parent && parent !== form; parent = parent.parentElement) {
          if (parent.tagName === 'DETAILS') parent.open = true;
        }
        requestError.textContent = 'Check the highlighted assignment field before saving.';
        form.reportValidity();
        invalidField.focus();
        return;
      }
      const payload = { action: 'create_workflow', workflow_id: id, owner_capsule_id: owner, workloads: editor.value(), policy: { ...(repairs.value === '' ? {} : { max_repair_rounds: Number(repairs.value) }), max_workers: Number(workers.value), ...(deadline.value === '' ? {} : { deadline_seconds: Number(deadline.value) }), task_list_requested: taskList.checked }, notify_owner: notifyOwner.checked, command_id: identifier(makeIdentity('command')) };
      const recovery=recoveryControls.value();if(recovery!==undefined)payload.policy.failure_recovery=recovery;
      if (fileScopes) payload.policy.file_scopes = structuredClone(fileScopes);
      if (revisionSource) {
        if (!revisionSource.rationale.trim()) throw new Error('Describe the revision scope before saving.');
        if (revisionSource.campaign) payload.campaign = { ...revisionSource.campaign,
          rationale:revisionSource.rationale, decisions:campaignDecisions() };
        else payload.revision_source = structuredClone(revisionSource);
      }
      if (campaignEnabled.checked && !revisionSource) payload.campaign = {
        campaign_id:id, expected_version:0, max_versions:Number(campaignLimit.value) };
      if (campaignEnabled.checked && revisionSource && !revisionSource.campaign) throw new Error('Remove the separate revision link before starting a campaign.');
      if (payload.campaign && (Number(repeatCount.value) > 1 || inboxEnabled.checked)) throw new Error('Campaigns cannot also repeat or process inbox messages.');
      if (Number(repeatCount.value) > 1 || inboxEnabled.checked) {
        if (!notifyOwner.checked) throw new Error('Repeated workflows need Return results to agent to retain the task budget.');
        if (deadline.value !== '' && (Number(repeatCount.value) - 1) * Number(repeatInterval.value) >= Number(deadline.value)) {
          throw new Error('The delays must fit within the series time limit. Reduce the runs or delay.');
        }
        payload.repeat = { count: Number(repeatCount.value), interval_seconds: Number(repeatInterval.value) };
        if (inboxEnabled.checked) {
          const types = inboxKinds.filter(item => item.control.checked).map(item => item.kind);
          if (!types.length) throw new Error('Choose at least one inbox message type.');
          payload.repeat.inbox = { sender_capsule_id: inboxSender.value, message_types: types, after_sequence: Number(inboxAfter.value) };
        }
      }
      JSON.stringify(payload); forbiddenReuse.add(id); selectWorkflow(id); cursor = null; pageNumber = 1; prepare(payload);
    } catch (failure) { requestError.textContent = failure.message || String(failure); }
  });
  function stop() {
    skillCandidate.suspend();
    revisionController?.abort(); revisionController = null; revisionLoading = false;
    generation++; readVersion++; listVersion++; readController?.abort(); listController?.abort();
    if (postController && sending && pending) {
      pending.acknowledged = false; pending.error = 'Result not confirmed. Refresh status before trying again.';
      postController.abort();
    }
    reading = false; listing = false; polling = false; scheduler.suspend();
  }
  function wake() {
    if (!visible()) return;
    if (pending && !pending.acknowledged) { notice.textContent = 'Result not confirmed. Refresh status before trying again.'; requestError.textContent = pending.error; }
    draw(); if (started) void refresh();
  }
  function suspend() { suspended = true; stop(); globalDirectory?.suspend(); }
  function resume() { if (disposed) return; suspended = false; globalDirectory?.resume(); wake(); }
  const visibility = () => { if (!visible()) { stop(); globalDirectory?.suspend(); } else { globalDirectory?.resume(); wake(); } };
  document.addEventListener('visibilitychange', visibility);
  const unsubscribeChanges = subscribeWorkflowChanges((workflowId) => {
    if (started && visible() && !sending && workflowId === selected) void refresh();
  });
  function dispose() { if (disposed) return; captureEvidence(); disposed = true; unsubscribeChanges(); skillCandidate.dispose(); stop(); globalDirectory?.dispose(); scheduler.dispose(); document.removeEventListener('visibilitychange', visibility); }
  function updateContext(nextProjection, nextGraph) {
    if (nextProjection?.capsule?.capsule_id !== owner) {
      throw new Error('Workflow context cannot change to another owner.');
    }
    if (!disposed) editor.updateScope(nextProjection, nextGraph);
  }
  // Only explicit editor/view state is retained. Server data and build permission
  // are always read again; an already-issued request is never resent on remount.
  const draftFields = { workflowId, repairs, workers, deadline, campaignLimit, repeatCount, repeatInterval,
    inboxSender, inboxAfter, timing, startAt, triggerId, triggerSender, candidateLimit, savedReviewIds, directId };
  const draftChecks = { taskList, notifyOwner, campaignEnabled, inboxEnabled, qualifySaved,
    ...Object.fromEntries(inboxKinds.map(({ kind, control }) => [`inbox_${kind}`, control])) };
  const draftDisclosures = { create, policy, campaignOptions, repeatOptions, buildPermission, savedReview, history };
  if (saved) {
    for (const [name, control] of Object.entries(draftFields)) {
      if (typeof saved.fields?.[name] === 'string') {
        const value = saved.fields[name];
        if (control.tagName === 'SELECT' && ![...control.options].some(option => option.value === value)) {
          const unavailable = node('option', '', `Unavailable - ${value}`);
          unavailable.value = value; unavailable.disabled = true; control.append(unavailable);
        }
        control.value = value;
      }
    }
    for (const [name, control] of Object.entries(draftChecks)) control.checked = saved.checks?.[name] === true;
    for (const [name, control] of Object.entries(draftDisclosures)) control.open = saved.disclosures?.[name] === true;
    for (const id of [...saved.recentViews].reverse()) rememberView(id);
    syncInbox();
    recoveryControls.restore(saved.recoveryDraft);
    if (selected !== saved.selected) {
      buildPermission.open = false; candidateLimit.value = '1'; savedReviewIds.value = ''; qualifySaved.checked = false;
    }
    if (pending) { requestError.textContent = pending.error || ''; notice.textContent = 'Previous request retained. Refresh status before explicitly retrying.'; }
  }
  function exportState() {
    captureEvidence();
    return { schema_version: 1, owner, selected, cursor, pageNumber, picker: picker.value,
      fields: Object.fromEntries(Object.entries(draftFields).map(([name, control]) => [name, control.value])),
      checks: Object.fromEntries(Object.entries(draftChecks).map(([name, control]) => [name, control.checked])),
      disclosures: Object.fromEntries(Object.entries(draftDisclosures).map(([name, control]) => [name, control.open])),
      workloads: editor.exportDraft(), recoveryDraft:recoveryControls.exportDraft(), recentViews: [...recentViews],
      fileScopes: fileScopes && structuredClone(fileScopes),
      revisionSource: revisionSource && structuredClone(revisionSource), revisionSuggestions: structuredClone(revisionSuggestions),
      evidence: [...evidenceStates].map(([id, value]) => [id, { outer: value.outer, tasks: [...value.tasks] }]),
      pending: pending && JSON.parse(JSON.stringify(pending)), retained: JSON.parse(JSON.stringify(retained)),
      forbiddenReuse: [...forbiddenReuse], globalDirectory: globalDirectory?.exportState() ?? null };
  }
  draw(); return { element, refresh, suspend, resume, dispose, updateContext, exportState };
}
