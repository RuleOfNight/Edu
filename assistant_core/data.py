"""Bound, read-only operations. No table name or SQL expression comes from a user."""
import os
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path, PureWindowsPath
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .access import valid_dimension_values, valid_identifier, valid_scope
from .connectors import query


def period(cfg, previous=False):
    today = datetime.now(ZoneInfo(cfg.timezone)).date()
    start = today.replace(day=cfg.period_start_day)
    if today < start:
        start = (start.replace(day=1) - timedelta(days=1)).replace(day=start.day)
    if previous:
        return (start.replace(day=1) - timedelta(days=1)).replace(day=start.day), start
    return start, (start.replace(day=28) + timedelta(days=5)).replace(day=start.day)


def _sqlite_path(directory, filename):
    windows = PureWindowsPath(filename)
    if (directory is None or windows.anchor or ".." in windows.parts or ":" in filename
            or Path(filename).is_absolute()):
        raise ValueError("Named SQLite databases must be relative to the configuration directory")
    root = Path(directory).resolve()
    path = root.joinpath(*windows.parts).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError("SQLite database outside the configuration directory")
    return path


class _Statement:
    """Local to one request. Only configured physical identifiers and generated aliases enter SQL."""
    def __init__(self, driver, run, resource, tenant, needed):
        self.driver = driver
        self.run = run
        self.params = {}
        self.resource = resource
        self.tenant = self.bind(resource.tenant_value(tenant))
        self.names = {}
        self.invalid = {}
        self.relation = self.table(resource)
        fields = sorted(set(needed).intersection(resource.lookups))
        self.prefix = "fact." if fields else ""
        if fields:
            self.relation += " AS fact"
        for field in fields:
            self.join(field, resource.lookups[field])

    def bind(self, value):
        key = "p" + str(len(self.params))
        self.params[key] = value
        if self.driver == "sqlite":
            return ":" + key
        if self.driver == "clickhouse":
            return "{" + key + (":Int64}" if type(value) is int else ":String}")
        return f"%({key})s"

    def quote(self, name):
        if not valid_identifier(name):
            raise ValueError("Invalid identifier")
        # SQLite may treat a missing double-quoted column as a string literal.
        char = '"' if self.driver == "postgres" else "`"
        return char + name + char

    def table(self, res):
        prefix = self.quote(res.schema_name) + "." if res.schema_name is not None else ""
        return prefix + self.quote(res.table)

    def column(self, name):
        if name in self.names:
            return self.names[name]
        return self.prefix + self.quote(name)

    def exact(self, col):
        """Force exact comparisons on databases with case-insensitive collations."""
        if self.driver == "mysql":
            return f"CAST({col} AS BINARY)"
        if self.driver == "postgres":
            return f'CAST({col} AS TEXT) COLLATE "C"'
        if self.driver == "sqlite":
            return f"CAST({col} AS TEXT) COLLATE BINARY"
        return col

    def tenant_predicate(self, prefix, table):
        col = prefix + self.quote(table.tenant_column)
        if table.tenant_type == "string":
            return f"{self.exact(col)} = {self.tenant}"
        # A stale DDL must not make a text key such as 01 or 1x match integer 1.
        if self.driver == "sqlite":
            return f"typeof({col}) = 'integer' AND {col} = {self.tenant}"
        if self.driver == "mysql":
            return f"{self.exact(col)} = {self.exact(self.tenant)}"
        return f"{col} = {self.tenant}"

    def join(self, name, lookup):
        # A stale UNIQUE declaration must never multiply a fact. Keep one parent per
        # key with a count, and reject any affected result in this same SQL snapshot.
        invalid = []
        local = [self.prefix + self.quote(c) for c in lookup.path[0].local]
        for index, step in enumerate(lookup.path):
            alias = f"j{len(self.names)}_{index}"
            remote = [self.exact("p." + self.quote(c)) for c in step.remote]
            window = "PARTITION BY " + ", ".join(remote)
            keys = [f"{col} AS key{i}" for i, col in enumerate(remote)]
            outputs = (lookup.path[index + 1].local if index + 1 < len(lookup.path)
                       else [lookup.column])
            values = [f"p.{self.quote(c)} AS val{i}" for i, c in enumerate(outputs)]
            parent_tenant = self.tenant_predicate("p.", step)
            projection = ", ".join(keys + values)
            parent = (f"SELECT {projection}, COUNT(*) OVER ({window}) AS n_matches, "
                      f"ROW_NUMBER() OVER ({window}) AS row_num FROM {self.table(step)} AS p "
                      f"WHERE {parent_tenant}")
            on = " AND ".join(f"{self.exact(col)} = {alias}.key{i}" for i, col in enumerate(local))
            self.relation += (f" LEFT JOIN (SELECT * FROM ({parent}) AS ranked WHERE row_num = 1) "
                              f"AS {alias} ON {on}")
            invalid.append(f"COALESCE({alias}.n_matches, 0) <> 1")
            local = [f"{alias}.val{i}" for i in range(len(outputs))]
        self.names[name] = local[0]
        self.invalid[name] = "(" + " OR ".join(invalid) + ")"

    def predicate(self, field, values):
        col = self.column(field)
        if self.resource.dimensions[field] == "string":
            col = self.exact(col)
        expr = col + " IN (" + ", ".join(map(self.bind, values)) + ")"
        # Keep an unresolved key visible to the error check even if it would be
        # discarded by the filter. A row rejected by other scope terms stays out.
        return f"({expr} OR {self.invalid[field]})" if field in self.invalid else expr

    def run_read(self, clauses, by):
        res = self.resource
        value = self.prefix + self.quote(res.value)
        selection = {"sum": f"SUM({value})", "avg": f"AVG({value})", "min": f"MIN({value})",
                     "max": f"MAX({value})", "count": f"COUNT({value})",
                     "count_distinct": f"COUNT(DISTINCT {value})", "document": value}[res.metric]
        suffix = ""
        order = []
        if by:
            dimension = self.column(by)
            selection = f"{dimension}, {selection}"
            suffix = f" GROUP BY {dimension}"
            order.append(dimension)
            # Preserve distinct labels even under case/accent insensitive collations.
            if res.dimensions[by] == "string" and self.driver != "clickhouse":
                exact = self.exact(dimension)
                suffix += f", {exact}"
                order.append(exact)
        elif res.metric != "document":
            suffix = " HAVING COUNT(*) > 0"
        if self.invalid:
            marker = "CASE WHEN " + " OR ".join(self.invalid.values()) + " THEN 1 ELSE 0 END"
            if res.metric != "document":
                marker = f"MAX({marker})"
            selection += f", {marker}"
            if by or res.metric == "document":
                # Put errors before the row limit, even if there are >100 groups.
                order.insert(0, marker + " DESC")
        if order:
            suffix += " ORDER BY " + ", ".join(order)
        sql = f"SELECT {selection} FROM {self.relation} WHERE " + " AND ".join(clauses)
        rows = self.run(sql + suffix + " LIMIT 101", self.params)
        if self.invalid and any(row[-1] for row in rows):
            raise HTTPException(409, "Không thể tổng hợp do thiếu hoặc trùng khóa liên kết.")
        columns = ([by] if by else []) + [res.label]
        return {"columns": columns, "rows": [list(row[:len(columns)]) for row in rows[:100]],
                "more": len(rows) > 100}


