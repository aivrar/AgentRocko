import test from 'node:test';
import assert from 'node:assert/strict';
import {needsEndpointKeyIntake, maskEndpointKeys, prepareEndpointKeyPrompt} from '../../src/agent_rocko/ui/endpoint-key-intake.js';

test('ordinary messages and already-sanitized retries do not make a credential request', async () => {
  const client={invoke:()=>assert.fail('no intake')};
  assert.equal(await prepareEndpointKeyPrompt(client,'Please inspect groq:chat'), 'Please inspect groq:chat');
  assert.equal(needsEndpointKeyIntake('What is an API key?'),false);
});
test('a direct user key goes to local intake and only its reference goes to the model', async () => {
  const prompt='Set up Groq. Groq API key: synthetic-user-key';
  const safe='Set up Groq using credential_ref groq:chat';
  assert.equal(maskEndpointKeys(prompt).includes('synthetic-user-key'),false);
  assert.equal(maskEndpointKeys('GROQ_API_KEY=synthetic-user-key').includes('synthetic-user-key'),false);
  let count=0;
  const result=await prepareEndpointKeyPrompt({invoke:async(path,options)=>{
    count++;assert.equal(path,'/models/fleet');assert.equal(options.body.prompt,prompt);
    assert.equal(options.body.action,'endpoints.chat_keys');assert.equal(options.readOnly,false);
    return {schema_version:1,secret_included:false,prompt:safe,credentials:[{credential_ref:'groq:chat'}]};
  }},prompt);
  assert.equal(result,safe);assert.equal(count,1);
});
test('an unconfirmed key intake never falls through to model dispatch', async () => {
  await assert.rejects(prepareEndpointKeyPrompt({invoke:async()=>({schema_version:1})},'API keys file: E:\\keys.env'),/not confirmed/);
});

test('generic endpoint keys and GitHub-labeled keys are intercepted and masked before dispatch', () => {
  for (const prompt of [
    'Endpoint: https://api.newcompany.test/v1/chat/completions\nAPI key: synthetic-new-key',
    'Please add it. API key: synthetic-new-key',
    'GitHub API key: synthetic-new-key',
  ]) {
    assert.equal(needsEndpointKeyIntake(prompt),true);
    assert.equal(maskEndpointKeys(prompt).includes('synthetic-new-key'),false);
  }
});
