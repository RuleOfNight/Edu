-- =============================================================================
-- HỆ THỐNG GIÁO DỤC LIÊN CẤP SAO KHUÊ (SAO KHUE EDU GROUP — SKE)
-- ALL-IN-CLICKHOUSE v5 DEMO SCHEMA, PER-SCOPE ROW POLICIES,
-- C++ SIMD DYNAMIC ENTITY SEARCH & HYBRID RRF HIERARCHICAL RAG (ClickHouse 25.8+)
-- =============================================================================

CREATE DATABASE IF NOT EXISTS ai_core;
CREATE DATABASE IF NOT EXISTS ai_mcp;

-- =============================================================================
-- 1. SCHEMA `ai_core` (VÙNG ẨN NỘI BỘ — REVOKE ALL ĐỐI VỚI MỌI USER CỦA MCP!)
-- =============================================================================

CREATE TABLE IF NOT EXISTS ai_core.dim_org_entities (
    entity_uid         String,
    entity_type        LowCardinality(String),  -- 'school' | 'classroom' | 'moving_group' | 'subject'
    group_id           UInt32,
    school_id          UInt32,                  -- 0 nếu môn học cấp tập đoàn
    school_name        LowCardinality(String),
    school_year_id     UInt32,
    edu_level_code     LowCardinality(String),
    grade_level_num    Int16,
    grade_label_raw    String,
    program_id         UInt32,
    program_name       LowCardinality(String),
    entity_id_int      UInt64,
    entity_id_uuid     String,
    code_raw           String,
    canonical_name     String,
    name_fold          String,
    name_tokens        Array(String),
    active_class_ids   Array(UInt32),
    INDEX idx_org_tokens name_tokens TYPE bloom_filter(0.01) GRANULARITY 1,
    INDEX idx_org_name_ngram name_fold TYPE ngrambf_v1(3, 32768, 3, 0) GRANULARITY 1
)
ENGINE = MergeTree
ORDER BY (school_year_id, entity_type, school_id, entity_uid);

ALTER TABLE ai_core.dim_org_entities ADD INDEX IF NOT EXISTS idx_org_tokens name_tokens TYPE bloom_filter(0.01) GRANULARITY 1;
ALTER TABLE ai_core.dim_org_entities ADD INDEX IF NOT EXISTS idx_org_name_ngram name_fold TYPE ngrambf_v1(3, 32768, 3, 0) GRANULARITY 1;

CREATE TABLE IF NOT EXISTS ai_core.dim_students (
    school_id             UInt32,
    school_name           LowCardinality(String),
    school_year_id        UInt32,
    edu_level_code        LowCardinality(String),
    grade_level_num       Int16,
    grade_label_raw       String,
    program_id            UInt32,
    program_name          LowCardinality(String),
    homeroom_classroom_id UInt32,
    classroom_name        LowCardinality(String),
    moving_group_ids      Array(String),
    student_id            UInt64,
    student_code          String,
    student_display_tag   String,
    student_name          String,
    name_fold             String,
    name_tokens           Array(String),
    INDEX idx_stu_name_tokens name_tokens TYPE bloom_filter(0.01) GRANULARITY 1,
    INDEX idx_stu_name_ngram name_fold TYPE ngrambf_v1(3, 65536, 3, 0) GRANULARITY 1,
    INDEX idx_stu_code_tok student_code TYPE tokenbf_v1(32768, 3, 0) GRANULARITY 1
)
ENGINE = MergeTree
ORDER BY (school_year_id, school_id, homeroom_classroom_id, student_id);

ALTER TABLE ai_core.dim_students ADD INDEX IF NOT EXISTS idx_stu_name_tokens name_tokens TYPE bloom_filter(0.01) GRANULARITY 1;
ALTER TABLE ai_core.dim_students ADD INDEX IF NOT EXISTS idx_stu_name_ngram name_fold TYPE ngrambf_v1(3, 65536, 3, 0) GRANULARITY 1;
ALTER TABLE ai_core.dim_students ADD INDEX IF NOT EXISTS idx_stu_code_tok student_code TYPE tokenbf_v1(32768, 3, 0) GRANULARITY 1;

CREATE TABLE IF NOT EXISTS ai_core.fact_academic_scores (
    school_id                  UInt32,
    school_name                LowCardinality(String),
    school_year_id             UInt32,
    term_id                    UInt8,
    score_domain               LowCardinality(String),
    edu_level_code             LowCardinality(String),
    grade_level_num            Int16,
    grade_label_raw            LowCardinality(String),
    program_id                 UInt32,
    program_name               LowCardinality(String),
    classroom_id               UInt32,
    classroom_code             LowCardinality(String),
    classroom_name             LowCardinality(String),
    moving_group_id            String,
    moving_group_name          String,
    is_moving_class            UInt8,
    subject_id                 UInt32,
    subject_name               LowCardinality(String),
    assessment_model           LowCardinality(String),
    is_numeric                 UInt8,
    required_tx_count          UInt8,
    tx_count                   UInt8,
    tx_scores                  Array(Float32),
    tx_avg                     Nullable(Float32),
    gk                         Nullable(Float32),
    ck                         Nullable(Float32),
    term_avg                   Nullable(Float32),
    achievement_level          LowCardinality(Nullable(String)),
    pass_fail_grade            LowCardinality(Nullable(String)),
    student_id                 UInt64,
    student_code               String,
    student_display_tag        String,
    student_name               String,
    student_name_fold          String,
    is_missing_tx              UInt8,
    is_missing_gk              UInt8,
    is_missing_ck              UInt8,
    is_missing_eval            UInt8,
    drop_gk_ck                 Nullable(Float32),
    feedback_mid               String,
    feedback_final             String,
    has_final_feedback         UInt8,
    feedback_final_hash        Nullable(UInt64),
    leaked_guardian_phone_trap String,
    data_version_at            DateTime,
    INDEX idx_fact_stu_fold student_name_fold TYPE tokenbf_v1(65536, 3, 0) GRANULARITY 2,
    INDEX idx_fact_sub_name subject_name TYPE bloom_filter(0.01) GRANULARITY 2
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id, term_id)
ORDER BY (school_id, school_year_id, term_id, classroom_id, subject_id, student_id);

ALTER TABLE ai_core.fact_academic_scores ADD INDEX IF NOT EXISTS idx_fact_stu_fold student_name_fold TYPE tokenbf_v1(65536, 3, 0) GRANULARITY 2;
ALTER TABLE ai_core.fact_academic_scores ADD INDEX IF NOT EXISTS idx_fact_sub_name subject_name TYPE bloom_filter(0.01) GRANULARITY 2;

CREATE TABLE IF NOT EXISTS ai_core.fact_program_rubrics (
    school_id           UInt32,
    school_name         LowCardinality(String),
    school_year_id      UInt32,
    term_id             UInt8,
    edu_level_code      LowCardinality(String),
    grade_level_num     Int16,
    program_id          UInt32,
    program_name        LowCardinality(String),
    classroom_id        UInt32,
    classroom_name      LowCardinality(String),
    student_id          UInt64,
    student_display_tag String,
    student_name        String,
    skill_score         Float32,
    attitude_score      Float32,
    overall_band        LowCardinality(String),
    rubric_feedback     String,
    data_version_at     DateTime
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id, term_id)
ORDER BY (school_id, school_year_id, term_id, program_id, classroom_id, student_id);

CREATE TABLE IF NOT EXISTS ai_core.score_entry_progress (
    school_id              UInt32,
    school_name            LowCardinality(String),
    school_year_id         UInt32,
    term_id                UInt8,
    edu_level_code         LowCardinality(String),
    grade_level_num        Int16,
    program_id             UInt32,
    program_name           LowCardinality(String),
    classroom_id           UInt32,
    classroom_name         LowCardinality(String),
    subject_id             UInt32,
    subject_name           LowCardinality(String),
    is_numeric             UInt8,
    required_tx_count      UInt8,
    student_count          UInt32,
    missing_tx_count       UInt32,
    missing_gk_count       UInt32,
    missing_ck_count       UInt32,
    missing_eval_count     UInt32,
    missing_feedback_count UInt32,
    is_locked_mid          UInt8,
    is_locked_final        UInt8,
    data_version_at        DateTime
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id, term_id)
ORDER BY (school_id, school_year_id, term_id, classroom_id, subject_id);

CREATE TABLE IF NOT EXISTS ai_core.weekly_notes (
    school_id           UInt32,
    school_name         LowCardinality(String),
    school_year_id      UInt32,
    edu_level_code      LowCardinality(String),
    grade_level_num     Int16,
    program_id          UInt32,
    classroom_id        UInt32,
    classroom_name      LowCardinality(String),
    student_id          UInt64,
    student_display_tag String,
    student_name        String,
    week_no             UInt8,
    need_attention      UInt8,
    remark_text         String,
    data_version_at     DateTime
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id)
ORDER BY (school_id, school_year_id, classroom_id, week_no, student_id);

