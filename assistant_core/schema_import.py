"""Offline DDL catalog and explicit resource mapping. Never connect to the source."""
import argparse
import json
import logging
import re
import sys
from pathlib import Path, PureWindowsPath
from threading import get_ident

import sqlglot
from pydantic import ValidationError
from sqlglot import exp

from .access import Settings, SourceSpec
from .relations import ImportErrorDDL, Relations

DIALECTS = ("sqlite", "postgres", "mysql", "clickhouse")
_TYPES = {
    "integer": "TINYINT SMALLINT MEDIUMINT INT BIGINT UTINYINT USMALLINT UMEDIUMINT UINT UBIGINT SMALLSERIAL SERIAL BIGSERIAL".split(),
    "number": "DECIMAL DECIMAL32 DECIMAL64 DECIMAL128 DECIMAL256 UDECIMAL FLOAT DOUBLE REAL BIGDECIMAL".split(),
    "string": "CHAR NCHAR BPCHAR VARCHAR NVARCHAR TEXT TINYTEXT MEDIUMTEXT LONGTEXT FIXEDSTRING UUID".split(),
    "date": "DATE DATE32 TIME TIMESTAMP DATETIME DATETIME64 TIMESTAMPTZ TIMESTAMPNTZ TIMESTAMPLTZ".split(),
}


def _type_info(dtype, dialect):
    # Reconstruct type metadata from a closed set of AST fields. Enum values,
    # custom type expressions, time zone strings and comments never reach JSON.
    if not isinstance(dtype, exp.DataType):
        return "UNKNOWN", "other", True
    code = dtype.this.value
    nullable = dtype.args.get("nullable") is not False
    if code == "LOWCARDINALITY" and dtype.expressions:
        name, kind, inner_null = _type_info(dtype.expressions[0], dialect)
        return f"LowCardinality({name})", kind, nullable or inner_null
    kind = next((k for k, names in _TYPES.items() if code in names), "other")
    name = code
    if dialect == "clickhouse" and kind != "other":
        name = exp.DataType(this=dtype.this, nullable=False).sql(dialect=dialect)
    precision = [p.this.this for p in dtype.expressions if isinstance(p, exp.DataTypeParam)
                 and isinstance(p.this, exp.Literal) and not p.this.is_string and p.this.this.isdigit()]
    if precision:
        name += "(" + ",".join(precision) + ")"
    if code in {"SERIAL", "SMALLSERIAL", "BIGSERIAL"} and dialect == "postgres":
        nullable = False
    return name, kind, nullable


def _table_id(node):
    if not isinstance(node, exp.Table) or node.catalog or not isinstance(node.this, exp.Identifier):
        raise ImportErrorDDL("Cần tên bảng hoặc schema.tên_bảng.")
    return node.db or None, node.name


def _key_names(nodes):
    result = []
    for node in nodes:
        if isinstance(node, exp.Ordered):
            node = node.this
        if not isinstance(node, (exp.Identifier, exp.Column)) or not node.name:
            raise ImportErrorDDL("Khóa cần gồm tên cột trực tiếp.")
        result.append(node.name)
    return result


def _constraint(table, node, column=None):
    if isinstance(node, (exp.Constraint, exp.AddConstraint)):
        for child in node.expressions:
            _constraint(table, child)
    elif isinstance(node, (exp.PrimaryKey, exp.PrimaryKeyColumnConstraint)):
        if table["primary_key"]:
            raise ImportErrorDDL("Bảng có nhiều khai báo PRIMARY KEY.")
        table["primary_key"] = [column] if column else _key_names(node.expressions)
    elif isinstance(node, exp.UniqueColumnConstraint):
        cols = [column] if column else _key_names(node.this.expressions if node.this else node.expressions)
        table["unique_keys"].append(cols)
    elif isinstance(node, (exp.ForeignKey, exp.Reference)):
        cols = [column] if column else _key_names(node.expressions)
        target = (node if column else node.args["reference"]).this
        refs = []
        if isinstance(target, exp.Schema):
            refs, target = _key_names(target.expressions), target.this
        schema, name = _table_id(target)
        if refs and len(refs) != len(cols):
            raise ImportErrorDDL("Số cột ở hai phía FOREIGN KEY không khớp.")
        table["foreign_keys"].append({"columns": cols, "schema_name": schema,
                                      "table": name, "references": refs})


