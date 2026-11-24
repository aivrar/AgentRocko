// Real inspector command qualification; no browser, render, or model process.
import { readFileSync } from "node:fs";
import { createTrackBeatInspector, createManualBeatInspector } from "../../../src/agent_rocko/ui/project-workspaces.js";
import { validateVMEProject } from "../../../src/agent_rocko/ui/vme-client.js";
class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = new Map(); this.attributes = new Map(); this._text = ""; this.value = ""; this.open = false; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this._text = ""; this.children = children; }
  setAttribute(key, value) { this.attributes.set(key, value); }
  addEventListener(type, callback) { this.listeners.set(type, callback); }
  dispatch(type) { this.listeners.get(type)?.(); }
}
globalThis.document = { createElement: tag => new Node(tag) };
const fixture = JSON.parse(readFileSync(process.argv[2], "utf8"));
const project = fixture.project, commands = [];
validateVMEProject(project);
function controls(panel) {
  const find = predicate => { const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean); return visit(panel.element); };
  return {
    set(label, value, event = "input") { const node = find(node => node.attributes.get("aria-label") === label); if (!node) throw Error(label); node.value = value; node.dispatch(event); },
    click(label) { const before = commands.length; find(node => node.tagName === "button" && node.textContent === label).dispatch("click"); if (commands.length !== before + 1) throw Error(panel.element.textContent); }
  };
}
const track = controls(createTrackBeatInspector({ project, state: {}, onPrepare: command => commands.push(command) }));
for (const clip of project.timeline.clips.filter(item => item.type === "audio")) {
  track.set(`Beat map for ${clip.id}`, fixture.beat_map_artifact_id);
  track.set(`Analysis receipt for ${clip.id}`, fixture.processing_receipt_artifact_id);
}
track.set("Track beat offset (s)", "0.05"); track.click("Prepare track events");
project.timeline = structuredClone(commands[0].timeline); validateVMEProject(project);
const clip = project.timeline.clips.find(item => item.type === "image");
const beat = controls(createManualBeatInspector({ project, clip, state: {}, onPrepare: command => commands.push(command) }));
beat.set("Beat source", "track:track-events-1", "change");
beat.set("Base value", "0.1"); beat.set("Beat amount", "0.4"); beat.set("Response intensity", "1.2");
beat.click("Prepare beat effect");
Object.assign(clip, structuredClone(commands[1].patch)); validateVMEProject(project);
process.stdout.write(JSON.stringify(commands));
