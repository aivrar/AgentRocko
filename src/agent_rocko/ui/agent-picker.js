// Presentation preferences only: never changes an agent's state or access.
const STORAGE_KEY='ar.agent-visits.v1';
const MAX_VISITS=64;
// One light-dismiss listener per document, including after workspace re-mounts.
const dismissals=new WeakMap();
function lightDismiss(documentRef,details,close) {
  let state=dismissals.get(documentRef);
  if(!state) {
    state={active:null}; dismissals.set(documentRef,state);
    documentRef.addEventListener('pointerdown',event=>{
      const active=state.active;
      if(active && (!active.details.isConnected || !active.details.contains(event.target))) {
        state.active=null;active.close();
      }
    },true);
  }
  details.addEventListener('toggle',()=>{
    if(details.open && details.isConnected) {
      if(state.active?.details!==details)state.active?.close();
      state.active={details,close};
    } else if(state.active?.details===details) state.active=null;
  });
}
export function readAgentVisits(storage) {
  try {
    const rows=JSON.parse(storage?.getItem(STORAGE_KEY)||'[]');
    return Array.isArray(rows)?rows.filter(r=>Array.isArray(r)&&typeof r[0]==='string'&&r[0].length<=256&&Number.isFinite(r[1])).slice(0,MAX_VISITS):[];
  } catch { return []; }
}
export function rememberAgentVisit(id,storage,now=Date.now()) {
  if(!id)return;
  try {storage?.setItem(STORAGE_KEY,JSON.stringify([[id,now],...readAgentVisits(storage).filter(r=>r[0]!==id)].slice(0,MAX_VISITS)));} catch { /* Storage can be disabled. */ }
}
function updated(item) {try{return BigInt(item.updated_at_ns||0);}catch{return 0n;}}
export function agentPickerRows(items,{masterId,selectedId,visits=[],query='',showAll=false,label=id=>id.capsule_id,limit=8,now=Date.now()}={}) {
  const seen=new Map(visits),search=query.trim().toLocaleLowerCase();
  const visitedNs=id=>BigInt(Math.trunc(seen.get(id)||0))*1000000n;
  const rank=item=>{const visit=visitedNs(item.capsule_id),change=updated(item);return visit>change?visit:change;};
  const rows=[...items].sort((a,b)=>{
    const left=rank(a),right=rank(b);
    return left===right?label(a).localeCompare(label(b)):left>right?-1:1;
  });
  const pinned=rows.filter(r=>r.capsule_id===masterId||r.capsule_id===selectedId)
    .sort((a,b)=>Number(b.capsule_id===masterId)-Number(a.capsule_id===masterId));
  const rest=rows.filter(r=>!pinned.includes(r));
  const recentFailureCutoff=BigInt(Math.trunc(now-7*86400000))*1000000n;
  const attention=rest.filter(r=>(r.state||r.status)==='waiting'||
    ((r.state||r.status)==='failed'&&updated(r)>recentFailureCutoff&&updated(r)>visitedNs(r.capsule_id)));
  const others=rest.filter(r=>!attention.includes(r));
  const matches=r=>`${label(r)} ${r.capsule_id}`.toLocaleLowerCase().includes(search);
  return [
    {label:'Rocko and current agent',items:pinned},
    {label:'Waiting or recently failed',items:attention.filter(matches)},
    {label:search?'Search results':showAll?'All other agents':'Recently viewed or updated',
      items:(search?others.filter(matches):showAll?others:others.filter(r=>(r.state||r.status)!=='archived').slice(0,limit))}
  ].filter(g=>g.items.length);
}
export function configureAgentPicker({choices,select,items,masterId,selectedId,label,onSelect,storage,viewState={},documentRef=document}) {
  const visits=readAgentVisits(storage);
  const details=documentRef.createElement('details');details.className='agent-picker-search';
  details.open=viewState.open===true;
  details.addEventListener('toggle',()=>{if(details.isConnected)viewState.open=details.open;});
  const summary=documentRef.createElement('summary');summary.textContent=`Find agent (${items.length})`;
  const close=()=>{details.open=false;viewState.open=false;};
  lightDismiss(documentRef,details,close);
  const panel=documentRef.createElement('div');panel.className='agent-picker-search-panel';
  const search=documentRef.createElement('input');search.type='search';search.maxLength=128;search.className='creator-input';
  search.placeholder='Search by name or ID';search.setAttribute('aria-label','Find an agent by name or ID');
  search.value=viewState.query||'';search.dataset.focusKey='orchestrator.search';
  const allLabel=documentRef.createElement('label');
  const all=documentRef.createElement('input');all.type='checkbox';
  all.checked=viewState.showAll===true;
  allLabel.append(all,documentRef.createTextNode('Show all agents'));
  const note=documentRef.createElement('p');note.className='creator-help';
  note.textContent='Choose a name below to open its chat and work. This list includes saved agents, not just running ones.';
  const count=documentRef.createElement('p');count.className='creator-help';count.setAttribute('role','status');
  const results=documentRef.createElement('div');results.className='agent-picker-results';
  results.setAttribute('aria-label','Agents');
  panel.append(search,allLabel,count,results,note);details.append(summary,panel);
  function draw() {
    select.replaceChildren();
    results.replaceChildren();
    const groups=agentPickerRows(items,{masterId,selectedId,visits,query:search.value,showAll:all.checked,label});
    for(const group of groups) {
      const options=documentRef.createElement('optgroup');options.label=group.label;
      const heading=documentRef.createElement('p');heading.className='agent-picker-group';heading.textContent=group.label;results.append(heading);
      for(const row of group.items) {
        const option=documentRef.createElement('option');option.value=row.capsule_id;
        option.textContent=label(row);option.title=`Agent ID: ${row.capsule_id}`;
        option.selected=row.capsule_id===selectedId;options.append(option);
        const choose=documentRef.createElement('button');choose.type='button';choose.className='agent-picker-result';
        choose.textContent=label(row);choose.title=`Agent ID: ${row.capsule_id}`;
        choose.setAttribute('aria-current',String(row.capsule_id===selectedId));
        choose.addEventListener('click',()=>{close();select.value=row.capsule_id;onSelect(row.capsule_id);});results.append(choose);
      }
      select.append(options);
    }
    select.value=selectedId;
    const otherCount=groups.filter(g=>g.label!=='Rocko and current agent').reduce((n,g)=>n+g.items.length,0);
    count.textContent=search.value.trim()?(otherCount?`${otherCount} other matching agent${otherCount===1?'':'s'}.`:'No other agents match. Rocko and your current selection stay available.'):`Choose from ${select.options?.length||groups.reduce((n,g)=>n+g.items.length,0)} of ${items.length} saved agents.`;
  }
  search.addEventListener('input',()=>{viewState.query=search.value;draw();});
  all.addEventListener('change',()=>{viewState.showAll=all.checked;draw();});
  details.addEventListener('keydown',event=>{
    if(event.key==='Escape') {event.preventDefault();event.stopPropagation();details.open=false;viewState.open=false;summary.focus();}
  });
  select.addEventListener('change',()=>{close();onSelect(select.value);});
  const defaultVisible=agentPickerRows(items,{masterId,selectedId,visits,label}).reduce((n,g)=>n+g.items.length,0);
  if(items.length>10||defaultVisible<items.length)choices.append(details);
  draw();
  return details;
}
