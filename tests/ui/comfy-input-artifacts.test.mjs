import assert from "node:assert/strict";
import test from "node:test";
import {comfyInputArtifacts} from "../../src/agent_rocko/ui/creative-workspaces.js";
test("image and mask bindings follow the exact graph, preserve channels, and reject incomplete IDs",()=>{
 const id="sha256:"+"a".repeat(64);
 const graph={1:{class_type:"LoadImage",inputs:{image:id}},2:{class_type:"LoadImageMask",inputs:{image:id,channel:"red"}},3:{class_type:"LoadImage",inputs:{image:"existing.png"}}};
 assert.deepEqual(comfyInputArtifacts(graph),[{artifact_id:id,node_id:"1",input_name:"image"},{artifact_id:id,node_id:"2",input_name:"image"}]);
 assert.equal(graph[2].inputs.channel,"red");
 graph[2].inputs.image="sha256:partial";assert.throws(()=>comfyInputArtifacts(graph),/complete Media Library/);
 graph[2].inputs.image=id;graph[2].inputs.channel="luma";assert.throws(()=>comfyInputArtifacts(graph),/mask channel/);
 delete graph[2];graph[1].inputs.image="existing.png";assert.deepEqual(comfyInputArtifacts(graph),[]);
});

test("audio/video use exact native fields and do not interpret extension uploads as bindings", () => {
 const id="sha256:"+"b".repeat(64);
 const graph={1:{class_type:"LoadAudio",inputs:{audio:id}},2:{class_type:"LoadVideo",inputs:{file:id}},
  3:{class_type:"OtherLoader",inputs:{file:id}},4:{class_type:"LoadAudio",inputs:{audio:"saved.wav"}}};
 assert.deepEqual(comfyInputArtifacts(graph),[{artifact_id:id,node_id:"1",input_name:"audio"},{artifact_id:id,node_id:"2",input_name:"file"}]);
 graph[2].inputs.file="sha256:partial";
 assert.throws(()=>comfyInputArtifacts(graph),/complete Media Library/);
});