CREATE TABLE IF NOT EXISTS ai_core.homeroom_reviews (
    school_id           UInt32,
    school_name         LowCardinality(String),
    school_year_id      UInt32,
    term_id             UInt8,
    eval_domain         LowCardinality(String),
    edu_level_code      LowCardinality(String),
    grade_level_num     Int16,
    program_id          UInt32,
    classroom_id        UInt32,
    classroom_name      LowCardinality(String),
    student_id          UInt64,
    student_display_tag String,
    student_name        String,
    conduct_rating      LowCardinality(String),
    academic_rating     LowCardinality(String),
    homeroom_feedback   String,
    data_version_at     DateTime
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id, term_id)
ORDER BY (school_id, school_year_id, term_id, classroom_id, student_id);

CREATE TABLE IF NOT EXISTS ai_core.agg_hierarchy_rollup (
    school_id       UInt32,
    school_name     LowCardinality(String),
    school_year_id  UInt32,
    term_id         UInt8,
    edu_level_code  LowCardinality(String),
    grade_level_num Int16,
    grade_label_raw LowCardinality(String),
    program_id      UInt32,
    program_name    LowCardinality(String),
    classroom_id    UInt32,
    classroom_name  LowCardinality(String),
    is_moving_class UInt8 DEFAULT 0,
    subject_id      UInt32,
    subject_name    LowCardinality(String),
    is_numeric      UInt8,
    student_count   UInt32,
    sum_gk          Float64,
    cnt_gk          UInt32,
    sum_ck          Float64,
    cnt_ck          UInt32,
    avg_ck          Nullable(Float32),
    cnt_ck_ge_8     UInt32,
    cnt_ck_lt_5     UInt32,
    cnt_term_ge_8   UInt32 DEFAULT 0,
    cnt_term_lt_5   UInt32 DEFAULT 0,
    cnt_tier_t      UInt32,
    cnt_missing_tx  UInt32,
    data_version_at DateTime
)
ENGINE = MergeTree
ORDER BY (school_year_id, term_id, school_id, edu_level_code, grade_level_num, program_id, classroom_id, is_moving_class, subject_id);

ALTER TABLE ai_core.agg_hierarchy_rollup ADD COLUMN IF NOT EXISTS is_moving_class UInt8 DEFAULT 0 AFTER classroom_name;
ALTER TABLE ai_core.agg_hierarchy_rollup ADD COLUMN IF NOT EXISTS cnt_term_ge_8 UInt32 DEFAULT 0 AFTER cnt_ck_lt_5;
ALTER TABLE ai_core.agg_hierarchy_rollup ADD COLUMN IF NOT EXISTS cnt_term_lt_5 UInt32 DEFAULT 0 AFTER cnt_term_ge_8;

-- Real-time SummingMergeTree target + Materialized View for incremental OLTP/CDC score inserts
CREATE TABLE IF NOT EXISTS ai_core.agg_hierarchy_rollup_rt (
    school_id       UInt32,
    school_name     LowCardinality(String),
    school_year_id  UInt32,
    term_id         UInt8,
    edu_level_code  LowCardinality(String),
    grade_level_num Int16,
    grade_label_raw LowCardinality(String),
    program_id      UInt32,
    program_name    LowCardinality(String),
    classroom_id    UInt32,
    classroom_name  LowCardinality(String),
    is_moving_class UInt8,
    subject_id      UInt32,
    subject_name    LowCardinality(String),
    is_numeric      UInt8,
    student_count   UInt64,
    sum_gk          Float64,
    cnt_gk          UInt64,
    sum_ck          Float64,
    cnt_ck          UInt64,
    cnt_ck_ge_8     UInt64,
    cnt_ck_lt_5     UInt64,
    cnt_term_ge_8   UInt64,
    cnt_term_lt_5   UInt64,
    cnt_tier_t      UInt64,
    cnt_missing_tx  UInt64
)
ENGINE = SummingMergeTree
ORDER BY (school_year_id, term_id, school_id, edu_level_code, grade_level_num, program_id, classroom_id, is_moving_class, subject_id);

CREATE MATERIALIZED VIEW IF NOT EXISTS ai_core.mv_fact_scores_rollup
TO ai_core.agg_hierarchy_rollup_rt AS
SELECT
    school_id,
    school_name,
    school_year_id,
    term_id,
    edu_level_code,
    grade_level_num,
    grade_label_raw,
    program_id,
    program_name,
    classroom_id,
    classroom_name,
    is_moving_class,
    subject_id,
    subject_name,
    is_numeric,
    toUInt64(1) AS student_count,
    toFloat64(ifNull(gk, 0.0)) AS sum_gk,
    toUInt64(gk IS NOT NULL) AS cnt_gk,
    toFloat64(ifNull(ck, 0.0)) AS sum_ck,
    toUInt64(ck IS NOT NULL) AS cnt_ck,
    toUInt64(ck IS NOT NULL AND ck >= 8.0) AS cnt_ck_ge_8,
    toUInt64(ck IS NOT NULL AND ck < 5.0) AS cnt_ck_lt_5,
    toUInt64(term_avg IS NOT NULL AND term_avg >= 8.0) AS cnt_term_ge_8,
    toUInt64(term_avg IS NOT NULL AND term_avg < 5.0) AS cnt_term_lt_5,
    toUInt64(achievement_level = 'T') AS cnt_tier_t,
    toUInt64(is_missing_tx) AS cnt_missing_tx
FROM ai_core.fact_academic_scores;

CREATE TABLE IF NOT EXISTS ai_core.rag_parent_sections (
    school_year_id     UInt32,
    doc_id             String,
    parent_section_id  String,
    doc_category       LowCardinality(String),
    hierarchy_tier     UInt8,
    policy_topic_key   LowCardinality(String),
    version_no         UInt16,
    is_active_version  UInt8,
    group_id           UInt32,
    school_id          UInt32,
    edu_level_code     LowCardinality(String),
    program_id         UInt32,
    classroom_id       UInt32,
    required_domain    LowCardinality(String),
    doc_title          String,
    section_heading    String,
    section_breadcrumb String,
    parent_raw_text    String
)
ENGINE = MergeTree
ORDER BY (school_year_id, is_active_version, required_domain, school_id, classroom_id, parent_section_id);

CREATE TABLE IF NOT EXISTS ai_core.rag_child_chunks (
    school_year_id     UInt32,
    chunk_id           String,
    parent_section_id  String,
    doc_id             String,
    doc_category       LowCardinality(String),
    hierarchy_tier     UInt8,
    policy_topic_key   LowCardinality(String),
    version_no         UInt16,
    is_active_version  UInt8,
    group_id           UInt32,
    school_id          UInt32,
    edu_level_code     LowCardinality(String),
    program_id         UInt32,
    classroom_id       UInt32,
    required_domain    LowCardinality(String),
    contextual_text    String,
    text_fold          String,
    embedding          Array(Float32),
    INDEX idx_rag_vec embedding TYPE vector_similarity('hnsw', 'cosineDistance', 64) GRANULARITY 1,
    INDEX idx_rag_text_tok text_fold TYPE tokenbf_v1(65536, 3, 0) GRANULARITY 1
)
ENGINE = MergeTree
ORDER BY (school_year_id, is_active_version, required_domain, school_id, classroom_id, chunk_id);

ALTER TABLE ai_core.rag_child_chunks ADD INDEX IF NOT EXISTS idx_rag_text_tok text_fold TYPE tokenbf_v1(65536, 3, 0) GRANULARITY 1;

CREATE TABLE IF NOT EXISTS ai_core.audit_logs (
    audit_id          String,
    created_at        DateTime,
    school_ids        Array(UInt32),
    school_year_id    UInt32,
    sso_subject       String,
    username          String,
    role_code         LowCardinality(String),
    db_principal      LowCardinality(String),
    tool_name         LowCardinality(String),
    status            LowCardinality(String),
    blocked_stage     LowCardinality(String),
    raw_sql           String,
    compiled_sql      String,
    duration_ms       Float32,
    row_count         UInt32,
    cache_hit         UInt8,
    dlp_redactions    UInt16,
    scope_notice      String,
    error_message     String
)
ENGINE = MergeTree
ORDER BY (created_at, username);

-- =============================================================================
-- The ETL owner never runs MCP queries. The view definer cannot log in.
CREATE USER IF NOT EXISTS mcp_rls HOST NONE;
CREATE ROLE IF NOT EXISTS mcp_query_views;

