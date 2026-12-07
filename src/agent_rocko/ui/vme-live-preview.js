import { createVmeLivePlayer } from "./vme-live-player.js";
import { clipTiming } from "./vme-timeline-edits.js";

const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const number = (value, fallback) => typeof value === "number" && Number.isFinite(value) ? value : fallback;

// Translate the saved AR project into the donor player's read-only view. Media
// references remain immutable artifact identities, never donor filesystem paths.
export function liveTimelineView(project) {
  const source = project.timeline;
  const media = new Map(project.media_bin.map(item => [item.media_id, item]));
  const tracks = new Map(source.tracks.map(item => [item.track, item]));
  const audioSolo = source.tracks.some(item => item.type === "audio" && item.solo === true);
  const visualSolo = source.tracks.some(item => item.type !== "audio" && item.solo === true);
  const clips = source.clips.map(clip => {
    const timing = clipTiming(clip);
    const item = media.get(clip.media_id);
    const track = tracks.get(clip.track) ?? {};
    const audio = track.type === "audio";
    const hidden = clip.type !== "audio" && !audio && visualSolo && !track.solo;
    const muted = track.muted === true || (audioSolo ? !audio || !track.solo : hidden);
    if (clip.type !== "text" && !ARTIFACT_ID.test(item?.artifact_id ?? "")) {
      throw new TypeError("A preview clip is missing its media artifact. Reimport its source.");
    }
    return {
      ...clip, ref: item?.artifact_id, filename: item?.display_name ?? clip.text ?? clip.id,
      mediaType: clip.type, media_type: clip.type,
      startAt: timing.start, inTime: timing.inTime, outTime: timing.outTime ?? timing.inTime + timing.duration,
      duration: timing.duration, srcDuration: number(item?.duration, timing.outTime ?? timing.duration),
      volume: number(clip.volume, 1),
      volumeKeyframes: clip.volume_keyframes ?? clip.keyframes?.find(group => group.property === "volume")?.points ?? [],
      trackVolume: number(track.volume, number(clip.track_volume, 1)),
      trackMuted: "muted" in track || audioSolo || visualSolo ? muted : clip.track_muted === true,
      trackOpacity: hidden ? 0 : number(track.opacity, number(clip.track_opacity, 1)),
      blendMode: track.blend_mode ?? clip.blend_mode ?? "normal",
      trackEffects: track.effects ?? clip.track_effects ?? [],
      style: clip.text_style ?? clip.style ?? {},
      normalize: track.normalize ?? clip.normalize_audio ?? false,
      normalizeTarget: number(track.normalize_target, number(clip.normalize_target, -16)),
      quality: track.quality ?? clip.audio_quality ?? "neutral"
    };
  });
  const visual = clips.filter(clip => clip.type === "video" || clip.type === "image")
    .sort((a, b) => a.startAt - b.startAt || a.track - b.track || a.id.localeCompare(b.id));
  const pairs = [...(source.transitions ?? []), ...(source.transition_pairs ?? [])];
  const pairByEndpoints = new Map();
  for (const item of pairs) {
    if (!item || typeof item.from_clip_id !== "string" || typeof item.to_clip_id !== "string") continue;
    const key = `${item.from_clip_id}\0${item.to_clip_id}`;
    if (!pairByEndpoints.has(key)) pairByEndpoints.set(key, item);
  }
  const transitions = visual.slice(0, -1).map((clip, index) => {
    const pair = pairByEndpoints.get(`${clip.id}\0${visual[index + 1].id}`);
    return pair ? { ...pair } : { type: "cut", duration: 0 };
  });
  return {
    visual, transitions, audio: clips.filter(clip => clip.type === "audio"),
    text: clips.filter(clip => clip.type === "text"),
    duration: Math.max(0, ...clips.map(clip => clip.startAt + clip.duration)),
    background: source.background, intro: source.intro, outro: source.outro
  };
}

