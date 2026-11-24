import assert from 'node:assert/strict';
import test from 'node:test';
import {createHash, webcrypto} from 'node:crypto';
import {createWorkspaceCheckpointPanel, workspaceTextDownload} from '../../src/agent_rocko/ui/workspace-checkpoints.js';
if (!globalThis.crypto) globalThis.crypto=webcrypto;
const sha=text=>createHash('sha256').update(text).digest('hex');
const receipt={schema_version:1,experiment_id:'copy',checkpoint_id:`workspace-checkpoint:${'a'.repeat(64)}`,
  receipt_sha256:'b'.repeat(64),file_count:2,total_bytes:20,execution_started:false,source_modified:false};
const saved=(path,content)=>({schema_version:1,experiment_id:'copy',path,content,exists:true,full_content:true,sha256:sha(content)});
const page=(files,more=false)=>({schema_version:1,experiment_id:'copy',directory:'',coverage:'current_copy_regular_files',
  content_hashed:false,files:files.map(path=>({path,size_bytes:10})),has_more:more,next_after_path:more?files.at(-1):null});
class Node {
  constructor(tag){Object.assign(this,{tag,children:[],attributes:{},listeners:{},value:'',_text:''});}
  set textContent(value){this._text=value;this.children=[];}
  get textContent(){return this._text+this.children.map(n=>n.textContent).join('');}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  setAttribute(k,v){this.attributes[k]=v;}
  addEventListener(k,v){this.listeners[k]=v;}
}
const find=(root,p)=>p(root)?root:root.children.map(n=>find(n,p)).find(Boolean);
const button=(root,text)=>find(root,n=>n.tag==='button'&&n.textContent===text);
const flush=()=>new Promise(resolve=>setImmediate(resolve));
async function setup(invoke,run){
  const prior=globalThis.document;
  globalThis.document={createElement:tag=>new Node(tag)};
  const panel=createWorkspaceCheckpointPanel({applicationClient:{invoke}});
  try{button(panel.element,'Experiments').listeners.click();await flush();await run(panel,panel.element);}
  finally{panel.dispose();globalThis.document=prior;}
}

test('download preserves exact UTF-8 and CRLF bytes, and refuses partial or mismatched content',async()=>{
  const text='\uFEFFprint("caf\u00e9")\r\n';
  const value=saved('nested/code.py',text);
  const result=await workspaceTextDownload(value);
  assert.equal(result.filename,'code.py');
  assert.deepEqual(Buffer.from(await result.blob.arrayBuffer()),Buffer.from(text));
  for(const invalid of [{...value,full_content:false},{...value,exists:false},{...value,sha256:'c'.repeat(64)},
    {...value,content:'a'.repeat(512*1024+1)}]) await assert.rejects(workspaceTextDownload(invalid));
});

test('copy listing pages by the exact cursor and opens the selected current file without writes',async()=>{
  const calls=[];
  await setup(async(path,options={})=>{
    calls.push({path,options});assert.notEqual(options.method,'POST');
    if(path.includes('action=experiments'))return {experiments:[receipt]};
    if(path.includes('action=experiment_files'))return path.includes('after_path=')?page(['next/b.py']):page(['nested/a.py'],true);
    return saved('next/b.py','print(2)\n');
  },async(_panel,root)=>{
    button(root,'Browse copy files').listeners.click();await flush();
    assert.ok(button(root,'Open nested/a.py'));
    button(root,'More copy files').listeners.click();await flush();
    assert.equal(button(root,'Open nested/a.py'),undefined);
    assert.match(calls[2].path,/after_path=nested%2Fa.py/);
    assert.equal(button(root,'More copy files').hidden,true);
    button(root,'Open next/b.py').listeners.click();await flush();
    assert.equal(find(root,n=>n.attributes['aria-label']==='Copy file content').value,'print(2)\n');
    assert.match(root.textContent,/not an earlier review approval/);
  });
});

test('crossed or nonadvancing listing pages and late responses cannot publish file controls',async()=>{
  for(const value of [{...page(['a.py']),experiment_id:'other'},page([],true),
      {...page(['a.py'],true),next_after_path:'unlisted.py'}]){
    await setup(async path=>path.includes('action=experiments')?{experiments:[receipt]}:value,async(_panel,root)=>{
      button(root,'Browse copy files').listeners.click();await flush();
      assert.match(root.textContent,/Invalid copy file page/);assert.equal(button(root,'Open a.py'),undefined);
    });
  }
  let release;
  await setup(async path=>path.includes('action=experiments')?{experiments:[receipt]}:new Promise(resolve=>{release=resolve;}),async(panel,root)=>{
    button(root,'Browse copy files').listeners.click();await flush();panel.suspend();release(page(['late.py']));await flush();
    assert.equal(button(root,'Open late.py'),undefined);
  });
});

