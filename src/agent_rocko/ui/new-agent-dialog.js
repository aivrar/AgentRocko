// A short path through the same creation and sharing actions used by Team.
export function createNewAgentDialog({invoke, client, makeIdentity, onCreated, reportError}) {
  const el=(tag,text='',cls='')=>{const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n;};
  let dialog=null,pending=null,busy=false,version=0;
  const close=()=>{if(busy)return;version++;dialog?.remove();dialog=null;};
  return {dispose:close,async open(parentId,parentName) {
    if(busy)return;
    if(pending&&pending.creation?.parent_capsule_id!==parentId)pending=null;
    close();const epoch=version;
    dialog=el('dialog','','model-switch-dialog new-agent-dialog');
    const heading=el('h2','New agent');heading.id=makeIdentity('new-agent-title');dialog.setAttribute('aria-labelledby',heading.id);
    const dismiss=el('button','Close','button secondary');dismiss.type='button';dismiss.addEventListener('click',close);
    const header=el('div','','creator-actions');header.append(heading,dismiss);
    const form=el('form','','work-stack');
    const field=(title,control)=>{const label=el('label',title,'creator-field');control.className='creator-input';control.setAttribute('aria-label',title);label.append(control);return label;};
    const name=el('input');name.maxLength=64;name.required=true;name.placeholder='For example, Research';
    const objective=el('textarea');objective.rows=3;objective.maxLength=4096;objective.placeholder='What should this agent help you with?';
    const profile=el('select'),model=el('select');
    const profileSummary=el('p','Starts as a single agent. You can grant workspace access in its chat.','creator-field-help');
    const option=(select,value,text)=>{const n=el('option',text);n.value=value;select.append(n);};
    option(profile,'','Custom agent');option(model,'','Use configured default');
    const share=el('p',`Starts a fresh conversation under ${parentName||parentId}. You and its parent can read it; you can chat with it immediately. It does not start work until you send a message.`);
    const feedback=el('p','Reading profiles and models…','inline-notice');feedback.setAttribute('role','status');
    const create=el('button','Create and open chat','button primary');create.type='submit';
    const discard=el('button','Start over','button secondary');discard.type='button';discard.hidden=true;
    const submitRow=el('div','','creator-actions');submitRow.append(create,discard);
    const controls=[name,objective,profile,model,create];controls.forEach(n=>n.disabled=true);
    discard.addEventListener('click',()=>{if(busy)return;pending=null;discard.hidden=true;create.textContent='Create and open chat';controls.slice(0,4).forEach(n=>n.disabled=false);feedback.textContent='Draft cleared. Choose a name and model, then open your new chat.';name.focus();});
    form.append(field('Agent profile',profile),profileSummary,field('Name',name),field('Purpose',objective),field('Model',model),
      el('p','Use a loaded model, saved on-demand setup, CLI or hosted connection. Loading on demand starts only when a message needs it.','creator-field-help'),share,feedback,submitRow);
    dialog.append(header,form);dialog.addEventListener('cancel',event=>{event.preventDefault();close();});
    document.body.append(dialog);dialog.showModal();
    const alive=()=>epoch===version&&dialog?.isConnected;
    let parent,profiles=[],knownModels=new Set(),defaultAvailable=false;
    function applyProfile() {
      const template=profiles.find(p=>p.profile_id===profile.value)?.template;
      const canCoordinate=template?.can_create_children && template.capability_ids.includes('orchestrators.manage');
      profileSummary.textContent=template
        ? `${canCoordinate?'Can create its own team.':'Starts as a single agent.'} ${template.capability_ids.length?'Uses the profile’s saved project and tool access.':'Uses the same app tools as Rocko.'} Workspace edits still need the permissions you grant in chat.`
        : (parent?.capability_ids.length?'Starts as a single agent with its parent’s existing project and tool access.':'Starts as a single agent with the same app tools as Rocko.')+' You can grant workspace edits in its chat.';
      if(!template)return;
      name.value=template.name;objective.value=template.objective;model.value=template.model_route_ref||'';
      if(template.model_route_ref&&model.value!==template.model_route_ref){option(model,template.model_route_ref,'Saved model unavailable — refresh its connection');model.value=template.model_route_ref;}
    }
    profile.addEventListener('change',applyProfile);
    try {
      const [owner,saved,routes]=await Promise.all([
        invoke('/orchestrators?action=capsule&view=identity&capsule_id='+encodeURIComponent(parentId),{method:'GET'}),
        client.agentProfiles(),invoke('/orchestrators?action=model_selection&capsule_id='+encodeURIComponent(parentId),{method:'GET'})]);
      if(!alive())return;
      parent=owner.capsule;
      if(parent?.capsule_id!==parentId||!parent.can_create_children||parent.max_descendant_depth<1)throw Error('This agent cannot create a team. Open Rocko and choose New agent there.');
      profiles=saved.profiles.filter(p=>p.template.capsule_kind==='sub_orchestrator');
      knownModels=new Set(routes.routes.map(r=>r.route_ref));defaultAvailable=routes.default_available!==false;
      for(const p of profiles)option(profile,p.profile_id,p.template.name);
      for(const r of routes.routes) {
        const effort=r.reasoning_effort?` · Reasoning: ${r.reasoning_effort}`:'';
        const context=Number.isSafeInteger(r.context_tokens)?` · ${r.context_tokens.toLocaleString()} tokens`:'';
        option(model,r.route_ref,`${r.display_name||r.model}${effort} · ${r.provider_id}${context}`);
      }
      model.value=routes.selected_route_ref||'';
      profile.value=profiles.some(p=>p.profile_id===saved.default_profile_id)?saved.default_profile_id:'';applyProfile();
      controls.forEach(n=>n.disabled=false);feedback.textContent='Choose a name and model, then open your new chat. Reusable agent profiles can be saved in Chat > Team > Agent profiles.';
      if(pending){name.value=pending.creation.name;objective.value=pending.creation.objective;model.value=pending.creation.model_route_ref||'';create.textContent='Finish opening created agent';discard.hidden=false;controls.slice(0,4).forEach(n=>n.disabled=true);feedback.textContent='A previous creation needs confirmation. This button reuses that request; it does not create a second agent.';}
      name.focus();
    }catch(error){if(alive()){feedback.textContent=error.message;reportError('Read new-agent options',error);}}
    form.addEventListener('submit',async event=>{
      event.preventDefault();if(busy||!parent)return;
      if(!pending) {
        if(!name.value.trim()){name.focus();return;}
        const template=profiles.find(p=>p.profile_id===profile.value)?.template;
        if(model.value?!knownModels.has(model.value):!defaultAvailable){feedback.textContent='Choose an available model, or connect an AI in Models > Connect AI first.';model.focus();return;}
        const master=parent.capsule_kind==='master_orchestrator';
        if(template && (template.max_descendant_depth>parent.max_descendant_depth-1 || (!master && (
            template.project_ids.some(id=>!parent.project_ids.includes(id)) || template.capability_ids.some(id=>!parent.capability_ids.includes(id)))))) {
          feedback.textContent='This profile needs permissions or delegation depth that its parent does not have. Choose Custom agent or adjust the profile in Team.';return;
        }
        const capsuleId=makeIdentity('agent');
        pending={creation:{action:'create',capsule_id:capsuleId,parent_capsule_id:parentId,capsule_kind:'sub_orchestrator',origin:'user',
          name:name.value.trim(),objective:objective.value.trim()||'Help with requests in this conversation.',isolation_level:'logical',
          project_ids:template?.project_ids||parent.project_ids,capability_ids:template?.capability_ids||parent.capability_ids,
          can_create_children:template?.can_create_children||false,max_descendant_depth:template?.max_descendant_depth||0,
          model_route_ref:model.value||null,share_with_creator:true,conversation:{mode:'fresh'},command_id:makeIdentity('new-agent')},
          grantId:makeIdentity('agent-chat'),grantCommand:makeIdentity('agent-chat-grant')};
      }
      busy=true;controls.forEach(n=>n.disabled=true);dismiss.disabled=true;feedback.textContent='Creating your agent and opening chat…';
      let creationConfirmed=false;
      try {
        const request=pending;await client.manageOrchestrator(request.creation);
        creationConfirmed=true;
        await client.manageOrchestrator({action:'grant',grant_id:request.grantId,subject_capsule_id:request.creation.capsule_id,
          grantee_kind:'user',grantee_id:'user',scope_kind:'capsule',scope_id:request.creation.capsule_id,
          permissions:['publish_content'],expires_at_ns:null,command_id:request.grantCommand});
        pending=null;busy=false;close();onCreated({capsule_id:request.creation.capsule_id,name:request.creation.name,capsule_kind:'sub_orchestrator',status:'active'});
      }catch(error){
        let rejected=false;
        if(!creationConfirmed&&[400,403,422].includes(error.status)) {
          try {await invoke('/orchestrators?action=capsule&view=identity&capsule_id='+encodeURIComponent(pending.creation.capsule_id),{method:'GET'});}
          catch(check){rejected=check.status===404;}
        }
        if(rejected){pending=null;discard.hidden=true;controls.slice(0,4).forEach(n=>n.disabled=false);create.textContent='Create and open chat';feedback.textContent=`${error.message} Adjust the details and try again.`;}
        else {discard.hidden=false;feedback.textContent=`${error.message||'Creation could not be confirmed.'} Retry to finish this same agent. No second agent will be created.`;create.textContent='Finish opening created agent';}
        reportError('Create agent',error);
      }
      finally{busy=false;dismiss.disabled=false;create.disabled=false;discard.disabled=false;}
    });
  }};
}
