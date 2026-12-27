"""Remember reviewed schema proposals locally. This command never opens a database."""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from .connection_mode import connection_hint
from .dialect import detect
from .relations import ImportErrorDDL
from .review import compile_reviewed, validate_proposals
from .schema_import import DIALECTS


@contextmanager
def _locked(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Hold an OS lock across read, proposal generation and commit. The lock file
    # stays in place so two callers cannot lock different inodes after a rename.
    with (directory / '.onboard.lock').open('a+b') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ImportErrorDDL('Thư mục --state đang bận hoặc không khóa được. Hãy thử lại.') from None
        yield directory / 'state.json'


def _save(path, data, *, replace=False):
    # Publish complete JSON only. Hard-link creation fails atomically if another
    # process has created --out, even when using a different workspace lock.
    output = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(output.name)
    try:
        with output:
            output.write((json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode())
            output.flush()
            os.fsync(output.fileno())
        if replace:
            os.replace(temp, path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _distinct(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ImportErrorDDL('JSON có khóa bị lặp.')
    return obj


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_distinct)


def _fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _inputs(args, profile):
    if args.dialect and len(args.schema) != 1:
        raise ImportErrorDDL('Chỉ dùng --dialect với một file. Với nhiều nguồn, dùng MÃ=DIALECT=FILE.')
    sources = profile.get('sources', {}) if profile is not None else {}
    inputs, implicit_main = {}, False
    for entry in args.schema:
        dialect = args.dialect
        if '=' not in entry or Path(entry).is_file():
            if len(args.schema) > 1:
                raise ImportErrorDDL('Với nhiều nguồn, ghi --schema MÃ=FILE cho mỗi file.')
            sid = next(iter(sources)) if len(sources) == 1 else 'main'
            implicit_main = sid == 'main' and not sources
            filename = entry
        else:
            sid, _, filename = entry.partition('=')
            first, sep, rest = filename.partition('=')
            if sep and first in DIALECTS:
                if dialect and dialect != first:
                    raise ImportErrorDDL('Hai khai báo dialect khác nhau cho cùng nguồn.')
                dialect, filename = first, rest
        if not re.fullmatch('[a-z][a-z0-9_]{0,31}', sid) or sid == 'db' or sid in inputs:
            raise ImportErrorDDL('Mã nguồn sai, trùng hoặc dùng mã dành riêng db.')
        if not filename or not Path(filename).is_file():
            raise ImportErrorDDL('Kiểm tra file DDL và dialect (sqlite, postgres, mysql, clickhouse).')
        inputs[sid] = (dialect, Path(filename))
    return inputs, implicit_main


def _default_state(inputs):
    # Key by location, not contents. A changed schema keeps its version history.
    locations = {sid: os.path.normcase(str(file.resolve())) for sid, (_, file) in inputs.items()}
    return Path.home() / '.assistant_core' / 'onboard' / _fingerprint(locations)


def _remembered(sql, saved):
    # A remembered answer is valid only if parsing with that driver reproduces
    # this source's catalog. Comments, literal values and filenames are excluded.
    for driver in dict.fromkeys(reversed(saved.values())):
        if driver not in DIALECTS:
            raise ImportErrorDDL('Loại cơ sở dữ liệu đã lưu không hợp lệ.')
        try:
            result = detect(sql, hint=driver)
        except ImportErrorDDL:
            continue
        if result.catalog and saved.get(_fingerprint(result.catalog)) == driver:
            return result
    return None


def _saved_drivers(state):
    if 'dialects' in state:
        return state['dialects']
    # Earlier versions required a driver for every input. Preserve that answer
    # when reopening an existing workspace with the file-only syntax.
    saved = {}
    for key, record in sorted(state['schemas'].items(), key=lambda pair: pair[0] == state['active']):
        if _fingerprint(record['catalogs']) != key:
            raise ImportErrorDDL('Phiên bản đã lưu không nhất quán. Kiểm tra lại --state.')
        for sid, catalog in record['catalogs'].items():
            if catalog['dialect'] in DIALECTS:
                saved.setdefault(sid, {})[_fingerprint(catalog)] = catalog['dialect']
    return saved


def _catalogs(args, state, path):
    catalogs, pending = {}, []
    saved = _saved_drivers(state)
    for sid, (explicit, filename) in args.inputs.items():
        sql = filename.read_text(encoding='utf-8-sig')
        try:
            driver = connection_hint(args.profile_data, sid)
            if driver and explicit and driver != explicit:
                raise ImportErrorDDL('Loại cơ sở dữ liệu đã chọn xung đột với kết nối. Kiểm tra --profile và --dialect.')
        except ImportErrorDDL as error:
            pending.append(f'[{sid}] {error}')
            continue
        hint = explicit or driver
        try:
            result = detect(sql, hint=hint) if hint else _remembered(sql, saved.get(sid, {})) or detect(sql)
        except ImportErrorDDL as error:
            if not hint:
                raise
            # Malformed input must leave the existing workspace untouched. If
            # the file is readable but the requested driver conflicts, block build.
            detect(sql)
            pending.append(f'[{sid}] {error}')
            continue
        if not result.catalog:
            options = ', '.join(result.candidates)
            switch = '--dialect DIALECT' if len(args.inputs) == 1 else f'--schema {sid}=DIALECT=FILE'
            pending.append(f'[{sid}] Các cách đọc DDL cho kết quả khác nhau. Nguồn này dùng hệ nào '
                           f'({options})? Chạy lại analyze với --profile hoặc {switch}.')
            continue
        if not result.resolved:
            catalogs[sid] = {**result.catalog, 'candidates': list(result.candidates)}
            continue
        catalog = catalogs[sid] = result.catalog
        if hint:
            versions = saved.setdefault(sid, {})
            digest = _fingerprint(catalog)
            versions.pop(digest, None)
            versions[digest] = result.resolved
    if pending:
        # A new, ambiguous request must never silently build the last good schema.
        # Keep its history intact and only persist the IDs still awaiting a driver.
        state['pending_sources'] = sorted(args.inputs.keys() - catalogs.keys())
        state['dialects'] = saved
        _save(path, state, replace=True)
        raise ImportErrorDDL('\n'.join(pending))
    state.pop('pending_sources', None)
    state['dialects'] = saved
    state['implicit_main'] = args.implicit_main
    return catalogs


def _bind_source(catalogs, raw, profile, implicit_main):
    # Rename only an anonymous single source. Explicit IDs remain authoritative.
    sources = profile.get('sources', {})
    if not implicit_main or set(catalogs) != {'main'} or len(sources) != 1 or 'main' in sources:
        return catalogs, raw
    sid = next(iter(sources))
    raw = deepcopy(raw)
    if 'main' in raw['tenant_columns']:
        raw['tenant_columns'][sid] = raw['tenant_columns'].pop('main')
    for proposal in raw['proposals']:
        for option in proposal['options']:
            option['resource']['source_id'] = sid
    return {sid: catalogs['main']}, raw


def _validate_choices(raw, choices):
    limits = {p['id']: len(p['options']) for p in raw['proposals']}
    if not isinstance(choices, dict) or any(
            rid not in limits or type(n) is not int or not 0 <= n <= limits[rid]
            for rid, n in choices.items()):
        raise ImportErrorDDL('Mã hoặc số lựa chọn không hợp lệ. Dùng số từ 1 đến số phương án, hoặc 0 để bỏ qua.')


def _answer(record, entries):
    selected = {}
    for entry in entries:
        rid, _, number = entry.partition('=')
        if rid in selected or not re.fullmatch('[0-9]+', number):
            raise ImportErrorDDL('Mỗi mã chỉ được chọn một lần trong cùng lệnh, ví dụ --choose sales=2.')
        selected[rid] = int(number)
    _validate_choices(record['raw'], selected)
    record['choices'].update(selected)


def _option(index, option):
    resource = option['resource']
    table = '.'.join(resource[k] for k in ('source_id', 'schema_name', 'table') if resource.get(k))
    metric, value = resource['metric'], resource['value']
    formula = (f'COUNT(DISTINCT {value})' if metric == 'count_distinct' else f'{metric.upper()}({value})')
    groups = list(resource.get('dimensions', []))
    for alias, lookup in resource.get('lookups', {}).items():
        target = '.'.join(lookup[k] for k in ('schema_name', 'table', 'column') if lookup.get(k))
        via = ' → '.join(', '.join(fields) for fields in lookup.get('via', []))
        groups.append(f'{alias}={target}' + (f' qua {via}' if via else ''))
    text = f"  {index}. {option['title']} | {table} | {formula}"
    if resource.get('unit'):
        text += ' ' + resource['unit']
    if groups:
        text += ' | Nhóm theo ' + ', '.join(groups)
    if resource.get('date_column'):
        text += ' | Ngày ' + resource['date_column']
    if resource.get('grain'):
        text += ' | ' + resource['grain']
    return text


def _pending(record):
    return [p['id'] for p in record['raw']['proposals'] if p['id'] not in record['choices']]


def _summary(record, directory):
    lines = []
    for proposal in record['raw']['proposals']:
        rid = proposal['id']
        choice = record['choices'].get(rid)
        if choice is None:
            question = proposal.get('question') or 'Bạn muốn dùng phương án nào?'
            lines.append(f'[{rid}] {question}')
            for i, option in enumerate(proposal['options'], 1):
                lines.append(_option(i, option) + f' | --choose {rid}={i}')
            lines.append(f'  0. Bỏ qua | --choose {rid}=0')
        elif choice:
            lines.append(f'[{rid}] Đã chọn' + _option(choice, proposal['options'][choice - 1]))
        else:
            lines.append(f'[{rid}] Đã bỏ qua.')
    todo = _pending(record)
    if todo:
        lines.append(f'Còn {len(todo)} câu hỏi. Chọn số tương ứng cho mỗi mã, ví dụ')
        lines.append(f'python -m assistant_core.onboard answer --state "{directory}" --choose {todo[0]}=1')
    elif any(record['choices'].values()):
        lines.append(f'python -m assistant_core.onboard build --state "{directory}" --profile profile.json --out config.json')
    else:
        lines.append('Chưa chọn chỉ tiêu nào. Dùng answer để thay đổi lựa chọn trước khi build.')
    return '\n'.join(lines)


def _load(path, action):
    if not path.exists():
        if action != 'analyze':
            raise ImportErrorDDL('Chưa có dữ liệu trong --state. Hãy chạy analyze trước.')
        return {'version': 1, 'active': None, 'schemas': {}}
    state = _read(path)
    if (not isinstance(state, dict) or state.get('version') != 1
            or not isinstance(state.get('schemas'), dict)
            or (state.get('active') not in state['schemas']
                and not (state.get('pending_sources') and state.get('active') is None))):
        raise ImportErrorDDL('Không đọc được phiên bản trạng thái. Kiểm tra lại --state.')
    if action != 'analyze' and state.get('pending_sources'):
        raise ImportErrorDDL('Cần chạy lại analyze để xác nhận loại cơ sở dữ liệu của nguồn '
                             + ', '.join(state['pending_sources']) + '.')
    return state


def _check_record(key, record):
    # A saved index only has meaning for the original, ordered set of options.
    catalogs, raw = record['catalogs'], record['raw']
    if (_fingerprint(catalogs) != key or _fingerprint(raw) != record['proposal_hash']
            or validate_proposals(catalogs, raw) != raw):
        raise ImportErrorDDL('Phiên bản đã lưu không nhất quán. Kiểm tra lại --state.')


def _equivalent_review(history, catalogs, active):
    # Promote only from a generic catalog which explicitly listed this driver
    # and has exactly the same imported tables. Preserve unrelated sources.
    keys = [active] if active else []
    keys.extend(key for key in reversed(history) if key != active)
    for key in keys:
        original = history[key]['catalogs']
        if original.keys() != catalogs.keys():
            continue
        if all(old == catalogs[sid] or (
                old['dialect'] == 'generic' and catalogs[sid]['dialect'] in old['candidates']
                and old['tables'] == catalogs[sid]['tables']) for sid, old in original.items()):
            return key
    return None


def _run(args, path):
    state = _load(path, args.action)
    incomplete = path.with_name('.onboard.pending')
    if args.action != 'analyze' and incomplete.exists():
        raise ImportErrorDDL('Phân tích schema chưa hoàn tất. Chạy lại analyze với file cần dùng trước khi tiếp tục.')
    current = state['active']
    history = state['schemas']
    key = current
    message = ''
    fresh = changed = False
    if args.action == 'analyze':
        old = {k: deepcopy(v) for k, v in state.items() if k != 'schemas'}
        catalogs = _catalogs(args, state, path)
        changed = old != {k: v for k, v in state.items() if k != 'schemas'}
        key = _fingerprint(catalogs)
        if current and current != key:
            # Block stale answers/builds even if the provider or state commit fails.
            # An empty marker leaves the last good snapshot byte-for-byte intact.
            incomplete.touch()
        shared = key if key in history else _equivalent_review(history, catalogs, current)
        for sid, catalog in catalogs.items():
            label = catalog['dialect'] if catalog['dialect'] != 'generic' else 'DDL dùng chung'
            message += f'[{sid}] {label}\n'
        if current and current != key and current != shared:
            message += 'Schema đã thay đổi. Chỉ dùng quyết định của đúng phiên bản schema.\n'
        if shared and shared != key:
            previous = history[shared]
            _check_record(shared, previous)
            if validate_proposals(catalogs, previous['raw']) == previous['raw']:
                history[key] = {**deepcopy(previous), 'catalogs': catalogs}
        if key not in history:
            from .proposal import propose
            raw = validate_proposals(catalogs, propose(catalogs))
            choices = {p['id']: 1 for p in raw['proposals'] if not p.get('question') and len(p['options']) == 1}
            history[key] = {'catalogs': catalogs, 'raw': raw, 'choices': choices, 'proposal_hash': _fingerprint(raw)}
            fresh = True
        else:
            message += 'Dùng lại phân tích và lựa chọn đã lưu.\n'
    record = history[key]
    catalogs, raw, choices = record['catalogs'], record['raw'], record['choices']
    if not fresh:
        _check_record(key, record)
    _validate_choices(raw, choices)
    if args.action == 'build':
        todo = _pending(record)
        if todo:
            raise ImportErrorDDL('Cần dùng answer --choose cho các mã ' + ', '.join(todo) + ' trước khi build.')
        profile = _read(args.profile)
        catalogs, raw = _bind_source(catalogs, raw, profile, state.get('implicit_main', False))
        config = compile_reviewed(catalogs, raw, choices, profile, args.profile.parent)
        _save(args.out, config)
        return 'Đã tạo cấu hình mới.'
    previous = choices.copy()
    if args.action == 'answer':
        _answer(record, args.choose)
    summary = _summary(record, args.state)
    if changed or choices != previous or current != key:
        state['active'] = key
        _save(path, state, replace=True)
    if args.action == 'analyze':
        # Reselecting the same good snapshot also clears an interrupted switch.
        incomplete.unlink(missing_ok=True)
    return message + summary


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m assistant_core.onboard',
                                     description='Phân tích schema, lưu lựa chọn và tạo cấu hình cho Core.')
    commands = parser.add_subparsers(dest='action', required=True)
    analyze = commands.add_parser('analyze', help='Đọc file DDL UTF-8. Chỉ gửi metadata cho mô hình.')
    analyze.add_argument('--schema', action='append', required=True, metavar='FILE',
                         help='File SQL UTF-8. Với nhiều nguồn, lặp --schema MÃ=FILE hoặc MÃ=DIALECT=FILE.')
    analyze.add_argument('--dialect', choices=DIALECTS, help='Xác nhận loại cơ sở dữ liệu cho một nguồn.')
    analyze.add_argument('--profile', type=Path, help='Hồ sơ JSON để nhận diện nguồn, không mở kết nối.')
    analyze.add_argument('--state', type=Path, help='Mặc định lưu riêng theo đường dẫn file và mã nguồn.')
    answer = commands.add_parser('answer', help='Ghi nhớ hoặc sửa lựa chọn theo mã.')
    answer.add_argument('--choose', required=True, action='append', metavar='MÃ=SỐ',
                        help='Lặp cho mỗi mã. Chọn từ 1 hoặc 0 để bỏ qua.')
    build = commands.add_parser('build', help='Biên dịch cấu hình khi đã trả lời đủ.')
    build.add_argument('--profile', required=True, type=Path, help='File JSON do quản trị viên cung cấp.')
    build.add_argument('--out', required=True, type=Path, help='File cấu hình mới. Không ghi đè.')
    for cmd in (answer, build):
        cmd.add_argument('--state', required=True, type=Path, help='Thư mục lưu riêng cho từng dự án.')
    args = parser.parse_args(argv)
    try:
        if args.action == 'analyze':
            args.profile_data = _read(args.profile) if args.profile else None
            args.inputs, args.implicit_main = _inputs(args, args.profile_data)
            args.state = args.state or _default_state(args.inputs)
        with _locked(args.state) as path:
            summary = _run(args, path)
        print(summary)
    except ImportErrorDDL as error:
        parser.error(str(error))
    except FileExistsError:
        parser.error('Đường dẫn đã tồn tại. Kiểm tra thư mục --state hoặc chọn file --out mới.')
    except (OSError, UnicodeError):
        parser.error('Không đọc hoặc ghi được file. Kiểm tra đường dẫn, quyền và mã hóa UTF-8.')
    except (KeyError, ValueError, TypeError, AttributeError):
        parser.error('Dữ liệu không hợp lệ. Kiểm tra file trạng thái, profile hoặc đề xuất.')
    except Exception:
        # A provider error may include credentials or a fragment of its input.
        parser.error('Không thể hoàn tất. Kiểm tra cấu hình mô hình và dữ liệu đầu vào.')


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    main()
