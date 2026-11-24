import assert from 'node:assert/strict';
import test from 'node:test';
import {createComfyModelSearch} from '../../src/agent_rocko/ui/comfy-model-search.js';
import {ComfyClient} from '../../src/agent_rocko/ui/comfy-client.js';

class Node {
  constructor(tag){Object.assign(this,{tag,children:[],listeners:{},value:'',_text:''});}
  set textContent(value){this._text=value;this.children=[];}
  get textContent(){return this._text+this.children.map(n=>n.textContent).join('');}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  setAttribute(){}
  addEventListener(name,fn){this.listeners[name]=fn;}
}
const nodes = root => [root,...root.children.flatMap(nodes)];
const buttons = (panel,title) => nodes(panel.element).filter(n=>n.tag==='button'&&n.textContent===title);
const row = source => ({catalog_key:'b'.repeat(64),name:'<b>Model</b>',filename:'weights.safetensors',save_path:'checkpoints/SDXL',description:'Catalog declaration',size_hint:'2GB',review_source:source});
const response = body => ({catalog_revision:'a'.repeat(64),query:body.query,category:body.category,offset:body.offset,
  stale:true,warning:'offline',total_matches:2,skipped_entries:1,has_more:false,effects:{downloads_files:false,binds_models:false},entries:[
    row({kind:'huggingface',repository_id:'example/weights',revision:'v2',filename:'weights.safetensors'}),
    row({kind:'direct_url',url:'https://example.com/weights.safetensors',filename:'weights.safetensors'}),
  ]});

test('catalog source selection preserves exact reviewed hints, remains plain text and does not download', async () => {
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  const calls=[],navigation=[];let panel;
  try{
    panel=createComfyModelSearch(new ComfyClient({invoke:async(path,{body})=>{calls.push(body);return response(body);}}),{navigate:(...args)=>navigation.push(args)});
    await panel.findModel('weights.safetensors','checkpoints');
    assert.equal(calls.length,1);assert.equal(calls[0].category,'checkpoints');
    assert.match(panel.element.textContent,/<b>Model<\/b>/);assert.match(panel.element.textContent,/Cached results: offline/);
    buttons(panel,'Review model source')[0].listeners.click();
    buttons(panel,'Review model source')[1].listeners.click();
    assert.deepEqual(navigation[0],['models','library',{modelSource:{repository_id:'example/weights',revision:'v2',filename:'weights.safetensors'}}]);
    assert.deepEqual(navigation[1],['models','library',{modelUrl:{url:'https://example.com/weights.safetensors',filename:'weights.safetensors'}}]);
    assert.equal(calls.length,1);
  }finally{panel?.dispose();globalThis.document=previous;}
});

test('leaving the catalog aborts its observation and ignores a late response', async () => {
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Node(tag)};
  let finish,signal,panel;
  try{
    panel=createComfyModelSearch({searchModelCatalog:(query,options)=>{signal=options.signal;return new Promise(resolve=>{finish=resolve;});}});
    const pending=panel.findModel('Example');panel.suspend();assert.equal(signal.aborted,true);
    finish(response({query:'Example',category:null,offset:0}));await pending;
    assert.doesNotMatch(panel.element.textContent,/<b>Model<\/b>/);
  }finally{panel?.dispose();globalThis.document=previous;}
});