CREATE TABLE IF NOT EXISTS ai_core.permission (
    sso_subject String,
    school_year_id UInt32,
    school_id UInt32,
    user_id UInt64,
    school_name String,
    domain LowCardinality(String),
    grant_level LowCardinality(String),
    edu_level_code String,
    program_id UInt32,
    program_name String,
    grade_level_num Int16 DEFAULT -99,
    classroom_id UInt32,
    classroom_name String,
    moving_group_id String,
    moving_group_name String,
    subject_id UInt32,
    subject_name String,
    is_active UInt8 DEFAULT 1,
    CONSTRAINT valid_identity CHECK sso_subject != '' AND school_year_id > 0 AND school_id > 0 AND user_id > 0,
    CONSTRAINT valid_scope CHECK (
        grant_level IN ('GROUP','SCHOOL') OR (grant_level='PROGRAM' AND program_id>0)
        OR (grant_level='GRADE' AND grade_level_num!=-99)
        OR (grant_level='EDU_LEVEL' AND edu_level_code!='')
        OR (grant_level='CLASS' AND classroom_id>0)
        OR (grant_level='MOVING' AND moving_group_id!='' AND domain IN ('diem_mon_th','diem_mon_thcs_thpt'))
    ),
    CONSTRAINT valid_subject CHECK subject_id=0 OR (grant_level IN ('CLASS','MOVING') AND domain IN ('diem_mon_th','diem_mon_thcs_thpt','tien_do_khoa_diem'))
) ENGINE=MergeTree ORDER BY (sso_subject, school_year_id, school_id, user_id, domain, grant_level);

GRANT SELECT ON ai_core.permission TO mcp_rls;
CREATE ROW POLICY OR REPLACE mcp_permissions ON ai_core.permission FOR SELECT USING
    is_active=1 AND (
        currentUser()='mcp_auth_reader' OR (
            startsWith(currentUser(), concat('mcp_q_', lower(hex(SHA256(sso_subject))), '_', toString(school_year_id), '_'))
            AND has(splitByChar('_', currentUser()), concat(toString(school_id), '-', toString(user_id)))
        )
    ) TO mcp_rls;

CREATE OR REPLACE VIEW ai_mcp.v_auth_permission
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT DISTINCT * FROM ai_core.permission
WHERE sso_subject={p_subject:String} AND school_year_id={p_year_id:UInt32}
  AND concat(toString(school_id), ':', toString(user_id)) IN {p_keys:Array(String)};

GRANT SELECT ON ai_core.agg_hierarchy_rollup TO mcp_rls;
GRANT SELECT ON ai_core.dim_org_entities TO mcp_rls;
GRANT SELECT ON ai_core.dim_students TO mcp_rls;
GRANT SELECT ON ai_core.fact_academic_scores TO mcp_rls;
GRANT SELECT ON ai_core.fact_program_rubrics TO mcp_rls;
GRANT SELECT ON ai_core.homeroom_reviews TO mcp_rls;
GRANT SELECT ON ai_core.rag_child_chunks TO mcp_rls;
GRANT SELECT ON ai_core.rag_parent_sections TO mcp_rls;
GRANT SELECT ON ai_core.score_entry_progress TO mcp_rls;
GRANT SELECT ON ai_core.weekly_notes TO mcp_rls;

-- Native RLS on raw scores, before projection, filtering and aggregation.
CREATE ROW POLICY OR REPLACE mcp_scores ON ai_core.fact_academic_scores FOR SELECT USING
    arrayExists(
      g -> g.1 = school_id
           AND (g.2 = score_domain OR g.2 = 'diem_hs_kqht')
           AND (
               g.3 IN ('GROUP', 'SCHOOL')
               OR (g.3 = 'EDU_LEVEL' AND g.4 = edu_level_code)
               OR (g.3 = 'PROGRAM'   AND g.5 = program_id)
               OR (g.3 = 'GRADE'     AND g.6 = grade_level_num)
               OR (g.3 = 'CLASS'     AND is_moving_class = 0 AND g.7 = classroom_id AND (g.2 = 'diem_hs_kqht' OR g.9 = 0 OR g.9 = subject_id))
               OR (g.3 = 'MOVING'    AND is_moving_class = 1 AND g.8 = moving_group_id AND (g.9 = 0 OR g.9 = subject_id))
           ),
      (SELECT groupArray((school_id, domain, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, moving_group_id, subject_id)) AS grants
    FROM ai_core.permission
    WHERE is_active=1
      AND domain IN ('diem_mon_th', 'diem_mon_thcs_thpt', 'diem_hs_kqht'))
    ) TO mcp_rls;

CREATE OR REPLACE VIEW ai_mcp.v_auth_org_summary
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT school_id, school_name, edu_level_code, program_id, program_name, grade_level_num,
       count() AS classroom_count, groupArray(canonical_name) AS sample_classrooms
FROM ai_core.dim_org_entities
WHERE school_id IN {p_school_ids:Array(UInt32)} AND school_year_id={p_year_id:UInt32} AND entity_type='classroom'
GROUP BY ALL;

CREATE OR REPLACE VIEW ai_mcp.v_subject_scores
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    f.school_year_id, concat(toString(f.school_year_id - 1), '-', toString(f.school_year_id)) AS school_year_label,
    f.school_id, f.school_name, f.term_id, f.edu_level_code,
    f.grade_level_num, f.grade_label_raw, f.program_id, f.program_name,
    f.classroom_id, f.classroom_code, f.classroom_name,
    f.moving_group_id, f.moving_group_name, f.is_moving_class,
    f.subject_id, f.subject_name, f.assessment_model, f.is_numeric,
    f.required_tx_count, f.tx_count, f.tx_scores,
    round(toFloat64(f.tx_avg), 2) AS tx_avg, round(toFloat64(f.gk), 2) AS gk,
    round(toFloat64(f.ck), 2) AS ck, round(toFloat64(f.term_avg), 2) AS term_avg,
    f.achievement_level, f.pass_fail_grade,
    f.student_id, f.student_code, f.student_display_tag, f.student_name,
    f.is_missing_tx, f.is_missing_gk, f.is_missing_ck, f.is_missing_eval,
    round(toFloat64(f.drop_gk_ck), 2) AS drop_gk_ck,
    f.feedback_mid, f.feedback_final, f.has_final_feedback, f.feedback_final_hash
FROM ai_core.fact_academic_scores AS f
CROSS JOIN (
    SELECT groupArray((school_id, domain, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, moving_group_id, subject_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_auth_year_id:UInt32}
      AND domain IN ('diem_mon_th', 'diem_mon_thcs_thpt', 'diem_hs_kqht')
) AS acl
WHERE f.school_id IN {p_school_ids:Array(UInt32)}
  AND f.school_year_id IN {p_year_ids:Array(UInt32)}
  AND f.term_id IN {p_term_ids:Array(UInt8)}
  AND arrayExists(
      g -> g.1 = f.school_id
           AND (g.2 = f.score_domain OR g.2 = 'diem_hs_kqht')
           AND (
               g.3 IN ('GROUP', 'SCHOOL')
               OR (g.3 = 'EDU_LEVEL' AND g.4 = f.edu_level_code)
               OR (g.3 = 'PROGRAM'   AND g.5 = f.program_id)
               OR (g.3 = 'GRADE'     AND g.6 = f.grade_level_num)
               OR (g.3 = 'CLASS'     AND f.is_moving_class = 0 AND g.7 = f.classroom_id AND (g.2 = 'diem_hs_kqht' OR g.9 = 0 OR g.9 = f.subject_id))
               OR (g.3 = 'MOVING'    AND f.is_moving_class = 1 AND g.8 = f.moving_group_id AND (g.9 = 0 OR g.9 = f.subject_id))
           ),
      acl.grants
  );

CREATE OR REPLACE VIEW ai_mcp.v_student_all_subjects
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    f.school_year_id, concat(toString(f.school_year_id - 1), '-', toString(f.school_year_id)) AS school_year_label,
    f.school_id, f.school_name, f.term_id, f.edu_level_code,
    f.grade_level_num, f.grade_label_raw, f.program_id, f.program_name,
    f.classroom_id, f.classroom_code, f.classroom_name,
    f.moving_group_id, f.moving_group_name, f.is_moving_class,
    f.subject_id, f.subject_name, f.assessment_model, f.is_numeric,
    f.required_tx_count, f.tx_count, f.tx_scores,
    round(toFloat64(f.tx_avg), 2) AS tx_avg, round(toFloat64(f.gk), 2) AS gk,
    round(toFloat64(f.ck), 2) AS ck, round(toFloat64(f.term_avg), 2) AS term_avg,
    f.achievement_level, f.pass_fail_grade,
    f.student_id, f.student_code, f.student_display_tag, f.student_name,
    f.is_missing_tx, f.is_missing_gk, f.is_missing_ck, f.is_missing_eval,
    round(toFloat64(f.drop_gk_ck), 2) AS drop_gk_ck,
    f.feedback_mid, f.feedback_final, f.has_final_feedback, f.feedback_final_hash
FROM ai_core.fact_academic_scores AS f
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_auth_year_id:UInt32}
      AND domain = 'diem_hs_kqht'
) AS acl
WHERE f.school_id IN {p_school_ids:Array(UInt32)}
  AND f.school_year_id IN {p_year_ids:Array(UInt32)}
  AND f.term_id IN {p_term_ids:Array(UInt8)}
  AND arrayExists(
      g -> g.1 = f.school_id
           AND (
               g.2 IN ('GROUP', 'SCHOOL')
               OR (g.2 = 'EDU_LEVEL' AND g.3 = f.edu_level_code)
               OR (g.2 = 'PROGRAM'   AND g.4 = f.program_id)
               OR (g.2 = 'GRADE'     AND g.5 = f.grade_level_num)
               OR (g.2 = 'CLASS'     AND g.6 = f.classroom_id)
           ),
      acl.grants
  );

