"""Bounded extraction and accent-insensitive, phrase-aware search for local documents."""
from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from xml.parsers import expat
from zipfile import ZipFile

TEXT_LIMIT = 256 * 1024
BINARY_LIMIT = 2 * 1024 * 1024
TEXT_TYPES = {'.txt', '.md'}
SUPPORTED = TEXT_TYPES | {'.docx', '.pdf'}
_CHUNK = 650


def _word(data: bytes) -> str:
    # Read only the body. Do not follow relationships, load macros or unpack files.
    with ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo('word/document.xml')
        if info.file_size > 2 * BINARY_LIMIT or info.flag_bits & 1:
            raise ValueError
        xml = archive.read(info)
    parts = []
    in_text = False

    def reject(*args):
        raise ValueError

    def start(name, attrs):
        nonlocal in_text
        tag = name.rsplit(' ', 1)[-1]
        if tag == 't':
            in_text = True
        elif tag in ('br', 'tab'):
            parts.append(' ')

    def end(name):
        nonlocal in_text
        tag = name.rsplit(' ', 1)[-1]
        if tag == 't':
            in_text = False
        elif tag == 'p':
            parts.append('\n')

    parser = expat.ParserCreate(namespace_separator=' ')
    parser.StartDoctypeDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = lambda value: parts.append(value) if in_text else None
    parser.Parse(xml, True)
    return ''.join(parts)


def _pdf_worker():
    # Keep parser settings and failure isolated from the running API process.
    from pypdf import PdfReader, overwrite_configuration
    overwrite_configuration(zlib_maximum_output_length=4 * BINARY_LIMIT,
                            lzw_maximum_output_length=4 * BINARY_LIMIT,
                            run_length_maximum_output_length=4 * BINARY_LIMIT)
    reader = PdfReader(io.BytesIO(sys.stdin.buffer.read(BINARY_LIMIT + 1)), strict=True)
    if reader.is_encrypted or len(reader.pages) > 40:
        raise ValueError
    result = bytearray()
    for page in reader.pages:
        result.extend((page.extract_text() + '\n').encode())
        if len(result) > TEXT_LIMIT:
            raise ValueError
    sys.stdout.buffer.write(result)


def extract(data: bytes, suffix: str) -> str:
    if suffix == '.docx':
        text = _word(data)
    elif suffix == '.pdf':
        if not data.startswith(b'%PDF-'):
            raise ValueError
        process = subprocess.run(
            [sys.executable, '-I', str(Path(__file__).resolve())], input=data, check=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        text = process.stdout.decode()
    else:
        text = data.decode('utf-8-sig')
    if not text.strip() or '\0' in text or len(text.encode()) > TEXT_LIMIT:
        raise ValueError
    return text


def _words(text: str) -> str:
    normalized = unicodedata.normalize('NFD', text.casefold().replace('đ', 'd'))
    return ' '.join(re.findall(r'[^\W_]+', ''.join(ch for ch in normalized if not unicodedata.combining(ch))))


@dataclass(frozen=True)
class Chunk:
    snippet: str
    folded: str


def chunks(text: str) -> tuple[Chunk, ...]:
    text = ' '.join(text.split())
    result = []
    start = 0
    while start < len(text):
        end = min(len(text), start + _CHUNK)
        if end < len(text):
            boundary = text.rfind(' ', end - 120, end)
            if boundary != -1:
                end = boundary
        snippet = text[start:end].strip()
        result.append(Chunk(snippet, ' ' + _words(snippet) + ' '))
        if end == len(text):
            break
        # Keep short phrases straddling a boundary searchable from either side.
        start = end - 96
    return tuple(result)


_STOP = set('toi minh hay giup xin cua duoc theo la cho trong voi nhung cac va co ve gi nao nhu the nao '
            'bao nhieu may khi dau den tu nay can ai ban mot day of what is and are how '
            'when where please show me tell about company'.split())
_FILLER = re.compile(r'\b(?:tai lieu|cho biet|cong ty|tim kiem|noi bo|tra cuu|giai thich|quy dinh ve|'
                     r'huong dan ve|cho hoi|nhu the nao|theo quy dinh|bao lau)\b')


def rank(files, query: str, limit: int) -> list[dict]:
    words = [w for w in _FILLER.sub(' ', _words(query[:2048])).split() if w not in _STOP][:32]
    terms = set(words)
    if not terms or all(w.isdigit() for w in terms):
        return []
    pairs = {f' {a} {b} ' for a, b in zip(words, words[1:])}
    phrase = ' ' + ' '.join(words) + ' '
    hits = []
    for doc in files:
        heading = doc.text[:160].split('\n', 1)[0] if doc.text.startswith('#') else ''
        title = ' ' + _words(Path(doc.source).stem + ' ' + heading) + ' '
        for number, chunk in enumerate(doc.parts, 1):
            body = chunk.folded
            found = {word for word in terms if f' {word} ' in body}
            if not found or len(terms) > 1 and len(found) < 2:
                continue
            paired = sum(pair in body for pair in pairs)
            coverage = len(found) / len(terms)
            # Long mixed questions can contain a small relevant clause. Require title
            # support for sparse matches, and avoid unrelated scattered syllables.
            title_hits = sum(f' {w} ' in title for w in found)
            if (coverage < 0.5 and not (paired and title_hits)) or (coverage < 0.75 and not paired):
                continue
            score = (4 * coverage + 3 * (phrase in body) + 2 * paired / max(1, len(pairs))
                     + title_hits / len(terms))
            hits.append(dict(source=doc.source, version=doc.version, chunk=number,
                             snippet=chunk.snippet, score=round(score, 3)))
    hits.sort(key=lambda h: -h['score'])
    return hits[:limit]


if __name__ == '__main__':
    _pdf_worker()
