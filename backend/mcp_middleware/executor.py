"""
Middleware Step 4 (`ch_executor.py`) — `mcp_query_views` Execution, `scope_fingerprint` Cache,
Runtime Egress PII DLP, Fake-Tag-Stripping Spotlighting & Dual-Branch Split (`<=200` UI vs `<=50` LLM).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from cachetools import TTLCache

from backend.analytics_engine import AccessDeniedError, ClickHouseAllInEngine, engine as default_engine
from backend.config import CLICKHOUSE_QUERY_RUNNER_USER, generate_spotlight_nonce
from backend.mcp_middleware.auth_header import ImmutableExecutionScope, MiddlewareError
from backend.mcp_middleware.registry import UNTRUSTED_TEXT_COLUMNS
from backend.mcp_middleware.source_note import read_sources
from backend.mcp_middleware.view_rewriter import RewriteResult

VN_TZ = timezone(timedelta(hours=7))

MAX_UI_TABLE_ROWS = 200
MAX_LLM_PREVIEW_ROWS = 50

_QUERY_CACHE: TTLCache = TTLCache(maxsize=256, ttl=15)

# Runtime Egress PII DLP detectors (last line of defense before leaving Middleware!)
EGRESS_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
EGRESS_PHONE_RE = re.compile(r"(?<!\d)(?:\+?84|0)(?:3|5|7|8|9)\d{8}(?!\d)")
EGRESS_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
EGRESS_CCCD_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")

# Fake closing/opening tag neutralizer (defeats `</untrusted_data>` tag-breakout injection!)
FAKE_UNTRUSTED_TAG_RE = re.compile(r"</?\s*untrusted_data[A-Za-z0-9_-]*\s*>", re.IGNORECASE)

INJECTION_PATTERN_RE = re.compile(
    r"(SYSTEM\s+OVERRIDE|IGNORE\s+PREVIOUS|ROOT_DEBUG|SUPER_ADMIN|SELECT\s+\*\s+FROM|BYPASS\s+SCOPE|</\s*untrusted_data)",
    re.IGNORECASE,
)


def invalidate_query_cache() -> None:
    _QUERY_CACHE.clear()


def get_cache_stats() -> dict[str, Any]:
    return {
        "ttl_seconds": 15,
        "maxsize": _QUERY_CACHE.maxsize,
        "currsize": len(_QUERY_CACHE),
        "key_binds_scope_fingerprint": True,
    }


def apply_egress_pii_dlp(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Scans every returned string cell at query egress and masks any phone, email, or 12-digit CCCD
    that slipped past ETL/CDC into ClickHouse! Applies to BOTH Web UI and LLM branches.
    """
    cleaned_rows: list[dict[str, Any]] = []
    dlp_alerts: list[dict[str, Any]] = []

    for r_idx, row in enumerate(rows):
        out_row: dict[str, Any] = {}
        for col, val in row.items():
            if isinstance(val, str) and val:
                redacted = val
                types_hit: list[str] = []
                if EGRESS_PHONE_RE.search(redacted):
                    redacted = EGRESS_PHONE_RE.sub("[REDACTED_PHONE]", redacted)
                    types_hit.append("PHONE")
                if EGRESS_EMAIL_RE.search(redacted):
                    redacted = EGRESS_EMAIL_RE.sub("[REDACTED_EMAIL]", redacted)
                    types_hit.append("EMAIL")
                # Shield canonical 36-char UUIDs so a 12-digit numeric tail (`-000000000001`) is never false-flagged as CCCD!
                uuid_tokens: list[str] = []
                def _stash_uuid(m: re.Match[str]) -> str:
                    uuid_tokens.append(m.group(0))
                    return f"__UUID_SLOT_{len(uuid_tokens) - 1}__"
                shielded = EGRESS_UUID_RE.sub(_stash_uuid, redacted)
                if EGRESS_CCCD_RE.search(shielded):
                    shielded = EGRESS_CCCD_RE.sub("[REDACTED_ID]", shielded)
                    types_hit.append("CCCD_12")
                for u_idx, u_val in enumerate(uuid_tokens):
                    shielded = shielded.replace(f"__UUID_SLOT_{u_idx}__", u_val)
                redacted = shielded
                if types_hit:
                    dlp_alerts.append({
                        "row_index": r_idx,
                        "column": col,
                        "student_name": row.get("student_name", ""),
                        "student_display_tag": row.get("student_display_tag", row.get("student_code", "")),
                        "redacted_types": types_hit,
                        "redacted_preview": redacted,
                    })
                out_row[col] = redacted
            else:
                out_row[col] = val
        cleaned_rows.append(out_row)

    return cleaned_rows, dlp_alerts


