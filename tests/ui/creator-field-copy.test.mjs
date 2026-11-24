import assert from 'node:assert/strict';
import test from 'node:test';
import {speechFieldCopy,speechFieldState,omniFieldEnabled,guidanceInterval} from '../../src/agent_rocko/ui/creator-field-copy.js';

test('speech defaults are display hints and dependencies match the donor pipeline',()=>{
  const source={type:'number',default:null};
  const bark=speechFieldCopy('temperature','bark',source,{effective_parameter_defaults:{temperature:0.7}});
  assert.equal(bark.display_default,0.7);assert.equal(bark.default,null);
  assert.equal(source.label,undefined);
  assert.equal(speechFieldState('speed','kokoro',{skip_post_process:true}).enabled,false);
  assert.equal(speechFieldState('whisper_model','kokoro',{verify_whisper:false}).enabled,false);
  assert.equal(speechFieldState('srt_words_per_line','kokoro',{generate_srt:true}).enabled,true);
  assert.equal(speechFieldState('language','bark',{verify_whisper:false}).visible,false);
  assert.equal(speechFieldState('language','bark',{verify_whisper:true}).visible,true);
  assert.equal(speechFieldState('language','xtts',{}).visible,true);
  assert.equal(speechFieldState('mode','bark',{}).visible,false);
  assert.deepEqual(speechFieldCopy('mode','xtts',{type:'string'},{}).values,['cloned','builtin']);
  assert.match(speechFieldCopy('pitch','edge',source,{}).label,/Hz/);
});

test('Omni dependency controls preserve engine defaults and build a typed guidance interval',()=>{
  assert.equal(omniFieldEnabled('lm_temperature','ace_step',{thinking:'false'},'generate'),false);
  assert.equal(omniFieldEnabled('lm_temperature','ace_step',{thinking:'false'},'create_sample'),true);
  assert.equal(omniFieldEnabled('dcw_scaler','ace_step',{},'generate'),true,'unknown default is not guessed off');
  assert.equal(omniFieldEnabled('dcw_scaler','ace_step',{dcw_enabled:false},'generate'),false);
  assert.equal(omniFieldEnabled('normalization_db','audio_lab',{enable_normalization:false},'generate'),false);
  assert.deepEqual(guidanceInterval(['0.2','0.8']),[0.2,0.8]);
  assert.deepEqual(guidanceInterval(['','']),[]);
  assert.throws(()=>guidanceInterval(['','1']),/Guidance/);
  assert.throws(()=>guidanceInterval([0.8,0.2]),/Guidance/);
});

test('native speech languages remain available without Whisper verification',()=>{
  const contract={field_overrides:{language:{values:['en','zh']}}};
  for(const model of ['breeze','tada','tada3b','qwen3tts_custom_small']){
    assert.equal(speechFieldState('language',model,{verify_whisper:false},contract).visible,true,model);
    const field=speechFieldCopy('language',model,{type:'string'},contract);
    assert.match(field.label,/Speech language/);
    assert.doesNotMatch(field.description,/Leave blank for English/);
  }
  assert.equal(speechFieldState('language','bark',{verify_whisper:false},{}).visible,false);
});

test('TADA zero means greedy text; the unavailable repetition control is disabled',()=>{
  for(const model of ['tada','tada3b']){
    assert.equal(speechFieldState('repetition_penalty',model,{temperature:0}).enabled,false);
    for(const temperature of [undefined,null,'',0.6]){
      assert.equal(speechFieldState('repetition_penalty',model,{temperature}).enabled,true);
    }
    assert.match(speechFieldCopy('temperature',model,{},{}).description,/greedy text/);
  }
  assert.equal(speechFieldState('repetition_penalty','qwen3tts_custom_small',{temperature:0}).enabled,true);
});

test('registry declarations override legacy engine-only whitelists',()=>{
  for(const [model,field,contract] of [
    ['qwen3tts_design','voice_description',{required_fields:['voice_description']}],
    ['tada','reference_text',{required_fields:['reference_text']}],
    ['qwen3tts_base_small','reference_text',{field_overrides:{reference_text:{label:'Reference transcript'}}}],
    ['qwen3tts_custom','voice_description',{field_overrides:{voice_description:{label:'Style instruction'}}}],
  ]) assert.equal(speechFieldState(field,model,{},contract).visible,true,`${model}.${field}`);
  assert.equal(speechFieldState('voice_description','bark',{},{}).visible,false);
});
