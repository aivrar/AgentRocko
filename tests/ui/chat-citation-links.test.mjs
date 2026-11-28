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

test('ATX headings interrupt paragraphs and lists without blank lines', () => {
  const root = render("Earlier paragraph.\n## Who I am\nI'm Rocko, ready to help.\n- First\n- Second\n### Next steps\n1. Start\n#### **Details** ####\nDetails here.\n# End");
  assert.deepEqual(root.children.map(node => [node.tagName, node.textContent]), [
    ['p', 'Earlier paragraph.'], ['h2', 'Who I am'], ['p', "I'm Rocko, ready to help."],
    ['ul', 'FirstSecond'], ['h3', 'Next steps'], ['ol', 'Start'], ['h4', 'Details'],
    ['p', 'Details here.'], ['h1', 'End']
  ]);
  assert.equal(all(root, 'strong')[0].textContent, 'Details');
});

test('heading markers inside fences, inline code or a sentence stay literal', () => {
  const root = render('A note with ## mid-line and `# inline`.\n```text\n## Fenced\n```\n~~~~\n### Still fenced\n~~~\n# Also fenced\n~~~~\n##NoSpace\n##### Fifth level\n    ## Indented');
  assert.deepEqual(root.children.map(node => node.tagName), ['p', 'pre', 'pre', 'p']);
  assert.equal(root.children[0].textContent, 'A note with ## mid-line and # inline.');
  assert.equal(root.children[1].textContent, '## Fenced\n');
  assert.equal(root.children[2].textContent, '### Still fenced\n~~~\n# Also fenced\n');
  assert.equal(root.children[3].textContent, '##NoSpace\n##### Fifth level\n    ## Indented');
});

test('a list item keeps its opening and continuation fences and indented comments out of headings', () => {
  const root = render('- ```sh\n  # comment\n  ## Also code\n  ```\n- Next item\n\n  ~~~sh\n  # Another comment\n  ~~~\nFollowing paragraph\n  # Indented comment\n## Real heading');
  assert.deepEqual(root.children.map(node => node.tagName), ['ul', 'p', 'h2']);
  assert.equal(all(root, 'li').length, 2);
  assert.deepEqual(all(root, 'code').map(node => node.textContent), ['# comment\n## Also code\n', '# Another comment\n']);
  assert.equal(root.children[1].textContent, 'Following paragraph\n  # Indented comment');
  assert.equal(root.children[2].textContent, 'Real heading');
});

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
