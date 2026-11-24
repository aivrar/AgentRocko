import assert from "node:assert/strict";
import test from "node:test";
import {ComfyClient, ComfyClientError} from "../../src/agent_rocko/ui/comfy-client.js";

const id="a".repeat(64), digest="b".repeat(64);
const detail={template:{template_id:id,name:"example",source:"blueprint",package:"",version:""},
 document_sha256:digest,format:"ui",models:[],unresolved_declarations:0,network_used:false,loads_weights:false};
const exported={workflow:{1:{class_type:"SaveImage",inputs:{}}},workflow_sha256:"c".repeat(64),
 template_sha256:digest,node_schema_sha256:"d".repeat(64),instance_id:"comfyui.test",generation:1,
 serializer:"native_comfy_frontend.graphToPrompt",queued:false,loads_weights:false,
 frontend_resources_sha256:"e".repeat(64),frontend_resource_count:12,
 runtime_identity:{core_version:"0.20.1",packages:{
 "comfyui-frontend-package":{version:"1.42.15",record_sha256:"f".repeat(64)},
 "comfyui-workflow-templates":{version:"0.9.69",record_sha256:"f".repeat(64)}},
 source_entry_sha256:{"requirements.txt":"a".repeat(64),"comfyui_version.py":"b".repeat(64),"main.py":"c".repeat(64)}}};

test("inspection stays offline; native export is explicit, content-pinned and never queued",async()=>{
 const calls=[];
 let response=structuredClone(detail);
 const client=new ComfyClient({invoke:async(path,options)=>{calls.push(options);return response;}});
 await client.templateGet(id);
 assert.deepEqual(calls[0].body,{action:"template_get",template_id:id,include_document:false});
 response={...detail,network_used:true,export:structuredClone(exported)};
 const options={exportApi:true,expectedDocumentSha256:digest,instanceId:"comfyui.test"};
 assert.deepEqual((await client.templateGet(id,options)).export.workflow,exported.workflow);
 assert.equal(calls[1].body.expected_document_sha256,digest);
 assert.equal(calls[1].body.instance_id,"comfyui.test");
 assert.ok(calls[1].timeoutMs>=60000);
 for(const patch of [{queued:true},{loads_weights:true},{template_sha256:"e".repeat(64)},{generation:0}]){
  response={...detail,network_used:true,export:{...exported,...patch}};
  await assert.rejects(client.templateGet(id,options),ComfyClientError);
 }
 await assert.rejects(client.templateGet(id,{exportApi:true}),TypeError);
});