def _create(statement, dialect):
    definition = statement.this
    if not isinstance(definition, exp.Schema) or statement.expression:
        raise ImportErrorDDL("Cần CREATE TABLE với khai báo cột tường minh.")
    schema, name = _table_id(definition.this)
    table = {"name": name, "schema_name": schema, "columns": [], "primary_key": [],
             "unique_keys": [], "foreign_keys": []}
    for field in definition.expressions:
        if not isinstance(field, (exp.ColumnDef, exp.Identifier)):
            _constraint(table, field)
            continue
        dtype, kind, nullable = _type_info(field.args.get("kind"), dialect)
        for rule in field.args.get("constraints", []):
            constraint = rule.args["kind"]
            if isinstance(constraint, exp.NotNullColumnConstraint):
                nullable = bool(constraint.args.get("allow_null"))
            elif isinstance(constraint, exp.GeneratedAsIdentityColumnConstraint):
                nullable = False
            else:
                _constraint(table, constraint, field.name)
        table["columns"].append({"name": field.name, "type": dtype, "kind": kind, "nullable": nullable})
    if statement.args.get("properties"):
        for prop in statement.args["properties"].expressions:
            if isinstance(prop, exp.PrimaryKey):
                _constraint(table, prop)
    return table


def inspect_schema(sql: str, dialect: str) -> dict:
    """Read only top-level declarations. Ignore INSERTs, views, grants and comments."""
    if dialect not in DIALECTS:
        raise ImportErrorDDL("Dialect không hỗ trợ.")
    if dialect == "postgres":
        # pg_dump adds these psql-only guards around a plain SQL export.
        sql = re.sub(r"(?m)^[ \t]*\\(?:un)?restrict[ \t]+[A-Za-z0-9]+[ \t]*\r?$", "", sql)
    # Unsupported SQL may be echoed by sqlglot's warning logger.
    thread = get_ident()
    logger = logging.getLogger("sqlglot")
    def other_threads(record):
        return record.thread != thread
    logger.addFilter(other_threads)
    try:
        statements = sqlglot.parse(sql, read=dialect)
    except Exception:
        raise ImportErrorDDL("Không đọc được DDL. Kiểm tra cú pháp và --dialect.") from None
    finally:
        logger.removeFilter(other_threads)

    tables = {}
    additions = []
    for stmt in statements:
        if not stmt:
            continue
        if isinstance(stmt, exp.Command) and stmt.name.upper() in {"CREATE", "ALTER"}:
            text = str(stmt.expression)
            if re.match(r"\s*TABLE\b", text, re.I) and not re.search(r"\bOWNER\s+TO\b", text, re.I):
                raise ImportErrorDDL("Gặp khai báo bảng chưa hỗ trợ. Hãy xuất DDL schema-only.")
        if stmt.args.get("kind") != "TABLE":
            continue
        if dialect == "postgres":
            for identifier in stmt.find_all(exp.Identifier):
                if not identifier.quoted:
                    identifier.set("this", identifier.this.lower())
        if isinstance(stmt, exp.Create):
            table = _create(stmt, dialect)
            key = table["schema_name"], table["name"]
            if key in tables:
                raise ImportErrorDDL("Tên bảng trùng trong cùng schema.")
            tables[key] = table
        elif isinstance(stmt, exp.Alter):
            for action in stmt.args.get("actions", []):
                if isinstance(action, exp.AddConstraint):
                    additions.append((_table_id(stmt.this), action))
                elif not (isinstance(action, exp.AlterColumn) and action.args.get("default")):
                    raise ImportErrorDDL("Hãy cung cấp DDL cuối cùng. Chỉ hỗ trợ ALTER TABLE ADD CONSTRAINT.")
    if not tables:
        raise ImportErrorDDL("Không có CREATE TABLE hợp lệ trong file.")
    for key, action in additions:
        if key not in tables:
            raise ImportErrorDDL("ALTER TABLE thiếu CREATE TABLE tương ứng.")
        _constraint(tables[key], action)
    for table in tables.values():
        names = {col["name"] for col in table["columns"]}
        if not names or len(names) != len(table["columns"]):
            raise ImportErrorDDL("Bảng thiếu cột hoặc có tên cột trùng.")
        for key in [table["primary_key"], *table["unique_keys"], *(f["columns"] for f in table["foreign_keys"])]:
            if not names.issuperset(key):
                raise ImportErrorDDL("Khóa tham chiếu cột không tồn tại trong bảng.")
        for col in table["columns"]:
            if col["name"] in table["primary_key"] and dialect != "clickhouse":
                col["nullable"] = False
    return {"dialect": dialect, "tables": list(tables.values())}