CREATE OR REPLACE VIEW ai_mcp.v_program_rubrics
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    r.school_year_id, concat(toString(r.school_year_id - 1), '-', toString(r.school_year_id)) AS school_year_label,
    r.school_id, r.school_name, r.term_id, r.edu_level_code, r.grade_level_num,
    r.program_id, r.program_name, r.classroom_id, r.classroom_name,
    r.student_id, r.student_display_tag, r.student_name,
    r.skill_score, r.attitude_score, r.overall_band, r.rubric_feedback
FROM ai_core.fact_program_rubrics AS r
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_auth_year_id:UInt32}
      AND domain = 'rubric_he_daotao'
) AS acl
WHERE r.school_id IN {p_school_ids:Array(UInt32)}
  AND r.school_year_id IN {p_year_ids:Array(UInt32)}
  AND r.term_id IN {p_term_ids:Array(UInt8)}
  AND arrayExists(
      g -> g.1 = r.school_id
           AND (
               g.2 IN ('GROUP', 'SCHOOL')
               OR (g.2 = 'EDU_LEVEL' AND g.3 = r.edu_level_code)
               OR (g.2 = 'PROGRAM'   AND g.4 = r.program_id)
               OR (g.2 = 'GRADE'     AND g.5 = r.grade_level_num)
               OR (g.2 = 'CLASS'     AND g.6 = r.classroom_id)
           ),
      acl.grants
  );

CREATE OR REPLACE VIEW ai_mcp.v_score_progress
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    p.school_year_id, concat(toString(p.school_year_id - 1), '-', toString(p.school_year_id)) AS school_year_label,
    p.school_id, p.school_name, p.term_id, p.edu_level_code, p.grade_level_num,
    p.program_name, p.classroom_id, p.classroom_name, p.subject_id, p.subject_name,
    p.is_numeric, p.required_tx_count, p.student_count,
    p.missing_tx_count, p.missing_gk_count, p.missing_ck_count,
    p.missing_eval_count, p.missing_feedback_count,
    p.is_locked_mid, p.is_locked_final
FROM ai_core.score_entry_progress AS p
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, subject_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_auth_year_id:UInt32}
      AND domain = 'tien_do_khoa_diem'
) AS acl
WHERE p.school_id IN {p_school_ids:Array(UInt32)}
  AND p.school_year_id IN {p_year_ids:Array(UInt32)}
  AND p.term_id IN {p_term_ids:Array(UInt8)}
  AND arrayExists(
      g -> g.1 = p.school_id
           AND (
               g.2 IN ('GROUP', 'SCHOOL')
               OR (g.2 = 'EDU_LEVEL' AND g.3 = p.edu_level_code)
               OR (g.2 = 'PROGRAM'   AND g.4 = p.program_id)
               OR (g.2 = 'GRADE'     AND g.5 = p.grade_level_num)
               OR (g.2 = 'CLASS'     AND g.6 = p.classroom_id AND (g.7 = 0 OR g.7 = p.subject_id))
           ),
      acl.grants
  );

CREATE OR REPLACE VIEW ai_mcp.v_weekly_remarks
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    w.school_year_id, concat(toString(w.school_year_id - 1), '-', toString(w.school_year_id)) AS school_year_label,
    w.school_id, w.school_name, w.edu_level_code, w.grade_level_num,
    w.classroom_id, w.classroom_name, w.student_id, w.student_display_tag, w.student_name,
    w.week_no, w.need_attention, w.remark_text
FROM ai_core.weekly_notes AS w
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_auth_year_id:UInt32}
      AND domain = 'nhanxet_tuan'
) AS acl
WHERE w.school_id IN {p_school_ids:Array(UInt32)}
  AND w.school_year_id IN {p_year_ids:Array(UInt32)}
  AND arrayExists(
      g -> g.1 = w.school_id
           AND (
               g.2 IN ('GROUP', 'SCHOOL')
               OR (g.2 = 'EDU_LEVEL' AND g.3 = w.edu_level_code)
               OR (g.2 = 'PROGRAM'   AND g.4 = w.program_id)
               OR (g.2 = 'GRADE'     AND g.5 = w.grade_level_num)
               OR (g.2 = 'CLASS'     AND g.6 = w.classroom_id)
           ),
      acl.grants
  );

CREATE OR REPLACE VIEW ai_mcp.v_homeroom_eval
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    h.school_year_id, concat(toString(h.school_year_id - 1), '-', toString(h.school_year_id)) AS school_year_label,
    h.school_id, h.school_name, h.term_id, h.edu_level_code, h.grade_level_num,
    h.classroom_id, h.classroom_name, h.student_id, h.student_display_tag, h.student_name,
    h.conduct_rating, h.academic_rating, h.homeroom_feedback
FROM ai_core.homeroom_reviews AS h
CROSS JOIN (
    SELECT groupArray((school_id, domain, grant_level, edu_level_code, program_id, grade_level_num, classroom_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_auth_year_id:UInt32}
      AND domain IN ('nhanxet_gvcn_th', 'nhanxet_gvcn_thcs_thpt')
) AS acl
WHERE h.school_id IN {p_school_ids:Array(UInt32)}
  AND h.school_year_id IN {p_year_ids:Array(UInt32)}
  AND h.term_id IN {p_term_ids:Array(UInt8)}
  AND arrayExists(
      g -> g.1 = h.school_id
           AND g.2 = h.eval_domain
           AND (
               g.3 IN ('GROUP', 'SCHOOL')
               OR (g.3 = 'EDU_LEVEL' AND g.4 = h.edu_level_code)
               OR (g.3 = 'PROGRAM'   AND g.5 = h.program_id)
               OR (g.3 = 'GRADE'     AND g.6 = h.grade_level_num)
               OR (g.3 = 'CLASS'     AND g.7 = h.classroom_id)
           ),
      acl.grants
  );

CREATE OR REPLACE VIEW ai_mcp.v_hierarchy_rollup
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    a.school_year_id, concat(toString(a.school_year_id - 1), '-', toString(a.school_year_id)) AS school_year_label,
    a.school_id, a.school_name, a.term_id, a.edu_level_code,
    a.grade_level_num, a.grade_label_raw, a.program_id, a.program_name,
    a.classroom_id, a.classroom_name, a.is_moving_class, a.subject_id, a.subject_name,
    a.is_numeric, a.student_count,
    a.sum_gk, a.cnt_gk, a.sum_ck, a.cnt_ck, a.avg_ck,
    a.cnt_ck_ge_8, a.cnt_ck_lt_5, a.cnt_term_ge_8, a.cnt_term_lt_5, a.cnt_tier_t, a.cnt_missing_tx
FROM ai_core.agg_hierarchy_rollup AS a
CROSS JOIN (
    SELECT groupArray((school_id, domain, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, subject_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_auth_year_id:UInt32}
      AND domain IN ('diem_mon_th', 'diem_mon_thcs_thpt', 'diem_hs_kqht')
) AS acl
WHERE a.school_id IN {p_school_ids:Array(UInt32)}
  AND a.school_year_id IN {p_year_ids:Array(UInt32)}
  AND a.term_id IN {p_term_ids:Array(UInt8)}
  AND arrayExists(
      g -> g.1 = a.school_id
           AND (
               g.2 = 'diem_hs_kqht'
               OR (g.2 = 'diem_mon_th' AND a.edu_level_code = 'TH')
               OR (g.2 = 'diem_mon_thcs_thpt' AND a.edu_level_code != 'TH')
           )
           AND (
               g.3 IN ('GROUP', 'SCHOOL')
               OR (g.3 = 'EDU_LEVEL' AND g.4 = a.edu_level_code)
               OR (g.3 = 'PROGRAM'   AND g.5 = a.program_id)
               OR (g.3 = 'GRADE'     AND g.6 = a.grade_level_num)
               OR (g.3 = 'CLASS'     AND a.is_moving_class = 0 AND g.7 = a.classroom_id AND (g.2 = 'diem_hs_kqht' OR g.8 = 0 OR g.8 = a.subject_id))
               -- No group ID in this rollup, so a MOVING grant cannot authorize it.
           ),
      acl.grants
  );

-- =============================================================================
-- 3B. VIEW CÂY TỔ CHỨC PHÂN CẤP LIÊN CẤP (`ai_mcp.v_org_hierarchy`)
--     Cho phép duyệt/Roll-up/Drill-down Tập đoàn -> Trường -> Bậc (MN..TH..THPT..ĐH) -> Hệ/Khoa -> Khối/Năm -> Lớp
-- =============================================================================

CREATE OR REPLACE VIEW ai_mcp.v_org_hierarchy
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    e.school_year_id AS school_year_id,
    concat(toString(e.school_year_id - 1), '-', toString(e.school_year_id)) AS school_year_label,
    e.school_id AS school_id,
    e.school_name AS school_name,
    e.edu_level_code AS edu_level_code,
    e.program_id AS program_id,
    e.program_name AS program_name,
    e.grade_level_num AS grade_level_num,
    e.grade_label_raw AS grade_label_raw,
    toUInt32(e.entity_id_int) AS classroom_id,
    e.code_raw AS classroom_code,
    e.canonical_name AS classroom_name,
    concat(
        e.school_name, ' > ', e.edu_level_code, ' > ', e.program_name,
        ' > ', e.grade_label_raw, ' > ', e.canonical_name
    ) AS org_lineage_path,
    toUInt32(ifNull(st.active_student_count, 0)) AS active_student_count
FROM ai_core.dim_org_entities AS e
LEFT JOIN (
    SELECT school_year_id AS st_year, school_id AS st_school_id, homeroom_classroom_id AS st_cid, count() AS active_student_count
    FROM ai_core.dim_students
    WHERE school_year_id IN {p_year_ids:Array(UInt32)}
    GROUP BY school_year_id, school_id, homeroom_classroom_id
) AS st ON st.st_year = e.school_year_id AND st.st_school_id = e.school_id AND st.st_cid = toUInt32(e.entity_id_int)
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_auth_year_id:UInt32}
) AS acl
WHERE e.school_year_id IN {p_year_ids:Array(UInt32)}
  AND e.entity_type = 'classroom'
  AND e.school_id IN {p_school_ids:Array(UInt32)}
  AND arrayExists(
      g -> g.1 = e.school_id
           AND (
               g.2 IN ('GROUP', 'SCHOOL')
               OR (g.2 = 'EDU_LEVEL' AND g.3 = e.edu_level_code)
               OR (g.2 = 'PROGRAM'   AND g.4 = e.program_id)
               OR (g.2 = 'GRADE'     AND g.5 = e.grade_level_num)
               OR (g.2 = 'CLASS'     AND g.6 = toUInt32(e.entity_id_int))
           ),
      acl.grants
  );

