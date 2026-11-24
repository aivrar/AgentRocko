import assert from 'node:assert/strict';
import test from 'node:test';
import {renderChatMarkdown} from '../../src/agent_rocko/ui/chat-markdown.js';

class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.attributes = {};
    this.ownerDocument = document;
    this.classList = {add() {}};
  }
  set textContent(value) { this.children = []; this.text = String(value); }
  get textContent() { return (this.text ?? '') + this.children.map(x => x.textContent).join(''); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.text = ''; this.children = items; }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  set innerHTML(value) { throw new Error('HTML must never be interpreted'); }
}
const document = {createElement: tag => new Node(tag)};
const all = (root, tag) => [root, ...root.children.flatMap(x => all(x))].filter(x => !tag || x.tagName === tag);
const render = text => { const root = new Node('div'); renderChatMarkdown(root, text); return root; };

test('research citations are usable without auto-navigation or opener/referrer access', () => {
  const url = 'https://docs.python.org/3/library/tomllib.html#tomllib.load';
  const root = render(`- [\`tomllib.load(fp)\`](${url}) reads a binary file.\n- [Source](http://example.com/?a=1&b=2)`);
  const links = all(root, 'a');
  assert.equal(links.length, 2);
  assert.equal(links[0].attributes.href, url);
  assert.equal(links[0].textContent, 'tomllib.load(fp)');
  assert.equal(all(links[0], 'code').length, 1);
  for (const link of links) {
    assert.equal(link.attributes.target, '_blank');
    assert.equal(link.attributes.rel, 'noopener noreferrer');
    assert.equal(link.attributes.referrerpolicy, 'no-referrer');
    assert.match(link.attributes.title, /^https?:\/\//);
    assert.ok(link.attributes['aria-label'].includes(link.attributes.href));
  }
});

test('unsafe or ambiguous destinations and Markdown images stay inert', () => {
  for (const destination of ['javascript:alert(1)', 'data:text/html,x', 'file:///secret',
    '//example.com/path', '/models/delete', 'https://user:pass@example.com',
    'https://example.com/\\evil', 'https://example.com/\u0000x', 'https://example.com/\tx',
    'https:///example.com', 'https://example.com/<img>', 'https://[invalid']) {
    const text = `[Source](${destination})`;
    const result = render(text);
    assert.equal(all(result, 'a').length, 0, destination);
    assert.equal(result.textContent, text);
  }
  assert.equal(all(render('![tracking](https://example.com/pixel.png)'), 'a').length, 0);
});

test('HTML and markup in labels are text; code and incomplete citations stay literal', () => {
  const root = render('[<img src=x onerror=alert>](https://example.com)');
  assert.equal(all(root, 'img').length, 0);
  assert.equal(all(root, 'a')[0].textContent, '<img src=x onerror=alert>');
  for (const text of ['`[Source](https://example.com)`', '```\n[Source](https://example.com)\n```',
    '[Source](https://example.com', '[outer [inner]](https://example.com)']) {
    assert.equal(all(render(text), 'a').length, 0, text);
  }
});

test('citation parsing shares the existing bounded node budget and literal fallback', () => {
  const text = '[x](https://example.com) '.repeat(900);
  const result = render(text);
  assert.ok(all(result, 'a').length > 0);
  assert.ok(all(result).length < 2600);
  assert.ok(result.textContent.endsWith('[x](https://example.com) '));
  const large = text.repeat(4);
  const literal = render(large);
  assert.equal(literal.textContent, large);
  assert.equal(all(literal, 'a').length, 0);
});