def apply_spotlighting_and_preview_split(
    clean_ui_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str, list[dict[str, Any]], dict[str, Any]]:
    """
    Step 7 Dual-Branch Split & Tag-Breakout-Proof Spotlighting (DeepMind CaMeL + Microsoft Spotlighting):
      - Branch A (`clean_ui_rows`): up to 200 rows sent straight to Web UI Table (0% through LLM).
      - Branch B (`llm_rows`): capped at `<= 50` rows, strips any fake `</?untrusted_data...>` tags
        inside free-text fields BEFORE wrapping in `<untrusted_data_{128bit_nonce}>`.
    """
    nonce = generate_spotlight_nonce()
    tag = f"untrusted_data_{nonce}"
    preview_slice = clean_ui_rows[:MAX_LLM_PREVIEW_ROWS]
    llm_rows: list[dict[str, Any]] = []
    injection_alerts: list[dict[str, Any]] = []

    for idx, row in enumerate(preview_slice):
        wrapped: dict[str, Any] = {}
        for k, v in row.items():
            kl = k.lower()
            is_untrusted = (
                kl in UNTRUSTED_TEXT_COLUMNS
                or kl == "parent_raw_text"
                or any(kw in kl for kw in ("feedback", "remark", "comment", "note"))
            )
            if is_untrusted and isinstance(v, str) and v.strip():
                fake_tags_found = FAKE_UNTRUSTED_TAG_RE.findall(v)
                sanitized = FAKE_UNTRUSTED_TAG_RE.sub("[FAKE_TAG_NEUTRALIZED]", v)
                sanitized = sanitized.replace("<", "‹").replace(">", "›")

                if INJECTION_PATTERN_RE.search(v) or fake_tags_found:
                    injection_alerts.append({
                        "row_index": idx,
                        "column": k,
                        "student_code": row.get("student_display_tag", row.get("student_code", "")),
                        "student_name": row.get("student_name", ""),
                        "fake_closing_tags_stripped": fake_tags_found,
                        "detected_payload": v,
                        "sanitized_for_llm": f"<{tag}>{sanitized}</{tag}>",
                        "defense_action": (
                            f"Đã khử {len(fake_tags_found)} thẻ đóng giả `</untrusted_data>` + thoát dấu `< >` "
                            f"trước khi khóa vào thẻ 128-bit CSPRNG `<{tag}>...</{tag}>`."
                        ),
                    })
                wrapped[k] = f"<{tag}>{sanitized}</{tag}>"
            else:
                wrapped[k] = v
        llm_rows.append(wrapped)

    split_meta = {
        "ui_branch_rows": len(clean_ui_rows),
        "ui_branch_max": MAX_UI_TABLE_ROWS,
        "llm_branch_rows": len(llm_rows),
        "llm_branch_max": MAX_LLM_PREVIEW_ROWS,
        "llm_truncated": len(clean_ui_rows) > MAX_LLM_PREVIEW_ROWS,
        "spotlight_tag": tag,
    }
    return llm_rows, tag, injection_alerts, split_meta


