import assert from "node:assert/strict";
import test from "node:test";

import {
  ACCOUNT_ACCESS_TOOL,
  accountAccessApproval,
  ConnectorAccountsClient,
  createConnectorAccountsPanel,
  connectorPanelModel,
  githubOperationApproval,
  githubRepositoryApproval,
  policyPatch,
  UPSTREAM_MODE_CHOICES,
  upstreamContributionApproval,
  upstreamPreferencesModel,
  upstreamPreviewRequest
} from "../../src/agent_rocko/ui/connector-accounts.js";

class PanelNode {
  constructor(tag){this.tag=tag;this.children=[];this.listeners=new Map();this.dataset={};this.value='';this.text='';}
  set textContent(value){this.text=String(value);this.children=[];}
  get textContent(){return this.text+this.children.map(node=>node.textContent).join('');}
  append(...nodes){for(const node of nodes){node.parent=this;this.children.push(node);}}
  replaceChildren(...nodes){this.text='';this.children=[];this.append(...nodes);}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(node=>node!==this);this.parent=null;}
  addEventListener(key,callback){this.listeners.set(key,callback);}
  setAttribute(){}
  contains(node){return this===node||this.children.some(child=>child.contains(node));}
  get isConnected(){return !!globalThis.document?.panelRoot?.contains(this);}
  focus(){globalThis.document.activeElement=this;}
  querySelectorAll(selector){
    const tags=selector.split(',');const matches=node=>tags.includes(node.tag)||(selector==='input[type="password"]'&&node.tag==='input'&&node.type==='password');
    return this.children.flatMap(node=>[...(matches(node)?[node]:[]),...node.querySelectorAll(selector)]);
  }
}
const findPanel=(node,predicate)=>predicate(node)?node:node.children.map(child=>findPanel(child,predicate)).find(Boolean);
const tick=()=>new Promise(resolve=>setImmediate(resolve));

function accountsHarness(t, overrides = {}) {
  const previous={document:globalThis.document,setTimeout:globalThis.setTimeout,clearTimeout:globalThis.clearTimeout};
  const timers=new Map(),calls=[],notices=[];let next=0;
  globalThis.document={createElement:tag=>new PanelNode(tag),activeElement:null};
  globalThis.setTimeout=callback=>{timers.set(++next,callback);return next;};globalThis.clearTimeout=id=>timers.delete(id);
  t.after(()=>Object.assign(globalThis,previous));
  const data={providers:[{provider:'github',title:'GitHub',auth_method:'device_flow'}],connections:[],flows:[]};
  const panel=createConnectorAccountsPanel({getAgentChoices:overrides.getAgentChoices,notify:message=>notices.push(message),applicationClient:{invoke:async(_path,{body})=>{
    calls.push(body);
    if(overrides[body.action])return overrides[body.action](body,data);
    if(body.action==='status')return structuredClone(data);
    if(body.action==='flow')return structuredClone(data.flows.find(flow=>flow.id===body.flow_id));
    throw new Error('Unexpected action '+body.action);
  }}});
  globalThis.document.panelRoot=panel.element;t.after(()=>panel.dispose());
  return {panel,timers,calls,notices,data,
    button:label=>findPanel(panel.element,node=>node.tag==='button'&&node.textContent===label),
    async poll(){const entry=[...timers][0];assert.ok(entry,'Expected a scheduled status check');timers.delete(entry[0]);await entry[1]();}
  };
}

test('account drafts and focused input survive refresh, polling and a failed submit without persistence',async t=>{
  const h=accountsHarness(t,{connect_token:async()=>{throw new Error('Test rejection');}});await tick();
  h.data.flows=[{id:'pending',provider:'github',status:'waiting',authorization_url:'https://github.com/login/device'}];
  await h.panel.refresh();
  const token=h.panel.element.querySelectorAll('input[type="password"]')[0];
  const name=h.panel.element.querySelectorAll('input').find(node=>node.placeholder?.startsWith('Optional name'));
  token.value='fake-draft-not-a-key';name.value='Draft account';name.focus();
  await h.panel.refresh();await h.button('Resume sign-in').listeners.get('click')();await h.poll();
  assert.equal(h.panel.element.querySelectorAll('input[type="password"]')[0],token);
  assert.equal(token.value,'fake-draft-not-a-key');assert.equal(name.value,'Draft account');assert.equal(document.activeElement,name);
  await h.button('Connect with token').listeners.get('click')();
  assert.match(h.panel.element.textContent,/Test rejection/);assert.equal(token.value,'fake-draft-not-a-key');
  assert.equal(h.calls.find(row=>row.action==='connect_token').account_label,'Draft account');
  h.panel.dispose();assert.equal(token.value,'');
});

test('pending sign-ins can resume after remount and failed cancellation leaves monitoring alive',async t=>{
  const h=accountsHarness(t,{cancel_flow:async()=>{throw new Error('Cancel unavailable');}});await tick();
  h.data.connections=[{id:'account',provider:'github',account_label:'Work',status:'needs_reauth'}];
  h.data.flows=[{id:'older',provider:'github',status:'waiting',user_code:'TEST-ONLY',verification_uri:'https://github.com/login/device'}];
  await h.panel.refresh();assert.match(h.panel.element.textContent,/Needs sign-in again/);
  assert.match(h.panel.element.textContent,/A sign-in for GitHub is still pending/);
  await h.button('Resume sign-in').listeners.get('click')();assert.match(h.panel.element.textContent,/TEST-ONLY/);
  await h.button('Cancel sign-in').listeners.get('click')();assert.match(h.panel.element.textContent,/Cancel unavailable/);
  assert.equal(h.timers.size,1,'A failed cancel must keep watching');
  h.data.flows[0]={id:'older',status:'expired',error:'Code expired'};await h.poll();
  assert.match(h.panel.element.textContent,/Sign-in expired. Code expired/);assert.equal(h.timers.size,0);
  assert.equal(h.button('Cancel sign-in'),undefined);
});

