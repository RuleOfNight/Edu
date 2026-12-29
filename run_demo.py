#!/usr/bin/env python3
"""Launcher for Hệ thống Giáo dục Liên cấp Sao Khuê — All-in-ClickHouse v5 MCP & RAG Live Demo."""

import os

import uvicorn

if __name__ == "__main__":
    print("=" * 76)
    print("  Sao Khuê Edu Group — All-in-ClickHouse v5 MCP Policy & Hierarchical RAG")
    print("  Web UI  : http://127.0.0.1:8000")
    print("  MCP API : http://127.0.0.1:8000/mcp  (Stateless JSON-RPC 2.0 HTTP)")
    print("  OpenAPI : http://127.0.0.1:8000/docs")
    print("=" * 76)
    # Opt in to local account selection only for this loopback demo launcher.
    os.environ.setdefault('MCP_SCHOOL_DEMO', '1')
    os.environ['MCP_CLICKHOUSE_DEMO'] = '1'
    uvicorn.run("backend.app:app", host="127.0.0.1", port=8000, reload=False)
