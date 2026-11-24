// Shared presentation only. Never changes requests, retry policy or error codes.
import {errorIdentity} from './debug-report.js';

export function humanError(error, {fallback='This step could not be completed.', readOnly=false}={}) {
  const code=typeof error?.code==='string'?error.code:'';
  const status=Number.isInteger(error?.status)?error.status:0;
  let title='Something went wrong',message=fallback;
  if (typeof error?.userMessage==='string' && error.userMessage.trim()) {
    title='Check this step';message=error.userMessage;
  } else if (code==='ui.request_failed' || code==='ui.connection_failed' ||
      (error instanceof TypeError && /failed to fetch|network|load failed/i.test(error.message))) {
    title='Cannot reach Rocko';message='The service may still be starting or may have stopped. Wait, then check again.';
    if(!readOnly)message+=' Check the current status before repeating this action.';
  } else if(code==='browser.stale_reference') {
    title='App controls changed';message='Refresh the app controls and review the app before another action.';
  } else if (code==='models.inference.request_identity_conflict') {
    title='Check the earlier request';message='This request ID belongs to earlier work. Check its result before sending a new request.';
  } else if (code==='models.inference.output_budget_exhausted' || code==='output_budget_exhausted') {
    title='Response limit reached';message='Increase Maximum output tokens, then review the request before trying again.';
  } else if (code==='models.inference.resource_not_admitted') {
    title='Waiting for resources';message='There are not enough available resources to start this request. Wait for other work to finish or reduce its resource needs.';
  } else if (code==='ui.request_timeout' || status===408) {
    title='Taking longer than expected';message=readOnly?'Loading did not finish. Refresh to check again.':'Check the current status before repeating this action; work may still be running.';
  } else if (status===400 || status===422) {
    title='Check the input';message='Check the values you entered. Technical details below show what was rejected.';
  } else if (status===401) {
    title='Sign-in needed';message='Refresh the connection or sign in again, then check the current status.';
  } else if (status===403) {
    title='Access needed';message='You do not have permission for this action. Check access or choose an item you can use.';
  } else if (status===404) {
    title='Not found';message='This item or service could not be found. Refresh the list or check its address.';
  } else if (status===409) {
    title='Check the latest status';message='This information changed or conflicts with earlier work. Refresh its status and review it before continuing.';
  } else if (status===429) {
    title='Service busy or usage limit reached';message='Check the current status and wait before trying again. Another available connection may be able to help.';
  } else if (status>=500) {
    title='Service could not complete the request';message=readOnly?'Refresh to check whether the service is available again.':'Check the current status before repeating the action; its result may be unknown.';
  } else if (/(?:response|schema|receipt|identity|cursor|contract).*(?:invalid|mismatch|differ)|invalid.*(?:response|schema|receipt)/i.test(code)) {
    title='Unexpected response';message='Rocko could not confirm the response. Check the current status before repeating the action.';
  }
  return {title,message,identity:errorIdentity(error),
    detail:typeof error?.message==='string'?error.message:typeof error==='string'?error:'',readOnly};
}

function factory(tag,css='',text=null) {
  const node=document.createElement(tag);node.className=css;
  if(text!==null)node.textContent=String(text);
  return node;
}
export function technicalErrorDetails(error,{element=factory}={}) {
  const info=humanError(error),details=element('details','ui-error-details');
  const lines=[info.identity.code,info.identity.http_status?`HTTP ${info.identity.http_status}`:null,
    info.identity.request_id?`Request ${info.identity.request_id}`:null,info.detail].filter(Boolean);
  if(!lines.length)return null;
  details.append(element('summary','','Technical details'),element('pre','',lines.join('\n').slice(0,4096)));
  return details;
}
export function errorState(error,{element=factory,className='',fallback,readOnly=true,onRetry=null,focusKey=null}={}) {
  const info=humanError(error,{fallback,readOnly});
  const panel=element('section',`panel ui-state ui-state--error ${className}`.trim());panel.setAttribute('role',readOnly?'status':'alert');
  panel.append(element('h3','',info.title),element('p','inline-error',info.message));
  if(onRetry) {
    const button=element('button','button primary','Try again');button.type='button';
    if(focusKey)button.dataset.focusKey=focusKey;
    button.addEventListener('click',onRetry);panel.append(button);
  }
  const details=technicalErrorDetails(error,{element});if(details)panel.append(details);
  return panel;
}
export function loadingState(message,{element=factory,className=''}={}) {
  const panel=element('section',`panel ui-state ui-state--loading ${className}`.trim());
  panel.setAttribute('aria-busy','true');panel.setAttribute('role','status');
  const spinner=element('span','ui-state-spinner');spinner.setAttribute('aria-hidden','true');
  panel.append(spinner,element('p','',message || 'Loading…'));
  return panel;
}
export function emptyState(title,description,{element=factory,className='',actionLabel=null,onAction=null}={}) {
  const panel=element('section',`panel ui-state ui-state--empty ${className}`.trim());
  panel.append(element('h3','',title),element('p','',description));
  if(actionLabel&&onAction) {
    const button=element('button','button primary',actionLabel);button.type='button';
    button.addEventListener('click',onAction);panel.append(button);
  }
  return panel;
}
