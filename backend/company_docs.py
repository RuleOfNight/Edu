"""Local company documents. All scope arguments come from the authenticated host.

Only the two self-contained demo folders allow text editing. Configured stores
are read-only, isolated by the organization selected by server middleware.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import stat
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from . import config
from .company_index import BINARY_LIMIT, SUPPORTED, TEXT_LIMIT, TEXT_TYPES, Chunk, chunks, extract, rank

log = logging.getLogger(__name__)
_DEMOS = ('school', 'retail')
_ORG = re.compile(r'org_[a-z0-9][a-z0-9_-]{0,47}')
_PERSONA = re.compile(r'[a-z0-9_-]{1,64}')
_MAX_FILES = 64
_MAX_TOTAL = 8 * 1024 * 1024
_MAX_ENTRIES = 512
_MAX_FOLDERS = 32
_INVALID_NAME = 'Tên tệp không hợp lệ. Dùng tên tối đa 128 ký tự và đuôi .txt hoặc .md.'
_INVALID_TEXT = 'Tệp phải có nội dung UTF-8 hợp lệ, tối đa 256 KiB.'
_READ_ONLY = 'Kho tài liệu này chỉ hỗ trợ tra cứu.'
_CONFLICT = 'Tài liệu đã thay đổi. Hãy tải lại trước khi lưu.'


def _name_ok(name, extensions):
    return (isinstance(name, str) and 1 <= len(name) <= 128 and name.strip() == name
            and not name.startswith('.') and '..' not in name
            and re.fullmatch(r'[\w ().-]+', name) and Path(name).suffix.lower() in extensions
            and not re.fullmatch(r'con|prn|aux|nul|(?:com|lpt)[0-9¹²³]', name.split('.')[0].strip().casefold()))


def _ordinary(info, *, directory=False):
    flags = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
    return (not getattr(info, 'st_file_attributes', 0) & flags
            and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1))


def _check_directory(folder: Path):
    # lstat every component. On Windows junctions are reparse points, not symlinks.
    for parent in (*reversed(folder.parents), folder):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError('Thư mục không an toàn.')
    if not _ordinary(info, directory=True) or folder.name.startswith('.'):
        raise OSError('Thư mục bị ẩn.')


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_stable(path: Path, limit: int):
    before = path.lstat()
    if not _ordinary(before) or before.st_size > limit:
        raise ValueError
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or _stamp(before) != _stamp(opened):
            raise OSError
        data = stream.read(limit + 1)
        if _stamp(opened) != _stamp(os.fstat(stream.fileno())):
            raise OSError
    if len(data) != before.st_size or _stamp(path.lstat()) != _stamp(before):
        raise OSError
    return data, _stamp(before)


@dataclass(frozen=True)
class _Document:
    source: str
    version: str
    text: str = ''
    parts: tuple[Chunk, ...] = ()
    error: str = ''


@dataclass(frozen=True)
class _Folder:
    revision: int = 0
    entries: tuple[_Document, ...] = ()


def _load(path: Path, previous: _Document | None, limit: int) -> _Document:
    data, stamp = _read_stable(path, limit)
    version = hashlib.sha256(data).hexdigest()[:20]
    if previous and previous.version == version:
        return previous
    try:
        text = extract(data, path.suffix.lower())
        entry = _Document(path.name, version, text, chunks(text))
    except Exception:
        # Broken documents and parser failures must evict their last valid version.
        entry = _Document(path.name, version, error='Không trích được văn bản hợp lệ hoặc vượt giới hạn.')
    if _stamp(path.lstat()) != stamp:
        raise OSError
    return entry


def _scan(folder: Path, previous: _Folder) -> tuple[_Document, ...]:
    try:
        _check_directory(folder)
        with os.scandir(folder) as entries:
            names = [e.name for e in islice(entries, _MAX_ENTRIES + 1)]
    except FileNotFoundError:
        return ()
    except OSError:
        return (_Document('', '', error='Không thể mở thư mục tài liệu.'),)
    if len(names) > _MAX_ENTRIES:
        return (_Document('', '', error='Thư mục có quá nhiều mục.'),)
    last = {entry.source: entry for entry in previous.entries}
    output = []
    budget = _MAX_TOTAL
    for name in sorted(names, key=str.casefold):
        if not _name_ok(name, SUPPORTED):
            continue
        path = folder / name
        try:
            info = path.lstat()
            if not _ordinary(info):
                continue
            if len(output) >= _MAX_FILES:
                output.append(_Document('', '', error='Thư mục vượt quá 64 tài liệu.'))
                break
            limit = TEXT_LIMIT if path.suffix.lower() in TEXT_TYPES else BINARY_LIMIT
            if info.st_size > min(limit, budget):
                output.append(_Document(name, '', error='Tệp hoặc thư mục vượt giới hạn dung lượng.'))
                continue
            budget -= info.st_size
            output.append(_load(path, last.get(name), min(limit, info.st_size)))
        except (OSError, ValueError):
            output.append(_Document(name, '', error='Tệp đang thay đổi hoặc không đọc được.'))
    try:
        _check_directory(folder)
    except OSError:
        return (_Document('', '', error='Thư mục tài liệu không còn khả dụng.'),)
    return tuple(output)


class CompanyDocuments:
    def __init__(self, root: Path | None = None, *, interval: float = 2.0):
        self._default = root is None
        self._base = Path(root or config.BASE_DIR / 'data' / 'company_docs').absolute()
        self._interval = interval
        self._lock = threading.RLock()
        self._folders: OrderedDict[Path, _Folder] = OrderedDict()
        self._lifecycle = asyncio.Lock()
        self._task = None
        self._stop = None

    def _location(self):
        custom = os.environ.get('MCP_DOCS_DIR', '').strip()
        production = bool(custom or os.environ.get('MCP_SCHEMA_CONFIG', '').strip())
        return (Path(custom).absolute() if custom and self._default else self._base), production

    def _scope(self, space: str, subject: str):
        if not isinstance(space, str) or not isinstance(subject, str):
            raise ValueError('Phạm vi không hợp lệ.')
        base, production = self._location()
        if space in _DEMOS and _PERSONA.fullmatch(subject):
            return () if production else (base / space, base / space / subject)
        if _ORG.fullmatch(space) and subject.strip() and len(subject) <= 512:
            return (base / space,)
        raise ValueError('Phạm vi không hợp lệ.')

    def supports(self, space, subject) -> bool:
        try:
            return bool(self._scope(space, subject))
        except ValueError:
            return False

    def _update(self, folder: Path):
        old = self._folders.get(folder, _Folder())
        entries = _scan(folder, old)
        state = old if old.entries == entries else _Folder(old.revision + 1, entries)
        self._folders[folder] = state
        self._folders.move_to_end(folder)
        while len(self._folders) > _MAX_FOLDERS:
            self._folders.popitem(last=False)
        return state

    def _snapshot(self, space: str, subject: str):
        with self._lock:
            paths = self._scope(space, subject)
            states = tuple(self._update(path) for path in paths)
            digest = hashlib.sha256()
            for state in states:
                digest.update(str(state.revision).encode())
                for doc in state.entries:
                    digest.update(repr((doc.source, doc.version, doc.error)).encode())
            return digest.hexdigest()[:20], states

    def refresh(self):
        with self._lock:
            root, production = self._location()
            targets = list(self._folders)
            if not production:
                targets.extend(root / space for space in _DEMOS)
        for folder in dict.fromkeys(targets):
            with self._lock:
                if root not in folder.parents or (production and not _ORG.fullmatch(folder.name)):
                    self._folders.pop(folder, None)
                    continue
                self._update(folder)

    def status(self, space, subject):
        revision, states = self._snapshot(space, subject)
        editable = len(states) == 2
        files, issues = [], []
        for index, state in enumerate(states):
            for doc in state.entries:
                if doc.error:
                    issues.append(dict(source=doc.source, reason=doc.error))
                else:
                    writable = editable and index == 0 and Path(doc.source).suffix.lower() in TEXT_TYPES
                    files.append(dict(source=doc.source, version=doc.version, editable=writable))
        return dict(revision=revision, files=files, editable=editable, skipped=len(issues), issues=issues)

    def search(self, space, subject, query, limit=4):
        if not isinstance(query, str) or type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError('Câu hỏi hoặc giới hạn kết quả không hợp lệ.')
        revision, states = self._snapshot(space, subject)
        docs = (doc for state in states for doc in state.entries if not doc.error)
        return dict(hits=rank(docs, query, limit), revision=revision)

    def _editor(self, space, subject, name):
        if not _name_ok(name, TEXT_TYPES):
            raise ValueError(_INVALID_NAME)
        paths = self._scope(space, subject)
        if len(paths) != 2:
            raise ValueError(_READ_ONLY)
        return paths[0] / name

    def read(self, space, subject, name):
        self._editor(space, subject, name)
        revision, states = self._snapshot(space, subject)
        if len(states) != 2:
            raise ValueError(_READ_ONLY)
        for doc in states[0].entries:
            if doc.source == name and not doc.error:
                return dict(source=name, version=doc.version, text=doc.text, revision=revision)
        raise FileNotFoundError('Không tìm thấy tài liệu.')

    def save(self, space, subject, name, text, version=None):
        path = self._editor(space, subject, name)
        if not isinstance(text, str) or not text.removeprefix('\ufeff').strip() or '\x00' in text or len(text) > TEXT_LIMIT:
            raise ValueError(_INVALID_TEXT)
        try:
            data = text.encode()
        except UnicodeError:
            raise ValueError(_INVALID_TEXT) from None
        if len(data) > TEXT_LIMIT:
            raise ValueError(_INVALID_TEXT)
        with self._lock:
            for folder in (path.parent.parent, path.parent):
                _check_directory(folder.parent)
                folder.mkdir(exist_ok=True)
                _check_directory(folder)
            state = self._update(path.parent)
            old = next((d for d in state.entries if d.source.casefold() == name.casefold()), None)
            if ((old is not None and (old.error or old.source != name or old.version != version))
                    or (old is None and version is not None)):
                raise FileExistsError(_CONFLICT)
            if (len(state.entries) + (old is None) > _MAX_FILES or any(not d.source for d in state.entries)):
                raise ValueError('Thư mục đã đầy.')
            used = sum((path.parent / d.source).lstat().st_size for d in state.entries if d.source != name)
            if used + len(data) > _MAX_TOTAL:
                raise ValueError('Thư mục vượt quá 8 MiB.')
            output = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.mcp-', delete=False)
            tmp = Path(output.name)
            try:
                with output:
                    output.write(data)
                _check_directory(path.parent)
                if old is None:
                    # Atomic create-only publication, including a race with a local file creator.
                    os.link(tmp, path)
                else:
                    try:
                        current, _ = _read_stable(path, TEXT_LIMIT)
                    except (ValueError, OSError):
                        raise FileExistsError(_CONFLICT) from None
                    if hashlib.sha256(current).hexdigest()[:20] != version:
                        raise FileExistsError(_CONFLICT)
                    os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
            result = self.read(space, subject, name)
            result.pop('text')
            return result

    def _seed(self):
        base, production = self._location()
        if production or not self._default:
            return
        _check_directory(base.parent)
        try:
            base.mkdir()
        except FileExistsError:
            return
        samples = config.BASE_DIR / 'examples' / 'mcp_schema' / 'company_docs'
        for space, name in (('school', 'huong-dan.md'), ('retail', 'doi-tra.md')):
            source = samples / space / name
            try:
                _check_directory(source.parent)
                data, _ = _read_stable(source, TEXT_LIMIT)
                self.save(space, 'demo', name, data.decode('utf-8-sig'))
            except (ValueError, OSError):
                log.warning('Không tạo được tài liệu mẫu %s.', name)

    async def _poll(self, stop):
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), self._interval)
            except asyncio.TimeoutError:
                try:
                    await asyncio.to_thread(self.refresh)
                except Exception:
                    log.warning('Không thể đồng bộ tài liệu. Sẽ thử lại.')

    async def start(self):
        async with self._lifecycle:
            await self._start()

    async def _start(self):
        if self._task is not None:
            return
        try:
            await asyncio.to_thread(self._seed)
        except OSError:
            log.warning('Thư mục tài liệu mẫu chưa sẵn sàng.')
        await asyncio.to_thread(self.refresh)
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._poll(self._stop))

    async def stop(self):
        async with self._lifecycle:
            if self._task is not None:
                self._stop.set()
                await self._task
                self._task = None


documents = CompanyDocuments()
