"use strict";
import {validateVMEProject} from "./vme-client.js";
import {VME_JSON_SNIPPETS} from "./vme-json-snippets.js";

const MAX_JSON_BYTES = 4 * 1024 * 1024;
const MAX_DRAFT_BYTES = 2 * 1024 * 1024;
const DRAFT_KEY = "agent-rocko.vme.json-drafts.v1";
const bytes = text => new TextEncoder().encode(text).byteLength;
const identity = loaded => JSON.stringify([loaded.selector, loaded.revision, loaded.change_token]);
const keyOf = selector => selector.kind === "named" ? `named:${selector.name}` : "current";
const encodePath = key => String(key).replaceAll("~", "~0").replaceAll("/", "~1");

export function canonicalProjectDifference(current, candidate, maximum = 200) {
  if (!Number.isSafeInteger(maximum) || maximum < 1 || maximum > 1000) throw new RangeError("Invalid diff limit.");
  const left = JSON.stringify(current), right = JSON.stringify(candidate);
  const currentBytes = bytes(left), candidateBytes = bytes(right);
  if (Math.max(currentBytes, candidateBytes) > MAX_JSON_BYTES) throw new RangeError("Project exceeds the diff size limit.");
  const changes = [], pending = [{a:current,b:candidate,path:"",depth:0}];
  let capped = false, visited = 0;
  const summary = value => {
    const text = JSON.stringify(value);
    return text.length > 500 ? text.slice(0, 500) + "... [truncated]" : text;
  };
  while (pending.length) {
    if (++visited > 100000 || changes.length >= maximum) { capped = true; break; }
    const {a,b,path,depth} = pending.pop();
    if (a === b) continue;
    if (depth > 64) throw new RangeError("Project exceeds the diff depth limit.");
    if (a && b && typeof a === "object" && typeof b === "object" && Array.isArray(a) === Array.isArray(b)) {
      const keys = [...new Set([...Object.keys(a), ...Object.keys(b)])].sort();
      for (let i=keys.length-1;i>=0;i--) {
        const key=keys[i], target=path+"/"+encodePath(key);
        if (!Object.hasOwn(a,key)) changes.push({path:target,kind:"added",after:summary(b[key])});
        else if (!Object.hasOwn(b,key)) changes.push({path:target,kind:"removed",before:summary(a[key])});
        else pending.push({a:a[key],b:b[key],path:target,depth:depth+1});
        if (changes.length >= maximum) { capped = pending.length > 0 || i > 0; break; }
      }
    } else changes.push({path:path || "/",kind:"changed",before:summary(a),after:summary(b)});
  }
  return {changed:changes.length > 0 || capped,current_bytes:currentBytes,candidate_bytes:candidateBytes,changes,capped};
}

export function projectJsonSnippets(example) {
  validateVMEProject(example);
  const templates=[];
  for (const [id,title,width,height] of [["landscape","Blank 1080p",1920,1080],["portrait","Blank vertical",1080,1920]]) {
    const project=structuredClone(example);
    project.output={...project.output,width,height,filename:`${id}.mp4`};
    project.media_bin=[];project.timeline.clips=[];project.timeline.transitions=[];project.timeline.transition_pairs=[];
    templates.push({id:`project:${id}`,category:"project",title,value:project},
      {id:`output:${id}`,category:"output",title:`${title} output`,value:structuredClone(project.output)});
  }
  return [...templates,...structuredClone(VME_JSON_SNIPPETS)];
}

export function insertProjectSnippet(text, snippet, start, end, replace = false) {
  if (!snippet || typeof snippet.value !== "object") throw new TypeError("Select a snippet.");
  const value=JSON.stringify(snippet.value,null,2);
  if (replace && snippet.category !== "project") throw new TypeError("Only a complete project template can replace the draft.");
  const next=replace ? value : text.slice(0,start)+value+text.slice(end);
  if (bytes(next)>MAX_JSON_BYTES) throw new RangeError("Project draft is too large.");
  return next;
}

