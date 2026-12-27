"""Name retrieval over the visible projection only. No row or SQL access."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from .discovery import build_index, fold, search


def normalize(text):
    text = re.sub(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', text)
    return ' '.join(re.findall(r'[^\W_]+', fold(text)))


# Question vocabulary is removed only after looking up actual identifiers.
STOP = re.compile(r'\b(?:co bao nhieu|bao nhieu|danh sach|liet ke|cho (?:toi|minh)|thong tin|tong quan|'
                  r'quan he|lien ket|lien quan|khoa (?:chinh|ngoai)|cau truc|(?:nhu )?the nao|kieu du lieu|'
                  r'khai bao|luoc do|ten tat ca|tat ca|dau|giua|nhau|du lieu|chi tiet|toan bo|lien he|'
                  r'trong|voi|bang|cot|truong|nao|gi|la|cua|co|nhung|cac|gom|va|duoc|tu|den|nay|noi|'
                  r'tables?|columns?|fields?|schema|ddl|how many|show|list|which|the|and|of|has|'
                  r'primary keys?|foreign keys?|join|fk|pk|relationships?|between|describe)\b')
_DOTTED = re.compile(r'\b[^\W\d][\w-]*(?:\.[\w-]+)+\b')
_IDENTIFIER = re.compile(r'\b\w+_\w+\b|\b[a-z][a-z0-9]*[A-Z]\w*\b')


@dataclass
class Matches:
    names: list[str]
    hits: dict[str, list[str]]
    ambiguous: bool = False


class SchemaSearch:
    def __init__(self, tables):
        self._docs = build_index(tables)
        self._names = defaultdict(list)
        self._titles = defaultdict(list)
        self._fields = defaultdict(list)
        self._singular = defaultdict(list)
        self._lengths = defaultdict(set)
        for name, meta in tables.items():
            base = name.split('.')[-1]
            self._names[base].append(name)
            for title in {base, name, *meta.get('aliases', ())}:
                key = normalize(title)
                self._titles[key].append(name)
            for col, spec in meta['columns'].items():
                for label in {col, *spec.get('aliases', ())}:
                    self._fields[normalize(label)].append((name, col))
            # Singular forms help find plural identifiers. They never create edges.
            key = normalize(base)
            if len(key) > 3 and key.endswith('s') and not key.endswith(('ss', 'us', 'is')):
                singular = key[:-3] + 'y' if key.endswith('ies') else key[:-1]
                self._singular[singular].append(name)
        for index in (self._titles, self._fields, self._singular):
            for key in index:
                self._lengths[key.partition(' ')[0]].add(len(key.split()))

    def _resolve(self, name):
        if '.' in name and name in self._docs:
            return name
        matches = self._names.get(name, ())
        if len(matches) != 1:
            raise ValueError('Tên bảng không xác định hoặc chưa đủ rõ.')
        return matches[0]

    def _qualified(self, token):
        # A mistyped schema must never fall back to an unrelated table with the same suffix.
        if token in self._docs:
            return [token], []
        parts = tuple(map(normalize, token.split('.')))
        names = [n for n in self._titles.get(normalize(token), ())
                 if tuple(map(normalize, n.split('.'))) == parts]
        if names:
            return names, []
        prefix, _, col = token.rpartition('.')
        candidates = {n for n in self._titles.get(normalize(prefix), ())
                      if tuple(map(normalize, n.split('.')))[1 - len(parts):] == parts[:-1]}
        fields = [(n, c) for n, c in self._fields.get(normalize(col), ()) if n in candidates]
        return list(dict.fromkeys(n for n, _ in fields)), fields

    def _mentions(self, query):
        names, fields, ambiguous = [], [], False
        for dotted in _DOTTED.findall(query):
            found, cols = self._qualified(dotted)
            if not found:
                return [], [], False, False
            ambiguous |= len(set(found)) > 1
            names.extend(found)
            fields.extend(cols)
        bare = _DOTTED.sub(' ', query)
        for token in _IDENTIFIER.findall(bare):
            key = normalize(token)
            if key not in self._titles and key not in self._fields and key not in self._singular:
                return [], [], False, False
        # Consume the longest identifier at each position. A match on customer_id
        # should not select a similarly named entity instead of the owning table.
        words = normalize(bare).split()
        pos = 0
        while pos < len(words):
            for width in sorted(self._lengths.get(words[pos], ()), reverse=True):
                key = ' '.join(words[pos:pos + width])
                if pos + width > len(words) or STOP.fullmatch(key):
                    continue
                titles = self._titles.get(key)
                columns = self._fields.get(key)
                if not titles and not columns:
                    titles = self._singular.get(key)
                if titles:
                    names.extend(titles)
                    ambiguous |= len(set(titles)) > 1
                elif columns:
                    fields.extend(columns)
                else:
                    continue
                pos += width
                break
            else:
                pos += 1
        return names, fields, ambiguous, True

    def find(self, query, tables, offset, limit):
        if not tables and offset >= len(self._docs):
            return Matches([], {})
        text = normalize(query)
        terms = STOP.sub(' ', text).strip()
        if tables:
            names = list(dict.fromkeys(self._resolve(t) for t in tables))
            fields, ambiguous = [], False
        else:
            names, fields, ambiguous, valid = self._mentions(query)
            if not valid:
                return Matches([], {})
            names = list(dict.fromkeys(names or (n for n, _ in fields)))
        if not names:
            if not terms:
                return Matches(list(self._docs), {})
            # Rank through the next item so a keyword search can continue on later pages.
            hits = search(self._docs, self._docs, terms, offset + limit + 1)
            return Matches(list(hits), hits)
        selected = names[offset:offset + limit]
        hits = search(self._docs, selected, terms, limit) if terms else {}
        exact = defaultdict(list)
        for name, col in fields:
            if name in selected:
                exact[name].append(col)
        for name, cols in exact.items():
            hits[name] = list(dict.fromkeys([*cols, *hits.get(name, ())]))[:6]
        return Matches(names, hits, ambiguous)
