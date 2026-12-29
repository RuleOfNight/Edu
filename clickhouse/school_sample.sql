-- School demo projection of clickhouse/init_clickhouse.sql. Schema only.
CREATE TABLE IF NOT EXISTS ai_core.dim_org_entities (
    entity_uid String,
    entity_type LowCardinality(String),
    school_id UInt32,
    school_name LowCardinality(String),
    school_year_id UInt32,
    grade_level_num Int16,
    program_id UInt32,
    canonical_name String
)
ENGINE = MergeTree
ORDER BY (school_year_id, entity_type, school_id, entity_uid);

CREATE TABLE IF NOT EXISTS ai_core.dim_students (
    school_id UInt32,
    school_year_id UInt32,
    grade_level_num Int16,
    program_id UInt32,
    homeroom_classroom_id UInt32,
    classroom_name LowCardinality(String),
    student_id UInt64,
    student_code String,
    student_name String
)
ENGINE = MergeTree
ORDER BY (school_year_id, school_id, homeroom_classroom_id, student_id);

CREATE TABLE IF NOT EXISTS ai_core.fact_academic_scores (
    school_id UInt32,
    school_year_id UInt32,
    term_id UInt8,
    classroom_id UInt32,
    subject_id UInt32,
    subject_name LowCardinality(String),
    student_id UInt64,
    tx_avg Nullable(Float32),
    gk Nullable(Float32),
    ck Nullable(Float32),
    term_avg Nullable(Float32)
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id, term_id)
ORDER BY (school_id, school_year_id, term_id, classroom_id, subject_id, student_id);

CREATE TABLE IF NOT EXISTS ai_core.fact_program_rubrics (
    school_id UInt32,
    school_year_id UInt32,
    term_id UInt8,
    program_id UInt32,
    classroom_id UInt32,
    student_id UInt64,
    skill_score Float32,
    attitude_score Float32,
    overall_band LowCardinality(String)
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id, term_id)
ORDER BY (school_id, school_year_id, term_id, program_id, classroom_id, student_id);

CREATE TABLE IF NOT EXISTS ai_core.score_entry_progress (
    school_id UInt32,
    school_year_id UInt32,
    term_id UInt8,
    classroom_id UInt32,
    subject_id UInt32,
    student_count UInt32,
    missing_tx_count UInt32,
    missing_gk_count UInt32,
    missing_ck_count UInt32
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id, term_id)
ORDER BY (school_id, school_year_id, term_id, classroom_id, subject_id);

CREATE TABLE IF NOT EXISTS ai_core.weekly_notes (
    school_id UInt32,
    school_year_id UInt32,
    classroom_id UInt32,
    student_id UInt64,
    week_no UInt8,
    need_attention UInt8,
    remark_text String
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id)
ORDER BY (school_id, school_year_id, classroom_id, week_no, student_id);

CREATE TABLE IF NOT EXISTS ai_core.homeroom_reviews (
    school_id UInt32,
    school_year_id UInt32,
    term_id UInt8,
    classroom_id UInt32,
    student_id UInt64,
    conduct_rating LowCardinality(String),
    academic_rating LowCardinality(String),
    homeroom_feedback String
)
ENGINE = MergeTree
PARTITION BY (school_id, school_year_id, term_id)
ORDER BY (school_id, school_year_id, term_id, classroom_id, student_id);

CREATE TABLE IF NOT EXISTS ai_core.agg_hierarchy_rollup (
    school_id UInt32,
    school_year_id UInt32,
    term_id UInt8,
    edu_level_code LowCardinality(String),
    grade_level_num Int16,
    program_id UInt32,
    classroom_id UInt32,
    is_moving_class UInt8 DEFAULT 0,
    subject_id UInt32,
    student_count UInt32,
    sum_ck Float64,
    cnt_ck UInt32,
    avg_ck Nullable(Float32)
)
ENGINE = MergeTree
ORDER BY (school_year_id, term_id, school_id, edu_level_code, grade_level_num, program_id, classroom_id, is_moving_class, subject_id);
