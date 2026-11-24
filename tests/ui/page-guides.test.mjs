import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import {createPageGuide} from '../../src/agent_rocko/ui/page-guides.js';
test('every current page has a readable orientation using canonical navigation metadata',()=>{
  const source=readFileSync(new URL('../../src/agent_rocko/ui/app.js',import.meta.url),'utf8');
  const start=source.indexOf('const NAVIGATION = ['),end=source.indexOf('\n];',start)+3;
  const nav=vm.runInNewContext(source.slice(start,end)+';NAVIGATION',{}, {timeout:1000});
  const tabs=nav.flatMap(g=>g.items.flatMap(w=>w.tabs));assert.equal(tabs.length,57);
  for(const tab of tabs){assert.ok(tab.title.length>5);assert.ok(tab.description.length>40);assert.doesNotMatch(tab.description,/truthful data plane|bounded|canonical|authoritative|capsule|provenance/i);}
});
test('page help is optional, keyboard dismissible and uses text content',()=>{
  class Node {constructor(tag){this.tag=tag;this.children=[];this.listeners={};}append(...children){this.children.push(...children);}addEventListener(name,handler){this.listeners[name]=handler;}focus(){this.focused=true;}}
  const doc={createElement:tag=>new Node(tag)};
  const help=createPageGuide({title:'Try a model',description:'Review the inputs before sending.'},{documentRef:doc});
  assert.equal(help.open,undefined);assert.equal(help.children[0].textContent,'Page help');
  help.open=true;let stopped=false;
  help.listeners.keydown({key:'Escape',preventDefault(){},stopPropagation(){stopped=true;}});
  assert.equal(help.open,false);assert.equal(stopped,true);assert.equal(help.children[0].focused,true);
  assert.equal(createPageGuide({}, {documentRef:doc}),null);
});
