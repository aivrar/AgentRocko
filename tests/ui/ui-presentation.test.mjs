import assert from "node:assert/strict";
import test from "node:test";
import { iconMarkup, addAgentFilter, homeActivityPanel, homeWorkspace, artifactTitle, artifactReferenceTitle, artifactTypeLabel, artifactProducerLabel,renderCleanupCandidates } from "../../src/agent_rocko/ui/ui-presentation.js";
test('known media producers have human names without changing file identity',()=>{
  assert.equal(artifactProducerLabel({producer:'browser.control'}),'Browser capture');
  assert.equal(artifactProducerLabel({producer:'agent-rocko.canvas-preview'}),'App preview');
});

test("artifact references prefer a matching manifest or a real Canvas label without extra reads",()=>{
  const record={artifactId:'sha256:'+'a'.repeat(64),native:true,sources:[{kind:'canvas',label:'Final soundtrack'}]};
  assert.equal(artifactReferenceTitle(record),'Final soundtrack');
  assert.equal(artifactReferenceTitle(record,{artifact_id:record.artifactId,metadata:{title:'Published score'}}),'Published score');
  assert.equal(artifactReferenceTitle({...record,sources:[{kind:'inbox',label:'completion'}]}),'Saved file');
  assert.equal(artifactReferenceTitle({...record,sources:[{kind:'canvas',label:record.artifactId}]}),'Saved file');
  assert.equal(artifactReferenceTitle(record,{artifact_id:'other',metadata:{title:'Wrong file'}}),'Final soundtrack');
});
class Node {
  constructor(tag, className = "", textContent = "") { Object.assign(this,{tag,className,textContent,children:[],listeners:{}}); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) {this.children=[...nodes];}
  prepend(node) { this.children.unshift(node); }
  setAttribute() {}
  addEventListener(type, callback) { this.listeners[type]=callback; }
}
test("navigation icons stay self-contained and unknown names cannot inject markup", () => {
  for (const name of ["home","welcome","models","<script>alert(1)</script>"]) {
    const value=iconMarkup(name); assert.match(value, /^<svg /); assert.match(value, /aria-hidden="true"/);
    assert.equal(value.includes("<script>"),false); assert.equal(value.includes("href="),false);
  }
});

test('cleanup exposes every candidate by name with only one small page in the DOM',()=>{
  const rows=Array.from({length:45},(_,i)=>({artifact_id:`sha256:${String(i).padStart(64,'0')}`,display_name:`Scene ${i+1}`,size_bytes:10,created_at_ns:1,reason:'older_than'}));
  const root=renderCleanupCandidates((...args)=>new Node(...args),rows,String,String);
  const [status,list,actions]=root.children;
  assert.equal(list.children.length,20);assert.match(list.children[0].textContent,/Scene 1/);
  actions.children[1].listeners.click();assert.match(list.children[0].textContent,/Scene 21/);
  actions.children[1].listeners.click();assert.equal(list.children.length,5);assert.match(status.textContent,/41–45 of 45/);
  assert.equal(actions.children[1].disabled,true);actions.children[0].listeners.click();assert.match(list.children[0].textContent,/Scene 21/);
});
test("agent filtering retains the selected agent and makes no remote calls", () => {
  const choices=new Node("div"), options=[{textContent:"Rocko",selected:true},{textContent:"Video helper"},{textContent:"Code helper"}];
  addAgentFilter(choices,{options},{createElement:tag=>new Node(tag)});
  const input=choices.children[0]; input.value="video"; input.listeners.input();
  assert.deepEqual(options.map(o=>o.hidden),[false,false,true]);
  input.value=""; input.listeners.input(); assert.ok(options.every(o=>!o.hidden));
});
test("Home uses only the current bounded snapshot and opens the exact selected output", () => {
  const opened=[], operations=Array.from({length:10},(_,i)=>({updated_at_ns:i,mode:"generation",state:"completed"}));
  const artifacts=Array.from({length:8},(_,i)=>({created_at_ns:i,artifact_id:`item-${i}`,sha256:`digest-${i}`,media_type:"video/mp4"}));
  const panel=homeActivityPanel((...args)=>new Node(...args),{operations:{operations},artifacts:{artifacts}}, id=>opened.push(id),()=>opened.push("work"));
  const buttons=panel.children.at(-1).children; assert.equal(buttons.length,4);
  buttons[1].listeners.click(); assert.deepEqual(opened,["item-7"]);
});
test("Home destinations navigate directly without claiming model health or global counts", () => {
  const routes = [], root = homeWorkspace((...args) => new Node(...args), {}, (...route) => routes.push(route), () => {});
  const actions = root.children[0].children[0].children.at(-1).children;
  assert.equal(actions.filter(node => node.className.includes("primary")).length, 1);
  actions[0].listeners.click();
  for (const button of root.children[1].children) button.listeners.click();
  assert.deepEqual(routes, [["chat", "conversation"], ["models", "connect"], ["work", "active"], ["media", "library"], ["projects", "all"]]);
});
test("artifact titles retain saved names and replace bare hashes with a readable type and date", () => {
  const artifact = { artifact_id: `sha256:${"a".repeat(64)}`, media_type: "video/mp4", created_at_ns: 1780000000000000000 };
  assert.match(artifactTitle(artifact), /^Video · /);
  assert.equal(artifactTitle({ ...artifact, display_name: artifact.artifact_id }), artifactTitle(artifact));
  assert.equal(artifactTitle({ ...artifact, metadata: { title: "My film" } }), "My film");
  assert.equal(artifactTitle({ ...artifact, metadata: { title: "😀".repeat(1024)+"hidden" } }), "😀".repeat(1024));
  assert.equal(artifactTitle({ ...artifact, metadata: { display_name: ` \t${"a".repeat(64)}\u00a0`, title: "\ufeff My film \u202f" } }), "My film");
  assert.equal(artifactTitle({ ...artifact, metadata: { display_name: "\t\u00a0", title: "My film" } }), "My film");
  assert.equal(artifactTitle({ ...artifact, metadata: { label: "Checkout screen" } }), "Checkout screen");
  for(const filename of [`${"b".repeat(64)}.mp4`,'ef2d127de37b942baad06145e54b0c61_00001_.mp4',"a".repeat(40)]) {
    assert.equal(artifactTitle({...artifact,metadata:{filename}}),artifactTitle(artifact));
  }
  assert.equal(artifactTitle({...artifact,metadata:{filename:'deadbeefdeadbeef_story.mp4'}}),'deadbeefdeadbeef_story.mp4');
  assert.equal(artifactTypeLabel({ media_type: "application/vnd.agent-rocko.vme-render-receipt+json" }), "Render report");
  assert.match(artifactTitle({ media_type: "application/json" }), /^Report · Saved item$/);
});
