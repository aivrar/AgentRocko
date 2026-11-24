import assert from "node:assert/strict";
import test from "node:test";
import {createArtifactBudgetPanel} from "../../src/agent_rocko/ui/host-storage-panel.js";

class Node {
  constructor(tag, cls, text="") { Object.assign(this,{tag,cls,_text:text,children:[],listeners:{},attrs:{},value:""}); }
  set textContent(value) { this._text=value; this.children=[]; }
  get textContent() { return this._text+this.children.map(c=>c.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  setAttribute(key,value) { this.attrs[key]=value; }
  addEventListener(key,handler) { this.listeners[key]=handler; }
}
function find(root,predicate) { if(predicate(root))return root;for(const child of root.children){const found=find(child,predicate);if(found)return found;}return null; }
const click=(root,text)=>find(root,n=>n.tag==="button" && n.textContent===text).listeners.click();
const input=(root,label)=>find(root,n=>n.attrs["aria-label"]===label);
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const policy={total_bytes:null,minimum_free_bytes:268435456,categories:Object.fromEntries(["image","audio","video","browser","exports","other"].map(c=>[c,null]))};
const review={schema_version:1,scope:"saved_artifacts_and_imports",policy,policy_sha256:"a".repeat(64),
  used_bytes:{image:1024},reserved_bytes:{image:2048},untracked_entries:0,free_bytes:10737418240,automatic_deletion:false};

test('budgets inspect without writes, validate units and save the exact reviewed policy identity',async()=>{
  const writes=[];
  const panel=createArtifactBudgetPanel((...args)=>new Node(...args),{invoke:async(path,opts)=>{
    if(opts.method==="GET"){assert.equal(path,"/artifacts/curation?action=storage_budget");return review;}
    writes.push(opts.body);return {...review,policy:opts.body.policy,policy_sha256:"b".repeat(64),saved:true};
  }});
  assert.deepEqual(writes,[]);
  click(panel,"Inspect budgets");await flush();
  assert.equal(input(panel,"Total limit (GiB)").value,"");
  assert.equal(input(panel,"Free-space reserve (GiB)").value,"0.25");
  input(panel,"Total limit (GiB)").value="8";
  input(panel,"Video (GiB)").value="0";
  click(panel,"Save budgets");await flush();assert.deepEqual(writes,[]);
  input(panel,"Video (GiB)").value="2";
  click(panel,"Save budgets");await flush();
  assert.equal(writes.length,1);
  assert.equal(writes[0].expected_policy_sha256,review.policy_sha256);
  assert.equal(writes[0].policy.total_bytes,8*1073741824);
  assert.equal(writes[0].policy.categories.video,2*1073741824);
  assert.equal(writes[0].policy.categories.audio,null);
  assert.match(panel.textContent,/Existing media and references are preserved/);
});
