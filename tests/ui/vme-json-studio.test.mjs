import assert from "node:assert/strict";
import test from "node:test";
import {canonicalProjectDifference,projectJsonSnippets,insertProjectSnippet,saveProjectDraft,readProjectDraft,removeProjectDraft} from "../../src/agent_rocko/ui/vme-json-studio.js";
import {validateVMEProject} from "../../src/agent_rocko/ui/vme-client.js";
const example={"schema": "vme.project", "version": 1, "revision": 0, "updated_at": "2026-09-27T07:03:33+00:00", "output": {"width": 1920, "height": 1080, "fps": 30, "filename": "video.mp4", "fit_mode": "auto", "acceleration": "auto", "gpu_index": "auto", "threads": 0}, "media_bin": [], "timeline": {"clips": [], "transitions": [], "transition_pairs": [], "render_contract": "vme.render-contract/2", "tracks": [{"track": 0, "type": "video", "name": "Video"}, {"track": 1, "type": "audio", "name": "Audio"}, {"track": 2, "type": "text", "name": "Text"}], "background": {"color": "#000000", "opacity": 0.0, "pattern": "none", "pattern_opacity": 0.2, "grain": 0.0, "animation": "none", "speed": 0.35, "patterns": []}, "intro": {"type": "cut", "duration": 0.5}, "outro": {"type": "cut", "duration": 0.5}}};
const store=()=>{const values=new Map();return {getItem:k=>values.get(k)??null,setItem:(k,v)=>values.set(k,v),removeItem:k=>values.delete(k),values};};
const loaded={selector:{kind:"named",name:"Example"},revision:7,change_token:"token",project:example};
test("structural diff ignores key order, distinguishes types, escapes paths and caps large changes",()=>{
 assert.equal(canonicalProjectDifference({a:1,b:2},{b:2,a:1}).changed,false);
 const diff=canonicalProjectDifference({"a/b":{"~x":0},arr:[1,2],gone:true},{"a/b":{"~x":"0"},arr:[1,3],added:4});
 assert.deepEqual(diff.changes.find(c=>c.path==="/a~1b/~0x"),{path:"/a~1b/~0x",kind:"changed",before:"0",after:'"0"'});
 assert.equal(diff.changes.length,4);assert.equal(diff.capped,false);
 const capped=canonicalProjectDifference({},Object.fromEntries(Array.from({length:100},(_,i)=>[i,i])),3);assert.equal(capped.changes.length,3);assert.equal(capped.capped,true);
 assert.throws(()=>canonicalProjectDifference({}, {a:"x".repeat(5*1024*1024)}),/size limit/);
});
test("donor snippet categories use valid AR project templates and exact cursor insertion",()=>{
 const snippets=projectJsonSnippets(example);assert.deepEqual(new Set(snippets.map(s=>s.category)),new Set(["project","output","effect","stack","beat","keyframe"]));
 for(const item of snippets.filter(s=>s.category==="project")){validateVMEProject(item.value);assert.equal(item.value.media_bin.length,0);assert.equal(item.value.timeline.clips.length,0);}
 const snippet={category:"effect",value:{type:"blur",strength:1}};
 assert.equal(insertProjectSnippet('[]',snippet,1,1),'['+JSON.stringify(snippet.value,null,2)+']');
 assert.throws(()=>insertProjectSnippet('{}',snippet,0,2,true),/complete project/);
 snippets[0].value.output.width=100;assert.equal(example.output.width,1920);
 const rgbJitter=snippets.find(s=>s.id==="beat:rgb_jitter.strength");
 assert.deepEqual(rgbJitter.value,{property:"rgb_jitter.strength",base:0.0,amount:1.1,min:0.0,max:1.7,mix_mode:"override"});
});
test("recovery retains incomplete JSON and base revision, bounds storage without eviction, protects another draft on apply",()=>{
 const storage=store();saveProjectDraft(storage,loaded,'{"unfinished":');
 const row=readProjectDraft(storage,loaded.selector);assert.equal(row.text,'{"unfinished":');assert.match(row.base,/,7,/);
 removeProjectDraft(storage,loaded.selector,"different applied text");assert.equal(readProjectDraft(storage,loaded.selector).text,row.text);
 for(let i=1;i<8;i++)saveProjectDraft(storage,{...loaded,selector:{kind:"named",name:String(i)}},'{}');
 assert.throws(()=>saveProjectDraft(storage,{...loaded,selector:{kind:"named",name:"ninth"}},'{}'),/full/);
 assert.equal(readProjectDraft(storage,loaded.selector).text,row.text);
 assert.throws(()=>saveProjectDraft(storage,loaded,'x'.repeat(3*1024*1024)),/2 MiB/);
 removeProjectDraft(storage,loaded.selector);assert.equal(readProjectDraft(storage,loaded.selector),null);
 storage.values.set([...storage.values.keys()][0],'corrupt');assert.throws(()=>saveProjectDraft(storage,loaded,'{}'));assert.equal([...storage.values.values()][0],'corrupt');
});
