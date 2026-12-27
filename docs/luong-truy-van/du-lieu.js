// Kết quả SELECT và đoạn mã đối chiếu tại thời điểm soạn tài liệu. G1 là bí danh.
const sample = {
  "lan": {
    "user": "mcp_q_0d2d90737a08afe201e9102c54b48ff1c4c18c3f1eb84118b4ad8d20963c9c49_2026_101-7102",
    "fp": "b11ff0fd83db210fbd4c",
    "sub": "thilan.tran@saokhue.edu.vn",
    "rights": [
      [
        "diem_hs_kqht",
        "CLASS",
        10101,
        "",
        0
      ],
      [
        "diem_mon_thcs_thpt",
        "CLASS",
        10101,
        "",
        201
      ],
      [
        "diem_mon_thcs_thpt",
        "CLASS",
        10102,
        "",
        202
      ],
      [
        "nhanxet_gvcn_thcs_thpt",
        "CLASS",
        10101,
        "",
        0
      ],
      [
        "nhanxet_tuan",
        "CLASS",
        10101,
        "",
        0
      ],
      [
        "rubric_he_daotao",
        "CLASS",
        10101,
        "",
        0
      ],
      [
        "rubric_he_daotao",
        "CLASS",
        10102,
        "",
        0
      ]
    ]
  },
  "tuan": {
    "user": "mcp_q_1f745e3b32569b0d04b5f46be2c2d40291e7c6ce7a5b6dcead9963d17ced4afc_2026_101-7101",
    "fp": "c6b24eb9bedd5105a277",
    "sub": "minhtuan.nguyen@saokhue.edu.vn",
    "rights": [
      [
        "diem_hs_kqht",
        "CLASS",
        10122,
        "",
        0
      ],
      [
        "diem_hs_kqht",
        "CLASS",
        10151,
        "",
        0
      ],
      [
        "diem_mon_th",
        "CLASS",
        10121,
        "",
        108
      ],
      [
        "diem_mon_th",
        "CLASS",
        10122,
        "",
        108
      ],
      [
        "diem_mon_th",
        "CLASS",
        10151,
        "",
        108
      ],
      [
        "diem_mon_th",
        "MOVING",
        0,
        "G1",
        106
      ],
      [
        "nhanxet_gvcn_th",
        "CLASS",
        10122,
        "",
        0
      ],
      [
        "nhanxet_gvcn_th",
        "CLASS",
        10151,
        "",
        0
      ],
      [
        "nhanxet_tuan",
        "CLASS",
        10122,
        "",
        0
      ],
      [
        "nhanxet_tuan",
        "CLASS",
        10151,
        "",
        0
      ],
      [
        "rubric_he_daotao",
        "CLASS",
        10121,
        "",
        0
      ],
      [
        "rubric_he_daotao",
        "CLASS",
        10122,
        "",
        0
      ],
      [
        "rubric_he_daotao",
        "CLASS",
        10151,
        "",
        0
      ]
    ]
  },
  "sql": {
    "score": [
      "SELECT subject_name,count() AS n FROM subject_scores WHERE term_id=1 AND classroom_id=10102 AND school_year_id=2026 GROUP BY subject_name",
      "SELECT\n  subject_name,\n  count() AS n\nFROM ai_mcp.v_subject_scores(\n  p_school_ids = {t0_schools:Array(UInt32)},\n  p_auth_year_id = {ctx_year:UInt32},\n  p_year_ids = {t0_years:Array(UInt32)},\n  p_term_ids = {t0_terms:Array(UInt8)}\n)\nWHERE\n  term_id = 1 AND classroom_id = 10102 AND school_year_id = 2026\nGROUP BY\n  subject_name\nLIMIT 200",
      {
        "ctx_year": 2026,
        "t0_schools": [
          101
        ],
        "t0_years": [
          2026
        ],
        "t0_terms": [
          1
        ]
      },
      [
        {
          "subject_name": "Toán Song Ngữ (Mathematics)",
          "n": 12
        }
      ]
    ],
    "weekly": [
      "SELECT classroom_name,count() AS n FROM weekly_remarks WHERE classroom_id IN (10101,10102) AND school_year_id=2026 GROUP BY classroom_name",
      "SELECT\n  classroom_name,\n  count() AS n\nFROM ai_mcp.v_weekly_remarks(\n  p_school_ids = {t0_schools:Array(UInt32)},\n  p_auth_year_id = {ctx_year:UInt32},\n  p_year_ids = {t0_years:Array(UInt32)}\n)\nWHERE\n  classroom_id IN (10101, 10102) AND school_year_id = 2026\nGROUP BY\n  classroom_name\nLIMIT 200",
      {
        "ctx_year": 2026,
        "t0_schools": [
          101
        ],
        "t0_years": [
          2026
        ]
      },
      [
        {
          "classroom_name": "10A1",
          "n": 36
        }
      ]
    ],
    "missing": [
      "SELECT count() AS n FROM hierarchy_rollup WHERE school_year_id=2026 AND term_id IN (1,2) AND subject_id=106 AND is_moving_class=1",
      "SELECT\n  count() AS n\nFROM ai_mcp.v_hierarchy_rollup(\n  p_school_ids = {t0_schools:Array(UInt32)},\n  p_auth_year_id = {ctx_year:UInt32},\n  p_year_ids = {t0_years:Array(UInt32)},\n  p_term_ids = {t0_terms:Array(UInt8)}\n)\nWHERE\n  school_year_id = 2026\n  AND term_id IN (1, 2)\n  AND subject_id = 106\n  AND is_moving_class = 1\nLIMIT 200",
      {
        "ctx_year": 2026,
        "t0_schools": [
          101
        ],
        "t0_years": [
          2026
        ],
        "t0_terms": [
          1,
          2
        ]
      },
      [
        {
          "n": 0
        }
      ]
    ],
    "detail": [
      "SELECT classroom_id,term_id,count() AS n FROM subject_scores WHERE school_year_id=2026 AND term_id IN (1,2) AND subject_id=106 AND is_moving_class=1 GROUP BY classroom_id,term_id ORDER BY classroom_id,term_id",
      "SELECT\n  classroom_id,\n  term_id,\n  count() AS n\nFROM ai_mcp.v_subject_scores(\n  p_school_ids = {t0_schools:Array(UInt32)},\n  p_auth_year_id = {ctx_year:UInt32},\n  p_year_ids = {t0_years:Array(UInt32)},\n  p_term_ids = {t0_terms:Array(UInt8)}\n)\nWHERE\n  school_year_id = 2026\n  AND term_id IN (1, 2)\n  AND subject_id = 106\n  AND is_moving_class = 1\nGROUP BY\n  classroom_id,\n  term_id\nORDER BY\n  classroom_id,\n  term_id\nLIMIT 200",
      {
        "ctx_year": 2026,
        "t0_schools": [
          101
        ],
        "t0_years": [
          2026
        ],
        "t0_terms": [
          1,
          2
        ]
      },
      [
        {
          "classroom_id": 10121,
          "term_id": 1,
          "n": 3
        },
        {
          "classroom_id": 10121,
          "term_id": 2,
          "n": 3
        },
        {
          "classroom_id": 10122,
          "term_id": 1,
          "n": 3
        },
        {
          "classroom_id": 10122,
          "term_id": 2,
          "n": 3
        },
        {
          "classroom_id": 10151,
          "term_id": 1,
          "n": 3
        },
        {
          "classroom_id": 10151,
          "term_id": 2,
          "n": 3
        },
        {
          "classroom_id": 10152,
          "term_id": 1,
          "n": 3
        },
        {
          "classroom_id": 10152,
          "term_id": 2,
          "n": 3
        }
      ]
    ]
  }
};
const source = {
  "policy": [
    "clickhouse/init_clickhouse.sql",
    434,
    446,
    "CREATE ROW POLICY OR REPLACE mcp_permissions ON ai_core.permission FOR SELECT USING\n    is_active=1 AND (\n        currentUser()='mcp_auth_reader' OR (\n            startsWith(currentUser(), concat('mcp_q_', lower(hex(SHA256(sso_subject))), '_', toString(school_year_id), '_'))\n            AND has(splitByChar('_', currentUser()), concat(toString(school_id), '-', toString(user_id)))\n        )\n    ) TO mcp_rls;\n\nCREATE OR REPLACE VIEW ai_mcp.v_auth_permission\nSQL SECURITY DEFINER DEFINER = mcp_rls AS\nSELECT DISTINCT * FROM ai_core.permission\nWHERE sso_subject={p_subject:String} AND school_year_id={p_year_id:UInt32}\n  AND concat(toString(school_id), ':', toString(user_id)) IN {p_keys:Array(String)};"
  ],
  "scores": [
    "clickhouse/init_clickhouse.sql",
    460,
    476,
    "CREATE ROW POLICY OR REPLACE mcp_scores ON ai_core.fact_academic_scores FOR SELECT USING\n    arrayExists(\n      g -> g.1 = school_id\n           AND (g.2 = score_domain OR g.2 = 'diem_hs_kqht')\n           AND (\n               g.3 IN ('GROUP', 'SCHOOL')\n               OR (g.3 = 'EDU_LEVEL' AND g.4 = edu_level_code)\n               OR (g.3 = 'PROGRAM'   AND g.5 = program_id)\n               OR (g.3 = 'GRADE'     AND g.6 = grade_level_num)\n               OR (g.3 = 'CLASS'     AND is_moving_class = 0 AND g.7 = classroom_id AND (g.2 = 'diem_hs_kqht' OR g.9 = 0 OR g.9 = subject_id))\n               OR (g.3 = 'MOVING'    AND is_moving_class = 1 AND g.8 = moving_group_id AND (g.9 = 0 OR g.9 = subject_id))\n           ),\n      (SELECT groupArray((school_id, domain, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, moving_group_id, subject_id)) AS grants\n    FROM ai_core.permission\n    WHERE is_active=1\n      AND domain IN ('diem_mon_th', 'diem_mon_thcs_thpt', 'diem_hs_kqht'))\n    ) TO mcp_rls;"
  ],
  "weekly": [
    "clickhouse/init_clickhouse.sql",
    628,
    654,
    "CREATE OR REPLACE VIEW ai_mcp.v_weekly_remarks\nSQL SECURITY DEFINER DEFINER = mcp_rls AS\nSELECT\n    w.school_year_id, concat(toString(w.school_year_id - 1), '-', toString(w.school_year_id)) AS school_year_label,\n    w.school_id, w.school_name, w.edu_level_code, w.grade_level_num,\n    w.classroom_id, w.classroom_name, w.student_id, w.student_display_tag, w.student_name,\n    w.week_no, w.need_attention, w.remark_text\nFROM ai_core.weekly_notes AS w\nCROSS JOIN (\n    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id)) AS grants\n    FROM ai_core.permission\n    WHERE school_year_id = {p_auth_year_id:UInt32}\n      AND domain = 'nhanxet_tuan'\n) AS acl\nWHERE w.school_id IN {p_school_ids:Array(UInt32)}\n  AND w.school_year_id IN {p_year_ids:Array(UInt32)}\n  AND arrayExists(\n      g -> g.1 = w.school_id\n           AND (\n               g.2 IN ('GROUP', 'SCHOOL')\n               OR (g.2 = 'EDU_LEVEL' AND g.3 = w.edu_level_code)\n               OR (g.2 = 'PROGRAM'   AND g.4 = w.program_id)\n               OR (g.2 = 'GRADE'     AND g.5 = w.grade_level_num)\n               OR (g.2 = 'CLASS'     AND g.6 = w.classroom_id)\n           ),\n      acl.grants\n  );"
  ],
  "detail": [
    "clickhouse/init_clickhouse.sql",
    503,
    525,
    "FROM ai_core.fact_academic_scores AS f\nCROSS JOIN (\n    SELECT groupArray((school_id, domain, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, moving_group_id, subject_id)) AS grants\n    FROM ai_core.permission\n    WHERE school_year_id = {p_auth_year_id:UInt32}\n      AND domain IN ('diem_mon_th', 'diem_mon_thcs_thpt', 'diem_hs_kqht')\n) AS acl\nWHERE f.school_id IN {p_school_ids:Array(UInt32)}\n  AND f.school_year_id IN {p_year_ids:Array(UInt32)}\n  AND f.term_id IN {p_term_ids:Array(UInt8)}\n  AND arrayExists(\n      g -> g.1 = f.school_id\n           AND (g.2 = f.score_domain OR g.2 = 'diem_hs_kqht')\n           AND (\n               g.3 IN ('GROUP', 'SCHOOL')\n               OR (g.3 = 'EDU_LEVEL' AND g.4 = f.edu_level_code)\n               OR (g.3 = 'PROGRAM'   AND g.5 = f.program_id)\n               OR (g.3 = 'GRADE'     AND g.6 = f.grade_level_num)\n               OR (g.3 = 'CLASS'     AND f.is_moving_class = 0 AND g.7 = f.classroom_id AND (g.2 = 'diem_hs_kqht' OR g.9 = 0 OR g.9 = f.subject_id))\n               OR (g.3 = 'MOVING'    AND f.is_moving_class = 1 AND g.8 = f.moving_group_id AND (g.9 = 0 OR g.9 = f.subject_id))\n           ),\n      acl.grants\n  );"
  ],
  "missing": [
    "clickhouse/init_clickhouse.sql",
    686,
    722,
    "CREATE OR REPLACE VIEW ai_mcp.v_hierarchy_rollup\nSQL SECURITY DEFINER DEFINER = mcp_rls AS\nSELECT\n    a.school_year_id, concat(toString(a.school_year_id - 1), '-', toString(a.school_year_id)) AS school_year_label,\n    a.school_id, a.school_name, a.term_id, a.edu_level_code,\n    a.grade_level_num, a.grade_label_raw, a.program_id, a.program_name,\n    a.classroom_id, a.classroom_name, a.is_moving_class, a.subject_id, a.subject_name,\n    a.is_numeric, a.student_count,\n    a.sum_gk, a.cnt_gk, a.sum_ck, a.cnt_ck, a.avg_ck,\n    a.cnt_ck_ge_8, a.cnt_ck_lt_5, a.cnt_term_ge_8, a.cnt_term_lt_5, a.cnt_tier_t, a.cnt_missing_tx\nFROM ai_core.agg_hierarchy_rollup AS a\nCROSS JOIN (\n    SELECT groupArray((school_id, domain, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, subject_id)) AS grants\n    FROM ai_core.permission\n    WHERE school_year_id = {p_auth_year_id:UInt32}\n      AND domain IN ('diem_mon_th', 'diem_mon_thcs_thpt', 'diem_hs_kqht')\n) AS acl\nWHERE a.school_id IN {p_school_ids:Array(UInt32)}\n  AND a.school_year_id IN {p_year_ids:Array(UInt32)}\n  AND a.term_id IN {p_term_ids:Array(UInt8)}\n  AND arrayExists(\n      g -> g.1 = a.school_id\n           AND (\n               g.2 = 'diem_hs_kqht'\n               OR (g.2 = 'diem_mon_th' AND a.edu_level_code = 'TH')\n               OR (g.2 = 'diem_mon_thcs_thpt' AND a.edu_level_code != 'TH')\n           )\n           AND (\n               g.3 IN ('GROUP', 'SCHOOL')\n               OR (g.3 = 'EDU_LEVEL' AND g.4 = a.edu_level_code)\n               OR (g.3 = 'PROGRAM'   AND g.5 = a.program_id)\n               OR (g.3 = 'GRADE'     AND g.6 = a.grade_level_num)\n               OR (g.3 = 'CLASS'     AND a.is_moving_class = 0 AND g.7 = a.classroom_id AND (g.2 = 'diem_hs_kqht' OR g.8 = 0 OR g.8 = a.subject_id))\n               -- No group ID in this rollup, so a MOVING grant cannot authorize it.\n           ),\n      acl.grants\n  );"
  ],
  "read": [
    "backend/analytics_engine.py",
    213,
    218,
    "    def fetch_permissions(self, subject, year, keys):\n        return self._run_select(\"auth_reader\", \"\"\"\n            SELECT * EXCEPT(sso_subject, school_year_id, is_active)\n            FROM ai_mcp.v_auth_permission(p_subject={sub:String},p_year_id={year:UInt32},p_keys={keys:Array(String)})\n            ORDER BY ALL\n        \"\"\", {\"sub\":subject, \"year\":year, \"keys\":list(keys)})[\"rows\"]"
  ],
  "verify": [
    "backend/mcp_middleware/auth_header.py",
    367,
    389,
    "    requested_schools = set(jwt_claims.get(\"_verified_requested_schools\") or [primary_school_id])\n    raw_memberships = jwt_claims.get(\"memberships\") or [\n        {\"school_id\": primary_school_id, \"account_id\": uid}\n    ]\n\n    active_pairs = tuple(sorted(\n        (m[\"school_id\"], m[\"account_id\"]) for m in raw_memberships\n        if m[\"school_id\"] in requested_schools\n    ))\n\n    uid_keys = tuple(f\"{s}:{u}\" for s, u in active_pairs)\n    jwt_claims.pop(\"access\", None)  # Legacy tickets cannot grant access.\n    if not sso_subject or not jwt_claims.get(\"is_active\", True):\n        raise MiddlewareError(\"Tài khoản không hoạt động.\", stage=\"STEP_1_AUTH_SCOPE\")\n    try:\n        rows = eng.fetch_permissions(sso_subject, school_year_id, uid_keys)\n        grants = tuple(ScopeGrant(identity_key=f\"{row['school_id']}:{row['user_id']}\", **row)\n                       for row in rows if (row[\"school_id\"], row[\"user_id\"]) in active_pairs)\n    except Exception as exc:\n        raise MiddlewareError(\"Không đọc được quyền ClickHouse.\", stage=\"STEP_1_AUTH_SCOPE\", http_status=503) from exc\n    if not grants:\n        raise MiddlewareError(f\"Tài khoản {username} không có quyền trong phạm vi yêu cầu.\",\n                              stage=\"STEP_1_AUTH_SCOPE\", http_status=403)"
  ],
  "principal": [
    "backend/rls.py",
    12,
    15,
    "def principal(subject, year, pairs):\n    key = hashlib.sha256(subject.encode()).hexdigest()\n    suffix = \"_\".join(f\"{s}-{u}\" for s, u in sorted(set(pairs)))\n    return f\"mcp_q_{key}_{year}_{suffix}\""
  ],
  "scope": [
    "backend/mcp_middleware/auth_header.py",
    398,
    429,
    "    active_sids = tuple(sorted({g.school_id for g in grants}))\n    fp_payload = sso_subject + json.dumps(\n        [\n            [g.identity_key, g.domain, g.grant_level, g.edu_level_code, g.program_id,\n             g.grade_level_num, g.classroom_id, g.moving_group_id, g.subject_id, school_year_id]\n            for g in grants\n        ],\n        separators=(\",\", \":\"),\n    )\n    scope_fp = hashlib.sha256(fp_payload.encode(\"utf-8\")).hexdigest()[:20]\n\n    return ImmutableExecutionScope(\n        user_id=uid,\n        username=username,\n        sso_subject=sso_subject,\n        full_name=full_name,\n        role_code=role_code,\n        primary_school_id=primary_school_id,\n        school_year_id=school_year_id,\n        default_term_id=DEFAULT_ACTIVE_TERM_ID,\n        can_debug_inspector=can_debug,\n        identity_pairs=active_pairs,\n        uid_keys=uid_keys,\n        active_school_ids=active_sids,\n        jwt_header=jwt_header,\n        jwt_claims=jwt_claims,\n        grants=grants,\n        org_tree_summary=tuple(org_rows),\n        scope_fingerprint=scope_fp,\n        scope_cache_hit=scope_cache_hit,\n        load_duration_ms=load_ms,\n    )"
  ],
  "rewrite": [
    "backend/mcp_middleware/server.py",
    855,
    869,
    "            try:\n                fw = parse_and_validate_sql(raw_sql, allowed_tables=allowed)\n                fw_trace = fw.to_trace_dict()\n\n                rw = intersect_and_rewrite_ast(fw, scope)\n                rw_trace = rw.to_trace_dict(include_internal_sql=show_debug_sql)\n\n                exec_res = execute_rewritten_query(\n                    raw_sql=raw_sql,\n                    rewrite=rw,\n                    scope=scope,\n                    target_engine=engine,\n                )\n                total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)\n"
  ],
  "cache": [
    "backend/mcp_middleware/executor.py",
    224,
    239,
    "    key_blob = json.dumps(\n        {\n            \"scope_fingerprint\": scope.scope_fingerprint,\n            \"sql\": rewrite.compiled_sql_clickhouse,\n            \"params\": rewrite.bound_params,\n        },\n        sort_keys=True,\n    )\n    cache_key = hashlib.sha256(key_blob.encode(\"utf-8\")).hexdigest()[:24]\n\n    cached = _QUERY_CACHE.get(cache_key)\n    if cached is not None:\n        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)\n        clean_ui_rows = cached[\"clean_ui_rows\"]\n        dlp_alerts = cached[\"dlp_alerts\"]\n        llm_rows, spotlight_tag, injection_alerts, split_meta = apply_spotlighting_and_preview_split(clean_ui_rows)"
  ],
  "rpc": [
    "backend/chat_host/llm_agent.py",
    438,
    463,
    ") -> dict[str, Any]:\n    rpc_id = f\"rpc_{step_num}_{uuid.uuid4().hex[:6]}\"\n    rpc_body = {\n        \"jsonrpc\": \"2.0\",\n        \"id\": rpc_id,\n        \"method\": \"tools/call\",\n        \"params\": {\n            \"name\": tool_name,\n            \"arguments\": arguments,\n        },\n    }\n    redacted_jwt = f\"{jwt_token[:24]}...{jwt_token[-12:]}\" if len(jwt_token) > 40 else jwt_token\n    headers_for_wire = {\n        \"Content-Type\": \"application/json\",\n        \"MCP-Protocol-Version\": \"2025-03-26\",\n        \"Authorization\": f\"Bearer {redacted_jwt}\",\n        \"x-strict-tenant\": str(school_id),\n        \"x-debug-inspector\": \"1\" if debug_inspector else \"0\",\n    }\n    real_headers = {\n        \"Content-Type\": \"application/json\",\n        \"MCP-Protocol-Version\": \"2025-03-26\",\n        \"Authorization\": f\"Bearer {jwt_token}\",\n        \"x-strict-tenant\": str(school_id),\n        \"x-debug-inspector\": \"1\" if debug_inspector else \"0\",\n    }"
  ],
  "stream": [
    "backend/app.py",
    224,
    240,
    "\n    async def event_generator():\n        try:\n            while True:\n                item = await queue.get()\n                if item is None:\n                    break\n                ev_name, ev_data = item\n                payload_str = json.dumps(ev_data, ensure_ascii=False, default=str)\n                yield f\"event: {ev_name}\\ndata: {payload_str}\\n\\n\"\n        finally:\n            if not task.done():\n                task.cancel()\n\n    return StreamingResponse(\n        event_generator(),\n        media_type=\"text/event-stream\","
  ],
  "rollup": [
    "backend/sync_worker.py",
    606,
    620,
    "    rollup_cols = [\n        \"school_id\", \"school_name\", \"school_year_id\", \"term_id\", \"edu_level_code\", \"grade_level_num\",\n        \"grade_label_raw\", \"program_id\", \"program_name\", \"classroom_id\", \"classroom_name\", \"is_moving_class\",\n        \"subject_id\", \"subject_name\", \"is_numeric\", \"student_count\", \"sum_gk\", \"cnt_gk\",\n        \"sum_ck\", \"cnt_ck\", \"avg_ck\", \"cnt_ck_ge_8\", \"cnt_ck_lt_5\", \"cnt_term_ge_8\", \"cnt_term_lt_5\",\n        \"cnt_tier_t\", \"cnt_missing_tx\", \"data_version_at\",\n    ]\n    rollup_matrix: list[list[Any]] = []\n\n    def _build_rollup_row(yr_id: int, cid: int, is_mov: int, sub_id: int, term_id: int, rows: list[list[Any]]) -> list[Any]:\n        c = class_by_id[cid]\n        sub = subj_by_id[sub_id]\n        gks = [r[24] for r in rows if r[24] is not None]\n        cks = [r[25] for r in rows if r[25] is not None]\n        tavgs = [r[26] for r in rows if r[26] is not None]"
  ],
  "asgi": [
    "backend/chat_host/llm_agent.py",
    488,
    490,
    "    transport = httpx.ASGITransport(app=app)\n    async with httpx.AsyncClient(transport=transport, base_url=\"http://mcp-internal\") as client:\n        resp = await client.post(\"/mcp\", headers=real_headers, json=rpc_body)"
  ],
  "jwt": [
    "backend/config.py",
    245,
    263,
    "    \"\"\"Sign identity and memberships only. ClickHouse owns the grants.\"\"\"\n    now = int(time.time())\n    payload = {\n        \"iss\": JWT_ISSUER,\n        \"aud\": JWT_AUDIENCE,\n        \"sub\": persona.sso_subject,\n        \"is_active\": persona.is_active,\n        \"uid\": persona.user_id,\n        \"username\": persona.username,\n        \"full_name\": persona.full_name,\n        \"role_code\": persona.role_code,\n        \"school_id\": persona.school_id,\n        \"school_year_id\": persona.school_year_id,\n        \"memberships\": [{\"school_id\": s, \"account_id\": u} for s, u in persona.memberships],\n        \"can_debug_inspector\": persona.can_debug_inspector,\n        \"iat\": now,\n        \"exp\": now + ttl_seconds,\n        \"jti\": str(uuid.uuid4()),\n    }"
  ],
  "ui": [
    "backend/mcp_middleware/server.py",
    885,
    920,
    "                llm_content_payload = {\n                    \"status\": query_status,\n                    \"columns\": exec_res[\"columns\"],\n                    \"row_count\": exec_res[\"row_count\"],\n                    \"preview_rows_count\": len(exec_res[\"llm_rows\"]),\n                    \"preview_truncated\": exec_res[\"branch_split\"][\"llm_truncated\"],\n                    \"rows\": exec_res[\"llm_rows\"],\n                    \"effective_table_scopes\": rw.scope_intersection_log.get(\"per_table_effective_scopes\", {}),\n                    \"scope_notice\": rw.scope_notice,\n                    \"acl_filtered_predicates\": rw.acl_filtered_predicates,\n                    \"spotlight_tag\": exec_res[\"spotlight_tag\"],\n                }\n                if zero_row_reason:\n                    llm_content_payload[\"zero_row_reason\"] = zero_row_reason\n                if suppress_ui_table:\n                    llm_content_payload[\"suppress_ui_table\"] = True\n                if recovery_hint:\n                    llm_content_payload[\"recovery_hint\"] = recovery_hint\n\n                ui_structured_payload: dict[str, Any] = {\n                    \"status\": query_status,\n                    \"zero_row_reason\": zero_row_reason,\n                    \"suppress_ui_table\": suppress_ui_table,\n                    \"explanation\": explanation,\n                    \"column_labels\": column_labels,\n                    \"columns\": exec_res[\"columns\"],\n                    \"row_count\": exec_res[\"row_count\"],\n                    \"rows\": exec_res[\"rows\"],  # Branch A: Up to 200 clean UI rows (0% through LLM!)\n                    \"scope_notice\": rw.scope_notice,\n                    \"acl_filtered_predicates\": rw.acl_filtered_predicates,\n                    \"cache_hit\": exec_res[\"cache_hit\"],\n                    \"db_user\": exec_res[\"db_user\"],\n                    \"engine_mode\": exec_res[\"engine_mode\"],\n                    \"spotlight_tag\": exec_res[\"spotlight_tag\"],\n                    \"injection_alerts\": exec_res[\"injection_alerts\"],\n                    \"dlp_alerts\": exec_res[\"dlp_alerts\"],"
  ]
};
