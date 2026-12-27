"""Validate untrusted KPI suggestions, then apply a separate administrator policy."""
import re
import unicodedata
from itertools import product
from math import prod
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal

from pydantic import AfterValidator, ConfigDict, Field, ValidationError

from .access import Resource, SourceId, SourceSpec, Strict, valid_identifier
from .connection_mode import connection_hint
from .relations import ImportErrorDDL, Relations, _compatible, _name
from .schema_import import DIALECTS, _compile_config, _mapped_resource


def _words(name):
    text = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', name)
    text = unicodedata.normalize('NFKD', text.casefold().replace('đ', 'd'))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(re.findall('[a-z0-9]+', text))


def sensitive_name(name: str) -> bool:
    """Same denylist for metadata sent to the model and for its responses."""
    return bool(re.search(
        r'\b(password|passwd|pwd|passphrase|secret|token|otp|credential|credentials|'
        r'api ?key|private ?key|access ?key|session ?id|cccd|cmnd|passport|ssn|'
        r'phone|mobile|email|e mail|address|card|cvv|iban|bank account|dob|birthdate|'
        r'sdt|mat khau|dien thoai|dia chi|can cuoc|ngay sinh|tai khoan ngan hang)\b', _words(name)))


def _text(value):
    if (value != value.strip() or not value.isprintable() or re.search(
            r'[/\\;`<>]|--|\b(select|insert|drop|delete|alter|update|truncate|exec|grant|union|attach)\b'
            r'|\b\w+\.(sql|sqlite|db|json|pem|env|csv)\b', value, re.I)):
        raise ValueError('Unsafe display text')
    return value


class _Input(Strict):
    model_config = ConfigDict(str_strip_whitespace=False)


_Text = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_text)]
_Label = Annotated[str, Field(max_length=400), AfterValidator(_text)]


class _Lookup(_Input):
    table: str
    schema_name: str | None = None
    column: str
    via: list[list[str]] | None = Field(default=None, min_length=1, max_length=4)


class _Suggestion(_Input):
    source_id: SourceId
    table: str
    schema_name: str | None = None
    tenant_column: str
    dimensions: list[str] = Field(max_length=64)
    dimension_labels: dict[str, _Text] = Field(default_factory=dict)
    lookups: dict[str, _Lookup] = Field(default_factory=dict, max_length=16)
    columns: list[str] | None = None
    date_column: str | None = None
    value: str
    metric: Literal['sum', 'avg', 'min', 'max', 'count', 'count_distinct']
    label: _Text
    grain: _Text
    unit: _Label = Field(default='', max_length=40)
    keywords: list[_Text] = Field(min_length=1, max_length=32)


class _Option(_Input):
    title: _Text
    resource: _Suggestion


class _Proposal(_Input):
    id: SourceId
    options: list[_Option] = Field(min_length=1, max_length=12)
    question: _Label = ''
    confidence: float | None = Field(default=None, ge=0, le=1)


class _Envelope(_Input):
    proposals: list[_Proposal] = Field(min_length=1, max_length=64)
    tenant_columns: dict[SourceId, dict[str, str]]


class _Source(_Input):
    source: str | None = None
    database: str
    tenant_columns: dict[str, str]
    scope_columns: dict[str, list[str]] = Field(default_factory=dict)
    column_domains: dict[str, dict[str, _Text]] = Field(default_factory=dict)


class _Profile(_Input):
    tenant_id: str
    issuer: str
    audience: str
    keys: dict[str, str]
    sources: dict[SourceId, _Source] = Field(min_length=1)
    domains: dict[SourceId, dict[str, _Text]] = Field(default_factory=dict)
    timezone: str = 'Asia/Ho_Chi_Minh'
    period_start_day: int = 1