test('failed or bounded sign-in watching is visible and Refresh reconciles completion',async t=>{
  let fail=true;
  const h=accountsHarness(t,{flow:async(_body,data)=>{if(fail)throw new Error('Network unavailable');return {...data.flows[0]};}});await tick();
  h.data.flows=[{id:'pending',provider:'github',status:'waiting'}];await h.panel.refresh();
  await h.button('Resume sign-in').listeners.get('click')();await h.poll();
  assert.match(h.panel.element.textContent,/Sign-in status could not be checked/);assert.equal(h.timers.size,0);
  fail=false;await h.panel.refresh();assert.equal(h.timers.size,1);assert.doesNotMatch(h.panel.element.textContent,/Network unavailable/);
  for(let i=0;i<450;i++)await h.poll();
  assert.match(h.panel.element.textContent,/Sign-in status is no longer refreshing/);assert.equal(h.timers.size,0);
  h.data.flows[0].status='complete';await h.panel.refresh();
  assert.ok(h.notices.includes('Account connected.'));assert.equal(h.button('Cancel sign-in'),undefined);assert.equal(h.timers.size,0);
});

test('GitHub exposes the required app registration before device sign-in and retains drafts on read failure',async t=>{
  let failStatus=false;
  const h=accountsHarness(t,{
    status:async(_body,data)=>{if(failStatus)throw new Error('Status unavailable');return structuredClone(data);},
    configure:async(body,data)=>{data.registrations={github:{client_id:body.client_id}};return {};}
  });await tick();
  assert.equal(h.button('Sign in with GitHub'),undefined);
  const client=h.panel.element.querySelectorAll('input').find(node=>node.placeholder==='OAuth client ID');
  assert.ok(client);client.value='fake-client';
  failStatus=true;await h.panel.refresh();assert.match(h.panel.element.textContent,/Status unavailable/);
  assert.equal(h.panel.element.querySelectorAll('input').find(node=>node.placeholder==='OAuth client ID'),client);
  assert.equal(client.value,'fake-client');
  failStatus=false;await h.button('Save app registration').listeners.get('click')();
  assert.equal(h.calls.find(row=>row.action==='configure').client_id,'fake-client');assert.ok(h.button('Sign in with GitHub'));
  assert.equal(h.panel.element.querySelectorAll('input').find(node=>node.placeholder==='OAuth client ID').value,'fake-client');
  assert.match(h.panel.element.textContent,/Change app registration/);
});

test('saved registration can be corrected without exposing its secret',async t=>{
  const h=accountsHarness(t,{configure:async(body,data)=>{data.registrations={github:{client_id:body.client_id}};return {};}});await tick();
  h.data.providers=[{provider:'microsoft_mail',title:'Microsoft Outlook',auth_method:'authorization_code_pkce'}];
  h.data.registrations={microsoft_mail:{client_id:'old-client',tenant:'old-tenant',has_client_secret:true}};
  // Select the now-available provider exactly as the UI does.
  await h.panel.refresh();const service=h.panel.element.querySelectorAll('select')[0];service.value='microsoft_mail';service.listeners.get('change')();
  assert.match(h.panel.element.textContent,/Change app registration/);assert.match(h.panel.element.textContent,/client secret saved/);
  const inputs=h.panel.element.querySelectorAll('input');
  const client=inputs.find(node=>node.placeholder==='OAuth client ID');client.value='correct-client';
  const secret=inputs.find(node=>node.placeholder==='Leave blank to keep the saved secret');assert.equal(secret.value,'');
  const tenant=inputs.find(node=>node.placeholder?.startsWith('Tenant'));tenant.value='correct-tenant';
  inputs.find(node=>node.type==='checkbox').checked=true;
  await h.button('Save app registration').listeners.get('click')();
  assert.deepEqual(h.calls.find(row=>row.action==='configure'),{action:'configure',provider:'microsoft_mail',client_id:'correct-client',client_secret:'',clear_secret:true,tenant:'correct-tenant'});
});

test('Accounts keyboard focus survives provider replacement, refresh and a failed busy status read',async t=>{
  let readFails=false,finishHealth;
  const h=accountsHarness(t,{
    status:async(_body,data)=>{if(readFails)throw new Error('Read failed');return structuredClone(data);},
    health:async()=>new Promise(resolve=>{finishHealth=resolve;})
  });await tick();
  h.data.providers.push({provider:'gmail',title:'Gmail',auth_method:'authorization_code_pkce'});
  h.data.connections=[{id:'work-account',provider:'github',account_label:'Work account',status:'ready'}];
  await h.panel.refresh();
  const providerSelect=()=>h.panel.element.querySelectorAll('select').find(node=>node.dataset.accountsField==='provider');
  const service=providerSelect();service.focus();service.value='gmail';service.listeners.get('change')();
  assert.notEqual(document.activeElement,service);assert.equal(document.activeElement,providerSelect());
  let refresh=h.button('Refresh accounts');refresh.focus();await refresh.listeners.get('click')();
  assert.equal(document.activeElement,h.button('Refresh accounts'));
  const check=h.button('Check');check.focus();const pending=check.listeners.get('click')();
  readFails=true;finishHealth({status:'ready'});await pending;
  assert.match(h.panel.element.textContent,/Work account/);assert.match(h.panel.element.textContent,/Read failed/);
  assert.equal(document.activeElement,h.button('Check'));assert.equal(document.activeElement.disabled,false);
});

test('Accounts cancels hidden status reads and ignores their late replies',async t=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new PanelNode(tag)};t.after(()=>{globalThis.document=previous;});
  const requests=[];
  const panel=createConnectorAccountsPanel({applicationClient:{invoke:(_path,options)=>new Promise(resolve=>requests.push({resolve,signal:options.signal}))}});
  panel.suspend();assert.equal(requests[0].signal.aborted,true);
  requests[0].resolve({connections:[{id:'late',account_label:'Stale account'}]});await tick();assert.doesNotMatch(panel.element.textContent,/Stale account/);
  panel.resume();assert.equal(requests.length,2);requests[1].resolve({providers:[],connections:[],flows:[]});await tick();
  assert.match(panel.element.textContent,/No accounts connected yet/);panel.dispose();
});

test('Accounts keeps keyboard focus after a policy save and at disconnect confirmation',async t=>{
  const h=accountsHarness(t,{set_policy:async(body,data)=>{
    data.connections[0].policy=body.policy;return {status:'ready'};
  }});await tick();
  h.data.connections=[{id:'work-account',provider:'github',account_label:'Work account',status:'ready',policy:{allow_read:true,allow_write:false}}];
  await h.panel.refresh();
  const checkbox=()=>findPanel(h.panel.element,node=>node.dataset.accountsField==='work-account:allow_write');
  const box=checkbox();box.focus();box.checked=true;
  await box.listeners.get('change')();
  assert.equal(document.activeElement,checkbox());assert.equal(checkbox().checked,true);
  const disconnect=h.button('Disconnect');disconnect.focus();disconnect.listeners.get('click')();
  assert.equal(document.activeElement,h.button('Confirm disconnect'));
  assert.equal(h.calls.filter(row=>row.action==='disconnect').length,0,'First click must only ask for confirmation');
});