def draft_mapping(catalog: dict) -> dict:
    """Leave identity, scope and KPI decisions to the administrator."""
    resources = {}
    for n, table in enumerate(catalog["tables"], 1):
        name = table["name"]
        item = {"table": name, "tenant_column": "tenant_id", "label": name,
                "metric": "", "value": "", "grain": "", "dimensions": [], "keywords": [name]}
        if table["schema_name"]:
            item["schema_name"] = table["schema_name"]
        resources[f"resource_{n}"] = item
    mapping = {"tenant_id": "", "issuer": "", "audience": "", "keys": {"sample": "public.pem"}}
    if catalog["dialect"] in DIALECTS:
        mapping["source"] = catalog["dialect"]
    return {**mapping, "resources": resources}


def _list_of_names(items):
    return (isinstance(items, list) and bool(items) and all(isinstance(v, str) and v for v in items)
            and len(items) == len(set(items)))


def _mapped_resource(item, tables, dialect, relations=None):
    if not isinstance(item, dict):
        raise ImportErrorDDL("Mỗi resource phải là một đối tượng.")
    if "tenant_type" in item:
        raise ImportErrorDDL("tenant_type chỉ được suy ra từ DDL.")
    if relations is None and ("lookups" in item or "source_id" in item):
        raise ImportErrorDDL("Chỉ dùng source_id và lookups với lệnh federate.")
    requests = item.get("lookups", {})
    if not isinstance(requests, dict):
        raise ImportErrorDDL("lookups phải ánh xạ tên dimension tới bảng và cột.")
    schema, name = item.get("schema_name"), item.get("table")
    if not isinstance(name, str) or (schema is not None and not isinstance(schema, str)):
        raise ImportErrorDDL("Thiếu table hoặc schema_name sai định dạng.")
    if (schema, name) not in tables:
        raise ImportErrorDDL("Không tìm thấy bảng. Kiểm tra table và schema_name.")
    fields = {c["name"]: c["kind"] for c in tables[schema, name]["columns"]}
    dims, value = item.get("dimensions"), item.get("value")
    tenant, date = item.get("tenant_column", "tenant_id"), item.get("date_column")
    if not _list_of_names(dims) and not (dims == [] and requests):
        raise ImportErrorDDL("dimensions cần ít nhất một tên cột và không được trùng.")
    names = [tenant, value, *dims] + ([date] if date is not None else [])
    if not all(isinstance(c, str) and c in fields for c in names):
        raise ImportErrorDDL("Không tìm thấy cột của tenant, value, dimensions hoặc date_column.")
    if any(s and s != s.strip() for s in [schema, name, *names]):
        raise ImportErrorDDL("Không hỗ trợ khoảng trắng ở hai đầu định danh.")
    if fields[tenant] not in ("string", "integer"):
        raise ImportErrorDDL("tenant_column phải có kiểu chuỗi hoặc số nguyên.")
    if any(fields[d] not in ("string", "integer") for d in dims):
        raise ImportErrorDDL("Mỗi dimension phải có kiểu chuỗi hoặc số nguyên.")
    # A provisional catalog can describe ISO text dates. Compilation checks the real driver.
    if date and fields[date] != "date" and not (dialect in ("generic", "sqlite") and fields[date] == "string"):
        raise ImportErrorDDL("date_column phải là ngày hoặc thời gian, hoặc chuỗi ISO trên SQLite.")
    metric = item.get("metric")
    if metric in ("sum", "avg", "min", "max"):
        if fields[value] not in ("integer", "number"):
            raise ImportErrorDDL("Chỉ tiêu này yêu cầu value kiểu số.")
    elif metric == "document":
        if fields[value] != "string":
            raise ImportErrorDDL("document yêu cầu value kiểu văn bản.")
    elif metric not in ("count", "count_distinct") or fields[value] == "other":
        raise ImportErrorDDL("metric hoặc kiểu value không được hỗ trợ.")
    dimensions = {d: fields[d] for d in dims}
    if relations is not None:
        lookups, kinds = relations.compile((schema, name), tenant, requests)
        dimensions.update(kinds)
        item = {**item, "lookups": lookups}
    columns = item.get("columns", list(dict.fromkeys([value, *dimensions])))
    if not _list_of_names(columns) or value not in columns or not set(columns) <= {value, *dimensions}:
        raise ImportErrorDDL("columns phải chứa value và chỉ được thêm cột thuộc dimensions.")
    return {**item, "tenant_column": tenant, "tenant_type": fields[tenant],
            "columns": columns, "dimensions": dimensions}