def _relations(catalogs, sid, tenants):
    if sid not in catalogs or sid == 'db':
        raise ImportErrorDDL('Nguồn dữ liệu không có trong catalog.')
    catalog = catalogs[sid]
    if catalog['dialect'] not in (*DIALECTS, 'generic'):
        raise ImportErrorDDL('Loại nguồn không hợp lệ trong catalog.')
    tables = {(t['schema_name'], t['name']): t for t in catalog['tables']}
    if any(sensitive_name(c) for c in tenants.values()):
        raise ImportErrorDDL('Cột nhạy cảm không được làm tenant.')
    return Relations(catalog['dialect'], tables, tenants, reviewed=True)


def _key_columns(table):
    keys = [table['primary_key'], *table['unique_keys'], *(f['columns'] for f in table['foreign_keys'])]
    return {c for key in keys for c in key}


def _identifier(name):
    return bool(re.search(r'\b(id|uuid|guid|code|key|ma|sku|identifier|serial|barcode)\b|^(?:order|user|store|shop|unit|branch|school|class|tenant|org|customer)id$', _words(name)))


def _date_candidate(column, dialect):
    return (column['kind'] == 'date' or dialect == 'sqlite' and column['kind'] == 'string'
            and bool(re.search(r'\b(date|time|datetime|timestamp|ngay|thang|nam|at|on)\b', _words(column['name']))))


def _check_metric(item, rel, start):
    fields, value, tenant = rel.fields[start], item['value'], item['tenant_column']
    date = item.get('date_column')
    if tenant in [value, date, *item['dimensions']] or value == date:
        raise ImportErrorDDL('Không dùng tenant làm chiều hoặc chỉ tiêu hay dùng value làm cột kỳ.')
    if date and not _date_candidate(fields[date], rel.dialect):
        raise ImportErrorDDL('Cột kỳ phải thể hiện ngày hoặc thời gian trong DDL.')
    if item['metric'] not in ('count', 'count_distinct'):
        if value in _key_columns(rel.tables[start]) or _identifier(value) or value in item['dimensions']:
            raise ImportErrorDDL('Không tính tổng, trung bình hay cực trị trên mã định danh, khóa hoặc chiều.')


def _root_code(rel, start, target, item):
    """Only an already exposed direct FK can stand in for an unavailable label."""
    parent = rel.tables[target]
    keys = [parent['primary_key'], *parent['unique_keys']]
    matches = set()
    for fk in rel.tables[start]['foreign_keys']:
        if rel._target(fk['schema_name'], fk['table']) != target or len(fk['columns']) != 1:
            continue
        local, = fk['columns']
        remote = fk['references'] or parent['primary_key']
        if (local in item['dimensions'] and local in item.get('columns', item['dimensions'])
                and len(remote) == 1 and remote in keys and not sensitive_name(remote[0])
                and _compatible(rel.fields[start].get(local), rel.fields[target].get(remote[0]))):
            matches.add(local)
    if len(matches) != 1:
        raise ImportErrorDDL('Cần một mã FK gốc xác định duy nhất để thay nhãn thiếu quyền tra cứu.')
    return matches.pop()


def _routes(rel, start, item, codes):
    """Expand alternatives from actual FK edges. Multiple fields on a target share a route."""
    by_target, aliases = {}, {}
    for alias, lookup in item.get('lookups', {}).items():
        target = rel._target(lookup.get('schema_name'), lookup['table'])
        if not target or target == start or rel.dialect == 'clickhouse':
            raise ImportErrorDDL('Bảng tra cứu không hợp lệ hoặc không hỗ trợ JOIN.')
        if target not in rel.allowed or not rel.same_tenant(start, target):
            column = lookup['column']
            names = [alias, column, *(x for x in target if x)]
            if ('via' in lookup or alias in rel.fields[start] or alias in item.get('columns', [])
                    or column == rel.allowed.get(target)
                    or rel.fields[target].get(column, {}).get('kind') not in ('string', 'integer')
                    or any(not _name(n) or sensitive_name(n) for n in names)
                    or rel.dialect == 'postgres' and any(len(n.encode()) > 63 for n in names)):
                raise ImportErrorDDL('Nhãn tra cứu không hợp lệ hoặc chứa trường nhạy cảm.')
            code = _root_code(rel, start, target, item)
            reason = 'chưa khai báo tenant' if target not in rel.allowed else 'khác phạm vi tenant'
            codes[code] = reason
            item['dimension_labels'].pop(alias, None)
            continue
        aliases[alias] = target
        if target not in by_target:
            paths = rel.paths(start, item['tenant_column'], target, limit=12)
            by_target[target] = [[edge['local'] for edge in path] for path in paths]
    if prod(len(paths) for paths in by_target.values()) > 12:
        raise ImportErrorDDL('Có quá nhiều đường nối, hãy thu hẹp các chiều tra cứu.')
    for combination in product(*by_target.values()):
        selected = dict(zip(by_target, combination))
        lookups = {}
        for alias, target in aliases.items():
            lookup = dict(item['lookups'][alias])
            lookup.pop('via', None)
            if len(by_target[target]) > 1:
                lookup['via'] = selected[target]
            lookups[alias] = lookup
        yield {**item, 'lookups': lookups}