test('a sign-in poll completing after disposal cannot restart its timer',async t=>{
  const previous={document:globalThis.document,setTimeout:globalThis.setTimeout,clearTimeout:globalThis.clearTimeout};
  const timers=new Map();let next=0,finishPoll;
  globalThis.document={createElement:tag=>new PanelNode(tag)};
  globalThis.setTimeout=callback=>{timers.set(++next,callback);return next;};globalThis.clearTimeout=id=>timers.delete(id);
  t.after(()=>Object.assign(globalThis,previous));
  const panel=createConnectorAccountsPanel({applicationClient:{invoke:async(_path,{body})=>{
    if(body.action==='status')return {providers:[{provider:'github',title:'GitHub',auth_method:'device_flow'}],registrations:{github:{client_id:'test'}},connections:[]};
    if(body.action==='begin')return {id:'flow-one',status:'waiting'};
    if(body.action==='flow')return new Promise(resolve=>{finishPoll=resolve;});
    throw new Error('unexpected action '+body.action);
  }}});
  await tick();await findPanel(panel.element,node=>node.tag==='button'&&node.textContent==='Sign in with GitHub').listeners.get('click')();
  const [id,callback]=[...timers][0];timers.delete(id);const pending=callback();panel.dispose();
  finishPoll({id:'flow-one',status:'waiting'});await pending;assert.equal(timers.size,0);
});

const status = {
  providers: [
    { provider: "github", title: "GitHub", auth_method: "device_flow", configured: false },
    { provider: "gmail", title: "Gmail", auth_method: "authorization_code_pkce", configured: false },
    { provider: "microsoft_mail", title: "Microsoft Outlook", auth_method: "authorization_code_pkce", configured: true },
    { provider: "discord", title: "Discord", auth_method: "bot_token", configured: true }
  ],
  registrations: { microsoft_mail: { client_id: "abc", has_client_secret: false } },
  connections: [
    { id: "c1", provider: "github", account_label: "octo", status: "ready", policy: { allow_read: true, allow_write: false } },
    { id: "c2", provider: "discord", display_name: "Bot", status: "error", last_error: "Token validation failed", policy: {} }
  ],
  flows: [{ id: "f1", status: "waiting" }, { id: "f0", status: "complete" }],
  oauth_redirect_uri: "http://127.0.0.1:10190/api/connectors/oauth/callback",
  vault_values_exposed: false
};

test("panel model shows accounts, sign-in modes and app registration needs", () => {
  const model = connectorPanelModel(status);
  assert.equal(model.empty, false);
  assert.deepEqual(model.connections.map((row) => [row.account, row.title, row.ready, row.allowWrite]), [
    ["octo", "GitHub", true, false], ["Bot", "Discord", false, false]
  ]);
  assert.equal(model.connections[1].error, "Token validation failed");
  const byProvider = Object.fromEntries(model.choices.map((choice) => [choice.provider, choice]));
  assert.equal(byProvider.github.signIn, "device");
  assert.equal(byProvider.github.needsClient, true, "Device sign-in also requires an OAuth app registration");
  assert.equal(byProvider.discord.signIn, "token");
  assert.equal(byProvider.gmail.needsClient, true, "Browser sign-in needs a registered app first");
  assert.equal(byProvider.microsoft_mail.needsClient, false);
  assert.equal(byProvider.microsoft_mail.needsTenant, true);
  assert.deepEqual(model.flows.map((flow) => flow.id), ["f1"], "Only active sign-ins are shown");
  assert.equal(model.redirectUri, status.oauth_redirect_uri);
  assert.equal(connectorPanelModel({}).empty, true);
});

test("destructive permission always requires write permission", () => {
  assert.deepEqual(policyPatch({ allow_read: true }, { allow_write: true }),
    { allow_read: true, allow_write: true, allow_destructive: false, allowed_tools: [], agent_access: {} });
  assert.equal(policyPatch({ allow_write: true, allow_destructive: true }, { allow_write: false }).allow_destructive, false);
  assert.equal(policyPatch({ allow_write: false }, { allow_destructive: true }).allow_destructive, false);
  assert.deepEqual(policyPatch({ allowed_tools: ["github_list_issues"] }, {}).allowed_tools, ["github_list_issues"]);
});

test("client reads status read-only and sends management actions to the local UI route", async () => {
  const calls = [];
  const client = new ConnectorAccountsClient({ invoke: async (path, options) => { calls.push([path, options]); return { ok: true }; } });
  await client.status();
  await client.manage({ action: "disconnect", connection_id: "c1" });
  assert.equal(calls[0][0], "/connectors/actions");
  assert.equal(calls[0][1].readOnly, true);
  assert.deepEqual(calls[0][1].body, { action: "status" });
  assert.equal(calls[1][1].readOnly, undefined);
  assert.deepEqual(calls[1][1].body, { action: "disconnect", connection_id: "c1" });
  assert.throws(() => new ConnectorAccountsClient({}), TypeError);
});

test('permission toggles preserve task, caller and destination restrictions',()=>{
  const rules={principals:['capsule/rocko'],task_ids:['exact-task'],expires_at:2000000000,
    email_recipients:['friend@example.com'],allow_public_posts:false};
  const patched=policyPatch({allow_read:true,allow_write:false,allowed_tools:['gmail_create_draft'],agent_access:rules},{allow_write:true});
  assert.deepEqual(patched.agent_access,rules);
  assert.deepEqual(patched.allowed_tools,['gmail_create_draft']);
  assert.equal(patched.allow_write,true);
});

