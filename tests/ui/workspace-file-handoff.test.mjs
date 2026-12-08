import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { renderCanvasFileHandoff } from "../../src/agent_rocko/ui/canvas-workspace.js";
import { renderRichArtifact } from "../../src/agent_rocko/ui/canvas-renderers.js";

class Element {
  constructor(tag) { Object.assign(this,{tag,children:[],attributes:{},listeners:{},dataset:{},value:"",isConnected:true}); }
  set textContent(value) { this.text=String(value);this.children=[]; }
  get textContent() { return (this.text||"")+this.children.map(child=>child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  prepend(...children) { this.children.unshift(...children); }
  replaceChildren(...children) { this.children=children; }
  setAttribute(name,value) { this.attributes[name]=value; }
  addEventListener(name,listener) { this.listeners[name]=listener; }
}
function find(root,predicate) { return predicate(root)?root:root.children.map(child=>find(child,predicate)).find(Boolean); }
const sha="a".repeat(64),artifactId=`sha256:${sha}`;
const review={experiment_id:"branch",path:"src/a.py",sha256:sha,artifact_id:artifactId,size_bytes:8,media_type:"text/x-python"};
const canvasSource=readFileSync(new URL("../../src/agent_rocko/ui/canvas-workspace.js",import.meta.url),"utf8");
function nested(name) {
  const match=new RegExp(`^    (?:async )?function ${name}\\(`,"m").exec(canvasSource);
  assert.ok(match);return canvasSource.slice(match.index,canvasSource.indexOf("\n    }",match.index)+6);
}
function handler({experimentId="branch",expectedSha256=sha,result=review}={}) {
  const calls=[],draft={experimentId,path:"src/a.py",label:"",expectedSha256,review:null,open:true};
  const state={busy:false,suspended:false,mounted:true,snapshot:{canvas_id:"canvas-one",revision:2,change_token:"token",lifecycle:"active"},
    documentClient:{refresh:async()=>{calls.push({refresh:true});}}};
  const run=vm.runInNewContext(`${nested("fileHandoff")}\nfileHandoff`,{
    state,fileHandoffDraft:draft,activationController:new AbortController(),pendingNodeId:null,
    ARTIFACT_ID:/^sha256:[0-9a-f]{64}$/,draw(){},Error,
    safeError:error=>error.message,
    deps:{makeIdentity:kind=>`${kind}-one`,applicationClient:{invoke:async(path,options)=>{
      calls.push({path,body:JSON.parse(JSON.stringify(options.body))});
      return options.body.action==="attach"?{canvas_id:"canvas-one",node_id:"node-one",artifact_id:artifactId,
        content_exposed_as_path:false,...(experimentId?{experiment_id:experimentId}:{})}:result;
    }}}
  });
  return {calls,draft,state,run};
}

test("Canvas copied-file inspection and attachment preserve exact copy and current hash",async()=>{
  const h=handler();await h.run();assert.equal(h.state.error,null);
  assert.deepEqual(h.calls[0],{path:"/canvases/preview",body:{action:"inspect_workspace_file",canvas_id:"canvas-one",path:"src/a.py",experiment_id:"branch"}});
  await h.run(true);
  assert.deepEqual(h.calls[1],{path:"/canvases/actions",body:{action:"attach",canvas_id:"canvas-one",expected_revision:2,
    expected_change_token:"token",command_id:"canvas-attach-one",node_id:"node-one",workspace_path:"src/a.py",expected_sha256:sha,experiment_id:"branch"}});
  assert.equal(h.state.selectedNodeId,"node-one");assert.equal(h.draft.review,null);
});

test("Canvas refuses changed opened bytes or crossed copy before offering capture",async()=>{
  for(const result of [{...review,experiment_id:"other"},{...review,path:"src/b.py"},
    {...review,sha256:"b".repeat(64),artifact_id:`sha256:${"b".repeat(64)}`}]){
    const h=handler({result});await h.run();assert.equal(h.draft.review,null);assert.ok(h.state.error);
    await assert.rejects(h.run(true),/Inspect the file/);
    assert.equal(h.calls.filter(call=>call.body?.action==="attach").length,0);
  }
});

test("base workspace handoff keeps its original request fields",async()=>{
  const {experiment_id,...baseReview}=review;
  const h=handler({experimentId:"",expectedSha256:null,result:baseReview});await h.run();await h.run(true);
  assert.deepEqual(h.calls[0].body,{action:"inspect_workspace_file",canvas_id:"canvas-one",path:"src/a.py"});
  assert.equal(Object.hasOwn(h.calls[1].body,"experiment_id"),false);
});

test("copy selection invalidates the inspected file and shows honest current-byte provenance",()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Element(tag)};
  try{
    let effects=0;const draft={open:true,path:"src/a.py",label:"",experimentId:"branch",expectedSha256:sha,review};
    const root=renderCanvasFileHandoff({draft,busy:false,inspect:()=>effects++,attach:()=>effects++,onError:assert.fail});
    assert.equal(effects,0,"rendering a handoff never publishes or inspects automatically");
    assert.match(root.textContent,/SHA-256/);assert.match(root.textContent,/no earlier approval/);
    const copy=find(root,node=>node.attributes["aria-label"]==="Workspace copy ID (optional)");
    copy.value="other";copy.listeners.input();
    assert.equal(draft.review,null);assert.equal(draft.expectedSha256,null);assert.equal(draft.experimentId,"other");
    assert.equal(find(root,node=>node.tag==="button"&&node.textContent==="Add file to Canvas").disabled,true);
  }finally{globalThis.document=previous;}
});