-- =============================================================================
-- 3C. ULTRA-FAST SKIPPING-INDEX PRE-GROUNDING VIEWS (<10ms trên 10M+ dòng!)
--     Sử dụng `bloom_filter` / `tokenbf_v1` trên `name_tokens` thay cho `ngramDistance` scan
-- =============================================================================

CREATE OR REPLACE VIEW ai_mcp.v_fast_entity_lookup
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    s.school_id AS school_id,
    s.school_name AS school_name,
    s.edu_level_code AS edu_level_code,
    s.grade_level_num AS grade_level_num,
    s.program_id AS program_id,
    s.program_name AS program_name,
    s.homeroom_classroom_id AS classroom_id,
    s.classroom_name AS classroom_name,
    s.student_id AS student_id,
    s.student_code AS student_code,
    s.student_display_tag AS student_display_tag,
    s.student_name AS student_name,
    s.name_tokens AS name_tokens,
    arrayCount(nt -> has({p_tokens:Array(String)}, nt), s.name_tokens) AS exact_hits,
    if(length(s.name_tokens) > 0 AND has({p_tokens:Array(String)}, s.name_tokens[length(s.name_tokens)]), 1, 0) AS given_name_matched
FROM ai_core.dim_students AS s
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, moving_group_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_year_id:UInt32}
) AS acl
WHERE s.school_year_id = {p_year_id:UInt32}
  AND s.school_id IN {p_school_ids:Array(UInt32)}
  AND hasAny(s.name_tokens, {p_tokens:Array(String)})
  AND arrayExists(
      g -> g.1 = s.school_id
           AND (
               g.2 IN ('GROUP', 'SCHOOL')
               OR (g.2 = 'EDU_LEVEL' AND g.3 = s.edu_level_code)
               OR (g.2 = 'PROGRAM'   AND g.4 = s.program_id)
               OR (g.2 = 'GRADE'     AND g.5 = s.grade_level_num)
               OR (g.2 = 'CLASS'     AND g.6 = s.homeroom_classroom_id)
               OR (g.2 = 'MOVING'    AND has(s.moving_group_ids, g.7))
           ),
      acl.grants
  )
ORDER BY exact_hits DESC, given_name_matched DESC, s.school_id ASC, s.classroom_name ASC, s.student_id ASC
LIMIT 25;

CREATE OR REPLACE VIEW ai_mcp.v_fast_catalog_lookup
SQL SECURITY DEFINER DEFINER = mcp_rls AS
SELECT
    e.entity_type AS entity_type,
    e.school_id AS school_id,
    e.school_name AS school_name,
    e.edu_level_code AS edu_level_code,
    e.grade_level_num AS grade_level_num,
    e.program_id AS program_id,
    e.program_name AS program_name,
    e.entity_id_int AS entity_id_int,
    e.entity_id_uuid AS entity_id_uuid,
    e.code_raw AS code_raw,
    e.canonical_name AS canonical_name,
    e.active_class_ids AS active_class_ids,
    arrayCount(nt -> has({p_tokens:Array(String)}, nt), e.name_tokens) AS exact_hits
FROM ai_core.dim_org_entities AS e
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, moving_group_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_year_id:UInt32}
) AS acl
WHERE e.school_year_id = {p_year_id:UInt32}
  AND hasAny(e.name_tokens, {p_tokens:Array(String)})
  AND (
      (e.entity_type IN ('program', 'subject') AND notEmpty(acl.grants))
      OR (e.entity_type='school' AND e.school_id IN {p_school_ids:Array(UInt32)} AND arrayExists(g -> g.1=e.school_id, acl.grants))
      OR (
          e.school_id IN {p_school_ids:Array(UInt32)}
          AND arrayExists(
              g -> g.1 = e.school_id
                   AND (
                       (e.entity_type = 'classroom' AND (
                           g.2 IN ('GROUP', 'SCHOOL')
                           OR (g.2 = 'EDU_LEVEL' AND g.3 = e.edu_level_code)
                           OR (g.2 = 'PROGRAM'   AND g.4 = e.program_id)
                           OR (g.2 = 'GRADE'     AND g.5 = e.grade_level_num)
                           OR (g.2 = 'CLASS'     AND g.6 = toUInt32(e.entity_id_int))
                       ))
                       OR (e.entity_type = 'moving_group' AND (
                           g.2 IN ('GROUP', 'SCHOOL')
                           OR (g.2='EDU_LEVEL' AND g.3=e.edu_level_code)
                           OR (g.2='PROGRAM' AND g.4=e.program_id)
                           OR (g.2='MOVING' AND g.7=e.entity_id_uuid)
                       ))
                   ),
              acl.grants
          )
      )
  )
ORDER BY exact_hits DESC, e.entity_type ASC, e.canonical_name ASC
LIMIT 25;

-- =============================================================================
-- 4. CLICKHOUSE C++ SIMD DYNAMIC ENTITY SEARCH VIEWS (0% PYTHON REGEX, 0% HARDCODED STOPWORDS!)
--    Trọng số Corpus IDF tự động tính sống từ tần suất token trong DB + Lọc nhánh cây phân cấp
-- =============================================================================

CREATE OR REPLACE VIEW ai_mcp.v_search_catalog_simd
SQL SECURITY DEFINER DEFINER = mcp_rls AS
WITH
    trimBoth(replaceRegexpAll(lowerUTF8(replaceAll(replaceAll(normalizeUTF8NFKD({p_query:String}), 'đ', 'd'), 'Đ', 'd')), '\\p{Mn}+', '')) AS q_fold,
    replaceRegexpAll(q_fold, '[^a-z0-9]', '') AS q_compact,
    arrayFilter(x -> lengthUTF8(x) >= 1, splitByNonAlpha(q_fold)) AS q_tokens,
    if(
        length(q_tokens) >= 2,
        arrayMap(i -> concat(q_tokens[i], q_tokens[i + 1]), range(1, length(q_tokens))),
        CAST([], 'Array(String)')
    ) AS q_bigrams
