"use strict";

// UI copy does not alter the synthesis contract, defaults, or stored requests.
const SPEECH = {
  text:["Text to speak","What the voice will say. Long text is split into chunks automatically."],
  voice:["Voice","Choose a built-in voice or a saved reference voice."],
  language:["Verification language","Language Whisper uses when checking the result. Leave blank for English."],
  mode:["Voice source","Clone a saved reference clip, or use a built-in XTTS speaker."],
  reference_text:["Reference transcript","Enter the words spoken in the reference recording. Required when the selected engine needs a transcript."],
  reference_audio_name:["Reference file name","Original name of the reference recording."],
  reference_artifact_ids:["Speaker reference clips","One Media audio reference per speaker, in speaker order."],
  voice_description:["Voice description","Describe the speaker's voice, pace and recording style."],
  speaker_idx:["Speaker number","Index in this engine's speaker table. The valid speakers depend on the model."],
  speed:["Speaking speed","1 is normal; larger values are faster. Applied after generation, so Skip clean-up turns this off."],
  temperature:["Variation (temperature)","Higher values increase sampling variation; lower values are steadier."],
  waveform_temperature:["Audio texture variation","Bark's sampling temperature for fine audio detail."],
  top_p:["Sampling range (top-p)","Restrict sampling to the most probable choices. Lower values narrow the range."],
  top_k:["Sampling choices (top-k)","How many likely next choices the model considers."],
  repetition_penalty:["Repetition guard","Discourage repeated sounds or words. Excessive values can reduce quality."],
  seed:["Random seed","Reuse a seed for more repeatable sampling. Results can differ between engines and versions."],
  exaggeration:["Emotion intensity","Chatterbox's delivery intensity. Higher values request more expressive speech."],
  cfg_weight:["Guidance weight","Chatterbox's model guidance setting. Leave blank for the tuned engine default."],
  cfg_scale:["Guidance strength","How strongly the model follows its conditioning. The useful range depends on the engine."],
  cfg_alpha:["Guidance strength (Voxtral)","Voxtral's native guidance setting. Leave blank for the tuned engine default."],
  nfe_step:["Refinement steps","More refinement steps take longer; the model's tuned default is a good starting point."],
  pitch:["Pitch offset (Hz)","Edge voices: raise or lower pitch in hertz."],
  volume:["Volume offset (%)","Edge voices: raise or lower the requested volume."],
  skip_post_process:["Skip clean-up","Keep raw output, bypassing speed adjustment, echo reduction, trimming and loudness processing."],
  de_reverb:["Room echo reduction","Strength of room echo reduction after generation."],
  de_ess:["Soften harsh S sounds","Reduce harsh sibilants after generation."],
  trim_db:["Silence threshold (dB)","Audio quieter than this is treated as silence when trimming the edges."],
  min_silence_ms:["Minimum silence (ms)","Only trim quiet stretches at least this long."],
  front_protect_ms:["Keep before speech (ms)","Silence retained before the first word."],
  end_protect_ms:["Keep after speech (ms)","Silence retained after the last word."],
  front_pad_sec:["Lead-in silence (seconds)","Silence added before the final audio."],
  padding_sec:["Output padding (seconds)","Extra silence applied by the engine's finishing profile."],
  inter_pause_sec:["Pause between chunks (seconds)","Gap between joined speech chunks."],
  crossfade_sec:["Blend quiet chunk edges (seconds)","Keeps your pauses and overlaps only quiet padding, up to 0.25 seconds. Set 0 to turn blending off."],
  lufs:["Loudness target (LUFS)","Target integrated loudness after generation. Less-negative numbers are louder."],
  clipping:["Peak limit","Maximum amplitude used in finishing. Values below 1 leave headroom."],
  verify_whisper:["Check speech against text","Transcribe the result with Whisper and compare it with your text."],
  tolerance:["Required match (%)","Minimum transcription match when speech checking is on."],
  whisper_model:["Speech checker size","Larger Whisper models use more resources and take longer."],
  auto_retry:["Retry attempts","Maximum retries for a failed speech chunk."],
  generate_srt:["Make subtitles (SRT)","Create a timed subtitle file alongside the speech."],
  srt_size:["Subtitle timing model","Whisper model used to time subtitles. Larger models use more resources."],
  srt_words_per_line:["Words per subtitle line","Maximum words in each subtitle line."],
  output_format:["File format","WAV and FLAC are lossless. MP3, M4A and OGG are compressed formats for sharing."],
  project_name:["Save into project","Optional managed project folder name."],
  output_stem:["Output file name","Base file name without an extension. Requires a project name."],
  device:["Processor","Optional engine device. Leave blank for automatic placement, or select a running worker in Runtime."],
  worker_id:["Worker (optional)","Target one running speech worker. Normally selected automatically."]
};
const ENGINE_ONLY = {mode:["xtts"],speaker_idx:["csm","speecht5"],voice_description:["higgs","parler"],
  reference_text:["f5","fish","csm","higgs","outetts","voxcpm2"]};
