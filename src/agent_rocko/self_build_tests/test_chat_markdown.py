import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


class ChatMarkdownTests(unittest.TestCase):
    def test_chat_markdown_behavior(self):
        ui = Path(__file__).resolve().parents[1] / 'ui'
        script = r'''
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
const ui = new URL(UI_URL);
class Node {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.attributes = {};
    this.className = ''; this.ownerDocument = document;
    this.classList = {add: name => { this.className += ' ' + name; }};
  }
  set textContent(value) { this.children = []; this.text = String(value); }
  get textContent() { return (this.text ?? '') + this.children.map(x => x.textContent).join(''); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.text = ''; this.children = items; }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  set innerHTML(value) { throw Error('HTML interpretation forbidden'); }
}
const document = {createElement: tag => new Node(tag)};
const element = (tag, cls = '', content) => {
  const result = document.createElement(tag); result.className = cls;
  if (content !== undefined) result.textContent = content;
  return result;
};
const moduleURL = new URL('chat-markdown.js', ui);
// On the original baseline execute the actual original conversationMessage;
// missing new modules must not turn the regression into an import error.
const renderChatMarkdown = existsSync(moduleURL)
  ? (await import(moduleURL.href)).renderChatMarkdown : undefined;
const actionsURL = new URL('chat-artifact-actions.js', ui);
const renderChatArtifactActions = existsSync(actionsURL)
  ? (await import(actionsURL.href)).renderChatArtifactActions : undefined;
const app = readFileSync(new URL('app.js', ui), 'utf8');
const start = app.indexOf('function conversationMessage(');
const end = app.indexOf('\nfunction conversationTurn(', start);
assert.ok(start >= 0 && end > start);
const conversationMessage = runInNewContext(
  app.slice(start, end) + '\nconversationMessage', {element, renderChatMarkdown, renderChatArtifactActions, decorateAvatar() {}});
const all = (root, tag) => [root, ...root.children.flatMap(x => all(x))].filter(x => !tag || x.tagName === tag);
const content = (role, text, streaming = false) => {
  const result = conversationMessage(role, text, 'metadata', streaming);
  return all(result).find(x => x.className.split(' ').includes('conversation-message-content'));
};
const formatted = content('assistant', 'Status **approved** with `x < 2`.\n\nNext paragraph.');
assert.equal(all(formatted, 'strong').length, 1, 'completed assistant bold must render');
assert.equal(all(formatted, 'strong')[0].textContent, 'approved');
assert.equal(all(formatted, 'code')[0].textContent, 'x < 2');
assert.equal(all(formatted, 'p').length, 2);
const raw = '**approved** `code` <script>alert(1)</script>\n- literal';
assert.equal(content('user', raw).textContent, raw);
assert.equal(all(content('user', raw), 'strong').length, 0);
const draft = content('assistant', raw, true);
assert.equal(draft.textContent, raw);
assert.equal(all(draft, 'strong').length, 0);
// Live draft updates remain literal; canonical completion constructs formatted content.
draft.textContent = '**done**';
assert.equal(draft.textContent, '**done**');
assert.equal(all(content('assistant', '**done**'), 'strong')[0].textContent, 'done');
const unsafe = '<script>alert(1)</script><img src=x onerror=alert(2)> [link](javascript:alert(3))';
const safe = content('assistant', unsafe);
assert.equal(safe.textContent, unsafe);
assert.ok(all(safe).every(x => ['div', 'p', 'span'].includes(x.tagName)));
const lists = content('assistant', '- one\n- **two**\n\n3. three\n5. five');
assert.equal(all(lists, 'ul').length, 1);
assert.equal(all(lists, 'ol')[0].attributes.start, '3');
assert.equal(all(lists, 'li').length, 4);
assert.equal(all(lists, 'li')[3].attributes.value, '5');
const codeText = '  const x = "<img>";\n\t**literal** `ticks`\n\n';
const code = content('assistant', '```js\n' + codeText + '```');
assert.equal(all(code, 'pre').length, 1);
assert.equal(all(code, 'code')[0].textContent, codeText);
assert.equal(all(code, 'strong').length, 0);
const headings = content('assistant', '# Heading 1\n\n#### **Heading 4**');
assert.equal(all(headings, 'h1').length, 1);
assert.equal(all(headings, 'h1')[0].textContent, 'Heading 1');
assert.equal(all(headings, 'h4').length, 1);
assert.equal(all(all(headings, 'h4')[0], 'strong')[0].textContent, 'Heading 4');
for (const malformed of ['**open', '`open', '```js\n  unfinished\n', '***triple***', '``double``', '##### unsupported']) {
  assert.equal(content('assistant', malformed).textContent, malformed);
}
assert.equal(all(content('assistant', '##### unsupported'), 'h5').length, 0);
for (const long of ['**x** '.repeat(20000), '- x\n'.repeat(10000), '`'.repeat(65536)]) {
  const rendered = content('assistant', long);
  assert.equal(rendered.textContent, long);
  assert.ok(all(rendered).length < 2600);
}
const many = content('assistant', '**x** '.repeat(5000));
assert.ok(all(many).length < 2600);
assert.ok(many.textContent.endsWith('**x** '), 'budget remainder must stay readable');
'''.replace('UI_URL', json.dumps(ui.as_uri() + '/'))
        result = subprocess.run(
            javascript_test_command() + ['--input-type=module'],
            input=script, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
