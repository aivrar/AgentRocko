"use strict";

// Download only a complete opened UTF-8 file whose exact bytes match its receipt.
export async function workspaceTextDownload(value) {
  if (!value?.exists || value.full_content !== true || typeof value.content !== 'string'
      || typeof value.path !== 'string' || !value.path || value.path.length > 4096
      || !/^[a-f0-9]{64}$/.test(value.sha256)) throw new TypeError('Open a complete saved file first.');
  const bytes = new TextEncoder().encode(value.content);
  if (bytes.length > 512 * 1024) throw new TypeError('This text download is limited to 512 KiB.');
  const digest = [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
    .map(part => part.toString(16).padStart(2, '0')).join('');
  if (digest !== value.sha256) throw new TypeError('Opened file bytes do not match their saved identity. Open the file again.');
  return {blob:new Blob([bytes], {type:'application/octet-stream'}),
    filename:value.path.split('/').at(-1).replace(/[\\/:*?"<>|\x00-\x1f]/g, '_') || 'workspace-file'};
}

function node(tag, className = "", text = "") {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

export function createWorkspaceCheckpointPanel({ applicationClient, openFileInCanvas = null }) {
  const root = node("details", "panel workspace-checkpoints");
  root.append(node("summary", "", "Rocko source checkpoints"), node("p", "",
    "Save selected files from Agent Rocko’s installed source and compare them later. Checkpoints keep immutable copies and use storage."));
  const label = node("label", "creator-field", "Source paths");
  const paths = node("textarea", "creator-input");
  paths.rows = 3;
  paths.maxLength = 65536;
  paths.placeholder = "src/agent_rocko/ui/capsule-memory-panel.js";
  paths.setAttribute("aria-label", "Source paths");
  label.append(paths, node("small", "creator-field-help", "One file or folder per line, relative to Agent Rocko’s installed source. Up to 64 paths and 512 files; choose focused folders."));
  const actions = node("div", "wo-actions");
  const message = node("p", ""); message.setAttribute("role", "status");
  const results = node("div", "wo-stack");
  const comparison = node("div", "wo-stack"); comparison.hidden = true;
  const controls = [];
  let active = true, suspended = false, busy = false, epoch = 0, controller = null;
  let after = null, loaded = false;
  let reviewDirty = false, pendingReview = null, reviewControls = [], reviewReason = null;
  const hash = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
  function clearReview() { reviewDirty = false; pendingReview = null; reviewControls = []; reviewReason = null; }
  function control(text, callback) {
    const button = node("button", "button", text); button.type = "button";
    button.addEventListener("click", callback); controls.push(button); return button;
  }
  const save = control("Save checkpoint", () => {
    const selected = paths.value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
    if (!selected.length || selected.length > 64 || new Set(selected).size !== selected.length) {
      message.textContent = "Enter 1–64 unique source paths."; return;
    }
    run("Saving checkpoint…", (signal) => applicationClient.invoke("/workspaces/actions", {
      method: "POST", body: { action: "checkpoint_capture", selected_paths: selected }, signal
    }), (value) => {
      validateSnapshot(value);
      clearReview();
      controls.splice(5);
      results.replaceChildren(renderSnapshot(value)); comparison.hidden = true;
      after = null; more.hidden = true;
      message.textContent = `Checkpoint saved · ${value.file_count} ${value.file_count === 1 ? "file" : "files"} · ${value.total_bytes.toLocaleString()} bytes.`;
    }, true);
  });
  const refresh = control("Browse checkpoints", () => load(null));
  const experiments = control('Experiments', () => run('Reading experiments…',
    signal => applicationClient.invoke('/workspaces?action=experiments', {signal}), value => {
      if (!Array.isArray(value.experiments) || value.experiments.length > 64) throw new TypeError('Invalid experiment directory.');
      const pending = value.pending_experiments ?? [];
      if (!Array.isArray(pending) || pending.length > 128) throw new TypeError('Invalid pending experiment directory.');
      clearReview(); controls.splice(5);
      results.replaceChildren(...value.experiments.map(item => renderExperiment(item)), ...pending.map(item => renderExperiment(item, true))); comparison.hidden = true;
      more.hidden = true; after = null;
      message.textContent = `${value.experiments.length} ${value.experiments.length === 1 ? 'experiment' : 'experiments'}. Copies contain only the selected checkpoint files.`;
      if (pending.length) message.textContent += ` ${pending.length} interrupted copies can be inspected for removal.`;
    }));
  const more = control("Next page", () => load(after)); more.hidden = true;
  const lookup = node("details", "inbox-payload");
  const reviewIdLabel = node("label", "creator-field", "Review ID");
  const reviewId = node("input", "creator-input"); reviewId.maxLength = 256; reviewId.setAttribute("aria-label", "Review ID");
  reviewIdLabel.append(reviewId);
  const readReview = control("Read review", () => {
    const id = reviewId.value.trim();
    if (!id || new TextEncoder().encode(id).length > 256 || /[\x00-\x20\x7f]/.test(id)) { message.textContent = "Enter a saved review ID."; return; }
    run("Reading saved review…", signal => applicationClient.invoke(`/workspaces?action=promotion_review&review_id=${encodeURIComponent(id)}`, { signal }), value => {
      if (!value || value.review_id !== id || !/^workspace-candidate:[0-9a-f]{64}$/.test(value.candidate_id) ||
          !hash(value.review_sha256) || !hash(value.comparison_sha256) || !hash(value.candidate_sha256) ||
          value.promotion_performed !== false || !["approved", "rejected"].includes(value.decision) ||
          typeof value.reason !== "string" || new TextEncoder().encode(value.reason).length > 16384 || typeof value.reviewer_id !== "string") {
        throw new TypeError("The saved review response is invalid.");
      }
      clearReview(); showReview(value); message.textContent = "Saved review loaded.";
    });
  });
  lookup.append(node("summary", "", "Find saved review"), reviewIdLabel, readReview);
  actions.append(save, refresh, experiments, more);
  root.append(label, actions, lookup, message, results, comparison);

  function validateSnapshot(value) {
    if (!value || !/^workspace-(checkpoint|candidate):[0-9a-f]{64}$/.test(value.snapshot_id)
      || !["checkpoint", "promotion_candidate"].includes(value.snapshot_kind)
      || !Number.isSafeInteger(value.file_count) || value.file_count < 0 || value.file_count > 512
      || !Number.isSafeInteger(value.total_bytes) || value.total_bytes < 0) {
      throw new TypeError("The checkpoint response is invalid. Browse checkpoints to inspect saved state.");
    }
  }
  function renderSnapshot(value) {
    validateSnapshot(value);
    const row = node("section", "panel wo-panel");
    row.append(node("strong", "", `${value.snapshot_kind === "checkpoint" ? "Checkpoint" : "Candidate"} · ${value.file_count} ${value.file_count === 1 ? "file" : "files"}`));
    const details = node("details", "inbox-payload");
    details.append(node("summary", "", "Identity and paths"), node("pre", "media-json",
      JSON.stringify({ snapshot_id: value.snapshot_id, selected_paths: value.selected_paths, total_bytes: value.total_bytes,
        created_by: value.created_by, base_checkpoint_id: value.base_checkpoint_id, snapshot_sha256: value.snapshot_sha256 }, null, 2)));
    row.append(details);
    if (value.snapshot_kind === 'checkpoint') {
      // Retain one exact identity if a response is lost; retry cannot make a second copy.
      const experimentId = `experiment-${globalThis.crypto.randomUUID()}`;
      row.append(control('Make experiment', () => run('Restoring checkpoint…',
        signal => applicationClient.invoke('/workspaces/actions', {method:'POST',signal,
          body:{action:'experiment_materialize',checkpoint_id:value.snapshot_id,experiment_id:experimentId}}),
        receipt => {
          if (receipt.experiment_id !== experimentId || receipt.checkpoint_id !== value.snapshot_id) throw new TypeError('Experiment response crossed identity.');
          clearReview(); controls.splice(5); results.replaceChildren(renderExperiment(receipt));
          comparison.hidden = true; more.hidden = true; after = null;
          message.textContent = 'Checkpoint restored as a separate copy. No command ran and source was unchanged.';
        }, true)));
    }
    if (value.snapshot_kind === "checkpoint") row.append(control("Compare with source", () => run("Comparing source…",
      (signal) => applicationClient.invoke(`/workspaces?action=checkpoint_compare&checkpoint_id=${encodeURIComponent(value.snapshot_id)}`, { signal }),
      (result) => {
        if (result.checkpoint_id !== value.snapshot_id || result.mutates_state !== false
          || typeof result.has_changes !== "boolean") throw new TypeError("The comparison response does not match this checkpoint.");
        const sections = [];
        for (const [key, title] of Object.entries({ added: "Added", deleted: "Deleted", modified: "Modified", mode_changed: "Permissions changed" })) {
          const files = result[key];
          if (!Array.isArray(files) || files.length > 512 || files.some((path) => typeof path !== "string" || path.length > 4096)) {
            throw new TypeError("The comparison file list is invalid.");
          }
          if (files.length) {
            const section = node("section", "");
            section.append(node("strong", "", `${title} (${files.length})`), node("pre", "media-json", files.join("\n")));
            sections.push(section);
          }
        }
        if (result.has_changes !== Boolean(sections.length)) throw new TypeError("The comparison counts are inconsistent.");
        comparison.replaceChildren(...sections);
        comparison.hidden = !result.has_changes;
        message.textContent = result.has_changes ? "Source changes found. Review the comparison below." : "No source changes since this checkpoint.";
      })));
    if (value.snapshot_kind === "checkpoint") row.append(control("Prepare candidate", () => run("Preparing source candidate…",
      signal => applicationClient.invoke("/workspaces/actions", { method: "POST", signal,
        body: { action: "promotion_prepare", checkpoint_id: value.snapshot_id } }), prepared => {
        validateSnapshot(prepared?.candidate);
        if (prepared.promotion_performed !== false || prepared.candidate.snapshot_kind !== "promotion_candidate" ||
            prepared.candidate.base_checkpoint_id !== value.snapshot_id) throw new TypeError("The candidate does not match this checkpoint.");
        validateCandidateComparison(prepared.candidate, prepared.comparison);
        clearReview(); controls.splice(5);
        results.replaceChildren(renderSnapshot(prepared.candidate)); after = null; more.hidden = true;
        showCandidate(prepared.candidate, prepared.comparison);
        message.textContent = "Candidate saved. Review its immutable changes; no installation was performed.";
      }, true)));
    else row.append(control("Compare candidate", () => run("Reading candidate changes…", async signal => {
      const candidate = await applicationClient.invoke(`/workspaces?action=snapshot&snapshot_id=${encodeURIComponent(value.snapshot_id)}`, { signal });
      validateSnapshot(candidate);
      if (candidate.snapshot_id !== value.snapshot_id || candidate.snapshot_kind !== "promotion_candidate" ||
          !/^workspace-checkpoint:[0-9a-f]{64}$/.test(candidate.base_checkpoint_id)) throw new TypeError("The candidate identity is invalid.");
      const diff = await applicationClient.invoke(`/workspaces?action=promotion_compare&checkpoint_id=${encodeURIComponent(candidate.base_checkpoint_id)}&candidate_id=${encodeURIComponent(candidate.snapshot_id)}`, { signal });
      return { candidate, diff };
    }, ({ candidate, diff }) => { showCandidate(candidate, diff); message.textContent = "Candidate comparison loaded. Review is independent from its author."; })));
    return row;
  }
  function renderExperiment(value, pending = false) {
    let removeControl = null;
    if (value?.schema_version !== 1 || typeof value.experiment_id !== 'string' || value.experiment_id.length > 256
        || !/^workspace-checkpoint:[a-f0-9]{64}$/.test(value.checkpoint_id) || !hash(value.receipt_sha256)
        || !Number.isSafeInteger(value.file_count) || value.file_count < 0 || value.file_count > 512
        || !Number.isSafeInteger(value.total_bytes) || value.total_bytes < 0 || value.total_bytes > 64*1024*1024
        || (value.file_count === 0 && value.total_bytes !== 0)
        || value.execution_started !== false || value.source_modified !== false) throw new TypeError('Invalid experiment receipt.');
    const row = node('section','panel wo-panel');
    const identity = node('details','inbox-payload');
    identity.append(node('summary','','Identity and size'),
      node('pre','media-json',JSON.stringify({experiment_id:value.experiment_id,checkpoint_id:value.checkpoint_id,
        receipt_sha256:value.receipt_sha256,total_bytes:value.total_bytes},null,2)));
    row.append(node('strong','',`${pending ? 'Interrupted experiment' : 'Experiment'} · ${value.file_count} ${value.file_count === 1 ? 'file' : 'files'}`),
      node('p','execution-history-note',value.experiment_id),
      node('p','execution-history-note','A separate copy of the selected files at this checkpoint.'),identity,
      control('Inspect removal', () => run('Inspecting experiment storage…',
        signal => applicationClient.invoke(`/workspaces?action=experiment_cleanup_review&experiment_id=${encodeURIComponent(value.experiment_id)}&pending=${pending}`, {signal}), review => {
          if (review?.schema_version !== 1 || review.experiment_id !== value.experiment_id || review.pending !== pending
              || review.receipt_sha256 !== value.receipt_sha256 || !hash(review.review_sha256) || review.mutates !== false
              || review.checkpoint_preserved !== true || !Number.isSafeInteger(review.reclaimable_bytes) || review.reclaimable_bytes < 0
              || !Number.isSafeInteger(review.file_count) || review.file_count < 0 || review.file_count > 513
              || !Number.isSafeInteger(review.test_run_count ?? 0) || (review.test_run_count ?? 0) < 0
              || (review.test_run_count ?? 0) > 128) throw new TypeError('Invalid experiment cleanup review.');
          if (removeControl) {
            const index = controls.indexOf(removeControl);
            if (index >= 0) controls.splice(index, 1);
          }
          removeControl = control('Remove experiment', () => {
              if (!globalThis.confirm?.(`Remove this experiment copy, including its changes and ${review.test_run_count ?? 0} retained test records and their logs? The saved checkpoint is kept.`)) return;
              run('Removing reviewed experiment…', signal => applicationClient.invoke('/workspaces/actions', {method:'POST',signal,
                body:{action:'experiment_remove',experiment_id:value.experiment_id,pending,review_sha256:review.review_sha256}}), result => {
                if (result?.schema_version !== 1 || result.experiment_id !== value.experiment_id || result.pending !== pending
                    || result.review_sha256 !== review.review_sha256 || result.removed !== true || result.checkpoint_preserved !== true
                    || !Number.isSafeInteger(result.freed_bytes) || result.freed_bytes !== review.reclaimable_bytes
                    || (result.removed_test_runs ?? 0) !== (review.test_run_count ?? 0)) throw new TypeError('Invalid experiment removal result.');
                row.hidden = true; comparison.hidden = true;
                message.textContent = 'Experiment copy removed. Saved checkpoint preserved.';
              });
            });
          comparison.replaceChildren(node('strong', '', value.experiment_id), node('p', '', `Remove this separate copy: ${review.file_count} files and ${review.test_run_count ?? 0} retained test records with their logs; ${review.reclaimable_bytes.toLocaleString()} bytes. Its saved checkpoint and Agent Rocko source are preserved.`), removeControl);
          comparison.hidden = false;
          message.textContent = 'Removal review ready. Nothing has been deleted.';
        })));
    if (!pending) row.append(control('Compare experiment', () => run('Comparing experiment…',
        signal=>applicationClient.invoke(`/workspaces?action=experiment_compare&experiment_id=${encodeURIComponent(value.experiment_id)}`,{signal}),result=>{
          if (result.experiment_id !== value.experiment_id || result.comparison?.checkpoint_id !== value.checkpoint_id
              || result.comparison?.mutates_state !== false) throw new TypeError('Experiment comparison crossed identity.');
          comparison.replaceChildren(node('pre','media-json',JSON.stringify(result.comparison,null,2)));
          comparison.hidden=false;message.textContent='Compared the experiment with its saved checkpoint.';
        })));
    if (!pending) row.append(control('Release conversation', () => run('Checking conversation ownership…',
      signal => applicationClient.invoke(`/workspaces?action=experiment_release_review&experiment_id=${encodeURIComponent(value.experiment_id)}`, {signal}), review => {
        if (review?.schema_version !== 1 || review.experiment_id !== value.experiment_id
            || typeof review.capsule_id !== 'string' || !hash(review.review_sha256)
            || !Number.isSafeInteger(review.conversation_count) || review.conversation_count < 0
            || review.files_preserved !== true || review.checkpoint_preserved !== true
            || typeof review.released !== 'boolean') throw new TypeError('Invalid session release review.');
        if (review.released) {
          message.textContent = 'Conversation already released. Inspect removal to remove the separate copy.';
          return;
        }
        const apply = control('Release reviewed owner', () => {
          if (!globalThis.confirm?.('Permanently release this archived or interrupted conversation from its workspace? Files are kept until you inspect and confirm removal separately.')) return;
          run('Releasing conversation ownership…', signal => applicationClient.invoke('/workspaces/actions', {method:'POST', signal,
            body:{action:'experiment_release', experiment_id:value.experiment_id, review_sha256:review.review_sha256}}), result => {
            if (result?.schema_version !== 1 || result.experiment_id !== value.experiment_id
                || result.capsule_id !== review.capsule_id || result.review_sha256 !== review.review_sha256
                || result.released !== true || result.files_preserved !== true
                || result.checkpoint_preserved !== true) throw new TypeError('Invalid session release result.');
            comparison.hidden = true;
            message.textContent = 'Conversation released. Files are kept; inspect removal when ready.';
          });
        });
        comparison.replaceChildren(node('strong', '', review.capsule_id),
          node('p', '', review.interrupted_creation ? 'Release this interrupted creation. Its original creation request will no longer resume.'
            : `Release this archived conversation tree (${review.conversation_count} ${review.conversation_count === 1 ? 'conversation' : 'conversations'}). Its workspace cannot be used again by this tree.`), apply);
        comparison.hidden = false;
        message.textContent = 'Release review ready. No files will be deleted.';
      })));
    if (!pending) row.append(editPanel(value), runPanel(value));
    return row;
  }
  function editPanel(value) {
    const panel=node('details','inbox-payload');
    panel.append(node('summary','','Edit copy'),node('p','',
      'Edit UTF-8 text up to 512 KiB in this separate copy. Saves check the current file identity; Agent Rocko’s installed source and saved checkpoint stay unchanged. Save your text before leaving this view.'));
    const file=node('input','creator-input');file.maxLength=4096;file.placeholder='src/module.py';file.setAttribute('aria-label','Copy file path');
    const text=node('textarea','creator-input');text.rows=12;text.maxLength=512*1024;text.setAttribute('aria-label','Copy file content');
    const fileLabel=node('label','creator-field','File'),textLabel=node('label','creator-field','Text');
    fileLabel.append(file);textLabel.append(text);
    let loaded=null,dirty=false,draftRevision=0;
    const provenance=node('p','creator-field-help');provenance.hidden=true;
    const handoff=control('Use file in Canvas',()=>{
      if(!loaded?.exists||dirty||loaded.path!==file.value.trim()){message.textContent='Open the saved file before using it in Canvas. Unsaved text is not published.';return;}
      try { openFileInCanvas({experiment_id:value.experiment_id,path:loaded.path,expected_sha256:loaded.sha256}); }
      catch(error) { message.textContent=String(error?.message||'The file could not be opened in Canvas.').slice(0,512); }
    });
    handoff.hidden=true;
    file.addEventListener('input',()=>{draftRevision+=1;loaded=null;handoff.hidden=true;provenance.hidden=true;});
    text.addEventListener('input',()=>{draftRevision+=1;dirty=true;handoff.hidden=true;});
    function openFile() {
      if(dirty&&!globalThis.confirm?.('Discard the unsaved text and open this file?'))return;
      const requested=file.value.trim(),requestedDraftRevision=draftRevision;
      run('Reading copy file…',signal=>applicationClient.invoke(
        `/workspaces?action=experiment_file&experiment_id=${encodeURIComponent(value.experiment_id)}&path=${encodeURIComponent(requested)}`,{signal}),result=>{
        if(result?.experiment_id!==value.experiment_id||result.path!==requested||typeof result.content!=='string'
            ||typeof result.exists!=='boolean'||result.full_content!==true
            ||(result.exists?!hash(result.sha256):result.sha256!==null))throw new TypeError('Invalid workspace file response.');
        if(file.value.trim()!==requested){message.textContent='Selection changed. Open the selected file again.';return;}
        if(draftRevision!==requestedDraftRevision){message.textContent='Draft or selection changed while the file was loading. Your text was kept; reopen when ready.';return;}
        if(typeof result.picture==='string'&&result.picture){
          loaded=null;text.value='';dirty=false;handoff.hidden=true;
          provenance.hidden=!result.exists;
          provenance.textContent=result.exists?`Current copy file: ${result.path} · SHA-256 ${result.sha256}. This identifies current saved bytes, not an earlier review approval.`:'';
          message.textContent=result.picture;return;
        }
        loaded=result;text.value=result.content;dirty=false;
        handoff.hidden=!result.exists||typeof openFileInCanvas!=='function';
        provenance.hidden=!result.exists;
        provenance.textContent=result.exists?`Current copy file: ${result.path} · SHA-256 ${result.sha256}. This identifies current saved bytes, not an earlier review approval.`:'';
        message.textContent=result.exists?'File loaded from the copy.':'New file. Saving will create its folders inside this copy.';
      });
    }
    const open=control('Open file',openFile);
    function save(remove) {
      if(!loaded||loaded.path!==file.value.trim()){message.textContent='Open this file before saving.';return;}
      if(remove&&!globalThis.confirm?.('Delete this file from the copy? The saved checkpoint and Agent Rocko source are kept.'))return;
      const sent={action:'experiment_file_write',experiment_id:value.experiment_id,path:loaded.path,
        expected_sha256:loaded.sha256,content:remove?null:text.value};
      run(remove?'Deleting copied file…':'Saving copied file…',signal=>applicationClient.invoke('/workspaces/actions',{method:'POST',signal,body:sent}),result=>{
        if(result?.experiment_id!==value.experiment_id||result.path!==sent.path||result.deleted!==remove
            ||result.source_modified!==false||(remove?result.sha256!==null:!hash(result.sha256)))throw new TypeError('Invalid workspace save result.');
        if(file.value.trim()===sent.path){
          if(remove&&!dirty)text.value='';
          loaded={...loaded,sha256:result.sha256,exists:!remove,content:remove?'':sent.content};
          dirty=remove?Boolean(text.value):text.value!==sent.content;
          handoff.hidden=remove||dirty||typeof openFileInCanvas!=='function';
          provenance.hidden=remove;
          provenance.textContent=remove?'':`Current copy file: ${sent.path} · SHA-256 ${result.sha256}. This identifies current saved bytes, not an earlier review approval.`;
        }
        message.textContent=`${remove?'Deleted':'Saved'} ${sent.path} in the copy.${dirty?' Unsaved text remains in the editor.':''}`;
      });
    }
    const download=control('Download opened file',()=>{
      const selected=loaded;
      if (!selected?.exists || dirty || selected.path!==file.value.trim()) {
        message.textContent='Open or save this file before downloading. Unsaved text is not downloaded.';return;
      }
      run('Checking opened file bytes...',()=>workspaceTextDownload(selected),result=>{
        if (loaded!==selected || dirty || selected.path!==file.value.trim()) throw new Error('Selection changed. Open the selected file again.');
        const url=URL.createObjectURL(result.blob),link=node('a');
        link.href=url;link.download=result.filename;
        try { link.click(); } finally { setTimeout(()=>URL.revokeObjectURL(url),1000); }
        message.textContent='Download requested for the exact opened file. Reopen to check for newer changes; this is not a review approval.';
      });
    });
    const listing=node('div','wo-stack');
    let cursor=null,listControls=[];
    const moreFiles=control('More copy files',()=>listFiles(cursor));moreFiles.hidden=true;
    function listFiles(after=null) {
      run('Reading copy file list...',signal=>applicationClient.invoke(
        `/workspaces?action=experiment_files&experiment_id=${encodeURIComponent(value.experiment_id)}&limit=25${after===null?'':`&after_path=${encodeURIComponent(after)}`}`,{signal}),page=>{
        if (page?.schema_version!==1 || page.experiment_id!==value.experiment_id || page.directory!==''
            || page.coverage!=='current_copy_regular_files' || page.content_hashed!==false
            || !Array.isArray(page.files) || page.files.length>25 || typeof page.has_more!=='boolean'
            || page.files.some(item=>typeof item.path!=='string' || !item.path || item.path.length>4096
              || !Number.isSafeInteger(item.size_bytes) || item.size_bytes<0)
            || new Set(page.files.map(item=>item.path)).size!==page.files.length
            || (page.has_more ? !page.files.length || page.next_after_path!==page.files.at(-1).path
              || page.next_after_path===after : page.next_after_path!==null)) throw new TypeError('Invalid copy file page.');
        for (const item of listControls) { const index=controls.indexOf(item);if(index>=0)controls.splice(index,1); }
        listControls=page.files.map(item=>control(`Open ${item.path}`,()=>{
          if(dirty&&!globalThis.confirm?.('Discard the unsaved text and open this file?'))return;
          file.value=item.path;loaded=null;dirty=false;handoff.hidden=true;provenance.hidden=true;openFile();
        }));
        listing.replaceChildren(...listControls);
        cursor=page.next_after_path;moreFiles.hidden=!page.has_more;
        message.textContent=`${page.files.length} files on this page${page.has_more?' - more available':''}. Open a file to read its current contents.`;
      });
    }
    const browse=control('Browse copy files',()=>listFiles());
    panel.append(browse,listing,moreFiles);
    const actions=node('div','wo-actions');actions.append(open,download,control('Save file',()=>save(false)),control('Delete file',()=>save(true)));
    actions.append(handoff);
    panel.append(fileLabel,textLabel,actions,provenance);return panel;
  }
  function runPanel(value) {
    const panel = node('details', 'inbox-payload');
    panel.append(node('summary', '', 'Run and debug'), node('p', '',
      'Bind this copy to a conversation first. Commands run offline in the managed Linux sandbox: 256 MiB memory, 16 processes, and up to 30 seconds. Project files are read-only; use /tmp for temporary output.'));
    const runtime = node('select', 'creator-input'); runtime.setAttribute('aria-label', 'Command runtime');
    for (const [key, label] of [['python','Python'],['bash','Bash']]) {
      const option = node('option','',label); option.value=key; runtime.append(option);
    }
    runtime.value='python';
    const args = node('textarea','creator-input'); args.rows=3; args.maxLength=16384;
    args.value='["-m", "unittest", "discover"]'; args.setAttribute('aria-label','Command arguments');
    const timeout = node('input','creator-input'); timeout.type='number'; timeout.min='1'; timeout.max='30';
    timeout.value='15'; timeout.setAttribute('aria-label','Command timeout');
    const runId = node('input','creator-input'); runId.maxLength=128; runId.setAttribute('aria-label','Run ID');
    for (const [text,input,help] of [['Runtime',runtime,'Installed Python or Bash. No package installation or network access.'],
      ['Arguments',args,'A JSON array of arguments, for example ["script.py"]. Python tests default to unittest discovery.'],
      ['Timeout (seconds)',timeout,'1–30 seconds. Stop cancels the owned process.'],
      ['Run ID',runId,'Assigned when starting a command. Keep it to inspect an interrupted request.']]) {
      const label=node('label','creator-field',text); label.append(input,node('small','creator-field-help',help));panel.append(label);
    }
    const output=node('pre','media-json');
    const details=node('details','inbox-payload'), evidence=node('pre','media-json');
    details.append(node('summary','','Execution details'),evidence);
    const history=node('div','wo-stack');
    function show(result) {
      if (result?.schema_version!==1 || result.experiment_id!==value.experiment_id || typeof result.run_id!=='string'
          || typeof result.state!=='string') throw new TypeError('Workspace run result crossed identity.');
      runId.value=result.run_id;
      output.textContent=result.log_tail||result.reason||result.message||'No output.';
      evidence.textContent=JSON.stringify({...result,log_tail:undefined},null,2);
      message.textContent=`Run ${result.state}${Number.isInteger(result.returncode)?` · exit ${result.returncode}`:''}.`;
    }
    const stop=node('button','button','Stop'); stop.type='button';stop.disabled=true;
    stop.addEventListener('click',()=>{controller?.abort();message.textContent='Stop requested. Inspect this run to confirm its outcome.';});
    const start=control('Run',()=>run('Running in the offline sandbox…', signal=>{
      const argumentsValue=JSON.parse(args.value),seconds=Number(timeout.value);
      if (!Array.isArray(argumentsValue)||!argumentsValue.length||argumentsValue.length>32
          ||argumentsValue.some(arg=>typeof arg!=='string')||!Number.isInteger(seconds)||seconds<1||seconds>30) {
        throw new TypeError('Use a JSON array of 1–32 arguments and a 1–30 second timeout.');
      }
      const ident=`run-${globalThis.crypto.randomUUID()}`;runId.value=ident;stop.disabled=false;
      return applicationClient.invoke('/workspaces/actions',{method:'POST',signal,timeoutMs:(seconds+15)*1000,
        body:{action:'experiment_run',experiment_id:value.experiment_id,run_id:ident,runtime:runtime.value,
          arguments:argumentsValue,timeout_seconds:seconds}}).finally(()=>{stop.disabled=true;});
    },show));
    function inspectRun(ident) {
      run('Reading run…',signal=>applicationClient.invoke(
        `/workspaces?action=experiment_run_result&experiment_id=${encodeURIComponent(value.experiment_id)}&run_id=${encodeURIComponent(ident)}`,{signal}),show);
    }
    const inspect=control('Inspect run',()=>inspectRun(runId.value.trim()));
    const browse=control('Run history',()=>run('Reading run history…',signal=>applicationClient.invoke(
      `/workspaces?action=experiment_runs&experiment_id=${encodeURIComponent(value.experiment_id)}`,{signal}),result=>{
      if (result?.experiment_id!==value.experiment_id||!Array.isArray(result.runs)||result.runs.length>128) throw new TypeError('Invalid workspace run history.');
      history.replaceChildren(...result.runs.map(item=>{
        if (typeof item.run_id!=='string'||!hash(item.record_sha256))throw new TypeError('Invalid run identity.');
        const row=node('section','panel wo-panel');
        const select=node('button','button','Inspect');select.type='button';
        select.addEventListener('click',()=>inspectRun(item.run_id));
        const remove=node('button','button','Remove record');remove.type='button';
        remove.addEventListener('click',()=>{
          if (!globalThis.confirm?.('Remove this run record and its diagnostic log? Workspace files and checkpoints are kept.'))return;
          run('Removing run record…',signal=>applicationClient.invoke('/workspaces/actions',{method:'POST',signal,
            body:{action:'experiment_run_remove',experiment_id:value.experiment_id,run_id:item.run_id,record_sha256:item.record_sha256}}),removed=>{
            if (removed?.removed!==true||removed.run_id!==item.run_id||removed.experiment_id!==value.experiment_id)throw new TypeError('Invalid run removal result.');
            row.hidden=true;message.textContent='Run record removed. Workspace files are kept.';
          });
        });
        const buttons=node('div','wo-actions');buttons.append(select,remove);
        row.append(node('strong','',`${item.state} · ${item.run_id}`),node('pre','media-json',`${item.runtime} ${item.arguments_preview}`),buttons);return row;
      }));
      message.textContent=`${result.runs.length} retained runs (limit 128).`;
    }));
    const actions=node('div','wo-actions');actions.append(start,stop,inspect,browse);panel.append(actions,output,details,history);
    return panel;
  }
  function validateCandidateComparison(candidate, diff) {
    if (!hash(candidate.snapshot_sha256) || candidate.snapshot_id !== `workspace-candidate:${candidate.snapshot_sha256}` ||
        !diff || diff.observed_snapshot_id !== candidate.snapshot_id || diff.checkpoint_id !== candidate.base_checkpoint_id ||
        !hash(diff.comparison_sha256) || diff.mutates_state !== false || typeof diff.has_changes !== "boolean") {
      throw new TypeError("The comparison does not match this immutable candidate.");
    }
    for (const key of ["added", "deleted", "modified", "mode_changed"]) {
      if (!Array.isArray(diff[key]) || diff[key].length > 512 || diff[key].some(path => typeof path !== "string" || path.length > 4096)) {
        throw new TypeError("The candidate change list is invalid.");
      }
    }
    if (diff.has_changes !== ["added", "deleted", "modified", "mode_changed"].some(key => diff[key].length)) {
      throw new TypeError("The candidate change counts are inconsistent.");
    }
  }
  function showCandidate(candidate, diff) {
    validateCandidateComparison(candidate, diff); clearReview();
    const summary = node("div", "wo-stack");
    summary.append(node("h4", "", "Candidate review"), node("p", "execution-history-note",
      `Author: ${candidate.created_by ?? "Unknown"}. An independent reviewer must inspect the saved changes. This records a decision; it does not install or modify source.`));
    for (const [key, title] of Object.entries({ added: "Added", deleted: "Deleted", modified: "Modified", mode_changed: "Permissions changed" })) {
      if (diff[key].length) summary.append(node("strong", "", `${title} (${diff[key].length})`), node("pre", "media-json", diff[key].join("\n")));
    }
    if (!diff.has_changes) summary.append(node("p", "", "No changes from the base checkpoint."));
    const identity = node("details", "inbox-payload");
    identity.append(node("summary", "", "Review identity"), node("pre", "media-json", JSON.stringify({
      candidate_id: candidate.snapshot_id, candidate_sha256: candidate.snapshot_sha256,
      checkpoint_id: candidate.base_checkpoint_id, comparison_sha256: diff.comparison_sha256 }, null, 2)));
    const label = node("label", "creator-field", "Review reason");
    reviewReason = node("textarea", "creator-input"); reviewReason.rows = 3; reviewReason.maxLength = 16384;
    reviewReason.setAttribute("aria-label", "Review reason");
    reviewReason.addEventListener("input", () => { reviewDirty = true; });
    label.append(reviewReason);
    const buttons = node("div", "wo-actions");
    function reviewButton(text, callback) {
      const button = node("button", "button secondary", text); button.type = "button";
      button.addEventListener("click", callback); reviewControls.push(button); buttons.append(button);
    }
    function saveReview(decision) {
      if (busy) return;
      const reason = reviewReason.value;
      if (!reason.trim() || new TextEncoder().encode(reason).length > 16384) {
        message.textContent = "Explain the review in up to 16 KiB of text."; return;
      }
      if (pendingReview && (pendingReview.decision !== decision || pendingReview.reason !== reason)) {
        message.textContent = "Confirm the previous review or discard this draft before changing its decision."; return;
      }
      pendingReview ??= { action: "promotion_review", candidate_id: candidate.snapshot_id,
        expected_candidate_sha256: candidate.snapshot_sha256, expected_comparison_sha256: diff.comparison_sha256,
        review_id: `workspace-review-${globalThis.crypto.randomUUID()}`, decision, reason };
      const sent = pendingReview;
      run("Saving independent review…", signal => applicationClient.invoke("/workspaces/actions", { method: "POST", body: sent, signal }), receipt => {
        if (!receipt || receipt.review_id !== sent.review_id || receipt.candidate_id !== sent.candidate_id ||
            receipt.candidate_sha256 !== sent.expected_candidate_sha256 || receipt.comparison_sha256 !== sent.expected_comparison_sha256 ||
            receipt.decision !== sent.decision || receipt.reason !== sent.reason || receipt.promotion_performed !== false ||
            !hash(receipt.review_sha256) || typeof receipt.created !== "boolean" ||
            typeof receipt.reviewer_id !== "string" || !receipt.reviewer_id || receipt.reviewer_id === candidate.created_by) {
          throw new TypeError("The review was not confirmed. Retry the same decision.");
        }
        clearReview(); showReview(receipt);
        message.textContent = receipt.created ? "Independent review saved." : "Previous review confirmed.";
      }, true, true);
    }
    reviewButton("Approve candidate", () => saveReview("approved"));
    reviewButton("Reject candidate", () => saveReview("rejected"));
    reviewButton("Discard review", () => { if (busy) return; clearReview(); comparison.replaceChildren(); comparison.hidden = true; message.textContent = "Review draft closed."; });
    summary.append(identity, label, buttons);
    comparison.replaceChildren(summary); comparison.hidden = false;
  }
  function showReview(receipt) {
    reviewId.value = receipt.review_id;
    comparison.replaceChildren(node("h4", "", `Review ${receipt.decision}`), node("p", "", receipt.reason),
      node("p", "execution-history-note", `Reviewer: ${receipt.reviewer_id} · Review ID: ${receipt.review_id}. No installation performed.`));
    comparison.hidden = false;
  }
  function setBusy(value) { busy = value; paths.disabled = value; reviewId.disabled = value; [...controls, ...reviewControls].forEach(button => { button.disabled = value; }); if (reviewReason) { reviewReason.disabled = value; reviewReason.readOnly = pendingReview !== null; } }
  function run(pending, request, done, writes = false, review = false) {
    if (!active || suspended || busy) return;
    if (!review && (reviewDirty || pendingReview)) { message.textContent = "Finish or discard the current review before navigating."; return; }
    const current = ++epoch; controller = new AbortController(); setBusy(true);
    message.textContent = pending;
    Promise.resolve().then(() => {
      if (!active || suspended || current !== epoch) return null;
      return request(controller.signal);
    }).then((value) => {
      if (active && !suspended && current === epoch) done(value);
    }).catch((error) => {
      if (active && !suspended && current === epoch) message.textContent =
        `${String(error?.message || "Request failed").slice(0, 512)}${review ? " Retry the same decision to confirm an uncertain save." : writes ? " Browse saved checkpoints or experiments before trying again; the save may have completed." : ""}`;
    }).finally(() => { if (current === epoch) { controller = null; setBusy(false); } });
  }
  function load(cursor) {
    run("Reading checkpoints…", (signal) => applicationClient.invoke(
      `/workspaces?action=list&limit=20${cursor ? `&after_snapshot_id=${encodeURIComponent(cursor)}` : ""}`, { signal }), (value) => {
      if (!Array.isArray(value.snapshots) || value.snapshots.length > 20) throw new TypeError("The checkpoint page is invalid.");
      // Drop references to controls from the replaced page; no retained DOM growth.
      clearReview();
      controls.splice(5);
      const rows = value.snapshots.map(renderSnapshot);
      results.replaceChildren(...rows); comparison.hidden = true;
      if (typeof value.has_more !== "boolean" || (value.has_more
        && (typeof value.next_snapshot_id !== "string" || value.next_snapshot_id === cursor
          || !/^workspace-(checkpoint|candidate):[0-9a-f]{64}$/.test(value.next_snapshot_id)))) {
        throw new TypeError("The checkpoint page cursor is invalid.");
      }
      after = value.has_more ? value.next_snapshot_id : null; more.hidden = !after; loaded = true;
      message.textContent = rows.length ? `${rows.length} checkpoints shown.` : "No checkpoints saved.";
    });
  }
  root.addEventListener("toggle", () => { if (root.open && !loaded) load(null); });
  function suspend() {
    if (!active || suspended) return;
    suspended = true; epoch += 1; controller?.abort(); controller = null;
    if (busy) message.textContent = "Request interrupted. Browse checkpoints to check saved state.";
    setBusy(false);
  }
  return { element: root, suspend, resume() { if (active) suspended = false; },
    dispose() { suspend(); active = false; } };
}