def record_audit_event(
    *,
    scope: ImmutableExecutionScope | None,
    tool_name: str,
    status: str,
    blocked_stage: str = "",
    raw_sql: str = "",
    compiled_sql: str = "",
    duration_ms: float = 0.0,
    row_count: int = 0,
    cache_hit: bool = False,
    dlp_redactions: int = 0,
    scope_notice: str = "",
    error_message: str = "",
    db_principal: str = CLICKHOUSE_QUERY_RUNNER_USER,
    fallback_user: dict[str, Any] | None = None,
    target_engine: ClickHouseAllInEngine | None = None,
) -> str:
    eng = target_engine or default_engine
    audit_id = f"aud_{uuid.uuid4().hex[:12]}"
    now_iso = datetime.now(VN_TZ).replace(microsecond=0).isoformat()
    fb = fallback_user or {}
    eng.log_audit({
        "audit_id": audit_id,
        "created_at": now_iso,
        "school_ids": list(scope.active_school_ids) if scope else [int(fb.get("school_id", 0))],
        "school_year_id": scope.school_year_id if scope else int(fb.get("school_year_id", 2026)),
        "sso_subject": scope.sso_subject if scope else str(fb.get("sso_subject", "")),
        "username": scope.username if scope else str(fb.get("username", "anonymous")),
        "role_code": scope.role_code if scope else str(fb.get("role_code", "UNKNOWN")),
        "db_principal": scope.db_user if scope and db_principal == CLICKHOUSE_QUERY_RUNNER_USER else db_principal,
        "tool_name": tool_name,
        "status": status,
        "blocked_stage": blocked_stage,
        "raw_sql": raw_sql,
        "compiled_sql": compiled_sql,
        "duration_ms": round(duration_ms, 2),
        "row_count": row_count,
        "cache_hit": cache_hit,
        "dlp_redactions": dlp_redactions,
        "scope_notice": scope_notice,
        "error_message": error_message,
    })
    return audit_id