function node(tag, name, text = null) {
  const value = document.createElement(tag);
  if (name) value.dataset.vmePlayer = name;
  if (text !== null) value.textContent = text;
  return value;
}

export function mountLivePreview({ project, contract, artifactClient, position = 0, onPosition }) {
  const view = liveTimelineView(project);
  const root = node("div");
  root.className = "vme-live-preview";
  const frame = node("div", "previewFrame");
  frame.className = "vme-live-frame";
  frame.style.aspectRatio = `${project.output.width || 16} / ${project.output.height || 9}`;
  frame.style.setProperty("--vme-preview-ratio", String((project.output.width || 16) / (project.output.height || 9)));
  for (const [tag, name] of [
    ["div", "previewBackground"], ["video", "videoA"], ["video", "videoB"],
    ["img", "imagePreview"], ["img", "imagePreviewB"], ["div", "previewEffectOverlay"],
    ["div", "previewTextOverlay"], ["div", "previewOverlay"], ["div", "previewPlaceholder"]
  ]) {
    const child = node(tag, name);
    if (tag === "video") { child.preload = "metadata"; child.playsInline = true; child.className = "preview-video"; }
    if (tag === "img") { child.alt = "Timeline preview"; child.className = "preview-image"; }
    if (name === "previewPlaceholder") child.textContent = "Add media or text to preview the timeline.";
    frame.append(child);
  }
  const controls = node("div");
  controls.className = "vme-live-transport";
  for (const [name, label] of [["btnGoToStart", "Start"], ["btnPlay", "Play"], ["btnGoToEnd", "End"], ["btnLoop", "Loop"]]) {
    const control = node("button", name, label);
    control.type = "button"; control.className = "button secondary";
    control.setAttribute("aria-label", label);
    controls.append(control);
  }
  const scrubber = node("input", "scrubber");
  Object.assign(scrubber, { type: "range", min: "0", max: "1000", step: "1", value: "0" });
  scrubber.setAttribute("aria-label", "Live preview position");
  controls.append(scrubber, node("output", "timeDisplay"));
  const caption = node("div");
  caption.className = "vme-live-caption";
  caption.append(node("span", "previewName"), node("span", "previewMeta"));
  const notice = node("p");
  notice.className = "inline-notice";
  notice.hidden = true;
  notice.setAttribute("role", "status");
  root.append(frame, controls, caption, notice);
  let cursor = position;
  const timeline = {
    getPlaylistView: () => view.visual, getTransitions: () => view.transitions,
    getTextOverlays: () => view.text, getAudioOverlays: () => view.audio,
    getBackground: () => view.background, getIntroTransition: () => view.intro ?? { type: "cut" },
    getOutroTransition: () => view.outro ?? { type: "cut" }, getTotalDuration: () => view.duration,
    getPlayheadPosition: () => cursor, getPlayheadAbsT: () => cursor,
    setPlayheadPosition(value) { cursor = value; onPosition(value); },
    forcePlayheadPosition(value) { cursor = value; onPosition(value); }
  };
  const player = createVmeLivePlayer({ root, timeline,
    render: { getOutputDims: () => project.output, getFitMode: () => project.output.fit_mode ?? "auto" },
    api: {
      mediaUrl(ref) {
        if (!ARTIFACT_ID.test(ref)) throw new TypeError("Preview requires a saved media artifact.");
        return artifactClient.nativeContentPath(ref);
      },
      fmtTime: value => `${Math.floor(Math.max(0, value) / 60)}:${(Math.max(0, value) % 60).toFixed(1).padStart(4, "0")}`,
      toast(message) { notice.textContent = message; notice.hidden = false; }
    }
  });
  if (!player.setRenderContract(contract)) throw new TypeError("The live preview render contract is unavailable.");
  try {
    player.init();
    player.loadTimeline(view.visual, view.transitions);
    player.seekTo(position, false);
  } catch (error) { player.destroy(); throw error; }
  return { root, player };
}
