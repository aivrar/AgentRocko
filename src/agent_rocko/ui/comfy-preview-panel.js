import { RecursivePollScheduler } from './poll-scheduler.js';

export function createComfyPreviewPanel(client) {
  const element = document.createElement('details'); element.className = 'creator-advanced';
  const summary = document.createElement('summary'); summary.textContent = 'Live preview';
  const status = document.createElement('p'); status.className = 'creator-runtime-status';
  status.setAttribute('role', 'status');
  const progress = document.createElement('progress'); progress.max = 1; progress.hidden = true;
  progress.style.cssText = 'width:100%;max-width:100%';
  progress.setAttribute('aria-label', 'Current sampling step progress');
  const image = document.createElement('img'); image.hidden = true;
  image.alt = 'Sampling preview, not the saved final output';
  image.style.cssText = 'max-width:100%;max-height:360px;object-fit:contain';
  const note = document.createElement('p'); note.className = 'creator-field-help';
  note.textContent = 'Shows this run only. Preview frames are temporary; final outputs are saved separately. Close to stop watching.';
  const body = document.createElement('div'); body.className = 'work-stack';
  body.append(status, progress, image, note); element.append(summary, body);
  let operation = null, controller = null, suspended = false, disposed = false, failures = 0, revision = 0;
  const terminal = () => !operation || ['completed', 'failed', 'cancelled', 'indeterminate'].includes(operation.state);
  const available = () => !disposed && !suspended && element.open && !document.hidden && !terminal() && typeof client?.preview === 'function';
  const scheduler = new RecursivePollScheduler(async () => {
    if (!available()) return;
    const expected = revision, selected = operation;
    const request = new AbortController(); controller = request;
    try {
      const result = await client.preview(selected.operation_id, {generation: selected.generation, signal: request.signal});
      if (request.signal.aborted || expected !== revision || !available()) return;
      failures = 0;
      if (result.reason === 'finished' && result.state !== 'pending') {
        status.textContent = 'Sampling ended. Refresh status to inspect the final result.';
        scheduler.suspend();
        return;
      }
      if (result.progress_fraction !== null) {
        progress.hidden = false; progress.value = result.progress_fraction;
      } else { progress.hidden = true; progress.removeAttribute('value'); }
      status.textContent = result.state === 'pending' ? 'Waiting for sampling to start…'
        : result.reason === 'busy' ? 'Another viewer is reading this run. Waiting…'
        : result.reason === 'disconnected' ? 'Preview connection closed. Reconnecting while this panel is open…'
        : `Watching${result.node_id ? ` node ${result.node_id}` : ''}${result.progress_fraction !== null ? ` · ${Math.round(result.progress_fraction * 100)}%` : ''}.`;
      if (result.image) {
        image.src = `data:${result.image.media_type};base64,${result.image.base64}`;
        image.hidden = false;
      } else if (!image.hasAttribute('src')) {
        status.textContent += ' No sampling image yet. The runtime preview method must be enabled.';
      }
    } catch (error) {
      if (request.signal.aborted || expected !== revision || !available()) return;
      failures += 1;
      status.textContent = failures >= 3 ? 'Preview unavailable. Close and reopen to retry; the run continues.'
        : 'Preview unavailable. Retrying the connection; the run continues.';
      if (failures >= 3) scheduler.suspend();
      throw error;
    } finally {
      if (controller === request) controller = null;
    }
  }, {intervalMs: 750, maximumBackoffMs: 5000, jitterRatio: 0});

  function stop() {
    revision += 1; scheduler.suspend(); controller?.abort();
    image.removeAttribute('src'); image.hidden = true; progress.hidden = true;
  }
  function synchronize() {
    if (available()) { failures = 0; status.textContent = 'Waiting for sampling progress…'; scheduler.resume(); }
    else { stop(); status.textContent = terminal() ? 'Open an active run to watch its sampling progress.' : 'Preview paused.'; }
  }
  element.addEventListener('toggle', synchronize);
  document.addEventListener('visibilitychange', synchronize);
  return {element,
    update(next) {
      const changed = next?.operation_id !== operation?.operation_id || next?.generation !== operation?.generation;
      operation = next;
      if (changed || terminal()) { stop(); element.open = false; }
    },
    suspend() { suspended = true; synchronize(); },
    resume() { suspended = false; synchronize(); },
    dispose() { disposed = true; stop(); scheduler.dispose(); document.removeEventListener('visibilitychange', synchronize); element.removeEventListener('toggle', synchronize); }
  };
}