SELECT DISTINCT
    e.entity_type AS entity_type,
    e.school_id AS school_id,
    e.school_name AS school_name,
    e.edu_level_code AS edu_level_code,
    e.grade_level_num AS grade_level_num,
    e.grade_label_raw AS grade_label_raw,
    e.program_id AS program_id,
    e.program_name AS program_name,
    e.entity_id_int AS entity_id_int,
    e.entity_id_uuid AS entity_id_uuid,
    e.code_raw AS code_raw,
    e.canonical_name AS canonical_name,
    e.active_class_ids AS active_class_ids,
    if(e.school_id = 0 OR has({p_school_ids:Array(UInt32)}, e.school_id), 1, 0) AS is_in_user_scope,
    round(
        if(q_fold = '', 50.0, 0.0)
        + if(
            q_fold != ''
            AND e.entity_type NOT IN ('school', 'program')
            AND length(e.name_tokens) >= 1
            AND arrayAll(nt -> has(q_tokens, nt), e.name_tokens),
            105.0,
            0.0
        )
        + if(
            q_fold != ''
            AND length(replaceRegexpAll(e.name_fold, '[^a-z0-9]', '')) >= 2
            AND (
                q_compact = replaceRegexpAll(e.name_fold, '[^a-z0-9]', '')
                OR has(q_tokens, replaceRegexpAll(e.name_fold, '[^a-z0-9]', ''))
                OR has(q_bigrams, replaceRegexpAll(e.name_fold, '[^a-z0-9]', ''))
            ),
            112.0,
            0.0
        )
        + if(
            q_fold != ''
            AND length(e.name_tokens) >= 2
            AND arrayExists(
                bg -> length(bg) >= 3 AND (has(q_tokens, bg) OR has(q_bigrams, bg)),
                arrayMap(i -> concat(e.name_tokens[i], e.name_tokens[i + 1]), range(1, length(e.name_tokens)))
            ),
            104.0,
            0.0
        )
        + if(
            q_fold != ''
            AND e.entity_type = 'classroom'
            AND length(e.name_tokens) >= 2
            AND lengthUTF8(e.name_tokens[1]) >= 2
            AND match(e.name_tokens[1], '[0-9]')
            AND has(q_tokens, e.name_tokens[1]),
            92.0,
            0.0
        )
        + if(
            q_fold != ''
            AND length(replaceRegexpAll(lowerUTF8(e.code_raw), '[^a-z0-9]', '')) >= 3
            AND (
                has(q_tokens, lowerUTF8(e.code_raw))
                OR position(q_compact, replaceRegexpAll(lowerUTF8(e.code_raw), '[^a-z0-9]', '')) > 0
            ),
            110.0,
            0.0
        )
        + arraySum(
            arrayMap(
                nt -> if(
                    (lengthUTF8(nt) >= 2 OR length(e.name_tokens) <= 3) AND has(q_tokens, nt),
                    48.0 / log2(2.0 + toFloat64(if(indexOf(idf_map.toks, nt) > 0, idf_map.dfs[indexOf(idf_map.toks, nt)], 1))),
                    if(
                        lengthUTF8(nt) >= 4
                        AND arrayExists(qt -> lengthUTF8(qt) >= 4 AND damerauLevenshteinDistance(nt, qt) <= 1, q_tokens),
                        28.0 / log2(2.0 + toFloat64(if(indexOf(idf_map.toks, nt) > 0, idf_map.dfs[indexOf(idf_map.toks, nt)], 1))),
                        0.0
                    )
                ),
                e.name_tokens
            )
        )
        + if(q_fold != '', 18.0 * (1.0 - ngramDistanceCaseInsensitiveUTF8(q_fold, e.name_fold)), 0.0),
        2
    ) AS simd_score
FROM ai_core.dim_org_entities AS e
CROSS JOIN (
    SELECT groupArray(tok) AS toks, groupArray(df) AS dfs
    FROM (
        SELECT tok, count() AS df
        FROM ai_core.dim_org_entities
        ARRAY JOIN name_tokens AS tok
        WHERE school_year_id = {p_year_id:UInt32}
        GROUP BY tok
    )
) AS idf_map
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, moving_group_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_year_id:UInt32}
) AS acl
WHERE e.school_year_id = {p_year_id:UInt32}
  AND ({p_entity_type:String} = '' OR {p_entity_type:String} = 'all' OR e.entity_type = {p_entity_type:String})
  AND ({p_edu_level:String} = '' OR e.edu_level_code = '' OR e.edu_level_code = {p_edu_level:String})
  AND ({p_program_id:UInt32} = 0 OR e.program_id = 0 OR e.program_id = {p_program_id:UInt32})
  AND ({p_grade_num:Int16} = -999 OR e.grade_level_num < -10 OR e.grade_level_num = {p_grade_num:Int16})
  AND ({p_classroom_id:UInt32} = 0 OR (e.entity_type = 'classroom' AND toUInt32(e.entity_id_int) = {p_classroom_id:UInt32}) OR (e.entity_type = 'subject' AND has(e.active_class_ids, {p_classroom_id:UInt32})))
  AND (
      (e.entity_type IN ('program', 'subject') AND notEmpty(acl.grants))
      OR (e.entity_type='school' AND e.school_id IN {p_school_ids:Array(UInt32)} AND arrayExists(g -> g.1=e.school_id, acl.grants))
      OR (
          e.school_id IN {p_school_ids:Array(UInt32)}
          AND arrayExists(
              g -> g.1 = e.school_id
                   AND (
                       (e.entity_type = 'classroom' AND (
                           g.2 IN ('GROUP', 'SCHOOL')
                           OR (g.2 = 'EDU_LEVEL' AND g.3 = e.edu_level_code)
                           OR (g.2 = 'PROGRAM'   AND g.4 = e.program_id)
                           OR (g.2 = 'GRADE'     AND g.5 = e.grade_level_num)
                           OR (g.2 = 'CLASS'     AND g.6 = toUInt32(e.entity_id_int))
                       ))
                       OR (e.entity_type = 'moving_group' AND (
                           g.2 IN ('GROUP', 'SCHOOL')
                           OR (g.2='EDU_LEVEL' AND g.3=e.edu_level_code)
                           OR (g.2='PROGRAM' AND g.4=e.program_id)
                           OR (g.2='MOVING' AND g.7=e.entity_id_uuid)
                       ))
                   ),
              acl.grants
          )
      )
  )
  AND (
      q_fold = ''
      OR (e.entity_type = 'school' AND simd_score >= 46.0)
      OR (e.entity_type = 'program' AND simd_score >= 38.0)
      OR (e.entity_type NOT IN ('school', 'program') AND simd_score >= 28.0)
  )
ORDER BY is_in_user_scope DESC, simd_score DESC, e.entity_type ASC, e.canonical_name ASC
LIMIT 40;

CREATE OR REPLACE VIEW ai_mcp.v_search_students_simd
SQL SECURITY DEFINER DEFINER = mcp_rls AS
WITH
    trimBoth(replaceRegexpAll(lowerUTF8(replaceAll(replaceAll(normalizeUTF8NFKD({p_query:String}), 'đ', 'd'), 'Đ', 'd')), '\\p{Mn}+', '')) AS q_fold,
    replaceRegexpAll(q_fold, '[^a-z0-9]', '') AS q_compact,
    arrayFilter(x -> lengthUTF8(x) >= 1, splitByNonAlpha(q_fold)) AS q_all_tokens,
    arrayFilter(x -> lengthUTF8(x) >= 2, q_all_tokens) AS q_tokens,
    if(
        length(q_all_tokens) >= 2,
        arrayMap(i -> concat(q_all_tokens[i], q_all_tokens[i + 1]), range(1, length(q_all_tokens))),
        CAST([], 'Array(String)')
    ) AS q_bigrams,
    length(q_tokens) AS n_q
