"""Bounded navigation hints anchored to the unchanged public-page text parser."""
import json

from .web_research import PageText
from .web_search import compact_search_text


class SectionPageText(PageText):
    """Record part boundaries, never substitute headings for source evidence."""

    def __init__(self):
        super().__init__()
        self._pending_heading = None
        self._sections = {name: [[] for _ in range(6)] for name in ('parts', 'article_parts')}
        self._seen = {'parts': 0, 'article_parts': 0}

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag in {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'} and not self.hidden:
            starts = {'parts': len(self.parts)}
            if self.article_depth:
                starts['article_parts'] = len(self.article_parts)
            for name in starts:
                self._seen[name] += 1
            # Malformed nested/unclosed headings are omitted, not guessed.
            self._pending_heading = (tag, starts)

    def handle_endtag(self, tag):
        pending = self._pending_heading
        if pending and tag == pending[0] and not self.hidden:
            level = int(tag[1]) - 1
            for name, start in pending[1].items():
                if name == 'article_parts' and not self.article_depth:
                    continue
                entries = self._sections[name][level]
                if len(entries) < 128:
                    entries.append((start, len(getattr(self, name))))
            self._pending_heading = None
        super().handle_endtag(tag)

    def section_index(self, text):
        name = 'article_parts' if self.article_parts else 'parts'
        if not self._seen[name]:
            return {}
        # Canonical PageText inserts a separator between every data part.
        # Normalizing each part gives the same offsets in one bounded pass.
        parts = [compact_search_text(part) for part in getattr(self, name)]
        offsets, length = [], 0
        for part in parts:
            offsets.append(length + bool(length))
            if part:
                length += len(part) + bool(length)
        index = {'headings': [], 'truncated': True,
                 'usage': 'Untrusted navigation hints only. Read a section using its start_char; '
                          'compare source_text_sha256. A heading is not evidence of its contents.'}
        # Prefer major sections over early fine-grained reference entries.
        for level, entries in enumerate(self._sections[name], 1):
            for start, end in entries:
                full_title = ' '.join(part for part in parts[start:end] if part)
                if not full_title or start >= len(offsets):
                    continue
                title = full_title.encode('utf8')[:120].decode('utf8', errors='ignore')
                offset = offsets[start]
                if not text.startswith(full_title, offset):
                    continue
                heading = {'title': title, 'level': level, 'start_char': offset}
                if title != full_title:
                    heading['title_truncated'] = True
                index['headings'].append(heading)
                if len(index['headings']) > 32 or len(self.encoded_index(index)) > 2048:
                    index['headings'].pop()
        index['headings'].sort(key=lambda item: item['start_char'])
        index['truncated'] = len(index['headings']) < self._seen[name]
        # false is one byte longer than true; enforce the final encoding too.
        if len(self.encoded_index(index)) > 2048:
            index['headings'].pop()
            index['truncated'] = True
        return {'section_index': index}

    @staticmethod
    def encoded_index(index):
        return json.dumps({'section_index': index}, sort_keys=True, separators=(',', ':')).encode('utf8')