def _question(item, rel, start):
    fields = rel.fields[start]
    key_columns = _key_columns(rel.tables[start])
    value, metric, unit = item['value'], item['metric'], item.get('unit', '')
    dates = [c for c, field in fields.items() if _date_candidate(field, rel.dialect) and not sensitive_name(c)]
    issues = []
    if dates and not item.get('date_column'):
        issues.append('không lọc theo ngày')
    elif len(dates) > 1:
        issues.append('ngày tính kỳ ' + item['date_column'])
    currency = {'đ': 'vnd', '₫': 'vnd', 'đồng': 'vnd', '$': 'usd', '€': 'eur'}.get(unit.lower(), unit.lower())
    if metric in ('count', 'count_distinct'):
        unique = set(rel.tables[start]['primary_key']) - {item['tenant_column']} == {value}
        if fields[value]['nullable'] or not unique:
            issues.append('cách đếm ' + value + (' và bỏ qua giá trị trống' if fields[value]['nullable'] else ''))
        if currency in ('vnd', 'usd', 'eur'):
            issues.append('đơn vị ' + unit)
    else:
        def category(name):
            words = _words(name)
            if re.search(r'\b(unit price|unit cost|don gia)\b', words):
                return 'rate'
            if re.search(r'\b(units?|quantity|qty|count|so luong|pieces?|products?)\b', words):
                return 'quantity'
            if re.search(r'\b(amount|cost|total|revenue|price|pay|payment|fee|sales|money|tien|gia|usd|vnd|eur)\b', words):
                return 'money'
            return 'other'

        kind = category(value)
        alternatives = [c for c, field in fields.items() if field['kind'] in ('integer', 'number')
                        and c not in key_columns and not _identifier(c) and not sensitive_name(c)
                        and category(c) == kind]
        if metric != 'avg' and (len(alternatives) > 1 or metric != 'sum' or kind in ('other', 'rate')):
            issues.append('công thức ' + metric.upper() + '(' + value + ')')
        if kind == 'money':
            if not currency or currency not in _words(value).split() or currency not in ('vnd', 'usd', 'eur'):
                issues.append('đơn vị ' + (unit or 'chưa xác định'))
        elif kind == 'quantity' and currency in ('vnd', 'usd', 'eur'):
            issues.append('đơn vị ' + unit)
        elif kind != 'quantity' and not unit:
            issues.append('đơn vị chưa xác định')
    if issues:
        return 'Bạn xác nhận ' + ', '.join(issues)[:350] + ' cho chỉ tiêu này không?'
    return ''