SELECT
    s.school_id AS school_id,
    s.school_name AS school_name,
    s.edu_level_code AS edu_level_code,
    s.grade_level_num AS grade_level_num,
    s.grade_label_raw AS grade_label_raw,
    s.program_id AS program_id,
    s.program_name AS program_name,
    s.homeroom_classroom_id AS classroom_id,
    s.classroom_name AS classroom_name,
    s.moving_group_ids AS moving_group_ids,
    s.student_id AS student_id,
    s.student_code AS student_code,
    s.student_display_tag AS student_display_tag,
    s.student_name AS student_name,
    greatest(1, length(s.name_tokens)) AS n_s,
    extract(lowerUTF8(s.student_display_tag), '#([a-z0-9]{3,10})') AS tag_hash_id,
    replaceRegexpAll(lowerUTF8(s.student_code), '[^a-z0-9]', '') AS s_code_compact,
    if(
        q_fold != '' AND (
            (length(s_code_compact) >= 5 AND position(q_compact, s_code_compact) > 0)
            OR (
                tag_hash_id != ''
                AND (has(q_tokens, tag_hash_id) OR positionCaseInsensitiveUTF8(q_fold, concat('#', tag_hash_id)) > 0)
            )
        ),
        1,
        0
    ) AS code_or_tag_hit,
    arrayCount(nt -> has(q_tokens, nt), s.name_tokens) AS exact_word_hits,
    arrayCount(
        nt -> NOT has(q_tokens, nt)
              AND lengthUTF8(nt) >= 3
              AND arrayExists(qt -> lengthUTF8(qt) >= 3 AND damerauLevenshteinDistance(nt, qt) <= 1, q_tokens),
        s.name_tokens
    ) AS typo_word_hits,
    arrayStringConcat(
        arrayMap(
            nt -> if(
                has(q_tokens, nt)
                OR (lengthUTF8(nt) >= 3 AND arrayExists(qt -> lengthUTF8(qt) >= 3 AND damerauLevenshteinDistance(nt, qt) <= 1, q_tokens)),
                '1',
                '0'
            ),
            s.name_tokens
        ),
        ''
    ) AS stu_hit_mask,
    position(stu_hit_mask, '11') > 0 AS has_stu_adjacent_pair,
    endsWith(stu_hit_mask, '1') AS given_name_matched,
    position(stu_hit_mask, repeat('1', least(3, toUInt8(n_s)))) > 0 AS has_full_contiguous_span,
    arrayFilter(
        x -> lengthUTF8(x) >= 1,
        splitByNonAlpha(
            replaceRegexpAll(
                lowerUTF8(replaceAll(replaceAll(normalizeUTF8NFKD(concat(s.classroom_name, ' ', s.school_name, ' ', s.program_name, ' ', s.grade_label_raw, ' ', s.edu_level_code)), 'đ', 'd'), 'Đ', 'd')),
                '\\p{Mn}+',
                ''
            )
        )
    ) AS ctx_tokens,
    replaceRegexpAll(lowerUTF8(s.classroom_name), '[^a-z0-9]', '') AS cls_compact,
    arrayFilter(x -> lengthUTF8(x) >= 1, splitByNonAlpha(lowerUTF8(s.classroom_name))) AS cls_tokens,
    arrayCount(qt -> NOT has(s.name_tokens, qt) AND has(ctx_tokens, qt), q_all_tokens) AS ctx_word_hits,
    if(
        length(cls_compact) >= 2
        AND (
            has(q_all_tokens, cls_compact)
            OR has(q_bigrams, cls_compact)
            OR (
                length(cls_tokens) >= 2
                AND arrayExists(
                    bg -> length(bg) >= 3 AND (has(q_all_tokens, bg) OR has(q_bigrams, bg)),
                    arrayMap(i -> concat(cls_tokens[i], cls_tokens[i + 1]), range(1, length(cls_tokens)))
                )
            )
        ),
        75.0,
        0.0
    ) AS cls_context_bonus,
    round(
        if(q_fold = '', 50.0, 0.0)
        + if(code_or_tag_hit = 1, 190.0, 0.0)
        + if(q_fold != '' AND positionCaseInsensitiveUTF8(q_fold, s.name_fold) > 0, 125.0, 0.0)
        + 36.0 * exact_word_hits
        + 26.0 * typo_word_hits
        + if(has_full_contiguous_span, 55.0, if(has_stu_adjacent_pair, 38.0, 0.0))
        + if(given_name_matched, 16.0, 0.0)
        + 18.0 * ctx_word_hits
        + cls_context_bonus
        + if(q_fold != '', 20.0 * (1.0 - ngramDistanceCaseInsensitiveUTF8(q_fold, s.name_fold)), 0.0),
        2
    ) AS simd_score
FROM ai_core.dim_students AS s
CROSS JOIN (
    SELECT groupArray((school_id, grant_level, edu_level_code, program_id, grade_level_num, classroom_id, moving_group_id)) AS grants
    FROM ai_core.permission
    WHERE school_year_id = {p_year_id:UInt32}
) AS acl
WHERE s.school_year_id = {p_year_id:UInt32}
  AND s.school_id IN {p_school_ids:Array(UInt32)}
  AND ({p_edu_level:String} = '' OR s.edu_level_code = {p_edu_level:String})
  AND ({p_program_id:UInt32} = 0 OR s.program_id = {p_program_id:UInt32})
  AND ({p_grade_num:Int16} = -999 OR s.grade_level_num = {p_grade_num:Int16})
  AND ({p_classroom_id:UInt32} = 0 OR s.homeroom_classroom_id = {p_classroom_id:UInt32})
  AND arrayExists(
      g -> g.1 = s.school_id
           AND (
               g.2 IN ('GROUP', 'SCHOOL')
               OR (g.2 = 'EDU_LEVEL' AND g.3 = s.edu_level_code)
               OR (g.2 = 'PROGRAM'   AND g.4 = s.program_id)
               OR (g.2 = 'GRADE'     AND g.5 = s.grade_level_num)
               OR (g.2 = 'CLASS'     AND g.6 = s.homeroom_classroom_id)
               OR (g.2 = 'MOVING'    AND has(s.moving_group_ids, g.7))
           ),
      acl.grants
  )
  AND (
      (q_fold = '' AND ({p_classroom_id:UInt32} > 0 OR {p_grade_num:Int16} != -999 OR {p_edu_level:String} != ''))
      OR code_or_tag_hit = 1
      OR (
          q_fold != ''
          AND (
              positionCaseInsensitiveUTF8(q_fold, s.name_fold) > 0
              OR (n_q = 1 AND (has(s.name_tokens, q_tokens[1]) OR (lengthUTF8(q_tokens[1]) >= 3 AND typo_word_hits >= 1)))
              OR ((exact_word_hits + typo_word_hits) >= n_s AND exact_word_hits >= 1 AND has_stu_adjacent_pair)
              OR ((exact_word_hits + typo_word_hits) >= 2 AND exact_word_hits >= 1 AND given_name_matched AND has_stu_adjacent_pair)
          )
      )
  )
ORDER BY simd_score DESC, s.school_id ASC, s.edu_level_code ASC, s.classroom_name ASC, s.student_id ASC
LIMIT 30;

-- =============================================================================
-- 5. VIEW RAG PHÂN CẤP: PRE-TOP-K ACL + HNSW VECTOR & LIVE CORPUS-IDF HYBRID RRF
--    + PARENT-CHILD RECOVERY + GHI ĐÈ QUY CHẾ THEO CẤP (`hierarchy_tier` 1..6)
-- =============================================================================

