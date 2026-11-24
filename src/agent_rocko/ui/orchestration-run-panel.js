// A saved AR execution, read once on inspection. Output paging is user initiated.
import { requestFailureExplanation } from './saved-chat-activity.js';

export function createOrchestrationRunPanel(data, readOutput, readEvidence = null) {
  const node = (tag, css = '', text = '') => {
    const result = document.createElement(tag);
    result.className = css; result.textContent = text; return result;
  };
  const human = value => String(value ?? 'Not reported').replaceAll('_', ' ');
  const operation = data.operation;
  const root = node('section', 'panel work-stack orchestration-run');
  root.append(node('h3', '', 'Tasks and reviews'), node('p', 'muted', operation.operation_id));
  root.append(node('p', '', `${human(operation.status)} · ${operation.workloads.length} tasks · ${Object.keys(data.outputs).length} saved outputs`));
  root.append(node('p', 'inline-notice', 'Saved snapshot. Inspect again to refresh. Resource cleanup is reported in the workflow status.'));
  if (data.partial_work?.notice) root.append(node('p', 'inline-notice', data.partial_work.notice));
  let busy = false;
  const controls = [];
  const sync = () => controls.forEach(({ button, allowed }) => {
    button.hidden = !allowed(); button.disabled = busy || button.hidden;
  });
  for (const task of operation.workloads) {
    const receipt = data.outputs[task.workload_id];
    const card = node('article', 'panel work-stack');
    card.append(node('h4', '', task.workload_id), node('p', '', `${human(task.state)} · Agent: ${task.owner_capsule_id} · Attempt ${task.attempt}`));
    const hostTest = receipt?.execution_kind === 'workspace_test'
      || operation.graph?.items?.some(item => item.request?.workload_id === task.workload_id
        && item.acceptance_check_ids?.includes('workspace-test-recorded'));
    if (hostTest) card.append(node('p', 'inline-notice', 'Host test: exact granted command; no model call. Recording a result does not mean the tests passed.'));
    if (task.failure_reason) {
      const code = task.failure_reason === 'executor_error:MediatedModelToolTurnLimit' ? 'tool_turn_limit'
        : task.failure_reason.startsWith('executor_error:') ? task.failure_reason.slice('executor_error:'.length) : task.failure_reason;
      const explanation = code === 'dependency_failed' ? 'This task could not start because a required earlier task failed.'
        : code === 'task_timeout' ? 'This task reached its time limit. Check saved work before starting a follow-up.'
        : requestFailureExplanation(code) || 'This task did not finish. See the saved diagnostics for its reported reason.';
      card.append(node('p', 'inline-error', explanation));
      const diagnostics = node('details', 'work-stack');
      diagnostics.append(node('summary', '', 'Failure details'), node('pre', 'media-text-preview', task.failure_reason));
      card.append(diagnostics);
    }
    if (!receipt) {
      const running = task.state === 'running';
      card.append(node('p', 'muted', running ? 'Task is running. No final output yet.'
        : ['pending', 'ready'].includes(task.state) ? 'Task has not started.' : 'No final output saved.'));
      const saved = data.partial_work?.tool_receipts.filter(row => row.workload_id === task.workload_id) ?? [];
      if (saved.length) {
        card.append(node('p', 'inline-notice', running
          ? 'Completed tool calls are saved below. Inspect again for newer activity.'
          : 'Work was saved before this task stopped. Check it before restarting.'));
        const partial = node('details', 'work-stack');
        partial.open = running;
        partial.append(node('summary', '', `${running ? 'Recent actions' : 'Saved actions'} (${saved.length})`));
        for (const row of saved) {
          const action = node('details', 'work-stack');
          action.append(node('summary', '', `${row.tool_id} · ${human(row.status)}`));
          if (row.observed_build_result?.candidate_id) action.append(node('p', '', `Candidate: ${row.observed_build_result.candidate_id}`));
          action.append(node('p', 'muted', `Receipt: ${row.receipt_sha256}`));
          partial.append(action);
        }
        card.append(partial);
      }
      root.append(card); continue;
    }
    const review = receipt.role === 'reviewer';
    const detail = node('details', 'work-stack');
    detail.open = review;
    detail.append(node('summary', '', review ? `Review · ${human(receipt.review?.verdict ?? 'unconfirmed')}` : 'Saved output'));
    const content = node('div', 'work-stack');
    const error = node('p', 'inline-error'); error.setAttribute('role', 'alert'); error.hidden = true;
    const progress = node('p', 'muted'); progress.setAttribute('aria-live', 'polite');
    const actions = node('div', 'creator-actions');
    let page = data.output_pages?.[task.workload_id] ?? null;
    const draw = () => {
      content.replaceChildren();
      if (!page) content.append(node('p', 'inline-notice', 'Output preview was not included. Read it to view the saved content.'));
      else {
        let parsed = null;
        if (review && page.offset === 0 && page.complete) {
          try { parsed = JSON.parse(page.content); } catch { /* Keep the exact saved text visible. */ }
        }
        if (parsed?.schema_version === 2 && typeof parsed.summary === 'string' && parsed.verdict === receipt.review?.verdict) {
          content.append(node('p', '', parsed.summary));
          for (const [key, title] of [['blocking_findings', 'Blocking findings'], ['suggested_tasks', 'Suggestions']]) {
            if (!Array.isArray(parsed[key]) || !parsed[key].length) continue;
            const extra = node('details', 'work-stack'); extra.append(node('summary', '', title));
            extra.append(node('pre', 'media-text-preview', JSON.stringify(parsed[key], null, 2))); content.append(extra);
          }
        } else content.append(node('pre', 'media-text-preview', page.content));
        progress.textContent = page.offset === 0 && page.complete ? 'Complete saved output.'
          : `Characters ${page.offset + 1}–${page.offset + Array.from(page.content).length}${page.complete ? ' · End of output' : ' · More available'}`;
      }
      sync();
    };
    const load = async offset => {
      if (busy) return;
      busy = true; sync(); error.textContent = ''; error.hidden = true; progress.textContent = 'Reading saved output…';
      try {
        const result = await readOutput(task.workload_id, receipt.artifact, offset);
        if (result) page = result;
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
      finally { busy = false; progress.textContent = ''; draw(); }
    };
    for (const [title, allowed, offset] of [
      ['Read output', () => page === null, () => 0],
      ['First page', () => page !== null && (page.offset > 0 || !page.complete), () => 0],
      ['Next page', () => page !== null && !page.complete, () => page.next_offset]
    ]) {
      const button = node('button', 'button secondary', title); button.type = 'button';
      controls.push({ button, allowed });
      button.addEventListener('click', () => { if (allowed()) void load(offset()); });
      actions.append(button);
    }
    const reference = node('details', 'work-stack'); reference.append(node('summary', '', 'Evidence reference'));
    reference.append(node('pre', 'media-text-preview', receipt.artifact.sha256));
    if (receipt.nested_return?.evidence?.sha256) reference.append(node('p', '', `Child lifecycle evidence: ${receipt.nested_return.evidence.sha256}`));
    detail.append(content, progress, error, actions, reference); card.append(detail);
    if (receipt.nested_return?.evidence && typeof readEvidence === 'function') {
      const child = node('details', 'work-stack');
      child.append(node('summary', '', 'Child team'));
      const facts = node('div', 'work-stack');
      const childProgress = node('p', 'muted'); childProgress.setAttribute('aria-live', 'polite');
      const childError = node('p', 'inline-error'); childError.hidden = true; childError.setAttribute('role', 'alert');
      const inspect = node('button', 'button secondary', 'Inspect child work'); inspect.type = 'button';
      let loaded = false;
      controls.push({ button: inspect, allowed: () => !loaded });
      inspect.addEventListener('click', async () => {
        if (busy || loaded) return;
        busy = true; sync(); childError.hidden = true; childError.textContent = '';
        childProgress.textContent = 'Reading saved child evidence…';
        try {
          const value = await readEvidence(task.workload_id, receipt);
          if (!value) return; // The owned read was cancelled or the workspace changed.
          const evidence = value.evidence, team = evidence.child_workflow;
          facts.replaceChildren();
          facts.append(node('p', '', `${human(team.completion.completion.status)} · ${team.original_workloads.length} child tasks`));
          facts.append(node('p', 'muted', `Workflow: ${team.workflow_id}`));
          facts.append(node('p', '', 'Parent resumed from the saved child completion.'));
          const tasks = node('ul');
          for (const work of team.original_workloads) {
            const output = team.outputs[work.workload_id];
            const status = output?.review ? `Review ${human(output.review.verdict)}`
              : output ? 'Output saved' : 'No saved output';
            tasks.append(node('li', '', `${human(work.role)}: ${work.workload_id} · ${status} · Agent: ${work.capsule_id}`));
          }
          facts.append(tasks);
          for (const [key, title] of [['first_segment', 'Coordinator tools'], ['continuation', 'Return tools']]) {
            const calls = evidence[key].tools.calls;
            const tools = node('details', 'work-stack');
            tools.append(node('summary', '', `${title} (${calls.length})`));
            if (!calls.length) tools.append(node('p', 'muted', 'No Agent Rocko tool calls recorded in this segment.'));
            for (const call of calls) {
              const item = node('details', 'work-stack');
              item.append(node('summary', '', `${call.tool_id} · ${human(call.status)}`));
              if (call.error_code) item.append(node('p', 'inline-error', call.error_code));
              item.append(node('pre', 'media-text-preview', JSON.stringify(call, null, 2)));
              tools.append(item);
            }
            facts.append(tools);
          }
          facts.append(node('p', 'muted', evidence.coverage));
          loaded = true;
        } catch (failure) {
          childError.textContent = failure.message || String(failure); childError.hidden = false;
        } finally {
          busy = false; childProgress.textContent = ''; sync();
        }
      });
      child.append(node('p', 'inline-notice', 'Saved handoff and return evidence from this output.'),
        facts, childProgress, childError, inspect);
      card.append(child);
    }
    root.append(card); draw();
  }
  if (data.partial_work?.omitted_receipts > 0) {
    root.append(node('p', 'muted', `${data.partial_work.omitted_receipts} other tool receipts are not shown in this bounded snapshot.`));
  }
  if (data.partial_work?.unverifiable_receipts > 0) {
    root.append(node('p', 'inline-notice', 'Some tool receipts could not be verified and are not shown.'));
  }
  return root;
}