def _mapping_source(mapping):
    from .dialect import normalize_dialect

    if not isinstance(mapping, dict):
        raise ImportErrorDDL("Mapping phải là một đối tượng JSON.")
    if "sources" in mapping:
        raise ImportErrorDDL("Chỉ dùng sources với lệnh federate.")
    return normalize_dialect(mapping["source"]) if "source" in mapping else None


def build_config(catalog: dict, mapping: dict) -> dict:
    """Compile only reviewed resources. Ticket grants are configured by the host."""
    source = _mapping_source(mapping)
    dialect = catalog["dialect"]
    if dialect not in DIALECTS:
        raise ImportErrorDDL("Cần xác định hệ quản trị để build. Điền source trong mapping hoặc dùng --dialect.")
    if source and source != dialect:
        raise ImportErrorDDL("source trong mapping không khớp với dialect của schema.")
    tables = {(t["schema_name"], t["name"]): t for t in catalog["tables"]}
    return _compile_config({**mapping, "source": dialect}, {None: (dialect, tables, None)})


def _read_ddl(base_dir, filename):
    if not isinstance(filename, str) or not filename or filename != filename.strip():
        raise ImportErrorDDL("Cần đường dẫn ddl tương đối với mapping.")
    path = PureWindowsPath(filename)
    if (path.anchor or not path.parts or re.search(r'[\x00-\x1f:?#%<>|"*]', filename)
            or any(part.endswith((".", " ")) or PureWindowsPath(part).is_reserved() for part in path.parts)):
        raise ImportErrorDDL("Đường dẫn ddl phải nằm trong thư mục mapping.")
    try:
        root = Path(base_dir).resolve(strict=True)
        ddl = root.joinpath(*path.parts).resolve(strict=True)
        if not ddl.is_relative_to(root) or not ddl.is_file():
            raise ImportErrorDDL("Cần file ddl trong thư mục mapping.")
        return ddl.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError, RuntimeError):
        raise ImportErrorDDL("Không đọc được file ddl UTF-8 trong thư mục mapping.") from None


def _detect_catalog(sql, hint, *, sid=None):
    from .dialect import detect

    result = detect(sql, hint)
    if result.catalog is not None and (sid is None or result.resolved):
        return result.catalog
    options = ", ".join(result.candidates)
    if sid is not None:
        raise ImportErrorDDL(f"Cần xác định hệ quản trị cho nguồn {sid}. Điền sources.{sid}.source ({options}).")
    raise ImportErrorDDL(f"{result.reason} Dùng --dialect ({options}).")


def build_federated(mapping: dict, base_dir: Path) -> dict:
    """Resolve each resource against its own offline DDL, then discard import metadata."""
    from .connection_mode import connection_hint

    if (not isinstance(mapping, dict) or "source" in mapping
            or not isinstance(mapping.get("sources"), dict) or not mapping["sources"]):
        raise ImportErrorDDL("Cần sources không rỗng và không khai báo source ở cấp gốc.")
    sources, catalogs = {}, {}
    for sid, spec in mapping["sources"].items():
        if not isinstance(sid, str) or not re.fullmatch("[a-z][a-z0-9_]{0,31}", sid) or not isinstance(spec, dict):
            raise ImportErrorDDL("Mã nguồn hoặc định nghĩa nguồn không hợp lệ.")
        hint = connection_hint(mapping, sid)
        catalog = _detect_catalog(_read_ddl(base_dir, spec.get("ddl")), hint, sid=sid)
        try:
            config = {k: v for k, v in spec.items() if k not in ("ddl", "tenant_columns")}
            source = SourceSpec.model_validate({**config, "source": catalog["dialect"]})
        except ValidationError:
            raise ImportErrorDDL("Chỉ khai báo source, database, ddl và tenant_columns hợp lệ cho mỗi nguồn.") from None
        tables = {(t["schema_name"], t["name"]): t for t in catalog["tables"]}
        relations = Relations(source.source, tables, spec.get("tenant_columns", {}))
        catalogs[sid] = (source.source, tables, relations)
        sources[sid] = source.model_dump()
    return _compile_config({**mapping, "sources": sources}, catalogs)


