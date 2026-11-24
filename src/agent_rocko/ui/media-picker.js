import { errorState, loadingState } from './ui-states.js';
import { artifactBareMediaType, describeSkippedMediaItems } from './artifact-client.js';

export function mediaChoiceName(artifact, names = {}) {
  const named = [names?.[artifact.artifact_id],artifact.display_name,artifact.metadata?.title,artifact.metadata?.filename]
    .find(value=>typeof value==='string'&&value.trim()&&value.trim()!==artifact.artifact_id&&!/^sha256:[a-f0-9]{64}$/i.test(value.trim()));
  if (named) return named.trim().slice(0, 200);
  const kind = String(artifact.media_type || '').split('/')[0];
  const title = ({audio:'Audio',image:'Image',video:'Video',text:'Text'})[kind] || 'Media item';
  const date = new Date(Number(artifact.created_at_ns) / 1e6);
  return Number.isFinite(date.getTime()) ? `${title} · ${date.toLocaleString()}` : title;
}

// Explicit, read-only browsing. Selection only fills the caller's draft; it never
// imports, downloads, publishes or runs the selected media.
export function createMediaPicker({ artifactClient, family = 'all', label = 'Media',
  selectedName = '', onSelect, disabled = false, allowedFamilies = null, viewState = {}, documentRef = document }) {
  const node = (tag, text = '', css = '') => {
    const item = documentRef.createElement(tag); item.textContent = text; item.className = css; return item;
  };
  const button = (text, action) => {
    const item = node('button',text,'button secondary'); item.type='button'; item.addEventListener('click',action); return item;
  };
  const root=node('div','','media-picker');
  const stateElement=(tag,css,text)=>node(tag,text,css);
  const selected=node('p',selectedName || 'No item selected.','creator-help'); selected.setAttribute('role','status');
  const details=node('details','','creator-advanced');
  details.open=viewState.open===true;
  details.append(node('summary','Choose from Media'));
  const query=node('input','','creator-input'); query.type='search'; query.maxLength=512;
  query.setAttribute('aria-label',`Search Media for ${label}`); query.placeholder='Search by name';
  query.value=typeof viewState.query==='string'?viewState.query:'';
  const rows=node('div','','work-stack');
  const controls=node('div','','creator-actions');
  let controller=null, disposed=false, generation=0, page=null, loading=false, loadedQuery='';
  const search=button('Search',()=>load(null));
  const first=button('Newest items',()=>{query.value='';viewState.query='';load(null);});
  const next=button('Next items',()=>{if(page?.hasMore&&!next.disabled)load(page.nextAfterArtifactId);});
  controls.append(search,first,next); details.append(query,controls,rows);root.append(selected,details);
  function flags(busy) {
    query.disabled=search.disabled=first.disabled=disabled||busy;
    next.disabled=disabled||busy||!page?.hasMore||query.value.trim()!==loadedQuery;
    rows.setAttribute('aria-busy',String(busy));
  }
  async function load(after) {
    if(disposed||disabled||!details.open)return;
    const version=++generation;controller?.abort();controller=new AbortController();loading=true;
    const requestedQuery=query.value.trim();viewState.query=query.value;
    rows.replaceChildren(loadingState(`Finding ${family==='all'?'Media items':family+' items'}…`,{element:stateElement}));flags(true);
    try {
      const value=await artifactClient.readMediaPage({query:requestedQuery,family,sort:'newest',limit:12,
        afterArtifactId:after,expectedArtifactInventoryRevision:after?page?.artifactInventoryRevision:null,
        expectedCurationRevision:after?page?.curationRevision:null,signal:controller.signal});
      if(disposed||version!==generation)return;
      page=value;loadedQuery=requestedQuery;rows.replaceChildren();
      const items=value.artifacts.filter(artifact=>!allowedFamilies||allowedFamilies.includes(artifactBareMediaType(artifact.media_type).split('/')[0]));
      for(const artifact of items) {
        const name=mediaChoiceName(artifact,value.names);
        const choice=button(name,()=>{
          if(disposed||disabled)return;
          selected.textContent=name;details.open=false;viewState.open=false;onSelect(artifact,name);details.querySelector('summary')?.focus?.();
        });
        choice.title=`${artifact.media_type} · ${artifact.artifact_id}`;rows.append(choice);
      }
      if(!items.length)rows.append(node('p',value.hasMore?'No usable items on this page. Choose Next items, or search by name.':'No matching items. Try another search, or import a file in Media.','creator-help'));
      const skippedNote=describeSkippedMediaItems(value.skipped);
      if(skippedNote)rows.append(node('p',skippedNote,'creator-help'));
    } catch(error) {
      if(disposed||version!==generation||error?.name==='AbortError')return;
      page=null;rows.replaceChildren(errorState(error,{element:stateElement,onRetry:()=>load(null),fallback:'Media could not be loaded.'}));
    } finally {if(!disposed&&version===generation){loading=false;flags(false);}}
  }
  query.addEventListener('input',()=>{viewState.query=query.value;flags(loading);});
  query.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();load(null);}});
  details.addEventListener('toggle',()=>{
    viewState.open=details.open;
    if(details.open&&!page&&!loading)load(null);
    if(!details.open){if(loading)page=null;loading=false;generation++;controller?.abort();flags(false);}
  });
  flags(false);
  if(details.open)queueMicrotask(()=>{if(!loading)load(null);});
  return {element:root,setSelectedName(value){selected.textContent=value||'No item selected.';},dispose(){
    viewState.open=details.open;viewState.query=query.value;disposed=true;generation++;controller?.abort();
  }};
}