const FINISHING = new Set(["speed","de_reverb","de_ess","trim_db","min_silence_ms","front_protect_ms","end_protect_ms","front_pad_sec","padding_sec","inter_pause_sec","crossfade_sec","lufs","clipping"]);

export function speechUsesLanguage(model, modelContract) {
  return model === "xtts" || modelContract?.model_parameter_names?.includes("language") === true ||
    Array.isArray(modelContract?.field_overrides?.language?.values);
}

export function speechFieldState(field, model, values, modelContract) {
  const tadaGreedy = ["tada","tada3b"].includes(model) && values.temperature !== undefined &&
    values.temperature !== null && values.temperature !== "" && Number(values.temperature) === 0;
  const declared = modelContract?.required_fields?.includes(field) ||
    modelContract?.model_parameter_names?.includes(field) || Object.hasOwn(modelContract?.field_overrides || {},field);
  const visible = (declared || !ENGINE_ONLY[field] || ENGINE_ONLY[field].includes(model)) &&
    (field !== "language" || speechUsesLanguage(model,modelContract) || values.verify_whisper === true);
  const enabled = !(["tolerance","whisper_model"].includes(field) && !values.verify_whisper) &&
    !(["srt_size","srt_words_per_line"].includes(field) && !values.generate_srt) &&
    !(FINISHING.has(field) && values.skip_post_process) &&
    !(field === "repetition_penalty" && tadaGreedy);
  return {visible,enabled};
}

export function speechFieldCopy(field, model, contract, modelContract) {
  const [label,description] = SPEECH[field] || [contract.label,""];
  const value = modelContract?.effective_parameter_defaults?.[field] ?? modelContract?.audio_profile_defaults?.[field] ?? contract.default;
  const nativeLanguage = field === "language" && speechUsesLanguage(model,modelContract);
  const tada = ["tada","tada3b"].includes(model);
  return {...contract, label:nativeLanguage ? (model === "xtts" ? "Text language" : "Speech language") : contract.label || label,
    description:nativeLanguage ? "Language of the text the model will speak." :
      tada && field === "temperature" ? "At 0, greedy text decoding is used; the audio still uses noise. The repetition guard applies only above 0." :
      tada && field === "repetition_penalty" ? "Discourage repeated words. TADA uses this only when variation is above 0." : description,
    ...(value !== undefined && value !== null && typeof value !== "object" ? {display_default:value} : {}),
    ...(field === "mode" ? {values:["cloned","builtin"],value_labels:{cloned:"Clone a reference voice",builtin:"Use a built-in speaker"}} : {}),
    ...(["output_format","srt_size","whisper_model"].includes(field) ? {value_labels:Object.fromEntries((contract.values||contract.formats||[]).map(value=>[value,field==="output_format"?value.toUpperCase():value[0].toUpperCase()+value.slice(1)]))} : {})};
}

export function labelCreatorFields(root) {
  const attribute=(node,name)=>node.getAttribute?.(name) || node.attributes?.get?.(name) || node.attributes?.[name];
  function visit(node, field = null) {
    const children = [...node.children];
    if (node.className?.split(" ").includes("creator-field")) {
      field={caption:children.find(item=>item.className==="creator-field-label"),description:children.find(item=>item.className==="creator-field-help")};
    }
    if (["INPUT","SELECT","TEXTAREA"].includes(node.tagName?.toUpperCase()) && field?.caption?.id) {
      if (!attribute(node,"aria-label") && !attribute(node,"aria-labelledby")) node.setAttribute("aria-labelledby",field.caption.id);
      if (field.description?.id && !attribute(node,"aria-describedby")) node.setAttribute("aria-describedby",field.description.id);
    }
    for (const child of children) visit(child,field);
  }
  visit(root);
}

