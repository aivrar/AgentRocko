import assert from "node:assert/strict";
import test from "node:test";
import {donorRelinkCommand,createDonorRelinkPanel,createDonorProjectImport} from "../../src/agent_rocko/ui/vme-project-import.js";

const project=()=>({media_bin:[{media_id:"image",media_type:"image/png",display_name:"Replacement"},{media_id:"audio",media_type:"audio/wav"}],
  timeline:{clips:[{id:"one",type:"image",donor_source_key:"first",timeline_start:3,placeholder:{state:"pending",label:"same.png"}},
    {id:"two",type:"image",donor_source_key:"first",timeline_start:5,placeholder:{state:"pending",label:"same.png",needs_duration:true}},
    {id:"other",type:"image",donor_source_key:"second",placeholder:{state:"pending",label:"same.png"}}]}});

test("relink groups exact source identities and requires missing duration without changing other clips",()=>{
  const source=project();const before=structuredClone(source);
  assert.throws(()=>donorRelinkCommand(source,"first","image"),/duration/);
  assert.throws(()=>donorRelinkCommand(source,"first","audio",4),/compatible/);
  const command=donorRelinkCommand(source,"first","image",4);
  assert.deepEqual(command,{type:"compound",commands:[{type:"resolve_placeholder",clip_id:"one",media_id:"image"},
    {type:"resolve_placeholder",clip_id:"two",media_id:"image",duration:4}]});
  assert.deepEqual(source,before);
});

class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.attributes={};this.value="";this.textContent="";}
  append(...values){this.children.push(...values);}
  setAttribute(name,value){this.attributes[name]=value;}
  addEventListener(name,callback){this.listeners[name]=callback;}
  dispatch(name){this.listeners[name]?.();}
}
const all=node=>[node,...node.children.flatMap(all)];

test("relink panel offers matching media and keeps missing duration errors visible",t=>{
  const old=globalThis.document;globalThis.document={createElement:tag=>new Element(tag)};t.after(()=>{globalThis.document=old;});
  let applied=null;
  const root=createDonorRelinkPanel({project:project(),busy:false,onRelink:value=>{applied=value;}});
  const select=all(root).find(n=>n.tagName==="select");
  assert.deepEqual(select.children.map(n=>n.value),["","image"]);
  select.value="image";select.dispatch("change");
  const button=all(root).find(n=>n.tagName==="button");button.dispatch("click");
  assert.equal(applied,null);assert.ok(all(root).some(n=>n.className==="inline-error"&&!n.hidden));
  const duration=all(root).find(n=>n.tagName==="input");duration.value="4";button.dispatch("click");
  assert.equal(applied.commands.length,2);
});

test("pending import exposes retry and prevents changing its destination name",t=>{
  const old=globalThis.document;globalThis.document={createElement:tag=>new Element(tag)};t.after(()=>{globalThis.document=old;});
  let retries=0;
  const root=createDonorProjectImport({state:{name:"Film",pending:{},review:{project:{timeline:{clips:[]}},sources:[],missing_count:0,warnings:[]}},busy:false,
    onSelect:()=>{},onReview:()=>{},onImport:()=>{retries++;},onEdit:()=>{}});
  assert.ok(all(root).find(n=>n.attributes["aria-label"]==="Imported project name").disabled);
  all(root).find(n=>n.textContent==="Retry import").dispatch("click");assert.equal(retries,1);
});