def _business_question(question, options, codes):
    """Surface constraints even if the model supplied its own question."""
    prompts = []
    averages = [o['resource'] for o in options if o['resource']['metric'] == 'avg']
    if averages:
        scores = all('diem' in _words(r['label'] + ' ' + r['unit']).split() for r in averages)
        row = 'dòng có điểm' if scores else 'dòng có giá trị'
        entity = 'học sinh' if all('hoc sinh' in _words(r['grain']) for r in averages) else 'đối tượng'
        prompts.append(f'Bạn đồng ý tính AVG theo từng {row}, bỏ qua NULL? '
                       f'Nếu cần bình quân theo {entity} hoặc trọng số khác, chọn 0.')
    for option in options:
        item = option['resource']
        if 'secondary' in _words(item['table']).split():
            text = ' '.join([option['title'], item['label'], *item['keywords']])
            levels = {'thcs', 'thpt'} & set(_words(text).split())
            if len(levels) == 1:
                level = levels.pop().upper()
                prompts.append(f'Bảng trung học chưa lọc riêng {level}. Bạn chấp nhận tính cả THCS và THPT trong phạm vi được phép?')
                break
    if codes:
        detail = ', '.join(f'{code} ({reason})' for code, reason in codes.items())
        if len(detail) > 110:
            detail = 'của các bảng thiếu hoặc khác phạm vi tenant'
        prompts.append(f'Bạn chấp nhận dùng mã gốc {detail} thay nhãn?')
    # Previously reviewed options no longer contain the inaccessible lookups.
    # Keep their original warning intact on subsequent validation and build.
    missing = [prompt for prompt in prompts if prompt not in question]
    text = ' '.join([*missing, question]).strip()
    return text if len(text) <= 400 else ' '.join(prompts)


def validate_proposals(catalogs, raw):
    """Normalize suggestions without granting access. Recheck even previously saved choices."""
    try:
        envelope = _Envelope.model_validate(raw)
        relations = {sid: _relations(catalogs, sid, hints) for sid, hints in envelope.tenant_columns.items()}
        proposals, ids = [], set()
        for proposal in envelope.proposals:
            if proposal.id in ids:
                raise ImportErrorDDL('Mã đề xuất KPI bị lặp.')
            ids.add(proposal.id)
            question, options, ambiguous, codes = proposal.question, [], False, {}
            submitted = [o.model_dump(exclude_none=True) for o in proposal.options]
            index = 0
            while index < len(submitted):
                option = submitted[index]
                item = option['resource']
                rel = relations.get(item['source_id'])
                start = item.get('schema_name'), item['table']
                if not rel or rel.allowed.get(start) != item['tenant_column']:
                    raise ImportErrorDDL('Bảng và cột tenant phải khớp tenant_columns của nguồn.')
                variants = list(_routes(rel, start, item, codes))
                # A stored discriminator is accepted only with the complete ordered
                # set of alternatives. A model cannot remove an inconvenient FK.
                if any('via' in lookup for lookup in item['lookups'].values()):
                    expected = [{'title': option['title'], 'resource': v} for v in variants]
                    if submitted[index:index + len(variants)] != expected:
                        raise ImportErrorDDL('Thiếu lựa chọn hoặc đường nối không khớp khóa ngoại trong DDL.')
                    index += len(variants)
                else:
                    index += 1
                ambiguous |= len(variants) > 1
                for variant in variants:
                    if len(options) >= 12:
                        raise ImportErrorDDL('Có quá nhiều lựa chọn, hãy thu hẹp các chiều tra cứu.')
                    mapped = _mapped_resource(variant, rel.tables, rel.dialect, rel)
                    resource = Resource.model_validate(mapped)
                    if any(sensitive_name(name) for name in resource.identifiers()):
                        raise ImportErrorDDL('Đề xuất KPI chứa trường nhạy cảm.')
                    if rel.dialect == 'postgres' and any(len(x.encode()) > 63 for x in resource.identifiers()):
                        raise ImportErrorDDL('Định danh PostgreSQL phải dài tối đa 63 byte.')
                    _check_metric(variant, rel, start)
                    options.append({'title': option['title'], 'resource': variant})
            if not question:
                if ambiguous:
                    question = 'Bạn muốn nối dữ liệu theo khóa ngoại nào?'
                elif len(options) > 1:
                    question = 'Bạn chọn cách tính, đơn vị và kỳ nào cho chỉ tiêu này?'
                else:
                    question = _question(options[0]['resource'], rel, start)
            question = _business_question(question, options, codes)
            proposals.append({'id': proposal.id, 'question': question, 'options': options})
        return {'proposals': proposals, 'tenant_columns': envelope.tenant_columns}
    except ValidationError:
        raise ImportErrorDDL('Đề xuất KPI sai cấu trúc, thiếu thông tin hoặc chứa trường không được phép.') from None


