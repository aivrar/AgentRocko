"use strict";

function node(tag, text = "", className = "") {
  const value = document.createElement(tag); value.textContent = text; value.className = className; return value;
}
function field(label, control) { const wrapper=node("label",label,"creator-field");wrapper.append(control);return wrapper; }
function control(tag,label) { const value=node(tag,"","creator-input");value.setAttribute("aria-label",label);return value; }

export function createDonorProjectImport({state,busy,onReview,onImport,onSelect,onEdit}) {
  const panel=node("details","","vme-import-section");panel.open=state.open===true;
  panel.addEventListener("toggle",()=>{state.open=panel.open;});
  panel.append(node("summary","Import a project file (JSON)"),node("p","Choose the JSON file from an existing project folder. The original JSON is preserved. Import media separately, then relink missing clips in the editor.","creator-field-help"));
  const file=control("input","Project file (JSON)");file.type="file";file.accept=".json,application/json";file.disabled=busy||!!state.pending;
  file.addEventListener("change",()=>{const selected=file.files?.[0];if(selected)onSelect(selected);});
  const name=control("input","Imported project name");name.value=state.name||"";name.maxLength=96;name.disabled=busy||!!state.pending;
  name.addEventListener("input",()=>{state.name=name.value;});
  panel.append(field("Project JSON",file),field("New project name",name));
  if(state.fileName)panel.append(node("p",state.fileName,"creator-field-help"));
  const review=node("button","Review import","button secondary");review.type="button";review.disabled=busy||!!state.pending||!state.sourceText;review.addEventListener("click",onReview);panel.append(review);
  if(state.review) {
    panel.append(node("p",`${state.review.project.timeline.clips.length} clips; ${state.review.missing_count} missing media sources. Nothing is overwritten.`,"inline-notice"));
    for(const row of state.review.sources.filter(row=>row.missing).slice(0,30))panel.append(node("p",`${row.label} - ${row.clip_ids.length} clips`,"creator-field-help"));
    if(state.review.missing_count>30)panel.append(node("p","The editor lists the remaining missing sources after import.","creator-field-help"));
    for(const warning of state.review.warnings)panel.append(node("p",warning,"inline-notice"));
    const save=node("button",state.pending?"Retry import":"Import project","button primary");save.type="button";save.disabled=busy;save.addEventListener("click",onImport);panel.append(save);
  }
  if(state.pending) {
    const edit=node("button","Edit import","button secondary");edit.type="button";edit.disabled=busy;edit.addEventListener("click",onEdit);panel.append(edit);
  }
  return panel;
}

export function donorRelinkCommand(project, sourceKey, mediaId, duration = null) {
  const clips=project.timeline.clips.filter(c=>c.donor_source_key===sourceKey && c.placeholder?.state==="pending");
  const media=project.media_bin.find(item=>item.media_id===mediaId);
  if(!clips.length || !media || clips.some(c=>!media.media_type.startsWith(`${c.type}/`)))throw new TypeError("Choose compatible media for these missing clips.");
  const commands=clips.map(clip=>{
    const command={type:"resolve_placeholder",clip_id:clip.id,media_id:mediaId};
    if(clip.placeholder.needs_duration) {
      if(!Number.isFinite(duration)||duration<=0||duration>86400)throw new TypeError("Enter a valid clip duration before relinking.");
      command.duration=duration;
    }
    return command;
  });
  return {type:"compound",commands};
}

export function createDonorRelinkPanel({project,busy,onRelink}) {
  const groups=new Map();
  for(const clip of project.timeline.clips)if(clip.donor_source_key && clip.placeholder?.state==="pending") {
    const rows=groups.get(clip.donor_source_key)||[];rows.push(clip);groups.set(clip.donor_source_key,rows);
  }
  if(!groups.size)return null;
  const panel=node("details","","vme-import-section");panel.open=true;
  panel.append(node("summary",`Missing media (${groups.size})`),node("p","Import replacement files into this project's media list, then link them here. Each link updates all matching clips in one undo step.","creator-field-help"));
  for(const [key,clips] of [...groups].slice(0,50)) {
    const row=node("div","","panel");row.append(node("strong",`${clips[0].placeholder.label} - ${clips.length} clips`));
    const select=control("select",`Replacement for ${clips[0].placeholder.label}`);select.disabled=busy;
    const empty=node("option","Choose media");empty.value="";select.append(empty);
    for(const item of project.media_bin.filter(m=>clips.every(c=>m.media_type.startsWith(`${c.type}/`)))) {
      const option=node("option",item.display_name||item.media_id);option.value=item.media_id;select.append(option);
    }
    row.append(select);
    let duration=null;
    if(clips.some(c=>c.placeholder.needs_duration)) {
      duration=control("input","Missing clip duration (seconds)");duration.type="number";duration.min="0.001";duration.max="86400";duration.step="any";duration.disabled=busy;
      row.append(field("Duration required (seconds)",duration));
    }
    const error=node("p","","inline-error");error.hidden=true;
    const link=node("button","Link clips","button secondary");link.type="button";link.disabled=busy||!select.value;
    select.addEventListener("change",()=>{link.disabled=busy||!select.value;});
    link.addEventListener("click",()=>{try{onRelink(donorRelinkCommand(project,key,select.value,duration?Number(duration.value):null));}catch(failure){error.textContent=failure.message;error.hidden=false;}});
    row.append(link,error);panel.append(row);
  }
  if(groups.size>50)panel.append(node("p","Showing the first 50 missing sources. Remaining sources appear as these are resolved.","creator-field-help"));
  return panel;
}