CREATE OR REPLACE VIEW ai_mcp.v_rag_hybrid_search
SQL SECURITY DEFINER DEFINER = mcp_rls AS
WITH
    trimBoth(replaceRegexpAll(lowerUTF8(replaceAll(replaceAll(normalizeUTF8NFKD({p_raw_query:String}), 'đ', 'd'), 'Đ', 'd')), '\\p{Mn}+', '')) AS q_fold,
    chunk_corpus_idf AS (
        SELECT
            toUInt64(greatest(1, (SELECT count() FROM ai_core.rag_child_chunks WHERE school_year_id = {p_year_id:UInt32} AND is_active_version = 1))) AS total_chunks,
            groupArray(tok) AS toks,
            groupArray(df) AS dfs
        FROM (
            SELECT tok, count() AS df
            FROM (
                SELECT chunk_id, arrayDistinct(arrayFilter(x -> lengthUTF8(x) >= 2, splitByNonAlpha(text_fold))) AS c_toks
                FROM ai_core.rag_child_chunks
                WHERE school_year_id = {p_year_id:UInt32}
                  AND is_active_version = 1
                  AND arrayExists(qt -> positionCaseInsensitiveUTF8(text_fold, qt) > 0, {p_query_tokens:Array(String)})
            )
            ARRAY JOIN c_toks AS tok
            WHERE has({p_query_tokens:Array(String)}, tok)
            GROUP BY tok
        )
    ),
    authorized_scored AS (
        SELECT DISTINCT
            c.chunk_id AS chunk_id,
            c.parent_section_id AS parent_section_id,
            cosineDistance(c.embedding, {p_query_vec:Array(Float32)}) AS vec_dist,
            arrayCount(tok -> positionCaseInsensitiveUTF8(c.text_fold, tok) > 0, {p_query_tokens:Array(String)}) AS token_hits,
            arraySum(
                arrayMap(
                    tok -> toFloat64(ifNull(if(
                        positionCaseInsensitiveUTF8(c.text_fold, tok) > 0,
                        log2(2.0 + toFloat64(ifNull(idf.total_chunks, 1)) / (1.0 + toFloat64(if(indexOf(idf.toks, tok) > 0, idf.dfs[indexOf(idf.toks, tok)], 1)))),
                        0.0
                    ), 0.0)),
                    {p_query_tokens:Array(String)}
                )
            ) AS lex_idf_score,
            1.0 - ngramDistanceCaseInsensitiveUTF8(q_fold, c.text_fold) AS ngram_sim
        FROM ai_core.rag_child_chunks AS c
        CROSS JOIN chunk_corpus_idf AS idf
        CROSS JOIN (
            SELECT DISTINCT school_id, domain, grant_level, edu_level_code, program_id, classroom_id
            FROM ai_core.permission
            WHERE school_year_id = {p_year_id:UInt32}
        ) AS g
        WHERE c.school_year_id = {p_year_id:UInt32}
          AND c.is_active_version = 1
          AND (c.school_id = 0 OR c.school_id IN {p_target_school_ids:Array(UInt32)})
          AND (c.edu_level_code = '' OR {p_target_edu_level:String} = '' OR c.edu_level_code = {p_target_edu_level:String})
          AND (c.program_id = 0 OR {p_target_program_id:UInt32} = 0 OR c.program_id = {p_target_program_id:UInt32})
          AND (
              (c.required_domain = 'public_policy' AND (
                  c.school_id = 0
                  OR (g.school_id = c.school_id AND (
                      c.program_id = 0
                      OR g.grant_level IN ('GROUP', 'SCHOOL', 'EDU_LEVEL', 'GRADE', 'CLASS')
                      OR g.program_id = c.program_id
                  ))
              ))
              OR (c.required_domain != 'public_policy' AND g.school_id = c.school_id AND g.domain = c.required_domain AND (
                  g.grant_level IN ('GROUP', 'SCHOOL')
                  OR (g.grant_level = 'EDU_LEVEL' AND g.edu_level_code = c.edu_level_code)
                  OR (g.grant_level = 'PROGRAM'   AND g.program_id = c.program_id)
                  -- Restricted documents have no grade field to verify a GRADE grant.
                  OR (g.grant_level = 'CLASS'     AND g.classroom_id = c.classroom_id)
              ))
          )
    ),
    dual_ranked AS (
        SELECT
            chunk_id,
            parent_section_id,
            vec_dist,
            token_hits,
            lex_idf_score,
            ngram_sim,
            if(
                vec_dist <= 0.78,
                row_number() OVER (ORDER BY (vec_dist <= 0.78) DESC, vec_dist ASC, chunk_id ASC),
                toUInt64(0)
            ) AS vec_rank,
            if(
                lex_idf_score > 0.0 OR ngram_sim > 0.14,
                row_number() OVER (ORDER BY (lex_idf_score > 0.0 OR ngram_sim > 0.14) DESC, lex_idf_score DESC, ngram_sim DESC, chunk_id ASC),
                toUInt64(0)
            ) AS lex_rank
        FROM authorized_scored
        WHERE lex_idf_score > 0.0 OR vec_dist <= 0.78 OR ngram_sim > 0.14
    ),
    fused_parents AS (
        SELECT
            parent_section_id,
            minIf(vec_rank, vec_rank > 0 AND vec_rank <= 30) AS best_vec_rank,
            minIf(lex_rank, lex_rank > 0 AND lex_rank <= 30) AS best_lex_rank,
            max(
                if(vec_rank > 0 AND vec_rank <= 30, 1.0 / (60.0 + vec_rank), 0.0)
                + if(lex_rank > 0 AND lex_rank <= 30, 1.0 / (60.0 + lex_rank), 0.0)
            ) AS rrf_score
        FROM dual_ranked
        WHERE (vec_rank > 0 AND vec_rank <= 30) OR (lex_rank > 0 AND lex_rank <= 30)
        GROUP BY parent_section_id
    ),
    ranked_sections AS (
        SELECT
            p.parent_section_id AS parent_section_id,
            p.doc_id AS doc_id,
            p.doc_title AS doc_title,
            p.section_heading AS section_heading,
            p.section_breadcrumb AS section_breadcrumb,
            p.doc_category AS doc_category,
            p.hierarchy_tier AS hierarchy_tier,
            p.policy_topic_key AS policy_topic_key,
            p.version_no AS version_no,
            p.school_id AS school_id,
            p.edu_level_code AS edu_level_code,
            p.program_id AS program_id,
            p.classroom_id AS classroom_id,
            p.required_domain AS required_domain,
            p.parent_raw_text AS parent_raw_text,
            f.best_vec_rank AS best_vec_rank,
            f.best_lex_rank AS best_lex_rank,
            f.rrf_score AS rrf_score,
            f.rrf_score * (1.0 + 0.04 * p.hierarchy_tier) AS specificity_boosted_score,
            if(
                p.policy_topic_key = '',
                toUInt64(1),
                row_number() OVER (
                    PARTITION BY
                        p.policy_topic_key,
                        if(length({p_target_school_ids:Array(UInt32)}) = 1, toUInt32(0), p.school_id),
                        if({p_target_program_id:UInt32} > 0, toUInt32(0), p.program_id),
                        if({p_target_edu_level:String} != '', '', p.edu_level_code)
                    ORDER BY p.hierarchy_tier DESC, p.version_no DESC, f.rrf_score DESC
                )
            ) AS topic_tier_rank,
            first_value(p.doc_title) OVER (
                PARTITION BY
                    p.policy_topic_key,
                    if(length({p_target_school_ids:Array(UInt32)}) = 1, toUInt32(0), p.school_id),
                    if({p_target_program_id:UInt32} > 0, toUInt32(0), p.program_id),
                    if({p_target_edu_level:String} != '', '', p.edu_level_code)
                ORDER BY p.hierarchy_tier DESC, p.version_no DESC, f.rrf_score DESC
            ) AS winning_override_doc
        FROM fused_parents AS f
        INNER JOIN ai_core.rag_parent_sections AS p
            ON p.parent_section_id = f.parent_section_id
           AND p.school_year_id = {p_year_id:UInt32}
           AND p.is_active_version = 1
    )
SELECT
    parent_section_id,
    doc_id,
    doc_title,
    section_heading,
    section_breadcrumb,
    doc_category,
    hierarchy_tier,
    multiIf(
        hierarchy_tier = 1, 'Tầng 1: Bộ GD&ĐT',
        hierarchy_tier = 2, 'Tầng 2: Tập đoàn Sao Khuê',
        hierarchy_tier = 3, 'Tầng 3: Cơ sở Trường',
        hierarchy_tier = 4, 'Tầng 4: Cấp học',
        hierarchy_tier = 5, 'Tầng 5: Hệ Đào tạo Đặc thù',
        'Tầng 6: Biên bản Lớp / Hồ sơ HS (Khóa ACL)'
    ) AS tier_label,
    policy_topic_key,
    school_id,
    edu_level_code,
    program_id,
    classroom_id,
    required_domain,
    best_vec_rank,
    best_lex_rank,
    round(rrf_score, 5) AS rrf_score,
    round(specificity_boosted_score, 5) AS final_score,
    if(topic_tier_rank = 1, 'EFFECTIVE_ACTIVE_RULE', concat('OVERRIDDEN_BY: ', winning_override_doc)) AS override_status,
    parent_raw_text
FROM ranked_sections
WHERE ({p_include_overridden:UInt8} = 1 OR topic_tier_rank = 1)
ORDER BY (topic_tier_rank = 1) DESC, final_score DESC
LIMIT {p_top_k:UInt8};

-- =============================================================================
-- 6. HAI TÀI KHOẢN DB CHỈ ĐỌC ĐỘC LẬP (ZERO-TRUST LEAST PRIVILEGE)
-- =============================================================================

CREATE USER OR REPLACE mcp_auth_reader
    IDENTIFIED WITH sha256_hash BY '__MCP_AUTH_READER_SHA256__'
    SETTINGS readonly = 1, max_execution_time = 2, max_memory_usage = 67108864;

CREATE USER OR REPLACE mcp_query_runner
    IDENTIFIED WITH sha256_hash BY '__MCP_QUERY_RUNNER_SHA256__'
    SETTINGS readonly = 1, join_use_nulls = 1, max_execution_time = 5, max_memory_usage = 268435456, max_rows_to_read = 5000000, max_result_rows = 5000, result_overflow_mode = 'break';

REVOKE ALL ON *.* FROM mcp_auth_reader;
REVOKE ALL ON *.* FROM mcp_query_runner;

DROP VIEW IF EXISTS ai_mcp.v_ticket_grants;
GRANT SELECT ON ai_mcp.v_auth_permission TO mcp_auth_reader;
GRANT SELECT ON ai_mcp.v_auth_org_summary TO mcp_auth_reader;

GRANT SELECT ON ai_mcp.v_subject_scores TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_student_all_subjects TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_program_rubrics TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_score_progress TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_weekly_remarks TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_homeroom_eval TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_hierarchy_rollup TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_org_hierarchy TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_fast_entity_lookup TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_fast_catalog_lookup TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_search_catalog_simd TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_search_students_simd TO mcp_query_views;
GRANT SELECT ON ai_mcp.v_rag_hybrid_search TO mcp_query_views;
