"""Compatibility re-export module pointing to `auth_header.py`."""

from backend.mcp_middleware.auth_header import (
    ImmutableExecutionScope as UserScopeContext,
    ImmutableExecutionScope,
    MiddlewareError,
    ScopeGrant,
    authenticate_and_load_scope,
    bind_execution_scope,
    get_current_scope,
    invalidate_scope_cache,
)

__all__ = [
    "ImmutableExecutionScope",
    "UserScopeContext",
    "MiddlewareError",
    "ScopeGrant",
    "authenticate_and_load_scope",
    "bind_execution_scope",
    "get_current_scope",
    "invalidate_scope_cache",
]
