"""Exact, bounded navigation of long public pages without widening research grants."""
import hashlib
import json

import pytest

from agent_rocko.web_page_reader import WebPageReader
from agent_rocko.web_research import PageText
from .test_web_page_reader import Pages, URL
from .test_web_search import _admitted


def reader(tmp_path, html):
    _, _, context, _ = _admitted(tmp_path)
    class Source(Pages):
        def extract_html(self, context, **kwargs):
            return {'url': URL, 'title': 'Manual', 'html': html}
    return WebPageReader(Source(occupied=1)), context


def test_late_major_section_is_reachable_without_walking_the_manual(tmp_path):
    html = '<main><h1>Manual</h1>' + ''.join(
        f'<h3>Detail {i}</h3><p>{"Reference text. " * 50}</p>' for i in range(190))
    html += '<h2>Programming guidelines</h2><p>Keep process entry safe.</p></main>'
    read, context = reader(tmp_path, html)
    first = read(context, {'url': URL})
    index = first['section_index']
    heading = next(h for h in index['headings'] if h['title'] == 'Programming guidelines')
    assert heading['start_char'] > 100000 and index['truncated']
    next_page = read(context, {'url': URL, 'start_char': heading['start_char']})
    assert next_page['text'].startswith('Programming guidelines Keep process entry safe.')
    assert next_page['source_text_sha256'] == first['source_text_sha256']
    assert 'section_index' not in next_page and first['untrusted_external_content']


@pytest.mark.parametrize('article', [False, True])
def test_offsets_match_canonical_text_with_duplicates_hidden_and_inline_markup(tmp_path, article):
    body = '<h2> Same <em>café</em><template><h2>hidden</h2></template> &amp; tea </h2><p>雪\ttext</p>'
    body += '<script><h2>fake</h2></script><template><h2>hidden</h2></template>'
    body += '<h2>Same <em>café</em> &amp; tea</h2><p>tail</p><h3>unfinished'
    html = '<h1>Outside</h1>' + ('<main>' + body + '</main>' if article else body)
    read, context = reader(tmp_path, html)
    page = read(context, {'url': URL})
    canonical = PageText(); canonical.feed(html)
    text = canonical.text(article=True)
    assert page['source_text_sha256'] == hashlib.sha256(text.encode()).hexdigest()
    headings = page['section_index']['headings']
    same = [h for h in headings if h['title'] == 'Same café & tea']
    assert len(same) == 2 and same[0]['start_char'] != same[1]['start_char']
    for heading in headings:
        assert text[heading['start_char']:].startswith(heading['title'])
    assert not any(h['title'] in {'fake', 'hidden', 'unfinished'} for h in headings)
    assert any(h['title'] == 'Outside' for h in headings) is (not article)
    assert page['section_index']['truncated']


def test_index_shares_existing_byte_budget_and_pages_still_reassemble(tmp_path):
    html = '<main>' + ''.join(f'<h2>{i} ' + '雪\x01' * 150 + '</h2><p>' + 'é' * 800 + '</p>' for i in range(12)) + '</main>'
    read, context = reader(tmp_path, html)
    canonical = PageText(); canonical.feed(html)
    chunks, offset, digests = [], 0, set()
    while True:
        page = read(context, {'url': URL, 'start_char': offset})
        metadata = json.dumps({'section_index': page['section_index']}, sort_keys=True, separators=(',', ':')).encode() if offset == 0 else b''
        assert len(metadata) <= 2048
        assert len(metadata) + len(page['text'].encode()) <= 8000
        assert len(json.dumps(page).encode()) < 64 * 1024
        assert page['text_sha256'] == hashlib.sha256(page['text'].encode()).hexdigest()
        if offset == 0:
            assert len(page['section_index']['headings']) <= 32
            assert any(h.get('title_truncated') for h in page['section_index']['headings'])
        chunks.append(page['text']); digests.add(page['source_text_sha256'])
        offset = page['next_start_char']
        if offset is None:
            break
    assert ''.join(chunks) == canonical.text(article=True)
    assert digests == {hashlib.sha256(''.join(chunks).encode()).hexdigest()}


def test_no_heading_preserves_existing_result_body(tmp_path):
    read, context = reader(tmp_path, '<main><p>' + 'a' * 10000 + '</p></main>')
    page = read(context, {'url': URL})
    assert 'section_index' not in page
    assert page['text'] == 'a' * 8000 and page['next_start_char'] == 8000
