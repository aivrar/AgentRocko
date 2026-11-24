import { validateWorkflowRecovery } from './orchestrator-client.js';

export function createWorkflowRecoveryControls({ getWorkloads, getCapsules }) {
  const el = (tag,text='') => {const n=document.createElement(tag);n.textContent=text;return n;};
  const root=el('details');root.className='work-stack';root.append(el('summary','Model recovery'));
  const body=el('fieldset');body.className='work-stack';body.append(el('legend','Safe retries and backup agents'));
  const field=(title,control)=>{const n=el('label');n.className='creator-field';control.setAttribute('aria-label',title);n.append(el('span',title),control);return n;};
  const input=(type,value)=>{const n=el('input');n.type=type;n.className=type==='checkbox'?'creator-checkbox':'creator-input';n.value=value;return n;};
  const enabled=input('checkbox',''), retry=input('checkbox','');enabled.checked=true;retry.checked=true;
  const context=input('number','32768');context.min='512';context.max='2097152';context.step='1';
  const privacy=el('select');privacy.className='creator-input';
  for(const [value,title] of [['route','Same access as the failed model'],['local_only','Local models only'],['remote_allowed','Allow hosted and CLI models']]){const o=el('option',title);o.value=value;privacy.append(o);}privacy.value='route';
  const grid=el('div');grid.className='creator-form-grid two';
  grid.append(field('Enable model recovery',enabled),field('Retry a transient failure once per model',retry),
    field('Recovery minimum context (tokens)',context),field('Recovery model access',privacy));
  const refresh=el('button','Choose backup agents');refresh.type='button';refresh.className='button secondary';
  const list=el('div');list.className='work-stack';
  const feedback=el('p');feedback.className='inline-notice';feedback.setAttribute('role','status');
  let assignments=[], choices={}, locked=false;
  const render=()=>{
    list.replaceChildren();
    for(const spec of assignments){
      const group=el('details');group.className='work-stack';group.append(el('summary',`${spec.workload_id} · ${spec.capsule_id}`));
      const slots=el('div');slots.className='creator-form-grid two';
      for(let i=0;i<4;i++){
        const select=el('select');select.className='creator-input';const none=el('option','No backup');none.value='';select.append(none);
        const candidates=getCapsules().filter(c=>c.capsule_id!==spec.capsule_id &&
          (spec.role==='reviewer'?c.capsule_kind==='reviewer':['worker','sub_orchestrator'].includes(c.capsule_kind)));
        for(const c of candidates){const option=el('option',`${c.name||c.capsule_id} (${c.capsule_id})`);option.value=c.capsule_id;select.append(option);}
        const value=choices[spec.workload_id]?.[i]||'';
        if(value&&!candidates.some(c=>c.capsule_id===value)){const missing=el('option',`Unavailable: ${value}`);missing.value=value;select.append(missing);}
        select.value=value;
        select.addEventListener('change',()=>{choices[spec.workload_id]??=['','','',''];choices[spec.workload_id][i]=select.value;});
        slots.append(field(`${spec.workload_id} backup ${i+1}`,select));
      }
      group.append(slots);list.append(group);
    }
  };
  refresh.addEventListener('click',()=>{try{
    assignments=getWorkloads();const known=new Set(assignments.map(s=>s.workload_id));
    choices=Object.fromEntries(Object.entries(choices).filter(([key])=>known.has(key)));render();
    feedback.textContent='Backups are tried in order. Create the agents first; permissions, workspace and model suitability are checked before use.';
  }catch(error){feedback.textContent=error.message||'Finish the assignments first.';}});
  body.append(grid,el('p','Recovery uses the same follow-up round budget and time limit as review repairs. Completed work is retained. Mutating or uncertain tool calls stop automatic recovery.'),refresh,list,feedback);root.append(body);
  return {root,
    value(){
      // Off is sent as null. Unchanged defaults are left out: the service applies the same defaults.
      if(!enabled.checked)return null;
      const mapping=Object.fromEntries(Object.entries(choices).map(([key,values])=>[key,values.filter(Boolean)]).filter(([,values])=>values.length));
      const specs=getWorkloads();
      if(Object.keys(mapping).some(key=>!specs.some(s=>s.workload_id===key)))throw Error('Assignments changed. Refresh backup choices before saving.');
      const value={retry_once:retry.checked,fallback_capsules:mapping,minimum_context_tokens:Number(context.value),privacy:privacy.value};
      validateWorkflowRecovery(value);
      const same=value.retry_once&&!Object.keys(mapping).length&&value.minimum_context_tokens===32768&&value.privacy==='route';
      return same?undefined:value;
    },
    load(value){
      enabled.checked=value!==null;retry.checked=value?.retry_once??true;context.value=String(value?.minimum_context_tokens??32768);privacy.value=value?.privacy??'route';
      choices=structuredClone(value?.fallback_capsules??{});assignments=getWorkloads();render();
    },
    lock(value){locked=value;body.disabled=locked;},
    exportDraft(){return {enabled:enabled.checked,retry:retry.checked,context:context.value,privacy:privacy.value,choices:structuredClone(choices),assignments:structuredClone(assignments),open:root.open===true};},
    restore(draft){if(!draft)return;enabled.checked=draft.enabled===true;retry.checked=draft.retry===true;context.value=draft.context;privacy.value=draft.privacy;choices=structuredClone(draft.choices);assignments=structuredClone(draft.assignments);root.open=draft.open===true;render();body.disabled=locked;}
  };
}
