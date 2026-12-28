"""
Single-Source-of-Truth Semantic Registry Loader (`semantic_registry.yaml`).
Eliminates schema drift across ClickHouse Views, `sqlglot` AST Column Whitelist,
Egress PII/Spotlighting policy, and the fixed LLM System Prompt Prefix (90% KV Cache).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REGISTRY_YAML_PATH = Path(__file__).resolve().parent / "semantic_registry.yaml"

_RAW_REG: dict[str, Any] = yaml.safe_load(REGISTRY_YAML_PATH.read_text(encoding="utf-8"))

REGISTRY_VERSION: str = str(_RAW_REG.get("version", "1.0-v1-simplified"))
BUSINESS_DEFINITIONS: dict[str, dict[str, Any]] = _RAW_REG.get("business_definitions", {})
UNAVAILABLE_MEASURES: dict[str, dict[str, str]] = _RAW_REG.get("unavailable_measures", {})
FORBIDDEN_HIDDEN_COLUMNS: set[str] = {
    str(c).lower() for c in _RAW_REG.get("forbidden_hidden_columns", [])
}

VIRTUAL_TABLES: dict[str, dict[str, Any]] = {}
VIRTUAL_TABLE_TO_VIEW: dict[str, str] = {}
VIRTUAL_TABLE_TO_DOMAINS: dict[str, list[str]] = {}
TERM_SCOPED_VIEWS: set[str] = set()
ALLOWED_COLUMNS_BY_VTABLE: dict[str, set[str]] = {}
ALL_ALLOWED_COLUMNS: set[str] = set()
UNTRUSTED_TEXT_COLUMNS: set[str] = set()

raw_vtables: dict[str, Any] = _RAW_REG.get("virtual_tables", {})

for vt_name, vt_meta in raw_vtables.items():
    if "inherit_columns_from" in vt_meta:
        parent_cols = dict(raw_vtables[vt_meta["inherit_columns_from"]]["columns"])
    else:
        parent_cols = dict(vt_meta.get("columns", {}))

    view_full = str(vt_meta["clickhouse_view"])
    view_short = view_full.split(".")[-1]

    context = vt_meta.get("context", "tenant")
    if context not in {"school", "tenant"}:
        raise ValueError(f"Unknown view context for {vt_name}: {context}")
    term_scoped = bool(vt_meta.get("term_scoped", context == "school"))
    if term_scoped and context != "school":
        raise ValueError(f"Only school views accept term_scoped: {vt_name}")
    VIRTUAL_TABLES[vt_name] = {
        "name": vt_name,
        "clickhouse_view": view_full,
        "view_short": view_short,
        "domains": list(vt_meta.get("domains", [])),
        "term_scoped": term_scoped,
        "description": str(vt_meta.get("description", "")),
        "summary": str(vt_meta.get("summary", "")),
        "title": str(vt_meta.get("title", "")),
        "aliases": vt_meta.get("aliases", []),
        "context": context,
        "columns": parent_cols,
    }
    VIRTUAL_TABLE_TO_VIEW[vt_name] = view_short
    VIRTUAL_TABLE_TO_DOMAINS[vt_name] = list(vt_meta.get("domains", []))
    if term_scoped:
        TERM_SCOPED_VIEWS.add(view_short)

    col_set = {c.lower() for c in parent_cols}
    ALLOWED_COLUMNS_BY_VTABLE[vt_name] = col_set
    ALL_ALLOWED_COLUMNS.update(col_set)

    for col_name, col_spec in parent_cols.items():
        if isinstance(col_spec, dict) and col_spec.get("untrusted_text"):
            UNTRUSTED_TEXT_COLUMNS.add(col_name.lower())


from .discovery import discover, build_index, search, join_hints
import copy

_CONFIGURED = copy.deepcopy(VIRTUAL_TABLES)
_INDEX = build_index(VIRTUAL_TABLES)


def refresh_live_schema_from_clickhouse(ch_engine: Any) -> int:
    """Run at initialization before accepting requests. YAML can narrow a projection."""
    global _INDEX
    found = discover(ch_engine)
    tables = {}
    names = {v['view_short']: name for name,v in _CONFIGURED.items()}
    for view, meta in found.items():
        name = names.get(view, view[2:])
        if name in _CONFIGURED and view not in names:
            continue
        base = _CONFIGURED.get(name)
        if base and (base['context'],base['term_scoped']) != (meta['context'],meta['term_scoped']):
            continue
        columns = {}
        for col,dtype in meta['columns'].items():
            if base and col not in base['columns']:
                continue
            spec = base['columns'][col] if base else {'desc':col.replace('_',' '), 'untrusted_text':'String' in dtype}
            columns[col] = dict(spec, type=dtype)
        if columns:
            tables[name] = dict(base or meta, name=name, clickhouse_view='ai_mcp.'+view,
                                view_short=view, columns=columns, discovered=not bool(base))
    for store in (VIRTUAL_TABLES,VIRTUAL_TABLE_TO_VIEW,VIRTUAL_TABLE_TO_DOMAINS,TERM_SCOPED_VIEWS,
                  ALLOWED_COLUMNS_BY_VTABLE,ALL_ALLOWED_COLUMNS,UNTRUSTED_TEXT_COLUMNS):
        store.clear()
    for name,t in tables.items():
        VIRTUAL_TABLES[name]=t
        VIRTUAL_TABLE_TO_VIEW[name]=t['view_short']
        VIRTUAL_TABLE_TO_DOMAINS[name]=t['domains']
        if t['term_scoped']:
            TERM_SCOPED_VIEWS.add(t['view_short'])
        ALLOWED_COLUMNS_BY_VTABLE[name]=set(t['columns'])
        ALL_ALLOWED_COLUMNS.update(t['columns'])
        UNTRUSTED_TEXT_COLUMNS.update(k for k,v in t['columns'].items() if v.get('untrusted_text'))
    _INDEX = build_index(tables)
    return sum(len(t['columns']) for t in tables.values())


def search_schema(allowed, query, limit=3):
    return search(_INDEX, [n for n in allowed if n in VIRTUAL_TABLES], query, limit)


def relevant(allowed, query, limit=5):
    return list(search_schema(allowed, query, limit))


def _short_ch_type(t: str) -> str:
    if not t:
        return ""
    s = t.strip()
    nullable = False
    if s.startswith("Nullable(") and s.endswith(")"):
        nullable = True
        s = s[9:-1]
    if s.startswith("Array(") and s.endswith(")"):
        inner = _short_ch_type(s[6:-1])
        return f"[{inner}]"
    mapping = {
        "UInt8": "u8", "UInt16": "u16", "UInt32": "u32", "UInt64": "u64",
        "Int8": "i8", "Int16": "i16", "Int32": "i32", "Int64": "i64",
        "Float32": "f32", "Float64": "f64", "String": "str", "DateTime": "dt", "Date": "date",
    }
    short = mapping.get(s, s)
    return f"{short}?" if nullable else short


def build_pruned_schema_prompt_block(allowed_vtables: list[str] | None = None) -> str:
    """Describe every authorized source, independent of the wording of a request."""
    allowed = set(VIRTUAL_TABLES if allowed_vtables is None else allowed_vtables)
    permitted = {k: v for k, v in VIRTUAL_TABLES.items() if k in allowed}
    if not permitted:
        return "No permitted SQL tables."
    lines = ["Authorized tables and columns (? nullable):"]
    signatures = {}
    for name, table in permitted.items():
        description = table.get("summary") or table["description"]
        view = table["clickhouse_view"].split(".")[-1]
        columns = []
        for key, spec in table["columns"].items():
            dtype = spec.get("type", "")
            columns.append(f"{key}:{_short_ch_type(dtype)}" if dtype else key)
        signature = tuple(columns)
        fields = f"same columns as {signatures[signature]}" if signature in signatures else ",".join(columns)
        signatures.setdefault(signature, name)
        lines.append(f"- {name} ({description}): {fields}")
    return "\n".join(lines)


def build_canonical_schema_prompt_block() -> str:
    return build_pruned_schema_prompt_block()


def authorized_tables(scope: Any) -> list[str]:
    return [name for name in VIRTUAL_TABLES if scope.allowed_school_ids_for_vtable(name)]


def has_school_context(tables: list[str]) -> bool:
    return any(VIRTUAL_TABLES[name].get("context") == "school" for name in tables)


def describe_data(allowed: list[str], requested: list[str], definitions: list[str], query: str = "") -> dict[str, Any]:
    """Restrict both search and explicit table requests to the authorized catalog."""
    visible = set(allowed).intersection(VIRTUAL_TABLES)
    selected = visible.intersection(requested) if requested else visible
    result: dict[str, Any] = {"tables": {}, "definitions": {}}
    if query:
        matches = search_schema([n for n in allowed if n in selected], query)
        requested = list(matches)
        selected = set(requested)
        result.update(ranked=requested, matched_columns=matches,
                      join_hints=join_hints(VIRTUAL_TABLES, requested))
    if not selected:
        return result
    for name in requested if query else VIRTUAL_TABLES:
        table = VIRTUAL_TABLES[name]
        if name not in selected or (definitions and not requested):
            continue
        if not requested:
            result["tables"][name] = {"description": table.get("summary") or table["description"]}
            continue
        keys = list(table["columns"])
        if query:
            # A search is a preview. Exact tables= lookups retain the complete contract.
            focus = matches[name] or keys[:4]
            keys = list(dict.fromkeys([*focus, *(k for k in keys if k.endswith('_id'))]))[:10]
        columns = {}
        for key in keys:
            spec = table["columns"][key]
            columns[key] = {
                "type": spec.get("type", ""),
                "description": spec.get("desc") or spec.get("description", ""),
                **{k: spec[k] for k in ("unit", "values") if k in spec},
            }
        result["tables"][name] = {"description": table.get("description", ""), "columns": columns}
        if len(keys) < len(table["columns"]):
            result["tables"][name]["columns_truncated"] = True
    # Listing field meanings alone must not prime the model with unrelated metrics.
    if not requested or definitions:
        for name, spec in BUSINESS_DEFINITIONS.items():
            targets = selected.intersection(spec.get("tables", []))
            if not targets or (definitions and name not in definitions):
                continue
            entry = {"label": spec.get("label", name), "tables": sorted(targets)}
            if definitions and "sql_rule" in spec:
                entry.update(sql_rule=spec["sql_rule"], formula=spec["formula"], use=f"quy_uoc('{name}')")
                if spec.get("per"):
                    entry["group_or_filter_by"] = spec["per"]
            result["definitions"][name] = entry
    return result