def _local_file(base_dir, name):
    # Reuse the same cross-platform filename policy as the runtime SQLite connector.
    SourceSpec(source='sqlite', database=name)
    root = Path(base_dir).resolve()
    target = root.joinpath(*PureWindowsPath(name).parts).resolve()
    if target == root or not target.is_relative_to(root):
        raise ImportErrorDDL('File phải nằm trong thư mục hồ sơ quản trị.')


def _policy(rel, source):
    scopes, domains = {}, {}
    for mapping, output in ((source.scope_columns, scopes), (source.column_domains, domains)):
        for label, columns in mapping.items():
            schema, _, table = label.rpartition('.')
            key = rel._target(schema or None, table)
            if (label.startswith('.') or key not in rel.allowed or key in output or not columns
                    or len(columns) > 32 or len(columns) != len(set(columns)) or any(
                        column == rel.allowed[key] or sensitive_name(column) or not valid_identifier(column)
                        or rel.fields[key].get(column, {}).get('kind') not in ('integer', 'string') for column in columns)):
                raise ImportErrorDDL('Kiểm tra bảng, scope_columns và column_domains trong hồ sơ quản trị.')
            output[key] = columns
    return scopes, domains


def _approved(item, rel, scope_policy, column_domains, domains, suggested):
    start = item.get('schema_name'), item['table']
    scope = scope_policy.get(start)
    if not scope or rel.allowed.get(start) != item['tenant_column']:
        raise ImportErrorDDL('Bảng gốc cần tenant_columns và scope_columns khớp hồ sơ quản trị.')
    dimensions, lookups = item['dimensions'], item['lookups']
    if item['metric'] not in ('count', 'count_distinct') and item['value'] in scope:
        raise ImportErrorDDL('Không dùng cột phân quyền làm cột tính tổng, trung bình hoặc cực trị.')
    if lookups:
        args = (start, item['tenant_column'], lookups)
        approved_paths, _ = rel.compile(*args)
        if approved_paths != suggested.compile(*args)[0]:
            raise ImportErrorDDL('Tenant hoặc đường nối đã thay đổi giữa đề xuất và hồ sơ quản trị.')
        # A row restriction on a lookup must already be implied by the root grant.
        for lookup in approved_paths.values():
            bound = set(scope)
            for step in lookup['path']:
                bound = {right for left, right in zip(step['local'], step['remote']) if left in bound}
                target = step['schema_name'], step['table']
                if not bound.issuperset(scope_policy.get(target, ())):
                    raise ImportErrorDDL('Đường nối không giữ đủ scope_columns của bảng tra cứu.')
    # A grant column absent from the suggestion is available to the host only.
    columns = item.get('columns', list(dict.fromkeys([item['value'], *dimensions, *lookups])))
    approved = {**item, 'columns': columns, 'scope_columns': scope,
                'dimensions': list(dict.fromkeys([*dimensions, *scope]))}
    physical = {c: (start, c) for c in dimensions}
    for alias, lookup in lookups.items():
        target = rel._target(lookup.get('schema_name'), lookup['table'])
        physical[alias] = (target, lookup['column'])
    if not domains.keys() <= physical.keys():
        raise ImportErrorDDL('Miền chung phải tham chiếu chiều đã kiểm chứng.')
    approved['dimension_domains'] = dict(domains)
    for alias, (target, column) in physical.items():
        domain = column_domains.get(target, {}).get(column)
        if domain and approved['dimension_domains'].setdefault(alias, domain) != domain:
            raise ImportErrorDDL('Miền chung theo cột và theo chỉ tiêu không thống nhất.')
    return approved