def _compile_config(mapping, catalogs):
    resources = mapping.get("resources")
    if not isinstance(resources, dict) or not resources:
        raise ImportErrorDDL("Cần ít nhất một resource được duyệt.")
    keys = mapping.get("keys")
    if not isinstance(keys, dict) or not keys or any(
        not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip()
        or "\n" in v or "-----BEGIN" in v for k, v in keys.items()
    ):
        raise ImportErrorDDL("keys cần mã khóa và tên file khóa công khai.")
    compiled = {}
    for index, (rid, item) in enumerate(resources.items(), 1):
        if not isinstance(rid, str) or not re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", rid):
            raise ImportErrorDDL(f"Mã resource thứ {index} không hợp lệ.")
        try:
            sid = item.get("source_id") if isinstance(item, dict) else None
            if (sid is not None and not isinstance(sid, str)) or sid not in catalogs:
                raise ImportErrorDDL("source_id phải trỏ tới một nguồn đã khai báo.")
            dialect, tables, relations = catalogs[sid]
            compiled[rid] = _mapped_resource(item, tables, dialect, relations)
        except ImportErrorDDL as error:
            raise ImportErrorDDL(f"{rid} — {error}") from None
    try:
        settings = Settings.model_validate({"version": 1, **mapping, "resources": compiled})
    except ValidationError as error:
        issue = error.errors(include_input=False)[0]
        loc = ".".join(map(str, issue["loc"])) if issue["type"] != "extra_forbidden" else "trường thừa"
        raise ImportErrorDDL(f"Cấu hình không hợp lệ ({loc or 'Settings'}, {issue['type']}).") from None
    config = settings.model_dump(mode="json", exclude_none=True, exclude={"source"} if settings.sources else {"sources"})
    # Keep version 1 text-only configurations readable by older strict clients.
    for resource in config["resources"].values():
        if resource["tenant_type"] == "string":
            del resource["tenant_type"]
            for lookup in resource["lookups"].values():
                for step in lookup["path"]:
                    del step["tenant_type"]  # Resource validation enforces matching types.
    return config


def _distinct_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ImportErrorDDL("Mapping JSON có khóa bị lặp.")
    return obj


def main(argv=None):
    from .dialect import normalize_dialect

    parser = argparse.ArgumentParser(prog="python -m assistant_core.schema_import",
                                     description="Đọc DDL UTF-8 ngoại tuyến, không thực thi SQL.")
    commands = parser.add_subparsers(dest="action", required=True)
    for action, help_text in [("inspect", "Liệt kê bảng, cột và khóa trong DDL."),
                              ("draft", "Tạo mapping trống để quản trị viên duyệt và điền."),
                              ("build", "Kiểm tra mapping và xuất config.json cho Core."),
                              ("federate", "Biên dịch nhiều nguồn và suy luận JOIN an toàn từ DDL.")]:
        cmd = commands.add_parser(action, help=help_text, description=help_text)
        if action != "federate":
            cmd.add_argument("file", metavar="FILE", type=Path, help="File SQL có CREATE TABLE.")
            cmd.add_argument("--dialect", type=normalize_dialect, choices=DIALECTS,
                             help="Tùy chọn. Mặc định tự nhận từ DDL hoặc source trong mapping khi build.")
        if action in ("build", "federate"):
            cmd.add_argument("--mapping", required=True, type=Path, help="Mapping JSON đã duyệt.")
        cmd.add_argument("--out", required=True, type=Path, help="File JSON mới. Không ghi đè.")
    args = parser.parse_args(argv)
    try:
        if args.action in ("build", "federate"):
            mapping = json.loads(args.mapping.read_text(encoding="utf-8-sig"), object_pairs_hook=_distinct_keys)
        if args.action == "federate":
            result = build_federated(mapping, args.mapping.parent)
        else:
            hint = args.dialect
            if args.action == "build" and not hint:
                hint = _mapping_source(mapping)
            result = _detect_catalog(args.file.read_text(encoding="utf-8-sig"), hint)
            if args.action == "draft":
                result = draft_mapping(result)
            elif args.action == "build":
                result = build_config(result, mapping)
        data = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        with args.out.open("xb") as output:
            output.write(data)
    except FileExistsError:
        parser.error("File đầu ra đã tồn tại. Hãy chọn --out khác.")
    except ImportErrorDDL as error:
        parser.error(str(error))
    except json.JSONDecodeError as error:
        parser.error(f"Mapping JSON không hợp lệ tại dòng {error.lineno}, cột {error.colno}.")
    except (OSError, UnicodeError):
        parser.error("Không đọc hoặc ghi được file. Kiểm tra đường dẫn, quyền và mã hóa UTF-8.")
    if args.action == "draft":
        if "source" not in result:
            print("Có thể chọn hệ quản trị khi build bằng source trong mapping hoặc --dialect.", file=sys.stderr)
        print("Cần duyệt mapping, xóa bảng không dùng, điền tenant, issuer, audience, keys, metric, value, grain và dimensions trước khi build.", file=sys.stderr)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    main()