test('account access uses agent names and saves exact agents, tasks, actions and recipients',async t=>{
  const h=accountsHarness(t,{getAgentChoices:()=>[{id:'rocko',name:'Rocko'},{id:'mail-helper',name:'Mail helper'}],
    set_policy:async(body,data)=>{data.connections[0].policy=structuredClone(body.policy);return {};}});
  await tick();
  h.data.providers=[{provider:'gmail',title:'Gmail',auth_method:'authorization_code_pkce',tools:[{name:'gmail_create_draft',effect:'write'}]}];
  h.data.connections=[{id:'mail',provider:'gmail',status:'ready',account_label:'Work mail',policy:{allow_read:true,allow_write:true}}];
  await h.panel.refresh();
  const field=name=>findPanel(h.panel.element,node=>node.dataset.accountsField===`mail:access-${name}`);
  const agents=field('agents');assert.deepEqual(agents.children.map(row=>row.textContent),['Rocko','Mail helper']);
  agents.children.find(row=>row.value==='capsule/mail-helper').selected=true;
  field('email_recipients').value='friend@example.com\nother@example.com';
  field('task_ids').value='exact-task';
  field('tools').children[0].selected=true;
  await h.button('Save account access').listeners.get('click')();
  const saved=h.calls.find(row=>row.action==='set_policy').policy;
  assert.deepEqual(saved.agent_access.principals,['capsule/mail-helper']);
  assert.deepEqual(saved.agent_access.task_ids,['exact-task']);
  assert.deepEqual(saved.agent_access.email_recipients,['friend@example.com','other@example.com']);
  assert.deepEqual(saved.allowed_tools,['gmail_create_draft']);assert.equal(saved.allow_write,true);
});

test('unsaved access drafts survive refresh and failed save; newly discovered agents are not auto-selected',async t=>{
  const agents=[{id:'rocko',name:'Rocko'}];
  const h=accountsHarness(t,{getAgentChoices:()=>agents,set_policy:async()=>{throw new Error('Rules not saved');}});
  await tick();h.data.connections=[{id:'mail',provider:'gmail',status:'ready',policy:{agent_access:{principals:['capsule/rocko']}}}];
  await h.panel.refresh();
  const field=()=>findPanel(h.panel.element,node=>node.dataset.accountsField==='mail:access-email_recipients');
  const original=field();original.value='draft@example.com';original.focus();
  agents.push({id:'new-agent',name:'New agent'});await h.panel.refresh();
  assert.equal(field(),original);assert.equal(field().value,'draft@example.com');assert.equal(document.activeElement,original);
  const selector=findPanel(h.panel.element,node=>node.dataset.accountsField==='mail:access-agents');
  assert.equal(selector.children.find(row=>row.value==='capsule/new-agent').selected,false);
  await h.button('Save account access').listeners.get('click')();
  assert.match(h.panel.element.textContent,/Rules not saved/);assert.equal(field().value,'draft@example.com');
});

test('a stale access draft cannot restore a revoked write permission and saves carry the policy hash',async t=>{
  const h=accountsHarness(t,{set_policy:async(body,data)=>{data.connections[0].policy=structuredClone(body.policy);data.connections[0].policy_sha256='b'.repeat(64);return {};}});
  await tick();h.data.connections=[{id:'mail',provider:'gmail',status:'ready',policy_sha256:'a'.repeat(64),
    policy:{allow_read:true,allow_write:true,agent_access:{principals:['capsule/rocko']}}}];
  await h.panel.refresh();
  const field=()=>findPanel(h.panel.element,node=>node.dataset.accountsField==='mail:access-email_recipients');
  field().value='pending@example.com';
  const write=findPanel(h.panel.element,node=>node.dataset.accountsField==='mail:allow_write');write.checked=false;
  await write.listeners.get('change')();
  assert.equal(h.data.connections[0].policy.allow_write,false);assert.equal(field().value,'pending@example.com');
  await h.button('Save account access').listeners.get('click')();
  assert.match(h.panel.element.textContent,/permissions changed/);
  assert.equal(h.calls.filter(row=>row.action==='set_policy').length,1,'A stale draft must not reach the server');
  assert.equal(h.calls.find(row=>row.action==='set_policy').expected_policy_sha256,'a'.repeat(64));
  await h.button('Reload saved access (discard draft)').listeners.get('click')();
  field().value='allowed@example.com';await h.button('Save account access').listeners.get('click')();
  const last=h.calls.filter(row=>row.action==='set_policy').at(-1);
  assert.equal(last.policy.allow_write,false);assert.equal(last.expected_policy_sha256,'b'.repeat(64));
});

const approvalAgent = {capsuleId: "rocko", name: "Rocko"};
const approvalHash = "a".repeat(64);
const approvalRequest = {action: "account_access", connection_id: "conn-1", expected_policy_sha256: approvalHash};
const approvalStatus = {providers: [{provider: "discord", title: "Discord"}], connections: [{
  id: "conn-1", provider: "discord", account_label: "team", policy_sha256: approvalHash,
  policy: {allow_read: true, allow_write: true, allow_destructive: true, allowed_tools: ["discord_get_channel"],
    agent_access: {allow_public_posts: true, allow_all_repositories: false, github_repositories: ["octo/docs"], discord_channels: ["123"],
      telegram_chats: ["-1001"], email_recipients: ["old@example.com"], expires_at: 2000000000}}
}]};

test("account approval previews inherited permissions and every rule across providers", () => {
  const args = { payload_json: JSON.stringify({ ...approvalRequest, github_repositories: [], discord_channels: [],
    telegram_chats: [], email_recipients: ["new@example.com"], allowed_tools: ["discord_list_channel_messages"] }) };
  const card = accountAccessApproval(ACCOUNT_ACCESS_TOOL, args, approvalAgent, approvalStatus);
  assert.equal(card.title, "Change connected account access");
  assert.match(card.summary, /Enable this agent/);
  assert.deepEqual(card.lines, ["Account: Discord (team)", "Agent: Rocko (capsule/rocko)", "Read: allowed",
    "Write: allowed", "Destructive (merge, delete): allowed", "Public posting: allowed",
    "Changes to these permissions and rules apply to all agents allowed on this account.",
    "Allowed GitHub repositories: any repository for reads when read access is allowed. Writes require explicit entries.",
    "Allowed Discord channels: any channel for reads when read access is allowed. Writes require explicit entries.",
    "Allowed Telegram chats: any chat for reads when read access is allowed. Writes require explicit entries.",
    "Allowed email recipients: new@example.com", "Allowed tools: discord_list_channel_messages",
    "Account access ends: 2033-05-18T03:33:20.000Z"]);
});

