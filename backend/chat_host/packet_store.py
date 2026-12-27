"""
Wire-Level Packet & Trace Capture Store.
Captures every HTTP request, JWT header decode, LLM prompt/response, MCP JSON-RPC 2.0 frame,
Middleware 4-Step pipeline stage, SQL Before/After diff, and OLAP result row for full inspection
and downloadable `.json` export in the Web Demo UI.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

VN_TZ = timezone(timedelta(hours=7))


class PacketStore:
    def __init__(self, max_packets: int = 800, max_traces: int = 100) -> None:
        self._lock = threading.RLock()
        self._packets: deque[dict[str, Any]] = deque(maxlen=max_packets)
        self._traces: dict[str, dict[str, Any]] = {}
        self._trace_order: deque[str] = deque(maxlen=max_traces)
        self._global_seq = 0

    def start_trace(self, *, source: str, username: str, role_code: str, summary: str) -> str:
        trace_id = f"trc_{uuid.uuid4().hex[:10]}"
        now_iso = datetime.now(VN_TZ).replace(microsecond=0).isoformat()
        with self._lock:
            if len(self._trace_order) == self._trace_order.maxlen:
                oldest = self._trace_order[0]
                self._traces.pop(oldest, None)
            self._trace_order.append(trace_id)
            self._traces[trace_id] = {
                "trace_id": trace_id,
                "created_at": now_iso,
                "source": source,
                "username": username,
                "role_code": role_code,
                "summary": summary,
                "packets": [],
            }
        return trace_id

    def add_packet(
        self,
        *,
        trace_id: str,
        direction: str,
        layer: str,
        protocol: str,
        endpoint: str,
        status: str,
        http_status: int | None = None,
        duration_ms: float = 0.0,
        headers: dict[str, Any] | None = None,
        payload: Any = None,
        summary: str = "",
    ) -> dict[str, Any]:
        now_iso = datetime.now(VN_TZ).isoformat(timespec="milliseconds")
        try:
            serialized = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            payload_bytes = len(serialized)
        except Exception:
            payload_bytes = len(str(payload).encode("utf-8"))

        with self._lock:
            self._global_seq += 1
            trace = self._traces.get(trace_id)
            local_seq = (len(trace["packets"]) + 1) if trace else 1
            pkt = {
                "packet_id": f"pkt_{self._global_seq:05d}",
                "global_seq": self._global_seq,
                "seq": local_seq,
                "trace_id": trace_id,
                "timestamp": now_iso,
                "direction": direction,
                "layer": layer,
                "protocol": protocol,
                "endpoint": endpoint,
                "status": status,
                "http_status": http_status,
                "duration_ms": round(duration_ms, 2),
                "payload_bytes": payload_bytes,
                "summary": summary,
                "headers": headers or {},
                "payload": payload,
            }
            self._packets.appendleft(pkt)
            if trace is not None:
                trace["packets"].append(pkt)
            return pkt

    def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        with self._lock:
            tr = self._traces.get(trace_id)
            return json.loads(json.dumps(tr, default=str)) if tr else None

    def list_recent_packets(self, limit: int = 120) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._packets)[:limit]

    def list_recent_traces(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(reversed(self._trace_order))[:limit]
            out = []
            for tid in ids:
                tr = self._traces.get(tid)
                if tr:
                    out.append({
                        "trace_id": tr["trace_id"],
                        "created_at": tr["created_at"],
                        "source": tr["source"],
                        "username": tr["username"],
                        "role_code": tr["role_code"],
                        "summary": tr["summary"],
                        "packet_count": len(tr["packets"]),
                        "total_bytes": sum(p["payload_bytes"] for p in tr["packets"]),
                    })
            return out


packet_store = PacketStore()
