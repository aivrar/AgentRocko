// Optional help uses the same tab metadata as navigation. No duplicate content catalog.
export function createPageGuide(tab,{documentRef=document}={}) {
  if(!tab?.title||!tab?.description)return null;
  const details=documentRef.createElement('details');details.className='workspace-page-guide';
  const summary=documentRef.createElement('summary');summary.textContent='Page help';
  const body=documentRef.createElement('div');body.className='workspace-page-guide-body';
  const heading=documentRef.createElement('strong');heading.textContent=tab.title;
  const copy=documentRef.createElement('p');copy.textContent=tab.description;
  body.append(heading,copy);details.append(summary,body);
  details.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();event.stopPropagation();details.open=false;summary.focus();}});
  return details;
}
