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

const rows = table => all(table, 'tr').map(tr => all(tr).filter(x => x.tagName === 'th' || x.tagName === 'td').map(x => x.textContent));

test('pipe tables render as an inert scrollable wrapper with header and body cells', () => {
  const root = render('| Name | Score |\n|:--|--:|\n| **Ann** | 3 |\n| \`b|c\` \\\\| d | 4 |\nAfter');
  assert.deepEqual(root.children.map(n => n.tagName), ['div', 'p']);
  const wrapper = root.children[0];
  assert.equal(wrapper.className, 'chat-markdown-table');
  assert.deepEqual(wrapper.children.map(n => n.tagName), ['table']);
  assert.deepEqual(wrapper.children[0].children.map(n => n.tagName), ['thead', 'tbody']);
  assert.deepEqual(wrapper.children[0].children[0].children[0].children.map(n => n.tagName), ['th', 'th']);
  assert.equal(all(wrapper, 'td').length, 4);
  assert.deepEqual(rows(wrapper)[0], ['Name', 'Score']);
  assert.equal(all(wrapper, 'strong')[0].textContent, 'Ann');
  assert.equal(root.children[1].textContent, 'After');
  for (const cell of all(wrapper)) assert.equal(cell.attributes.style, undefined);
});

test('HTML in table cells stays text and ragged rows are padded or trimmed', () => {
  const root = render('| a | b |\n|---|---|\n| <b>x</b> | <img src=x onerror=alert(1)> |\n| only |\n| 1 | 2 | 3 |');
  assert.equal(all(root, 'b').length, 0);
  assert.equal(all(root, 'img').length, 0);
  assert.deepEqual(rows(root), [['a', 'b'], ['<b>x</b>', '<img src=x onerror=alert(1)>'], ['only', ''], ['1', '2']]);
});

test('a table directly after a paragraph starts cleanly and ordinary pipes stay paragraphs', () => {
  const root = render('Intro line\n| a | b |\n|---|---|\n| 1 | 2 |\nTrailing');
  assert.deepEqual(root.children.map(n => n.tagName), ['p', 'div', 'p']);
  assert.equal(root.children[0].textContent, 'Intro line');
  for (const text of ['a | b\nplain text', '| a | b |\n| 1 | 2 |', 'x | y\n---', '| a | b |\n|---|']) {
    const plain = render(text);
    assert.equal(all(plain, 'table').length, 0, text);
    assert.equal(plain.textContent, text);
  }
});

test('tables over the row or column cap fall back to literal text', () => {
  const wide = (n, text) => Array.from({length: n}, () => text).join('|');
  const columns = `|${wide(13, ' h ')}|\n|${wide(13, '---')}|\n|${wide(13, ' 1 ')}|`;
  const tooWide = render(columns);
  assert.equal(all(tooWide, 'table').length, 0);
  assert.equal(tooWide.textContent, columns);
  const allowed = render(columns.replaceAll('|' + wide(13, ' h ') + '|', '|' + wide(12, ' h ') + '|').split('\n').map((l, i) => '|' + wide(12, i === 1 ? '---' : ' 1 ') + '|').join('\n'));
  assert.equal(all(allowed, 'table').length, 1);
  const body = Array.from({length: 101}, (_, i) => `| ${i} | x |`).join('\n');
  const tooTall = render(`| n | v |\n|---|---|\n${body}`);
  assert.equal(all(tooTall, 'table').length, 0);
  assert.equal(tooTall.textContent, `| n | v |\n|---|---|\n${body}`);
  const exact = render(`| n | v |\n|---|---|\n${body.split('\n').slice(0, 100).join('\n')}`);
  assert.equal(all(exact, 'td').length, 200);
});

test('single-asterisk italics do not collide with bold, bullets or spaced math', () => {
  const mixed = render('**bold** and *soft* then 2 * 3 * 4 and 2*3*4');
  assert.deepEqual(all(mixed, 'strong').map(n => n.textContent), ['bold']);
  assert.deepEqual(all(mixed, 'em').map(n => n.textContent), ['soft']);
  assert.equal(mixed.textContent, 'bold and soft then 2 * 3 * 4 and 2*3*4');
  assert.equal(all(render('**only bold**'), 'em').length, 0);
  assert.equal(all(render('* one\n* two *x*'), 'ul').length, 1);
  assert.equal(all(render('* one\n* two *x*'), 'em')[0].textContent, 'x');
  assert.equal(all(render('2 * 3 * 4'), 'em').length, 0);
  assert.equal(all(render('a *unclosed and **bold** b'), 'em').length, 0);
  assert.equal(all(render('| *h* |\n|---|\n| *c* |'), 'em').length, 2);
});

test('table cells and italics share the bounded inline node budget', () => {
  const cells = Array.from({length: 100}, () => '| *a* | **b** |').join('\n');
  const result = render(`| h | h |\n|---|---|\n${cells}`);
  assert.ok(all(result, 'em').length + all(result, 'strong').length <= 512);
  assert.ok(result.textContent.includes('b'));
});