test('unsaved editing prevents download and declining a file change preserves the current text',async()=>{
  const previous=globalThis.confirm;globalThis.confirm=()=>false;
  try{
    await setup(async path=>path.includes('action=experiments')?{experiments:[receipt]}:
      path.includes('action=experiment_files')?page(['second.py']):saved('first.py','original'),async(_panel,root)=>{
      const file=find(root,n=>n.attributes['aria-label']==='Copy file path');file.value='first.py';
      button(root,'Open file').listeners.click();await flush();
      const text=find(root,n=>n.attributes['aria-label']==='Copy file content');text.value='unsaved';text.listeners.input();
      button(root,'Download opened file').listeners.click();assert.match(root.textContent,/Unsaved text is not downloaded/);
      button(root,'Browse copy files').listeners.click();await flush();
      button(root,'Open second.py').listeners.click();assert.equal(file.value,'first.py');assert.equal(text.value,'unsaved');
    });
  }finally{globalThis.confirm=previous;}
});

test('after saving, download uses the new saved bytes and releases its temporary URL',async()=>{
  const priorCreate=URL.createObjectURL,priorRevoke=URL.revokeObjectURL,priorTimer=globalThis.setTimeout;
  const clicks=[],revoked=[];let downloaded,ready;
  const completed=new Promise(resolve=>{ready=resolve;});
  URL.createObjectURL=blob=>{downloaded=blob;return 'blob:copy-test';};
  URL.revokeObjectURL=url=>{revoked.push(url);ready();};
  globalThis.setTimeout=callback=>{callback();return 0;};
  Node.prototype.click=function(){clicks.push({href:this.href,download:this.download});};
  try{
    await setup(async(path,options={})=>{
      if(options.method==='POST')return {schema_version:1,experiment_id:'copy',path:'code.py',deleted:false,
        sha256:sha(options.body.content),source_modified:false};
      return path.includes('action=experiments')?{experiments:[receipt]}:saved('code.py','before');
    },async(_panel,root)=>{
      const file=find(root,n=>n.attributes['aria-label']==='Copy file path');file.value='code.py';
      button(root,'Open file').listeners.click();await flush();
      const text=find(root,n=>n.attributes['aria-label']==='Copy file content');text.value='after\r\n';text.listeners.input();
      button(root,'Save file').listeners.click();await flush();
      button(root,'Download opened file').listeners.click();await completed;
      assert.deepEqual(Buffer.from(await downloaded.arrayBuffer()),Buffer.from('after\r\n'));
      assert.deepEqual(clicks,[{href:'blob:copy-test',download:'code.py'}]);
      assert.deepEqual(revoked,['blob:copy-test']);
    });
  }finally{
    URL.createObjectURL=priorCreate;URL.revokeObjectURL=priorRevoke;globalThis.setTimeout=priorTimer;delete Node.prototype.click;
  }
});

for (const change of ['typed text','path changed and restored']) {
  test(`late copy read preserves draft after ${change}`,async()=>{
    let release;
    await setup(async path=>path.includes('action=experiments')?{experiments:[receipt]}:
      new Promise(resolve=>{release=resolve;}),async(_panel,root)=>{
      const file=find(root,n=>n.attributes['aria-label']==='Copy file path');
      const text=find(root,n=>n.attributes['aria-label']==='Copy file content');
      file.value='code.py';text.value='retained draft';
      button(root,'Open file').listeners.click();await flush();
      if(change==='typed text'){text.value='new unsaved text';text.listeners.input();}
      else{file.value='other.py';file.listeners.input();file.value='code.py';file.listeners.input();}
      release(saved('code.py','late server text'));await flush();
      assert.equal(text.value,change==='typed text'?'new unsaved text':'retained draft');
      assert.match(root.textContent,/changed while the file was loading/);
      button(root,'Download opened file').listeners.click();
      assert.match(root.textContent,/Open or save this file/);
    });
  });
}
