// Saved operation evidence only. Never refresh a worker or infer graph ancestry.
const ARTIFACT = /^sha256:[a-f0-9]{64}$/;
const NODE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
export const OPERATION_INPUT_PAGE_SIZE = 20;

export async function readProducingOperationInputs(manifest, comfyClient, {signal = null} = {}) {
  if (manifest.producer !== "comfyui" || !manifest.operation_id) return null;
  const unavailable = () => { throw new Error("Saved producing-operation evidence does not match this artifact."); };
  if (!ARTIFACT.test(manifest.artifact_id) || manifest.job_id !== `comfy:${manifest.operation_id}`) unavailable();
  // The existing service checks the current principal's access to this exact job.
  const {operation} = await comfyClient.status(manifest.operation_id, {refresh: false, signal});
  const receipt = operation?.final_receipt;
  if (operation?.operation_id !== manifest.operation_id || !Array.isArray(receipt?.outputs)
      || !Array.isArray(receipt.artifact_ids) || !receipt.artifact_ids.includes(manifest.artifact_id)) unavailable();
  const outputs = receipt.outputs.filter(output => output.artifact_id === manifest.artifact_id);
  if (!outputs.length || outputs.some(output => output.sha256 !== manifest.sha256
      || output.size_bytes !== manifest.size_bytes || output.media_type !== manifest.media_type)) unavailable();
  // Older receipts without input evidence are unknown, not an empty-input proof.
  if (!Array.isArray(receipt.input_artifacts)) return {status: "unrecorded", operationId: manifest.operation_id};
  if (receipt.input_artifacts.length > 4096) unavailable();
  const seen = new Set();
  const inputs = receipt.input_artifacts.map(input => {
    if (!input || !ARTIFACT.test(input.artifact_id) || !NODE.test(input.node_id)
        || !["image", "audio", "file"].includes(input.input_name)) unavailable();
    const selector = `${input.node_id}/${input.input_name}`;
    if (seen.has(selector)) unavailable();
    seen.add(selector);
    return {artifactId: input.artifact_id, nodeId: input.node_id, inputName: input.input_name};
  });
  return {status: "recorded", operationId: manifest.operation_id, inputs};
}