test("account approval shows inherited lists and enforces the write prerequisite", () => {
  const off = accountAccessApproval("application.connectors.invoke", { payload: { ...approvalRequest,
    enable_for_self: false, allow_write: false, allow_destructive: true, allowed_tools: [], expires_at: null } },
    approvalAgent, approvalStatus);
  assert.match(off.summary, /Disable this agent/);
  for (const line of ["Destructive (merge, delete): not allowed",
    "Public posting: not allowed (enabled by the rule, but write is disabled)",
    "Allowed GitHub repositories: octo/docs", "Allowed Discord channels: 123", "Allowed Telegram chats: -1001",
    "Allowed email recipients: old@example.com", "Allowed tools: no tool allowlist restriction", "Account access does not expire"]) {
    assert.ok(off.lines.includes(line), line);
  }
  const args = {payload: approvalRequest};
  assert.ok(accountAccessApproval(ACCOUNT_ACCESS_TOOL, args, approvalAgent).lines.includes("Loading current account permissions…"));
  assert.ok(accountAccessApproval(ACCOUNT_ACCESS_TOOL, args, approvalAgent, null).lines.includes("Could not load current account permissions"));
  assert.equal(accountAccessApproval(ACCOUNT_ACCESS_TOOL, { payload: { action: "github.create_issue" } }), null);
  assert.equal(accountAccessApproval("application.storage.manage.effects", args), null);
  assert.equal(accountAccessApproval(ACCOUNT_ACCESS_TOOL, { payload_json: "{not json" }), null);
});

test('GitHub access saves the all-repositories switch and keeps it off by default',async t=>{
  const h=accountsHarness(t,{set_policy:async(body,data)=>{data.connections[0].policy=structuredClone(body.policy);return {};}});
  await tick();
  h.data.connections=[{id:'gh',provider:'github',status:'ready',account_label:'octo',
    policy:{allow_read:true,allow_write:true,agent_access:{principals:['capsule/rocko']}}}];
  await h.panel.refresh();
  const all=()=>findPanel(h.panel.element,node=>node.dataset.accountsField==='gh:access-all-repositories');
  assert.equal(all().checked,false);
  assert.match(h.panel.element.textContent,/Allow all repositories on this account \(skip per-repo allowlist\)/);
  all().checked=true;
  await h.button('Save account access').listeners.get('click')();
  const saved=h.calls.find(row=>row.action==='set_policy').policy;
  assert.equal(saved.agent_access.allow_all_repositories,true);
  assert.deepEqual(saved.agent_access.principals,['capsule/rocko']);
  assert.equal(all().checked,true,'the saved switch is shown after refresh');
});

test('the all-repositories switch is GitHub-only',async t=>{
  const h=accountsHarness(t,{set_policy:async()=>({})});await tick();
  h.data.connections=[{id:'mail',provider:'gmail',status:'ready',policy:{agent_access:{principals:['capsule/rocko']}}}];
  await h.panel.refresh();
  assert.equal(findPanel(h.panel.element,node=>node.dataset.accountsField==='mail:access-all-repositories'),undefined);
  await h.button('Save account access').listeners.get('click')();
  assert.equal(Object.hasOwn(h.calls.find(row=>row.action==='set_policy').policy.agent_access,'allow_all_repositories'),false);
});

const githubStatus = {providers: [{provider: "github", title: "GitHub"}], connections: [{
  id: "conn-1", provider: "github", account_label: "octo", policy_sha256: approvalHash,
  policy: {allow_read: true, allow_write: true, allow_destructive: false, allowed_tools: [],
    agent_access: {allow_public_posts: false, allow_all_repositories: false, github_repositories: []}}}]};

test("account approval says plainly when every GitHub repository is allowed", () => {
  const on = accountAccessApproval(ACCOUNT_ACCESS_TOOL, {payload: {...approvalRequest, allow_all_repositories: true,
    github_repositories: []}}, approvalAgent, githubStatus);
  assert.ok(on.lines.includes("All GitHub repositories: allowed (any repository on this account)"), on.lines.join(" | "));
  assert.ok(on.lines.includes("Allowed GitHub repositories: none listed (the all-repositories rule applies)"));
  assert.ok(on.lines.includes("Changes to these permissions and rules apply to all agents allowed on this account."));
  const listed = accountAccessApproval(ACCOUNT_ACCESS_TOOL, {payload: {...approvalRequest, allow_all_repositories: true,
    github_repositories: ["octo/docs"]}}, approvalAgent, githubStatus);
  assert.ok(listed.lines.some(line => /still limits access until it is cleared/.test(line)));
  const off = accountAccessApproval(ACCOUNT_ACCESS_TOOL, {payload: {...approvalRequest, allow_all_repositories: false}},
    approvalAgent, githubStatus);
  assert.ok(off.lines.includes("All GitHub repositories: not allowed (only listed repositories)"));
  const untouched = accountAccessApproval(ACCOUNT_ACCESS_TOOL, {payload: approvalRequest}, approvalAgent, githubStatus);
  assert.ok(!untouched.lines.some(line => line.startsWith("All GitHub repositories")));
});

test("account approval identifies unknown inherited repository scope", () => {
  const args = {payload_json: {...approvalRequest, allow_all_repositories: true}};
  for (const [status, label] of [[undefined, "Loading current rules…"], [null, "Current account rules unavailable"]]) {
    const card = accountAccessApproval(ACCOUNT_ACCESS_TOOL, args, approvalAgent, status);
    assert.ok(card.lines.includes(`Effective repository scope: ${label}`));
    assert.ok(!card.lines.some(line => line.includes("any repository on this account")));
  }
  const resolved = accountAccessApproval(ACCOUNT_ACCESS_TOOL, args, approvalAgent, githubStatus);
  assert.ok(resolved.lines.includes("All GitHub repositories: allowed (any repository on this account)"));
  const explicit = accountAccessApproval(ACCOUNT_ACCESS_TOOL,
    {payload_json: {...args.payload_json, github_repositories: []}}, approvalAgent);
  assert.ok(explicit.lines.includes("All GitHub repositories: allowed (any repository on this account)"));
});