def _bind_sources(catalogs, profile, sources):
    """Bind only to drivers that produced equivalent metadata during analysis."""
    bound = dict(catalogs)
    for sid in sources:
        if sid not in catalogs:
            raise ImportErrorDDL('Nguồn dữ liệu không có trong catalog.')
        catalog = catalogs[sid]
        hint = connection_hint(profile, sid)
        if catalog['dialect'] != 'generic':
            if hint and hint != catalog['dialect']:
                raise ImportErrorDDL(f'Loại kết nối của nguồn {sid} không khớp DDL đã phân tích. Hãy chạy lại analyze.')
            continue
        if not hint:
            raise ImportErrorDDL(f'Chưa biết hệ quản trị của nguồn {sid}. Khai báo sources.{sid}.source trong hồ sơ trước khi build.')
        candidates = catalog.get('candidates')
        if not isinstance(candidates, list) or hint not in candidates:
            raise ImportErrorDDL(f'Nguồn {sid} chưa được xác nhận có cùng kiểu cột, NULL và khóa. Hãy chạy lại analyze với hồ sơ kết nối.')
        bound[sid] = {**catalog, 'dialect': hint}
    return bound


def compile_reviewed(catalogs, raw, choices, profile, base_dir):
    """Compile only selected resources. Credentials and allowed tables come from the host."""
    reviewed = validate_proposals(catalogs, raw)
    proposals = {p['id']: p for p in reviewed['proposals']}
    if not isinstance(choices, dict) or choices.keys() - proposals.keys():
        raise ImportErrorDDL('Lựa chọn không thuộc danh sách đề xuất.')
    try:
        admin = _Profile.model_validate(profile)
        bound = _bind_sources(catalogs, profile, admin.sources)
        if bound != catalogs and validate_proposals(bound, reviewed) != reviewed:
            raise ImportErrorDDL('Loại kết nối làm thay đổi lựa chọn KPI. Hãy chạy lại analyze với hồ sơ kết nối.')
        catalogs = bound
        if admin.domains.keys() - proposals.keys():
            raise ImportErrorDDL('Miền chung khai báo cho chỉ tiêu không có trong danh sách.')
        mapping = admin.model_dump(exclude={'sources', 'domains'})
        for key in admin.keys.values():
            _local_file(base_dir, key)
        sources, compilers, policies, resources, suggested = {}, {}, {}, {}, {}
        for sid, source in admin.sources.items():
            rel = _relations(catalogs, sid, source.tenant_columns)
            spec = SourceSpec(source=rel.dialect, database=source.database)
            if spec.source == 'sqlite':
                _local_file(base_dir, spec.database)
            sources[sid] = spec.model_dump()
            compilers[sid] = (rel.dialect, rel.tables, rel)
            policies[sid] = _policy(rel, source)
            suggested[sid] = _relations(catalogs, sid, reviewed['tenant_columns'].get(sid, {}))
        for rid, proposal in proposals.items():
            choice = choices.get(rid, None if proposal['question'] else 1)
            if type(choice) is not int or not 0 <= choice <= len(proposal['options']):
                raise ImportErrorDDL('Hãy trả lời từng câu hỏi bằng số phương án hoặc 0 để bỏ qua.')
            if not choice:
                continue
            item = proposal['options'][choice - 1]['resource']
            sid = item['source_id']
            if sid not in compilers:
                raise ImportErrorDDL('Nguồn được chọn chưa có trong hồ sơ quản trị.')
            rel = compilers[sid][2]
            resources[rid] = _approved(item, rel, *policies[sid], admin.domains.get(rid, {}), suggested[sid])
        return _compile_config({**mapping, 'sources': sources, 'resources': resources}, compilers)
    except (ValidationError, OSError, RuntimeError):
        raise ImportErrorDDL('Hồ sơ quản trị không hợp lệ. Kiểm tra nguồn, khóa và đường dẫn tương đối.') from None