test("file handoff navigation consumes one bounded draft without changing chat or agent selection",()=>{
  const app=readFileSync(new URL("../../src/agent_rocko/ui/app.js",import.meta.url),"utf8");
  const declaration=name=>{const match=new RegExp(`^function ${name}\\(`,"m").exec(app);assert.ok(match);
    return app.slice(match.index,app.indexOf("\n}",match.index)+2);};
  const state={selectedCapsuleId:"rocko",pendingCanvasFile:null,chatDraft:"keep this draft"},routes=[];
  const api=vm.runInNewContext(["openWorkspaceFileInCanvas","takeCanvasWorkspaceFile"].map(declaration).join("\n")
    +"\n({openWorkspaceFileInCanvas,takeCanvasWorkspaceFile})",{uiState:state,TextEncoder,navigate:(...args)=>routes.push(args)});
  const selected={experiment_id:"branch",path:"src/a.py",expected_sha256:sha};
  api.openWorkspaceFileInCanvas(selected);
  assert.deepEqual(routes,[["chat","canvas"]]);assert.equal(state.selectedCapsuleId,"rocko");assert.equal(state.chatDraft,"keep this draft");
  assert.deepEqual(JSON.parse(JSON.stringify(api.takeCanvasWorkspaceFile())),selected);
  assert.equal(api.takeCanvasWorkspaceFile(),null);
  for(const value of [{...selected,expected_sha256:"wrong"},{...selected,unexpected:true},{...selected,path:"x".repeat(1025)}]){
    assert.throws(()=>api.openWorkspaceFileInCanvas(value),/current identity/);
  }
  assert.equal(routes.length,1);assert.equal(state.pendingCanvasFile,null);
});

test("saved artifact preview downloads the exact authority-owned reference",()=>{
  const state={artifact:{id:artifactId,status:"ready",detail:{manifest:{media_type:"text/x-python"}},text:"print(1)",truncated:false},
    snapshot:{canvas_id:"canvas-one"}};
  const calls=[],expanded=[];
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Element(tag)};
  try{
    const render=vm.runInNewContext(`${nested("renderArtifactPreview")}
renderArtifactPreview`,{
      MANAGED_PREVIEW_MEDIA_TYPE:"application/vnd.agent-rocko.web-preview+json",renderRichArtifact,
      nodeTitle:node=>node.label,cleanups:new Set(),openExpandDialog:(...args)=>expanded.push(args),
      managedPreview:{render:()=>assert.fail("a Python file is not a managed preview")},
      state,element:(tag,css,text)=>{const node=new Element(tag);node.className=css;if(text!==undefined)node.textContent=text;return node;},
      deps:{artifactClient:{nativeContentPath:id=>{calls.push(id);return `/artifacts/content?artifact_id=${id}`;}}}
    });
    const root=render({reference_id:artifactId,label:"a.py"});
    const link=find(root,node=>node.tag==="a"&&node.textContent==="Download");
    assert.equal(link.href,`/artifacts/content?artifact_id=${artifactId}`);assert.equal(link.download,"a.py");
    assert.deepEqual(calls,[artifactId]);assert.match(root.textContent,/print\(1\)/);
    assert.deepEqual(expanded,[],"rendering never opens the expanded view by itself");
  }finally{globalThis.document=previous;}
});