test("GitHub repository cards state visibility and the exact repository", () => {
  const card = (action, args) => githubRepositoryApproval(ACCOUNT_ACCESS_TOOL,
    {payload_json: JSON.stringify({action, connection_id: "conn-1", arguments: args})});
  const pub = card("github.create_repository", {owner: "octo", repo: "site", private: false, license_template: "apache-2.0"});
  assert.equal(pub.title, "Create a GitHub repository");
  // Visibility leads as the summary and is never repeated in the list below it.
  assert.deepEqual(pub.lines, ["Repository: octo/site", "License: apache-2.0"]);
  assert.equal(pub.summary, "Visibility: PUBLIC (anyone on the internet can see it)");
  const priv = card("github.create_repository", {owner: "aivrar", repo: "agent-rocko"});
  assert.equal(priv.summary, "Visibility: private");
  assert.deepEqual(priv.lines, ["Repository: aivrar/agent-rocko", "License: none"]);
  for (const value of [null, "false", 0, 1]) {
    assert.equal(card("github.create_repository", {owner: "octo", repo: "p", private: value}).summary,
      "Visibility: private must be true or false");
    const invalid = card("github.update_repository", {owner: "o", repo: "r", private: value, archived: value});
    assert.equal(invalid.summary, "Visibility: private must be true or false");
    assert.deepEqual(invalid.lines, ["Repository: o/r", "Archived: must be true or false"]);
  }
  const bootstrap = card("github.create_private_repository", {owner: "octo", repo: "p"});
  assert.equal(bootstrap.summary, "Visibility: private");
  assert.deepEqual(bootstrap.lines, ["Repository: octo/p", "License: mit"]);
  const update = card("github.update_repository", {owner: "octo", repo: "site", private: false, archived: true});
  assert.equal(update.summary, "Visibility: change to PUBLIC (anyone on the internet can see it)");
  assert.deepEqual(update.lines, ["Repository: octo/site", "Archived: yes (read-only)"]);
  assert.equal(card("github.update_repository", {owner: "o", repo: "r", visibility: "private"}).summary,
    "Visibility: change to private");
  assert.equal(card("github.update_repository", {owner: "o", repo: "r", visibility: "internal"}).summary,
    "Visibility: visibility must be public or private");
  assert.equal(card("github.update_repository", {owner: "o", repo: "r", visibility: null}).summary,
    "Visibility: visibility must be public or private");
  assert.equal(card("github.update_repository", {owner: "o", repo: "r", visibility: "private", private: false}).summary,
    "Visibility: private and visibility disagree");
  assert.equal(card("github.update_repository", {owner: "o", repo: "r", visibility: "public", private: false}).summary,
    "Visibility: change to PUBLIC (anyone on the internet can see it)");
  const topics = card("github.update_repository", {owner: "o", repo: "r", topics: ["a"]});
  assert.equal(topics.summary, "Repository: o/r");
  assert.deepEqual(topics.lines, ["Topics: a"]);
  for (const action of ["github.create_repository", "github.create_private_repository", "github.update_repository",
    "github.delete_repository"]) {
    const shown = card(action, {owner: "o", repo: "r", private: true, confirm_repository: "o/r"});
    const all = [shown.summary, ...shown.lines];
    assert.equal(new Set(all).size, all.length, `${action} repeats a line`);
    assert.ok(all.filter((line) => line.startsWith("Visibility: ")).length <= 1);
  }
  const del = card("github.delete_repository", {owner: "octo", repo: "site", confirm_repository: "octo/site"});
  assert.equal(del.title, "Permanently delete a GitHub repository");
  assert.equal(del.summary, "Repository: octo/site");
  assert.ok(!del.lines.includes("Repository: octo/site"));
  assert.ok(del.lines.includes("Confirmed name: octo/site"));
  for (const confirm_repository of ["octo/other", "Octo/Site", " octo/site", "octo/site ", null, 123]) {
    assert.ok(card("github.delete_repository", {owner: "octo", repo: "site", confirm_repository}).lines
      .some(line => /does not match/.test(line)));
  }
  const exact = githubRepositoryApproval(ACCOUNT_ACCESS_TOOL, {payload_json: {action: "github.delete_repository",
    arguments: {owner: "Octo", repo: ".GitHub", confirm_repository: "Octo/.GitHub"}}});
  assert.ok(exact.lines.includes("Confirmed name: Octo/.GitHub"));
  assert.equal(card("github.create_issue", {owner: "o", repo: "r"}), null);
  assert.equal(githubRepositoryApproval("application.storage.manage.effects", {payload: {action: "github.create_repository"}}), null);
});