function readDrafts(storage) {
  const text=storage.getItem(DRAFT_KEY);
  if (!text) return [];
  if (bytes(text)>MAX_DRAFT_BYTES) throw new RangeError("Saved draft collection exceeds its limit.");
  const rows=JSON.parse(text);
  if (!Array.isArray(rows) || rows.length>8) throw new TypeError("Saved drafts are malformed.");
  const seen=new Set();
  for (const row of rows) {
    if (row.schema!==1 || typeof row.key!=="string" || row.key.length>128 || seen.has(row.key) ||
        typeof row.base!=="string" || row.base.length>1024 || typeof row.text!=="string" ||
        typeof row.saved_at!=="string" || Number.isNaN(Date.parse(row.saved_at))) throw new TypeError("Saved draft is malformed.");
    seen.add(row.key);
  }
  return rows;
}
export function readProjectDraft(storage, selector) { return readDrafts(storage).find(row=>row.key===keyOf(selector)) ?? null; }
export function saveProjectDraft(storage, loaded, text, base = identity(loaded)) {
  if (typeof text!=="string" || bytes(text)>MAX_DRAFT_BYTES) throw new RangeError("Draft exceeds its 2 MiB recovery limit. Export or shorten it before leaving.");
  const rows=readDrafts(storage), key=keyOf(loaded.selector), row={schema:1,key,base,text,saved_at:new Date().toISOString()};
  const index=rows.findIndex(item=>item.key===key);
  if (index<0) rows.push(row);else rows[index]=row;
  const encoded=JSON.stringify(rows);
  if (rows.length>8 || bytes(encoded)>MAX_DRAFT_BYTES) throw new RangeError("Draft storage is full. Discard an unneeded draft first; existing drafts were retained.");
  storage.setItem(DRAFT_KEY,encoded);return row;
}
export function removeProjectDraft(storage, selector, expectedText = null) {
  const rows=readDrafts(storage).filter(row=>row.key!==keyOf(selector) || (expectedText !== null && row.text !== expectedText));
  if (rows.length) storage.setItem(DRAFT_KEY,JSON.stringify(rows));else storage.removeItem(DRAFT_KEY);
}

const node=(tag,text,cls="")=>{const n=document.createElement(tag);n.textContent=text;n.className=cls;return n;};
const action=(text,handler)=>{const n=node("button",text,"button secondary");n.type="button";n.addEventListener("click",handler);return n;};