export const OMNI_MODE_LABELS = {
  generate:"Create music or sound",simple:"Quick song from an idea",generate_ranked:"Make variations and rank them",
  audio_to_audio:"Restyle audio",cover:"Make a cover version",repaint:"Redo a section",inpaint:"Fill a section",
  extend:"Extend a track",edit:"Change lyrics or remix",vocal_to_bgm:"Add backing music to vocals",
  extract:"Extract a part (Base variants)",lego:"Add a part (Base variants)",complete:"Complete parts (Base variants)",
  create_sample:"Plan a song",format_sample:"Refine a song plan",analyze_audio:"Analyze audio",understand:"Analyze audio codes (expert)",
  lyric2vocal:"Lyrics to vocals — weights unavailable",text2samples:"Text to samples — weights unavailable",
  clap_score:"Compare audio with text",vae_encode:"Encode audio to latent",vae_decode:"Decode latent to audio",
  unconditional:"Create sound without a prompt",chat:"Chat about text or media",speech:"Create speech",caption:"Describe an image"
};
const OMNI_LABELS = {
  prompt:"Describe the music or sound",negative_prompt:"Avoid",lyrics:"Lyrics",query:"Your idea",instrumental:"Instrumental only",
  duration_s:"Length (seconds)",seed:"Random seed",batch_size:"Variations",steps:"Refinement steps",cfg_scale:"Prompt strength",
  text:"Text or message",timesteps:"Custom timesteps (expert)",voice:"Voice",speed:"Speaking speed",temperature:"Variation (temperature)",top_p:"Sampling range (top-p)",max_new_tokens:"Maximum reply (tokens)",
  audio_artifact_id:"Audio clip from Media",image_artifact_id:"Image from Media",init_audio_artifact_id:"Source audio from Media",
  reference_audio_artifact_id:"Style reference from Media",latent_artifact_id:"Latent file from Media",sample_rate:"Sample rate (Hz)",
  init_sample_rate:"Source sample rate (Hz)",reference_sample_rate:"Reference sample rate (Hz)",init_noise_level:"How much to change",
  edit_mode:"What to change",source_prompt:"Original description",source_lyrics:"Original lyrics",extend_mode:"Where to add music",
  extend_duration_s:"Added length (seconds)",mask_start_s:"Section start (seconds)",mask_end_s:"Section end (seconds)",
  track_name:"Part to extract or add",track_names:"Parts to complete",audio_codes:"Audio codes (expert)",shape:"Latent dimensions (expert)",
  bpm:"Tempo (BPM)",keyscale:"Musical key",timesignature:"Time signature",vocal_language:"Vocal language code",
  fade_in_s:"Fade in (seconds)",fade_out_s:"Fade out (seconds)",enable_normalization:"Normalize loudness",normalization_db:"Peak target (dB)",
  guidance_interval:"Guidance interval",scheduler:"Solver",shift:"Timestep shift",infer_method:"Inference method",use_adg:"Adaptive guidance (ADG)",
  dcw_enabled:"Wavelet conditioning (DCW)",dcw_mode:"Wavelet conditioning mode",dcw_wavelet:"Wavelet family",dcw_scaler:"Low-frequency strength",
  dcw_high_scaler:"High-frequency strength",thinking:"Language model planning",use_cot_caption:"Plan the description",use_cot_metas:"Plan music metadata",
  use_cot_language:"Plan the language",use_cot_lyrics:"Plan the lyrics",lm_temperature:"Planning variation",lm_cfg_scale:"Planning guidance",
  lm_top_k:"Planning choices (top-k)",lm_top_p:"Planning sampling range (top-p)",use_constrained_decoding:"Constrain planning output",
  audio_cover_strength:"Source audio influence",cover_noise_strength:"Cover noise strength",velocity_norm_threshold:"Velocity norm threshold",
  velocity_ema_factor:"Velocity smoothing",overlapped_decode:"Overlapped audio decoding",sampler:"Audio sampler",sampler_type:"Audio sampler",
  sigma_min:"Minimum noise level",sigma_max:"Maximum noise level",rho:"Noise schedule curve",eta:"Sampler noise amount",
  model_params:"Extra model settings",n:"Candidates",candidate_seeds:"Candidate seeds",score_worker_id:"Audio scoring worker"
};
const OPTION_LABELS = {ode:"ODE (deterministic solver)",sde:"SDE (adds sampling noise)",euler:"Euler",heun:"Heun",dpmpp:"DPM++",
  only_lyrics:"Only the lyrics",remix:"Remix the music",prepend:"Before the start",append:"After the end",low:"Low frequencies",
  high:"High frequencies",double:"Low and high frequencies",pix:"pix (upstream mode)",haar:"Haar",db2:"Daubechies 2",db4:"Daubechies 4",
  sym4:"Symlet 4",sym8:"Symlet 8",coif2:"Coiflet 2",wav:"WAV audio"};
export const omniOptionLabel = value => OPTION_LABELS[value] || String(value).replaceAll("_"," ");
export const omniFieldLabel = name => OMNI_LABELS[name];
export function omniFieldEnabled(name,engine,values,mode) {
  const off = value => value === false || value === "false";
  if (name === "normalization_db" && off(values.enable_normalization)) return false;
  if (name === "reference_sample_rate" && !values.reference_audio_artifact_id) return false;
  if (engine !== "ace_step") return true;
  if ((name.startsWith("use_cot_") || name.startsWith("lm_") || name === "use_constrained_decoding") &&
      !["create_sample","format_sample","understand"].includes(mode) && off(values.thinking)) return false;
  if (name.startsWith("dcw_") && name !== "dcw_enabled" && off(values.dcw_enabled)) return false;
  if (["audio_cover_strength","cover_noise_strength"].includes(name) && !values.init_audio_artifact_id && !values.reference_audio_artifact_id) return false;
  return true;
}
export function guidanceInterval(raw) {
  if (!Array.isArray(raw)) {try {raw=JSON.parse(raw);} catch {throw new Error("Enter both guidance interval endpoints, or leave both blank.");}}
  if (raw.length === 0 || raw.every(value=>value === "" || value == null)) return [];
  if (raw.length !== 2 || raw.some(value=>value === "" || value == null || !Number.isFinite(Number(value)) || Number(value)<0 || Number(value)>1) || Number(raw[0])>Number(raw[1])) {
    throw new Error("Guidance start and end must be between 0 and 1, with start no later than end.");
  }
  return raw.map(Number);
}
