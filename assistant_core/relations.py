"""Compile reviewed dimensions to unambiguous, many-to-one, tenant-scoped joins."""
from collections import defaultdict

from .access import valid_identifier


class ImportErrorDDL(ValueError):
    """Safe diagnostic that contains neither SQL fragments nor mapping values."""


def _name(value):
    return isinstance(value, str) and value == value.strip() and valid_identifier(value)


def _compatible(left, right):
    if not left or not right or left["kind"] != right["kind"]:
        return False
    # PostgreSQL UUIDs bind as text parameters but cannot be equated to a text column.
    return left["kind"] in ("string", "integer") and (left["type"] == "UUID") == (right["type"] == "UUID")


class Relations:
    def __init__(self, dialect, tables, tenant_columns, *, reviewed=False):
        self.reviewed = reviewed
        self.dialect, self.tables = dialect, tables
        self.fields = {key: {c["name"]: c for c in table["columns"]} for key, table in tables.items()}
        self.by_name = defaultdict(list)
        for key in tables:
            self.by_name[key[1]].append(key)
        if not isinstance(tenant_columns, dict):
            raise ImportErrorDDL("tenant_columns phải ánh xạ bảng tới cột tenant.")
        self.allowed = {}
        for label, column in tenant_columns.items():
            if not isinstance(label, str) or label.startswith(".") or not _name(column):
                raise ImportErrorDDL("Định danh không hợp lệ trong tenant_columns.")
            schema, _, name = label.rpartition(".")
            key = self._target(schema or None, name)
            if not key or key in self.allowed or self.fields[key].get(column, {}).get("kind") not in ("string", "integer"):
                raise ImportErrorDDL("tenant_columns cần bảng xác định duy nhất và cột tenant kiểu chuỗi hoặc số nguyên.")
            self.allowed[key] = column

    def _target(self, schema, name):
        if not _name(name) or (schema is not None and not _name(schema)):
            return None
        if schema is not None:
            return (schema, name) if (schema, name) in self.tables else None
        matches = self.by_name.get(name, ())
        return matches[0] if len(matches) == 1 else None

    def _tenant_domain(self, key, column):
        table = self.tables[key]
        for fk in table["foreign_keys"]:
            if fk["columns"] == [column]:
                parent = self._target(fk["schema_name"], fk["table"])
                if parent:
                    return parent, fk["references"] or self.tables[parent]["primary_key"]
        if table["primary_key"] == [column]:
            return key, [column]

    def same_tenant(self, start, target, tenant=None):
        """Match tenant domains even when the business FK omits the tenant."""
        left = tenant or self.allowed.get(start)
        right = self.allowed.get(target)
        field = self.fields[start].get(left)
        if not _compatible(field, self.fields[target].get(right)):
            return False
        origin = self._tenant_domain(start, left)
        destination = self._tenant_domain(target, right)
        if origin and destination:
            return origin == destination
        # Existing text policies can map differently named tenant columns.
        return field["kind"] == "string" or left == right

    def _edges(self, child, tenants):
        for fk in self.tables[child]["foreign_keys"]:
            parent = self._target(fk["schema_name"], fk["table"])
            if parent not in tenants:
                continue
            table = self.tables[parent]
            local = fk["columns"]
            remote = fk["references"] or table["primary_key"]
            if not remote or len(local) != len(remote) or len(set(local)) != len(local):
                continue
            keys = [table["primary_key"], *table["unique_keys"]]
            if len(set(remote)) != len(remote) or not any(
                    len(remote) == len(key) and set(remote) == set(key) for key in keys):
                continue
            if not all(_name(a) and _name(b) and (a == tenants[child]) == (b == tenants[parent])
                       and _compatible(self.fields[child].get(a), self.fields[parent].get(b))
                       for a, b in zip(local, remote)):
                continue
            yield parent, {"table": parent[1], "schema_name": parent[0], "tenant_column": tenants[parent],
                           "tenant_type": self.fields[parent][tenants[parent]]["kind"], "local": local, "remote": remote}

    def paths(self, start, tenant, target, limit=1):
        if start == target or self.dialect == "clickhouse":
            raise ImportErrorDDL("Không hỗ trợ tự nối hoặc suy luận JOIN từ khóa ClickHouse.")
        tenants = {**self.allowed, start: tenant}
        paths = []

        def visit(child, seen, steps):
            if len(steps) == 4:
                return
            for parent, edge in self._edges(child, tenants):
                if parent in seen:
                    raise ImportErrorDDL("Phát hiện chu kỳ khóa ngoại trong đường JOIN.")
                if (not self.same_tenant(start, parent, tenant)
                        or not self.same_tenant(child, parent, tenants[child])):
                    continue
                if parent == target:
                    if len(paths) >= limit:
                        raise ImportErrorDDL("Có nhiều đường JOIN hợp lệ đến cùng bảng, vượt giới hạn cho phép.")
                    paths.append([*steps, edge])
                else:
                    visit(parent, seen | {parent}, [*steps, edge])

        visit(start, {start}, [])
        if not paths:
            raise ImportErrorDDL("Không có đường JOIN 1–4 bước qua FK tới đủ khóa PRIMARY KEY hoặc UNIQUE có tenant.")
        return paths

    def compile(self, start, tenant, requests):
        if self.allowed.get(start, tenant) != tenant:
            raise ImportErrorDDL("tenant_column không khớp tenant_columns của bảng gốc.")
        lookups, kinds, paths = {}, {}, {}
        fields = {"schema_name", "table", "column"}
        if self.reviewed:
            fields.add("via")
        for alias, item in requests.items():
            if not _name(alias) or alias in self.fields[start]:
                raise ImportErrorDDL("Tên lookup không hợp lệ hoặc trùng cột gốc.")
            if not isinstance(item, dict) or item.keys() - fields:
                raise ImportErrorDDL("Lookup chỉ nhận table, column và schema_name.")
            target = self._target(item.get("schema_name"), item.get("table"))
            column = item.get("column")
            if target not in self.allowed or not _name(column):
                raise ImportErrorDDL("Kiểm tra bảng lookup, column và tenant_columns.")
            kind = self.fields[target].get(column, {}).get("kind")
            if kind not in ("string", "integer") or column == self.allowed[target]:
                raise ImportErrorDDL("Cần cột lookup kiểu chuỗi hoặc số nguyên khác cột tenant.")
            if target not in paths:
                paths[target] = self.paths(start, tenant, target, limit=12 if self.reviewed else 1)
            matches = paths[target]
            if "via" in item:
                matches = [path for path in matches if [edge["local"] for edge in path] == item["via"]]
            if len(matches) != 1:
                raise ImportErrorDDL("Cần chọn một đường JOIN duy nhất bằng các khóa ngoại có thật.")
            lookups[alias] = {"column": column, "path": matches[0]}
            kinds[alias] = kind
        return lookups, kinds