// Browser drafts recover uncommitted JSON only. AR's revision store remains canonical.
export function createProjectJsonStudio({loaded,example,state,onChange,onApply,busy=false,storage=globalThis.localStorage}) {
  const root=node("section","","creator-settings-group");
  const error=node("p","","inline-error");error.setAttribute("role","status");error.hidden=true;
  const notice=node("p","","creator-field-help");notice.setAttribute("role","status");
  const report=err=>{error.textContent=err.message || String(err);error.hidden=false;};
  const source=node("textarea","","creator-input creator-code-editor");source.rows=22;source.spellcheck=false;source.value=state.text;
  source.setAttribute("aria-label","Project JSON draft");source.disabled=busy;
  const currentBase=identity(loaded);
  state.base ??= currentBase;
  let timer=null, pendingSave=false;
  state.review=null;state.confirmed=false;
  const persist=()=>{
    clearTimeout(timer);timer=null;
    if (!state.dirty || !pendingSave) return;
    try { saveProjectDraft(storage,loaded,state.text,state.base);pendingSave=false;notice.textContent="Recovery draft saved in this app's browser storage."; }
    catch(err) { report(err); }
  };
  const invalidate=()=>{state.review=null;state.confirmed=false;confirm.checked=false;apply.disabled=true;diff.replaceChildren();};
  const changed=()=>{state.text=source.value;state.dirty=true;pendingSave=true;invalidate();onChange(state.text);clearTimeout(timer);timer=setTimeout(persist,600);};
  source.addEventListener("input",changed);
  const recovery=node("div","","creator-actions");
  const saved=()=>readProjectDraft(storage,loaded.selector);
  try {
    const prior=saved();
    if (prior && !state.dirty) notice.textContent=`Recovery draft available from ${prior.saved_at}. Saved project revision is unchanged.`;
  } catch(err) {report(err);}
  const restore=action("Restore draft",()=>{try {const row=saved();if(!row)throw new Error("No recovery draft for this project.");clearTimeout(timer);pendingSave=false;source.value=state.text=row.text;state.base=row.base;state.dirty=true;invalidate();onChange(state.text);notice.textContent=state.base===currentBase ? "Draft restored. Review changes before replacing the saved revision." : "Draft belongs to an older revision. Compare with the current project before applying.";}catch(err){report(err);}});
  const discard=action("Discard recovery copy",()=>{try{removeProjectDraft(storage,loaded.selector);clearTimeout(timer);pendingSave=false;notice.textContent="Recovery copy removed. The current editor text is retained.";}catch(err){report(err);}});
  const save=action("Save draft",()=>{pendingSave=true;persist();});const reload=action("Use saved project",()=>{
    persist();clearTimeout(timer);pendingSave=false;
    state.text=source.value=JSON.stringify(loaded.project,null,2);state.base=currentBase;state.dirty=false;
    invalidate();onChange(state.text);notice.textContent="Showing the saved project. Any recovery copy is retained until you discard it.";
  });
  recovery.append(restore,save,reload,discard);
  root.append(node("p","Applied timeline edits are already saved as project revisions. JSON changes remain a draft until reviewed and applied. Recovery copies are limited to eight projects and 2 MiB total.","creator-field-help"),recovery,notice);
  const snippets=projectJsonSnippets(example);
  const picker=node("details","","creator-advanced");picker.append(node("summary","Snippet library"));
  const filters=node("div","","creator-form-grid two");
  const category=node("select","","creator-input");category.setAttribute("aria-label","Snippet category");
  ["all",...new Set(snippets.map(item=>item.category))].forEach(value=>category.append(new Option(value,value)));
  category.value=state.category || "all";
  const search=node("input","","creator-input");search.type="search";search.placeholder="Search snippets";search.setAttribute("aria-label","Search snippets");search.value=state.search || "";
  const list=node("select","","creator-input");list.size=7;list.setAttribute("aria-label","Snippet");
  const preview=node("pre","","creator-json");
  const selected=()=>snippets.find(item=>item.id===list.value);
  const show=()=>{state.snippet=list.value;preview.textContent=selected()?JSON.stringify(selected().value,null,2):"No matches.";replace.disabled=busy || selected()?.category!=="project";insert.disabled=busy || !selected();};
  const choose=()=>{state.category=category.value;state.search=search.value;list.replaceChildren();snippets.filter(item=>(category.value==="all"||item.category===category.value)&&`${item.title} ${item.id}`.toLowerCase().includes(search.value.toLowerCase())).forEach(item=>list.append(new Option(item.title,item.id)));if([...list.options].some(option=>option.value===state.snippet))list.value=state.snippet;show();};
  const place=replaceAll=>{try{source.value=insertProjectSnippet(source.value,selected(),source.selectionStart,source.selectionEnd,replaceAll);changed();source.focus();}catch(err){report(err);}};
  const insert=action("Insert at cursor",()=>place(false)),replace=action("Use project template",()=>place(true));
  category.addEventListener("change",choose);search.addEventListener("input",choose);list.addEventListener("change",show);choose();
  filters.append(category,search);picker.append(filters,list,preview,insert,replace);root.append(picker,source);
  const diff=node("div","","creator-settings-group");
  const confirm=node("input","");confirm.type="checkbox";confirm.checked=false;
  const label=node("label","","creator-check");label.append(confirm,document.createTextNode("Apply only the reviewed changes to this saved revision"));
  const review=action("Review changes",()=>{
    try {
      error.textContent="";error.hidden=true;
      const candidate=JSON.parse(state.text);validateVMEProject(candidate);
      const difference=canonicalProjectDifference(loaded.project,candidate);
      diff.replaceChildren(node("p",difference.capped ? "Review capped. Narrow the changes before applying." : `${difference.changes.length} changed paths; final semantics are checked again by the server.`,"creator-field-help"));
      for(const item of difference.changes){const row=node("article","","creator-settings-group");row.append(node("strong",`${item.kind}: ${item.path}`));if(item.before!==undefined)row.append(node("pre",`Before: ${item.before}`,"creator-json"));if(item.after!==undefined)row.append(node("pre",`After: ${item.after}`,"creator-json"));diff.append(row);}
      state.review=difference.changed&&!difference.capped ? {text:state.text,base:currentBase} : null;
      state.confirmed=false;confirm.checked=false;apply.disabled=true;
      if(state.base!==currentBase)notice.textContent="Compared the recovered draft with the current saved revision. Confirm only after reviewing these differences.";
    } catch(err){invalidate();report(err);}
  });
  const apply=action("Replace project document",()=>{try {
    if (!state.confirmed || state.review?.text!==state.text || state.review?.base!==identity(loaded)) throw new Error("Review and confirm the current draft again.");
    onApply(JSON.parse(state.text));
  }catch(err){report(err);}});
  apply.className="button danger";apply.disabled=true;
  confirm.addEventListener("change",()=>{state.confirmed=confirm.checked;apply.disabled=busy || !confirm.checked || state.review?.text!==state.text || state.review?.base!==currentBase;});
  root.append(error,review,diff,label,apply);
  root.querySelectorAll("input,select,textarea,button").forEach(control=>{if(busy)control.disabled=true;});
  const pagehide=()=>persist();globalThis.addEventListener?.("pagehide",pagehide);
  return {element:root,flush:persist,dispose(){persist();globalThis.removeEventListener?.("pagehide",pagehide);}};
}
