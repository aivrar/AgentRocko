// Enable an exact recipe for future use; this panel never starts a model.
export function createOnDemandSetup({invoke,makeIdentity,getRecipe,documentRef=document}) {
  const el=(tag,text='')=>{const n=documentRef.createElement(tag);n.textContent=text;return n;};
  const root=el('details');root.className='panel creator-advanced';root.append(el('summary','Load when needed'));
  root.append(el('p','Save the settings above as a model choice for any agent. The first message loads it; restarting keeps the choice without loading it. Idle unload frees its memory. Other active models are not evicted.'));
  const field=(text,node)=>{const label=el('label',text);label.className='creator-field';node.className='creator-input';node.setAttribute('aria-label',text);label.append(node);return label;};
  const name=el('input');name.maxLength=64;name.placeholder='For example, Coding — two requests';
  const idle=el('input');idle.type='number';idle.min='0';idle.max='604800';idle.value='600';
  const review=el('button','Review on-demand setup');review.type='button';review.className='button secondary';
  const enable=el('button','Enable loading when needed');enable.type='button';enable.className='button primary';enable.disabled=true;
  const confirmation=el('input');confirmation.type='checkbox';
  const consent=el('label');consent.className='creator-check';consent.append(confirmation,el('span','Allow this exact setup to load automatically when an agent uses it, including after restarting.'));
  const feedback=el('p');feedback.className='inline-notice';feedback.setAttribute('role','status');
  const list=el('div');list.className='work-stack';
  const refresh=el('button','Show on-demand setups');refresh.type='button';refresh.className='button secondary';
  root.append(field('On-demand setup name',name),field('Unload after idle seconds',idle),review,consent,enable,feedback,refresh,list);
  root.append(el('p','Use 0 to keep the model loaded until you unload it or close Agent Rocko. Otherwise choose at least 60 seconds.'));
  let plan=null,snapshot=null,busy=false,pending=null,reviewedForm=null,reviewVersion=0;
  const canonical=value=>JSON.stringify(value&&typeof value==='object'&&!Array.isArray(value)?Object.fromEntries(Object.keys(value).sort().map(k=>[k,JSON.parse(canonical(value[k]))])):Array.isArray(value)?value.map(v=>JSON.parse(canonical(v))):value);
  const call=(action,body={})=>invoke('/models/fleet',{method:'POST',body:{action:'on_demand.'+action,...body},readOnly:['list','plan'].includes(action),timeoutMs:['plan','save'].includes(action)&&body.recipe?.backend==='local'?180000:60000});
  const ready=()=>{enable.disabled=busy||!plan||!confirmation.checked;review.disabled=refresh.disabled=name.disabled=idle.disabled=confirmation.disabled=busy;};
  const invalidate=()=>{reviewVersion++;plan=null;pending=null;confirmation.checked=false;ready();};
  name.addEventListener('input',invalidate);idle.addEventListener('input',invalidate);confirmation.addEventListener('change',ready);
  async function show() {
    snapshot=await call('list');list.replaceChildren();
    for(const setup of snapshot.setups) {
      const row=el('div');row.className='creator-actions';const remove=el('button','Remove');remove.type='button';remove.className='button secondary';
      remove.setAttribute('aria-label','Remove on-demand setup '+setup.name);
      remove.addEventListener('click',async()=>{if(busy)return;busy=true;ready();try{await call('remove',{route_ref:setup.route_ref,expected_revision:snapshot.revision,command_id:makeIdentity('on-demand-remove'),confirmed:true});await show();feedback.textContent='Future automatic loads disabled. A loaded model keeps its existing unload settings.';}catch(error){feedback.textContent=error.message;}finally{busy=false;ready();}});
      const status=snapshot.runtime?.[setup.route_ref];
      const labels={ready:'Loaded',loading:'Loading',backoff:'Waiting before retry',unavailable:'Needs attention',stopping:'Unloading'};
      row.append(el('span',setup.name+' · '+(labels[status?.state]||'Loads when needed')),remove);list.append(row);
      if(status?.error)list.append(el('p',status.error));
    }
    if(!snapshot.setups.length)list.append(el('p','No on-demand setups saved.'));
  }
  refresh.addEventListener('click',async()=>{if(busy)return;busy=true;ready();try{await show();}catch(error){feedback.textContent=error.message;}finally{busy=false;ready();}});
  review.addEventListener('click',async()=>{if(busy)return;busy=true;plan=null;confirmation.checked=false;ready();feedback.textContent='Checking this configuration without loading…';
  const epoch=++reviewVersion;
  const started=Date.now(),timer=setInterval(()=>{if(busy&&epoch===reviewVersion&&root.isConnected)feedback.textContent=`Checking model and engine files — ${Math.floor((Date.now()-started)/1000)} seconds. A first review may read the model from disk. Nothing is loading.`;},1000);
  try{
    const recipe={...getRecipe(),idle_seconds:Number(idle.value)};
    const reviewedName=name.value.trim(),identity=canonical({name:reviewedName,recipe});
    const reviewed=await call('plan',{name:reviewedName,recipe});await show();
    if(epoch!==reviewVersion){feedback.textContent='Settings changed. Review the setup again.';return;}
    reviewedForm=identity;plan=reviewed;feedback.textContent=`${plan.notice} Model: ${recipe.backend==='local'?recipe.configuration.served_model_id:recipe.model_key}. Idle unload: ${recipe.idle_seconds} seconds.`;
  }catch(error){feedback.textContent=error.message;}finally{clearInterval(timer);busy=false;ready();}});
  enable.addEventListener('click',async()=>{if(enable.disabled)return;busy=true;ready();try{
    // Read the form again so changing the model after review cannot enable stale settings.
    const current={...getRecipe(),idle_seconds:Number(idle.value)};
    if(canonical({name:name.value.trim(),recipe:current})!==reviewedForm){invalidate();throw Error('Load settings changed. Review the setup again.');}
    pending||={name:plan.name,recipe:plan.recipe,reviewed_sha256:plan.reviewed_sha256,expected_revision:snapshot.revision,command_id:makeIdentity('on-demand-save'),confirmed:true};
    const saved=await call('save',pending);pending=null;plan=null;confirmation.checked=false;
    root.dispatchEvent(new CustomEvent('on-demand-saved',{bubbles:true,detail:{route_ref:saved.route_ref}}));
    try{await show();feedback.textContent='Enabled. Choose this setup in New agent or Change model. Nothing has been loaded.';}catch(refreshError){feedback.textContent='Enabled. Choose this setup in New agent or Change model. Could not refresh list: '+refreshError.message;}
  }catch(error){feedback.textContent=error.message;}finally{busy=false;ready();}});
  return root;
}
