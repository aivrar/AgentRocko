import { readFileSync } from "node:fs";
import { createEffectAnimationInspector } from "../../../src/agent_rocko/ui/project-workspaces.js";
import { validateVMEProject } from "../../../src/agent_rocko/ui/vme-client.js";
class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = new Map(); this.attributes = new Map(); this._text = ""; this.value = ""; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this._text = ""; this.children = children; }
  setAttribute(key, value) { this.attributes.set(key, value); }
  addEventListener(type, callback) { this.listeners.set(type, callback); }
  dispatch(type) { this.listeners.get(type)?.(); }
}
globalThis.document = { createElement: tag => new Node(tag) };
const project = JSON.parse(readFileSync(process.argv[2], "utf8"));
validateVMEProject(project);
const clip = project.timeline.clips.find(item => item.type === "image");
const commands = [];
const panel = createEffectAnimationInspector({ clip, onPrepare: command => commands.push(command) });
const visit = node => node.tagName === "button" && node.textContent === "Prepare animation" ? node : node.children.map(visit).find(Boolean);
visit(panel.element).dispatch("click");
if (commands.length !== 1) throw Error(panel.element.textContent);
Object.assign(clip, structuredClone(commands[0].patch));
validateVMEProject(project);
process.stdout.write(JSON.stringify(commands[0]));