test("GitHub file, branch, fork and sync cards say what changes where, without dumping content", () => {
  const card = (action, args) => githubRepositoryApproval(ACCOUNT_ACCESS_TOOL,
    {payload_json: JSON.stringify({action, connection_id: "conn-1", arguments: args})});
  const readme = "# Agent Rocko\n\n<script>alert(1)</script>\n" + "x".repeat(4000);
  const file = card("github.create_or_update_file", {owner: "aivrar", repo: "agent-rocko", path: "README.md",
    message: "Add README", content: readme, branch: "main"});
  assert.deepEqual(file, {title: "Create or update a GitHub file", summary: "Repository: aivrar/agent-rocko",
    lines: ["Branch: main", "Path: README.md", "Commit message: Add README", `Content: ${readme.length} characters`]});
  assert.ok(![file.summary, ...file.lines].some((line) => line.includes("<script>") || line.includes("x".repeat(50))));
  assert.equal(card("github.create_or_update_file", {owner: "o", repo: "r", path: "a.txt", message: "m", content: ""})
    .lines[0], "Branch: default branch");
  assert.equal(card("github.create_or_update_file", {owner: "o", repo: "r", path: "a.txt", message: "m"}).lines[3],
    "Content: missing");
  assert.deepEqual(card("github.delete_file", {owner: "o", repo: "r", path: "old.md", message: "Remove old notes",
    branch: "docs"}), {title: "Delete a GitHub file", summary: "Repository: o/r",
    lines: ["Branch: docs", "Path: old.md", "Commit message: Remove old notes"]});
  for (const action of ["github.create_or_update_file", "github.delete_file"]) {
    assert.equal(card(action, {path: " README.md "}).lines[1], "Path:  README.md ");
  }
  assert.deepEqual(card("github.create_branch", {owner: "o", repo: "r", branch: "ar-fix/1", from_branch: "main"}),
    {title: "Create a GitHub branch", summary: "Repository: o/r", lines: ["New branch: ar-fix/1", "From: main"]});
  assert.deepEqual(card("github.create_branch", {owner: "o", repo: "r", branch: "b"}).lines, ["New branch: b", "From: default branch"]);
  assert.deepEqual(card("github.create_branch", {owner: "o", repo: "r", branch: "b", from_sha: "a".repeat(40)}).lines,
    ["New branch: b", `From: commit ${"a".repeat(40)}`]);
  assert.deepEqual(card("github.delete_branch", {owner: "o", repo: "r", branch: "stale"}),
    {title: "Delete a GitHub branch", summary: "Repository: o/r", lines: ["Branch: stale"]});
  assert.deepEqual(card("github.fork_repository", {owner: "aivrar", repo: "AgentRocko"}),
    {title: "Fork a GitHub repository", summary: "Source repository: aivrar/AgentRocko",
      lines: ["Destination: Your GitHub account", "Default branch only: yes"]});
  assert.deepEqual(card("github.fork_repository", {owner: "aivrar", repo: "AgentRocko", organization: "team",
    name: "rocko", default_branch_only: false}).lines, ["Destination: team/rocko", "Default branch only: no"]);
  assert.deepEqual(card("github.fork_repository", {owner: "aivrar", repo: "AgentRocko", name: "rocko"}).lines[0],
    "Destination: your GitHub account/rocko");
  assert.equal(card("github.fork_repository", {owner: "o", repo: "r", default_branch_only: "no"}).lines[1],
    "Default branch only: must be true or false");
  assert.deepEqual(card("github.sync_fork", {owner: "me", repo: "AgentRocko", branch: "main"}),
    {title: "Sync a GitHub fork", summary: "Repository: me/AgentRocko", lines: ["Branch: main"]});
  for (const action of ["github.create_or_update_file", "github.delete_file", "github.create_branch",
    "github.delete_branch", "github.fork_repository", "github.sync_fork"]) {
    const shown = card(action, {owner: "o", repo: "r", branch: "b", path: "p", message: "m", content: "c"});
    assert.ok(!shown.lines.includes(shown.summary), `${action} repeats its summary`);
    assert.deepEqual(githubOperationApproval(ACCOUNT_ACCESS_TOOL,
      {payload: {action, arguments: {owner: "o", repo: "r", branch: "b", path: "p", message: "m", content: "c"}}}), shown);
    assert.equal(githubOperationApproval("application.storage.manage.effects", {payload: {action}}), null);
  }
  assert.equal(card("github.fork_repository", null).summary, "Source repository: ?/?");
  assert.equal(githubOperationApproval(ACCOUNT_ACCESS_TOOL, {payload: {action: "github.create_issue"}}), null);
  assert.equal(githubOperationApproval(ACCOUNT_ACCESS_TOOL, {payload: {action: "toString"}}), null);
});

// --- Upstream Bugfix PRs ---------------------------------------------------------------------------------------
const UPSTREAM_REVISION = "a".repeat(64);
const NEXT_UPSTREAM_REVISION = "b".repeat(64);
const UPSTREAM_VIEW = Object.freeze({
  revision: UPSTREAM_REVISION,
  preferences: { mode: "ask", upstream_repository: "aivrar/AgentRocko", upstream_base_branch: "main",
    dedupe_open_prs: true, include_verification_evidence: true, account_id: "" },
  defaults: { mode: "ask", upstream_repository: "aivrar/AgentRocko", upstream_base_branch: "main" },
  modes: ["off", "ask", "auto_draft", "auto_ready"], saved: false,
  github_accounts: [{ id: "gh-1", account_label: "alice", status: "ready" }, { id: "gh-2", account_label: "work", status: "needs_reauth" }],
  resolved_account_id: "gh-1", account_resolution: "automatic"
});

function upstreamHarness(t, overrides = {}) {
  const saved = [];
  const h = accountsHarness(t, {
    upstream_contribution_preferences: async () => structuredClone(UPSTREAM_VIEW),
    set_upstream_contribution_preferences: async (body) => {
      saved.push(body);
      const { action: _action, expected_revision: _revision, ...changes } = body;
      return { ...structuredClone(UPSTREAM_VIEW), revision: NEXT_UPSTREAM_REVISION,
        preferences: { ...UPSTREAM_VIEW.preferences, ...changes }, saved: true };
    },
    ...overrides
  });
  const field = (key) => findPanel(h.panel.element, (node) => (node.dataset.accountsField ?? node.dataset.accountsAction) === key);
  const section = findPanel(h.panel.element, (node) => node.className?.includes("settings-upstream-prs"));
  const open = async () => {
    if (section.open) return;
    section.open = true;
    section.listeners.get("toggle")();
    await tick();
  };
  return { ...h, saved, field, section, open };
}

test("Upstream Bugfix PRs loads only when opened and shows every preference and connected account", async (t) => {
  const h = upstreamHarness(t); await tick();
  assert.equal(h.calls.filter((row) => row.action === "upstream_contribution_preferences").length, 0);
  assert.match(h.section.textContent, /Upstream Bugfix PRs/);
  await h.open(); await h.open();
  assert.equal(h.calls.filter((row) => row.action === "upstream_contribution_preferences").length, 1);
  assert.deepEqual(h.field("upstream:mode").querySelectorAll("option").map((node) => [node.value, node.textContent]),
    [["off", "Off"], ["ask", "Ask before opening PR (Approval card)"], ["auto_draft", "Auto-open Draft PR"], ["auto_ready", "Auto-open Ready PR"]]);
  assert.equal(h.field("upstream:mode").value, "ask");
  assert.equal(h.field("upstream:repository").value, "aivrar/AgentRocko");
  assert.equal(h.field("upstream:repository").placeholder, "aivrar/AgentRocko");
  assert.equal(h.field("upstream:branch").value, "main");
  assert.equal(h.field("upstream:branch").placeholder, "main");
  assert.equal(h.field("upstream:dedupe").checked, true);
  assert.equal(h.field("upstream:evidence").checked, true);
  assert.deepEqual(h.field("upstream:account").querySelectorAll("option").map((node) => [node.value, node.textContent]),
    [["", "Auto (connected GitHub account)"], ["gh-1", "alice"], ["gh-2", "work (needs reauth)"]]);
  assert.equal(h.field("upstream:save").disabled, false);
});