class Source:
    def __init__(self, cfg, database=None, *, config_dir=None):
        self.cfg = cfg
        self.db = database or os.getenv("ASSISTANT_DB")
        self.local = cfg.source == "sqlite"
        self.config_dir = Path(config_dir).resolve() if config_dir is not None else None
        for spec in cfg.sources.values():
            if spec.source == "sqlite":
                _sqlite_path(self.config_dir, spec.database)

    def run(self, sql, params):
        if self.cfg.sources:
            raise ValueError("A resource must select a named source")
        return query(self.cfg.source, self.db, sql, params)

    def _statement(self, res, needed):
        if not self.cfg.sources:
            return _Statement(self.cfg.source, self.run, res, self.cfg.tenant_id, needed)
        spec = self.cfg.sources[res.source_id]
        database = (_sqlite_path(self.config_dir, spec.database)
                    if spec.source == "sqlite" else spec.database)
        run = partial(query, spec.source, database, source_id=res.source_id)
        return _Statement(spec.source, run, res, self.cfg.tenant_id, needed)

    def check(self):
        period(self.cfg)
        for res in self.cfg.resources.values():
            stmt = self._statement(res, res.lookups)
            fields = {res.tenant_column, *res.dimensions, *res.columns}
            if res.date_column:
                fields.add(res.date_column)
            selection = ", ".join(stmt.column(col) for col in sorted(fields))
            tenant = stmt.tenant_predicate(stmt.prefix, res)
            stmt.run(f"SELECT {selection} FROM {stmt.relation} WHERE {tenant} LIMIT 0", stmt.params)

    def read(self, ctx, name, by=None, filters=None, when="all"):
        scopes = ctx.scopes(name)
        res = self.cfg.resources.get(name)
        if (res is None or not scopes or ctx.ticket.tenant_id != self.cfg.tenant_id or
                not all(valid_scope(res, scope) for scope in scopes)):
            raise HTTPException(403)
        filters = filters or {}
        needed = {key for scope in scopes for key in scope}
        if by is not None:
            if not isinstance(by, str) or by not in res.dimensions or by not in res.columns:
                raise HTTPException(403)
            if res.metric == "document":
                raise HTTPException(422)
            needed.add(by)
        for key, value in filters.items():
            if key not in res.columns or not valid_dimension_values(res, key, [value]):
                raise HTTPException(403)
            needed.add(key)
        stmt = self._statement(res, needed)
        clauses = [stmt.tenant_predicate(stmt.prefix, res)]
        groups = ["(" + " AND ".join(stmt.predicate(k, vs) for k, vs in scope.items()) + ")"
                  for scope in scopes]
        clauses.append("(" + " OR ".join(groups) + ")")
        clauses.extend(stmt.predicate(k, [v]) for k, v in filters.items())
        if when != "all":
            if not res.date_column or when not in ("current", "previous"):
                raise HTTPException(422, "Chỉ tiêu chưa khai báo kỳ báo cáo.")
            start, end = period(self.cfg, when == "previous")
            date = stmt.prefix + stmt.quote(res.date_column)
            clauses.extend([f"{date} >= {stmt.bind(start.isoformat())}",
                            f"{date} < {stmt.bind(end.isoformat())}"])
        return stmt.run_read(clauses, by)