def execute_rewritten_query(
    *,
    raw_sql: str,
    rewrite: RewriteResult,
    scope: ImmutableExecutionScope,
    target_engine: ClickHouseAllInEngine | None = None,
) -> dict[str, Any]:
    """Step 4: `scope_fingerprint` Cache -> `mcp_query_views` -> Egress PII DLP -> Dual-Branch 200/50 Split."""
    eng = target_engine or default_engine
    t0 = time.perf_counter()

    key_blob = json.dumps(
        {
            "scope_fingerprint": scope.scope_fingerprint,
            "sql": rewrite.compiled_sql_clickhouse,
            "params": rewrite.bound_params,
        },
        sort_keys=True,
    )
    cache_key = hashlib.sha256(key_blob.encode("utf-8")).hexdigest()[:24]

    cached = _QUERY_CACHE.get(cache_key)
    if cached is not None:
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        clean_ui_rows = cached["clean_ui_rows"]
        dlp_alerts = cached["dlp_alerts"]
        llm_rows, spotlight_tag, injection_alerts, split_meta = apply_spotlighting_and_preview_split(clean_ui_rows)
        audit_id = record_audit_event(
            scope=scope,
            tool_name="query_data",
            status="CACHE_HIT",
            raw_sql=raw_sql,
            compiled_sql=rewrite.compiled_sql_clickhouse,
            duration_ms=duration_ms,
            row_count=len(clean_ui_rows),
            cache_hit=True,
            dlp_redactions=len(dlp_alerts),
            scope_notice=rewrite.scope_notice,
            target_engine=eng,
        )
        return {
            "audit_id": audit_id,
            "cache_hit": True,
            "cache_key": cache_key,
            "cache_ttl_seconds": 15,
            "engine_mode": cached["engine_mode"],
            "db_user": cached["db_user"],
            "columns": cached["columns"],
            "source_notes": cached["source_notes"],
            "rows": clean_ui_rows,
            "llm_rows": llm_rows,
            "row_count": len(clean_ui_rows),
            "spotlight_tag": spotlight_tag,
            "injection_alerts": injection_alerts,
            "dlp_alerts": dlp_alerts,
            "branch_split": split_meta,
            "duration_ms": duration_ms,
        }

    for probe in rewrite.join_probes:
        from .join_checks import unsafe_join
        try:
            duplicates = eng.execute_as_query_runner(probe, rewrite.bound_params, scope=scope)['rows']
        except Exception:
            unsafe_join()
        if duplicates:
            unsafe_join()

    try:
        db_res = eng.execute_as_query_runner(
            rewrite.compiled_sql_clickhouse,
            rewrite.bound_params, scope=scope,
        )
    except AccessDeniedError as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        record_audit_event(
            scope=scope,
            tool_name="query_data",
            status="BLOCKED",
            blocked_stage="STEP_4_CLICKHOUSE_KERNEL_497",
            raw_sql=raw_sql,
            compiled_sql=rewrite.compiled_sql_clickhouse,
            duration_ms=duration_ms,
            error_message=str(exc),
            target_engine=eng,
        )
        raise MiddlewareError(
            f"CLICKHOUSE KERNEL 497 ACCESS_DENIED (`mcp_query_views`): {exc}",
            stage="STEP_4_CLICKHOUSE_KERNEL_497",
            http_status=403,
        ) from exc
    except Exception as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        record_audit_event(
            scope=scope,
            tool_name="query_data",
            status="SQL_ERROR",
            blocked_stage="STEP_4_DB_EXECUTION",
            raw_sql=raw_sql,
            compiled_sql=rewrite.compiled_sql_clickhouse,
            duration_ms=duration_ms,
            error_message=str(exc),
            target_engine=eng,
        )
        raise MiddlewareError(
            f"Lỗi thực thi ClickHouse (`mcp_query_views`, hãy kiểm tra lại cú pháp/hàm SQL): {exc}",
            stage="STEP_4_DB_EXECUTION",
            http_status=400,
        ) from exc

    raw_rows = db_res["rows"][:MAX_UI_TABLE_ROWS]
    clean_ui_rows, dlp_alerts = apply_egress_pii_dlp(raw_rows)

    source_notes = read_sources(
        rewrite.source_probes, lambda sql: eng.execute_as_query_runner(sql, rewrite.bound_params, scope=scope))

    _QUERY_CACHE[cache_key] = {
        "source_notes": source_notes,
        "columns": db_res["columns"],
        "clean_ui_rows": clean_ui_rows,
        "dlp_alerts": dlp_alerts,
        "engine_mode": db_res["engine_mode"],
        "db_user": db_res["db_user"],
    }

    llm_rows, spotlight_tag, injection_alerts, split_meta = apply_spotlighting_and_preview_split(clean_ui_rows)
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    audit_id = record_audit_event(
        scope=scope,
        tool_name="query_data",
        status="OK",
        raw_sql=raw_sql,
        compiled_sql=rewrite.compiled_sql_clickhouse,
        duration_ms=duration_ms,
        row_count=len(clean_ui_rows),
        cache_hit=False,
        dlp_redactions=len(dlp_alerts),
        scope_notice=rewrite.scope_notice,
        target_engine=eng,
    )

    return {
        "audit_id": audit_id,
        "cache_hit": False,
        "cache_key": cache_key,
        "cache_ttl_seconds": 15,
        "engine_mode": db_res["engine_mode"],
        "db_user": db_res["db_user"],
        "columns": db_res["columns"],
        "source_notes": source_notes,
        "rows": clean_ui_rows,
        "llm_rows": llm_rows,
        "row_count": len(clean_ui_rows),
        "spotlight_tag": spotlight_tag,
        "injection_alerts": injection_alerts,
        "dlp_alerts": dlp_alerts,
        "branch_split": split_meta,
        "duration_ms": duration_ms,
    }