for (const [mode] of UPSTREAM_MODE_CHOICES) {
  test(`Upstream Bugfix PRs saves mode ${mode} with repository, branch, checkboxes and account`, async (t) => {
    const h = upstreamHarness(t); await tick(); await h.open();
    h.field("upstream:mode").value = mode;
    h.field("upstream:repository").value = "  me/AgentRocko ";
    h.field("upstream:branch").value = "develop";
    h.field("upstream:dedupe").checked = false;
    h.field("upstream:evidence").checked = mode !== "auto_ready";
    h.field("upstream:account").value = "gh-1";
    await h.field("upstream:save").listeners.get("click")(); await tick();
    assert.deepEqual(h.saved, [{ action: "set_upstream_contribution_preferences", expected_revision: UPSTREAM_REVISION,
      ...(mode === "ask" ? {} : { mode }), upstream_repository: "me/AgentRocko", upstream_base_branch: "develop",
      dedupe_open_prs: false, ...(mode === "auto_ready" ? { include_verification_evidence: false } : {}), account_id: "gh-1" }]);
    assert.equal(h.field("upstream:mode").value, mode);
    assert.equal(h.field("upstream:account").value, "gh-1");
    assert.match(h.section.textContent, /Upstream preferences saved\./);
    assert.ok(h.notices.includes("Upstream bug-fix PR preferences saved."));
  });
}

test("Upstream Bugfix PRs preserves a dirty field through a conflicting refresh and retries with the latest revision", async (t) => {
  let view = structuredClone(UPSTREAM_VIEW);
  const h = upstreamHarness(t, {
    upstream_contribution_preferences: async () => structuredClone(view),
    set_upstream_contribution_preferences: async ({ expected_revision, upstream_base_branch }) => {
      if (expected_revision !== view.revision) {
        throw Object.assign(new Error("Upstream preferences changed."), { code: "connectors.preferences_conflict" });
      }
      view.preferences.upstream_base_branch = upstream_base_branch;
      return structuredClone(view);
    }
  });
  await tick();
  await h.open();
  h.field("upstream:branch").value = "draft-branch";
  view = { ...view, revision: NEXT_UPSTREAM_REVISION, preferences: { ...view.preferences,
    upstream_repository: "team/AgentRocko", upstream_base_branch: "release" } };
  await h.panel.refresh();
  assert.equal(h.field("upstream:branch").value, "draft-branch");
  assert.equal(h.field("upstream:repository").value, "team/AgentRocko");

  const save = h.field("upstream:save").listeners.get("click");
  await save();
  assert.match(h.section.textContent, /were not saved\. Upstream preferences changed/);
  assert.equal(view.preferences.upstream_base_branch, "release");
  assert.equal(h.field("upstream:branch").value, "draft-branch");
  assert.equal(h.field("upstream:repository").value, "team/AgentRocko");
  await save();
  assert.deepEqual(h.calls.filter(row => row.action === "set_upstream_contribution_preferences"), [
    { action: "set_upstream_contribution_preferences", expected_revision: UPSTREAM_REVISION, upstream_base_branch: "draft-branch" },
    { action: "set_upstream_contribution_preferences", expected_revision: NEXT_UPSTREAM_REVISION, upstream_base_branch: "draft-branch" }
  ]);
  assert.match(h.section.textContent, /Upstream preferences saved\./);
  assert.equal(view.preferences.upstream_base_branch, "draft-branch");
  assert.equal(view.preferences.upstream_repository, "team/AgentRocko");
});

test("Upstream Bugfix PRs keeps the draft and says why when saving or loading fails", async (t) => {
  const h = upstreamHarness(t, {
    set_upstream_contribution_preferences: async () => { throw new Error("upstream_repository must be an exact owner/repository name"); }
  });
  await tick(); await h.open();
  h.field("upstream:repository").value = "not a repo";
  h.field("upstream:branch").value = "";
  await h.field("upstream:save").listeners.get("click")(); await tick();
  const status = findPanel(h.section, (node) => node.className === "inline-error");
  assert.match(status.textContent, /were not saved\. upstream_repository must be an exact owner\/repository name/);
  assert.equal(h.field("upstream:repository").value, "not a repo");
  assert.equal(h.field("upstream:save").disabled, false);
  assert.equal(h.calls.find((row) => row.action === "set_upstream_contribution_preferences").upstream_base_branch, "main");

  const failing = upstreamHarness(t, { upstream_contribution_preferences: async () => { throw new Error("service offline"); } });
  await tick(); await failing.open();
  assert.match(failing.section.textContent, /could not be loaded\. service offline/);
});

test("Upstream Bugfix PRs explains a missing GitHub account and keeps a saved account choice visible", () => {
  const none = upstreamPreferencesModel({ preferences: { mode: "bogus" }, github_accounts: [], account_resolution: "none" });
  assert.equal(none.mode, "ask");
  assert.equal(none.upstreamRepository, "aivrar/AgentRocko");
  assert.match(none.note, /No GitHub account is connected/);
  const missing = upstreamPreferencesModel({ preferences: { ...UPSTREAM_VIEW.preferences, account_id: "gone" },
    github_accounts: [], account_resolution: "missing" });
  assert.equal(missing.accountId, "gone");
  assert.match(missing.note, /no longer connected/);
});

test("upstream approval previews cover agent tools, partial preference changes and the loading state", () => {
  const prefs = upstreamContributionApproval("github_set_upstream_contribution_preferences", { mode: "off" });
  assert.equal(prefs.title, "Change upstream bug-fix PR preferences");
  assert.deepEqual(prefs.lines, ["Mode: Off", "Upstream repository: unchanged", "Base branch: unchanged",
    "Skip duplicate open PRs: unchanged", "Include verification evidence: unchanged"]);
  assert.equal(upstreamPreviewRequest("github_set_upstream_contribution_preferences", { mode: "off" }), null);
  const args = { title: "Fix foo", draft: true, verification_passed: false, files: [{ path: "src/a.py", content: "x" }] };
  const loading = upstreamContributionApproval("github_contribute_upstream_fix", args);
  assert.deepEqual(loading.lines, ["Checking the file allowlist and scanning for secrets…"]);
  assert.deepEqual(loading.files, []);
  assert.deepEqual(upstreamPreviewRequest("github_contribute_upstream_fix", args),
    { action: "upstream_contribution_preview", arguments: args });
  assert.equal(upstreamContributionApproval(ACCOUNT_ACCESS_TOOL, { payload: { action: "account_access" } }), null);
  assert.equal(upstreamContributionApproval("application.models.fleet.effects", { action: "check" }), null);
});
