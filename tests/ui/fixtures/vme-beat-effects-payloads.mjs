import { readFileSync } from "node:fs";
import { createManualBeatInspector, createKeyColorInspector } from "../../../src/agent_rocko/ui/project-workspaces.js";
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
const commands = [];
const keyColor = process.argv[3] === "key_color";
for (const clip of project.timeline.clips.filter(item => (keyColor ? ["visual"] : ["visual", "title"]).includes(item.id))) {
  const panel = (keyColor ? createKeyColorInspector : createManualBeatInspector)({ clip, project, state: {}, onPrepare: command => commands.push(command) });
  const find = predicate => {
    const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean);
    const result = visit(panel.element); if (!result) throw Error(panel.element.textContent); return result;
  };
  const field = label => find(node => node.attributes.get("aria-label") === label);
  const selector = keyColor ? "Key mode" : "Beat effect";
  for (const property of field(selector).children.map(option => option.value)) {
    field(selector).value = property; field(selector).dispatch("change");
    if (!keyColor && property.endsWith(".strength") && field("Combine").children.some(option => option.value === "add")) {
      field("Combine").value = "add"; field("Combine").dispatch("change");
    }
    const count = commands.length;
    find(node => node.tagName === "button" && node.textContent === (keyColor ? "Prepare color key" : "Prepare beat effect")).dispatch("click");
    if (commands.length !== count + 1) throw Error(panel.element.textContent);
    const edited = structuredClone(project);
    Object.assign(edited.timeline.clips.find(item => item.id === clip.id), commands.at(-1).patch);
    validateVMEProject(edited);
  }
}
process.stdout.write(JSON.stringify(commands));
