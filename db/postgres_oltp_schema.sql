-- =============================================================================
-- HỆ THỐNG GIÁO DỤC LIÊN CẤP SAO KHUÊ (SAO KHUE EDU GROUP — SKE)
-- POSTGRESQL OLTP MULTI-CAMPUS PRODUCTION SIMULATION SCHEMA (22 BẢNG)
--
-- Thiết kế mô phỏng 100% độ phức tạp thực tế của hệ thống SIS đa trường lớn:
--   1. Đa cơ sở (3 trường: Cầu Giấy K-12, Nam Sài Gòn Quốc tế không mã HS, Hòa Lạc THPT)
--   2. 1 lãnh đạo liên trường có nhiều `account_id` khác nhau ở mỗi cơ sở (nối qua `sso_subject`)
--   3. Tên khối không đồng nhất ('Khối 5', 'Grade 5', 'K10', 'Mầm 2') & lớp '5A' vs '5A2' vs '5A1 - Ngôi Nhà Cầu Vồng'
--   4. Lớp Moving xuyên khối dùng khóa UUID (`acad_moving_groups`) tách ngoài `acad_classrooms`
--   5. Trùng tên môn ('Toán Tiểu học' vs 'Toán Song Ngữ') khóa theo `acad_class_curricula`
--   6. 3 mô hình điểm vật lý: Tiểu học TT27 (`T/H/C`), Trung học TT22 (`tx`, `gk`, `ck`, `Đ/CĐ`), Rubric Hệ đào tạo
--   7. Bẫy phân quyền (`is_legacy_admin_flag=TRUE`, chuyên môn khả năng dạy vs phân công thật, soft-delete)
--   8. Cột PII nhạy cảm + PII gõ lẫn trong nhận xét + Prompt Injection thoát thẻ `</untrusted_data>`
--   9. Kho tài liệu Quy chế & Biên bản 5 tầng (`kb_documents`, `kb_sections`) có phiên bản & ghi đè theo cấp
-- =============================================================================

-- Dọn sạch cả bảng phiên bản cũ (nếu còn trên DB test) và bảng mới để chạy idempotent 100%
DROP TABLE IF EXISTS student_homeroom_eval CASCADE;
DROP TABLE IF EXISTS student_weekly_remark CASCADE;
DROP TABLE IF EXISTS score_lock_status CASCADE;
DROP TABLE IF EXISTS student_subject_score CASCADE;
DROP TABLE IF EXISTS student CASCADE;
DROP TABLE IF EXISTS classroom_teachers CASCADE;
DROP TABLE IF EXISTS teacher_subject_assignment CASCADE;
DROP TABLE IF EXISTS profile_teacher CASCADE;
DROP TABLE IF EXISTS subject CASCADE;
DROP TABLE IF EXISTS classroom CASCADE;
DROP TABLE IF EXISTS permission_user_permission CASCADE;
DROP TABLE IF EXISTS permission_role_permission CASCADE;
DROP TABLE IF EXISTS permission CASCADE;
DROP TABLE IF EXISTS user_roles CASCADE;
DROP TABLE IF EXISTS role CASCADE;
DROP TABLE IF EXISTS users CASCADE;

DROP TABLE IF EXISTS kb_sections CASCADE;
DROP TABLE IF EXISTS kb_documents CASCADE;
DROP TABLE IF EXISTS acad_gradebook_locks CASCADE;
DROP TABLE IF EXISTS acad_homeroom_reviews CASCADE;
DROP TABLE IF EXISTS acad_weekly_notes CASCADE;
DROP TABLE IF EXISTS acad_program_rubrics CASCADE;
DROP TABLE IF EXISTS acad_secondary_assessments CASCADE;
DROP TABLE IF EXISTS acad_primary_assessments CASCADE;
DROP TABLE IF EXISTS stu_profiles CASCADE;
DROP TABLE IF EXISTS acad_moving_instructors CASCADE;
DROP TABLE IF EXISTS acad_moving_enrollments CASCADE;
DROP TABLE IF EXISTS acad_moving_groups CASCADE;
DROP TABLE IF EXISTS acad_class_curricula CASCADE;
DROP TABLE IF EXISTS acad_class_assignments CASCADE;
DROP TABLE IF EXISTS hr_qualified_subjects CASCADE;
DROP TABLE IF EXISTS hr_faculty_profiles CASCADE;
DROP TABLE IF EXISTS acad_subjects CASCADE;
DROP TABLE IF EXISTS acad_classrooms CASCADE;
DROP TABLE IF EXISTS iam_account_permissions CASCADE;
DROP TABLE IF EXISTS iam_role_permissions CASCADE;
DROP TABLE IF EXISTS iam_permissions CASCADE;
DROP TABLE IF EXISTS iam_account_roles CASCADE;
DROP TABLE IF EXISTS iam_roles CASCADE;
DROP TABLE IF EXISTS iam_accounts CASCADE;
DROP TABLE IF EXISTS org_terms CASCADE;
DROP TABLE IF EXISTS org_academic_years CASCADE;
DROP TABLE IF EXISTS org_programs CASCADE;
DROP TABLE IF EXISTS org_schools CASCADE;
DROP TABLE IF EXISTS org_groups CASCADE;

-- =============================================================================
-- KHỐI 1: CẤU TRÚC TẬP ĐOÀN, CƠ SỞ TRƯỜNG, HỆ ĐÀO TẠO & CỬA SỔ HỌC KỲ (5 BẢNG)
-- =============================================================================

CREATE TABLE org_groups (
    id          INT PRIMARY KEY,
    code        VARCHAR(32) NOT NULL UNIQUE,
    name        VARCHAR(160) NOT NULL
);

CREATE TABLE org_schools (
    id                  INT PRIMARY KEY,
    group_id            INT NOT NULL REFERENCES org_groups(id),
    campus_code         VARCHAR(32) NOT NULL UNIQUE,
    name                VARCHAR(180) NOT NULL,
    region              VARCHAR(64) NOT NULL,
    has_student_code    BOOLEAN NOT NULL DEFAULT TRUE, -- Cơ sở 102 = FALSE (không có mã HS hiển thị!)
    grade_naming_style  VARCHAR(32) NOT NULL           -- 'VI_KHOI' | 'EN_GRADE' | 'COMPACT_K'
);

CREATE TABLE org_programs (
    id          INT PRIMARY KEY,
    code        VARCHAR(32) NOT NULL UNIQUE, -- 'STD' (Hệ Chuẩn), 'CLC' (Chất lượng cao), 'BILINGUAL' (Song ngữ Quốc tế)
    name        VARCHAR(120) NOT NULL
);

CREATE TABLE org_academic_years (
    id          INT PRIMARY KEY,
    label       VARCHAR(32) NOT NULL UNIQUE, -- '2025-2026'
    is_current  BOOLEAN NOT NULL DEFAULT TRUE
);

-- Cửa sổ nhập điểm học vụ (`grading_open_at..grading_close_at`) tách riêng lịch hành chính (`calendar_start..calendar_end`)
CREATE TABLE org_terms (
    id                  SMALLINT PRIMARY KEY,
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    code                VARCHAR(16) NOT NULL, -- 'HK1', 'HK2'
    calendar_start      DATE NOT NULL,
    calendar_end        DATE NOT NULL,
    grading_open_at     TIMESTAMPTZ NOT NULL,
    grading_close_at    TIMESTAMPTZ NOT NULL
);

-- =============================================================================
-- KHỐI 2: ĐỊNH DANH ĐA CƠ SỞ (SSO -> MULTI ACCOUNT_ID) & PHÂN QUYỀN RBAC (6 BẢNG)
-- =============================================================================

-- Lưu ý thực tế: bảng tài khoản phân mảnh theo từng `school_id`.
-- Cùng 1 lãnh đạo (`sso_subject`) làm việc ở 3 cơ sở sẽ có 3 dòng `id` (`account_id`) khác nhau!
CREATE TABLE iam_accounts (
    id              BIGINT PRIMARY KEY,
    school_id       INT NOT NULL REFERENCES org_schools(id),
    sso_subject     VARCHAR(150) NOT NULL,   -- Định danh người thật xuyên cơ sở (VD: 'minhtri.le@saokhue.edu.vn')
    username        VARCHAR(64) NOT NULL,
    full_name       VARCHAR(150) NOT NULL,
    personal_email  VARCHAR(150) NOT NULL,   -- PII: bị DROP 100% khi đồng bộ sang ClickHouse
    password_hash   VARCHAR(255) NOT NULL,   -- Secret: bị DROP 100% khi đồng bộ
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    deleted_at      TIMESTAMPTZ NULL,
    UNIQUE (school_id, username)
);

CREATE TABLE iam_roles (
    id                      INT PRIMARY KEY,
    school_id               INT NOT NULL REFERENCES org_schools(id),
    role_code               VARCHAR(50) NOT NULL,  -- 'GROUP_DIRECTOR', 'PRINCIPAL', 'PROG_COORD', 'ACADEMIC_STAFF', 'TEACHER', 'INTERN'
    name                    VARCHAR(140) NOT NULL,
    is_legacy_admin_flag    BOOLEAN NOT NULL DEFAULT FALSE, -- BẪY DB THẬT: cả TEACHER và INTERN đều đặt TRUE!
    is_master_template      BOOLEAN NOT NULL DEFAULT FALSE, -- BẪY DB THẬT: không dùng để mở quyền!
    is_active               BOOLEAN NOT NULL DEFAULT TRUE,
    deleted_at              TIMESTAMPTZ NULL
);

CREATE TABLE iam_account_roles (
    id          SERIAL PRIMARY KEY,
    account_id  BIGINT NOT NULL REFERENCES iam_accounts(id),
    role_id     INT NOT NULL REFERENCES iam_roles(id),
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    deleted_at  TIMESTAMPTZ NULL
);

CREATE TABLE iam_permissions (
    id          INT PRIMARY KEY,
    code        VARCHAR(120) NOT NULL UNIQUE,
    description VARCHAR(220) NOT NULL,
    is_action   BOOLEAN NOT NULL DEFAULT FALSE,
    env_enabled BOOLEAN NOT NULL DEFAULT TRUE, -- Mô phỏng cờ bật/tắt theo môi trường prod
    deleted_at  TIMESTAMPTZ NULL
);

CREATE TABLE iam_role_permissions (
    id              SERIAL PRIMARY KEY,
    role_id         INT NOT NULL REFERENCES iam_roles(id),
    permission_id   INT NOT NULL REFERENCES iam_permissions(id),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    deleted_at      TIMESTAMPTZ NULL
);

CREATE TABLE iam_account_permissions (
    id                  SERIAL PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    account_id          BIGINT NOT NULL REFERENCES iam_accounts(id),
    permission_id       INT NOT NULL REFERENCES iam_permissions(id),
    scoped_program_id   INT NULL REFERENCES org_programs(id), -- Hỗ trợ Điều phối viên Hệ đào tạo (VD: chỉ Hệ Song ngữ)
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    deleted_at          TIMESTAMPTZ NULL
);

-- =============================================================================
-- KHỐI 3: LỚP HÀNH CHÍNH, LỚP MOVING XUYÊN KHỐI (UUID), MÔN & PHÂN CÔNG (8 BẢNG)
-- =============================================================================

CREATE TABLE acad_classrooms (
    id                  INT PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    edu_level_code      VARCHAR(16) NOT NULL CHECK (length(trim(edu_level_code)) BETWEEN 2 AND 16),
    grade_label_raw     VARCHAR(50) NOT NULL,  -- Không đồng nhất giữa các trường: 'Khối 5' | 'Grade 5' | 'K10' | 'Mầm 2'
    program_id          INT NOT NULL REFERENCES org_programs(id),
    code                VARCHAR(40) NOT NULL,  -- Khác với name! VD: code='5A1-DEMO-SN', name='5A1 - Ngôi Nhà Cầu Vồng'
    name                VARCHAR(100) NOT NULL, -- VD: '5A', '5A2', '5A1 - Ngôi Nhà Cầu Vồng', '5/1', '5/2', '5 Starlight'
    deleted_at          TIMESTAMPTZ NULL
);

CREATE TABLE acad_subjects (
    id                      INT PRIMARY KEY,
    group_id                INT NOT NULL REFERENCES org_groups(id),
    code                    VARCHAR(40) NOT NULL UNIQUE,
    name                    VARCHAR(120) NOT NULL, -- Có trùng biến thể: 'Toán Tiểu học' vs 'Toán Song Ngữ (Maths Primary)'
    edu_level_code          VARCHAR(16) NOT NULL CHECK (length(trim(edu_level_code)) BETWEEN 2 AND 16),
    assessment_model        VARCHAR(16) NOT NULL CHECK (assessment_model IN ('PRIMARY_TT27', 'SECONDARY_TT22', 'PASS_FAIL')),
    is_numeric              BOOLEAN NOT NULL DEFAULT TRUE,
    required_regular_cnt    SMALLINT NOT NULL DEFAULT 0,
    deleted_at              TIMESTAMPTZ NULL
);

-- Bảng ràng buộc Khung chương trình thực học của từng lớp trong năm học (Chống bắt nhầm môn trùng tên!)
CREATE TABLE acad_class_curricula (
    id              SERIAL PRIMARY KEY,
    classroom_id    INT NOT NULL REFERENCES acad_classrooms(id),
    subject_id      INT NOT NULL REFERENCES acad_subjects(id),
    UNIQUE (classroom_id, subject_id)
);

CREATE TABLE hr_faculty_profiles (
    id                  INT PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    account_id          BIGINT NOT NULL REFERENCES iam_accounts(id),
    staff_code          VARCHAR(32) NOT NULL,
    full_name           VARCHAR(150) NOT NULL,
    mobile_phone        VARCHAR(20) NOT NULL,  -- PII giáo viên: DROP 100% khi sync
    national_id_cccd    VARCHAR(20) NOT NULL,  -- PII giáo viên: DROP 100% khi sync
    deleted_at          TIMESTAMPTZ NULL
);

-- BẪY SCHEMA: Danh sách môn giáo viên CÓ BẰNG CẤP/CHUYÊN MÔN DẠY (không phải phân công lớp thật!)
CREATE TABLE hr_qualified_subjects (
    id                  INT PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    faculty_profile_id  INT NOT NULL REFERENCES hr_faculty_profiles(id),
    subject_id          INT NOT NULL REFERENCES acad_subjects(id),
    deleted_at          TIMESTAMPTZ NULL
);

-- NGUỒN PHÂN CÔNG LỚP HÀNH CHÍNH THẬT (Chuỗi 4 bảng: acad_class_assignments -> acad_classrooms + hr_qualified_subjects -> hr_faculty_profiles)
CREATE TABLE acad_class_assignments (
    id                      SERIAL PRIMARY KEY,
    classroom_id            INT NOT NULL REFERENCES acad_classrooms(id),
    qualified_subject_id    INT NOT NULL REFERENCES hr_qualified_subjects(id),
    assignment_type         SMALLINT NOT NULL CHECK (assignment_type IN (1, 2)), -- 1 = GVCN (Homeroom), 2 = GVBM (Subject)
    deleted_at              TIMESTAMPTZ NULL
);

-- TRỤC 2: LỚP MOVING XUYÊN KHỐI (Khóa UUID, gom học sinh từ nhiều khối khác nhau!)
CREATE TABLE acad_moving_groups (
    id                  UUID PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    edu_level_code      VARCHAR(16) NOT NULL,
    subject_id          INT NOT NULL REFERENCES acad_subjects(id),
    code                VARCHAR(40) NOT NULL,
    name                VARCHAR(140) NOT NULL, -- VD: 'Nhóm Moving Tiếng Anh Bổ trợ B1 (Xuyên Khối 2-5)'
    deleted_at          TIMESTAMPTZ NULL
);

CREATE TABLE acad_moving_instructors (
    id                  SERIAL PRIMARY KEY,
    moving_group_id     UUID NOT NULL REFERENCES acad_moving_groups(id),
    faculty_profile_id  INT NOT NULL REFERENCES hr_faculty_profiles(id),
    deleted_at          TIMESTAMPTZ NULL
);

-- =============================================================================
-- KHỐI 4: HỒ SƠ HỌC SINH (KÈM PII), 3 BẢNG ĐIỂM VẬT LÝ & NHẬN XÉT (7 BẢNG)
-- =============================================================================

CREATE TABLE stu_profiles (
    id                      BIGINT PRIMARY KEY,
    school_id               INT NOT NULL REFERENCES org_schools(id),
    homeroom_classroom_id   INT NOT NULL REFERENCES acad_classrooms(id),
    student_code            VARCHAR(32) NULL,      -- NULL ở Cơ sở 102 Nam Sài Gòn!
    full_name               VARCHAR(150) NOT NULL, -- Có học sinh trùng tên xuyên trường & trùng ngay cùng lớp 5/2!
    gender                  VARCHAR(10) NOT NULL,
    birth_date              DATE NOT NULL,         -- ETL chỉ trích Tháng/Năm làm nhãn gỡ trùng nếu thiếu student_code, DROP ngày sinh đầy đủ!
    enrollment_status       SMALLINT NOT NULL DEFAULT 2, -- 2 = Đang theo học; 3 = Đã rút hồ sơ / chuyển trường
    -- 5 cột PII phụ huynh nhạy cảm (Bị cắt sạch 100% tại cổng ETL 1 chiều):
    guardian_fullname       VARCHAR(150) NOT NULL,
    guardian_phone          VARCHAR(20) NOT NULL,
    guardian_email          VARCHAR(150) NOT NULL,
    guardian_national_id    VARCHAR(20) NOT NULL,
    residence_address       VARCHAR(255) NOT NULL,
    deleted_at              TIMESTAMPTZ NULL
);

CREATE TABLE acad_moving_enrollments (
    id                  SERIAL PRIMARY KEY,
    moving_group_id     UUID NOT NULL REFERENCES acad_moving_groups(id),
    student_id          BIGINT NOT NULL REFERENCES stu_profiles(id),
    UNIQUE (moving_group_id, student_id)
);

-- Mô hình điểm 1: Tiểu học (Thông tư 27 — Mức đạt T/H/C + Điểm kiểm tra định kỳ GK/CK + hỗ trợ cả lớp Moving)
CREATE TABLE acad_primary_assessments (
    id                  BIGSERIAL PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    term_id             SMALLINT NOT NULL CHECK (term_id IN (1, 2)),
    student_id          BIGINT NOT NULL REFERENCES stu_profiles(id),
    subject_id          INT NOT NULL REFERENCES acad_subjects(id),
    moving_group_id     UUID NULL REFERENCES acad_moving_groups(id), -- Khác NULL nếu học theo nhóm Moving xuyên khối!
    achievement_level   VARCHAR(8) NULL CHECK (achievement_level IN ('T', 'H', 'C')), -- Hoàn thành Tốt / Hoàn thành / Chưa hoàn thành
    midterm_score       NUMERIC(4, 1) NULL,
    final_score         NUMERIC(4, 1) NULL,
    teacher_comment     TEXT NOT NULL DEFAULT '',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (student_id, subject_id, term_id)
);

-- Mô hình điểm 2: Trung học THCS & THPT (Thông tư 22 — Mảng ĐĐGtx + GK + CK + ĐTBmhk hoặc Đ/CĐ)
CREATE TABLE acad_secondary_assessments (
    id                  BIGSERIAL PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    term_id             SMALLINT NOT NULL CHECK (term_id IN (1, 2)),
    student_id          BIGINT NOT NULL REFERENCES stu_profiles(id),
    subject_id          INT NOT NULL REFERENCES acad_subjects(id),
    moving_group_id     UUID NULL REFERENCES acad_moving_groups(id),
    regular_scores      JSONB NOT NULL DEFAULT '[]'::jsonb,
    midterm_score       NUMERIC(4, 1) NULL,
    final_score         NUMERIC(4, 1) NULL,
    term_average        NUMERIC(4, 1) NULL,
    pass_fail_grade     VARCHAR(8) NULL CHECK (pass_fail_grade IN ('D', 'CD')),
    midterm_comment     TEXT NOT NULL DEFAULT '',
    final_comment       TEXT NOT NULL DEFAULT '',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (student_id, subject_id, term_id)
);

-- Mô hình điểm 3: Đánh giá Năng lực Hệ Đào tạo (Rubric kỹ năng / thái độ cho Hệ Chuẩn / CLC / Song ngữ)
CREATE TABLE acad_program_rubrics (
    id                  BIGSERIAL PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    term_id             SMALLINT NOT NULL CHECK (term_id IN (1, 2)),
    student_id          BIGINT NOT NULL REFERENCES stu_profiles(id),
    program_id          INT NOT NULL REFERENCES org_programs(id),
    skill_score         NUMERIC(4, 1) NOT NULL,
    attitude_score      NUMERIC(4, 1) NOT NULL,
    overall_band        VARCHAR(32) NOT NULL, -- 'Xuất sắc (Distinction)', 'Đạt chuẩn (Merit)', 'Cần hỗ trợ (Support)'
    rubric_feedback     TEXT NOT NULL DEFAULT '',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (student_id, program_id, term_id)
);

CREATE TABLE acad_gradebook_locks (
    id                  SERIAL PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    classroom_id        INT NOT NULL REFERENCES acad_classrooms(id),
    subject_id          INT NOT NULL REFERENCES acad_subjects(id),
    term_id             SMALLINT NOT NULL CHECK (term_id IN (1, 2)),
    is_locked_mid       BOOLEAN NOT NULL DEFAULT FALSE,
    is_locked_final     BOOLEAN NOT NULL DEFAULT FALSE,
    locked_at           TIMESTAMPTZ NULL,
    UNIQUE (classroom_id, subject_id, term_id)
);

CREATE TABLE acad_weekly_notes (
    id                  BIGSERIAL PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    classroom_id        INT NOT NULL REFERENCES acad_classrooms(id),
    student_id          BIGINT NOT NULL REFERENCES stu_profiles(id),
    week_no             SMALLINT NOT NULL,
    requires_followup   BOOLEAN NOT NULL DEFAULT FALSE,
    note_text           TEXT NOT NULL,
    author_account_id   BIGINT NOT NULL REFERENCES iam_accounts(id),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (student_id, week_no)
);

CREATE TABLE acad_homeroom_reviews (
    id                  BIGSERIAL PRIMARY KEY,
    school_id           INT NOT NULL REFERENCES org_schools(id),
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    classroom_id        INT NOT NULL REFERENCES acad_classrooms(id),
    student_id          BIGINT NOT NULL REFERENCES stu_profiles(id),
    term_id             SMALLINT NOT NULL CHECK (term_id IN (1, 2)),
    conduct_tier        VARCHAR(32) NOT NULL,
    academic_tier       VARCHAR(32) NOT NULL,
    review_summary      TEXT NOT NULL,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (student_id, term_id)
);

-- =============================================================================
-- KHỐI 5: KHO VĂN BẢN TRI THỨC & BIÊN BẢN PHÂN CẤP 6 TẦNG (2 BẢNG — NGUỒN RAG)
-- =============================================================================

CREATE TABLE kb_documents (
    doc_id              VARCHAR(64) PRIMARY KEY,
    academic_year_id    INT NOT NULL REFERENCES org_academic_years(id),
    doc_category        VARCHAR(32) NOT NULL, -- 'REGULATION' | 'HANDBOOK' | 'CLASS_MINUTES' | 'STUDENT_CASE'
    -- Tầng phân cấp: 1=Bộ GD | 2=Tập đoàn | 3=Trường/Cơ sở | 4=Cấp học | 5=Hệ đào tạo | 6=Lớp/Học sinh
    hierarchy_tier      SMALLINT NOT NULL CHECK (hierarchy_tier BETWEEN 1 AND 6),
    policy_topic_key    VARCHAR(80) NOT NULL DEFAULT '', -- VD: 'academic.warning_threshold', 'grading.award_criteria'
    version_no          SMALLINT NOT NULL DEFAULT 1,
    is_active_version   BOOLEAN NOT NULL DEFAULT TRUE,   -- FALSE = văn bản phiên bản cũ đã hết hiệu lực!
    supersedes_doc_id   VARCHAR(64) NULL,
    group_id            INT NOT NULL REFERENCES org_groups(id),
    school_id           INT NULL REFERENCES org_schools(id),       -- NULL = áp dụng toàn Tập đoàn / Bộ GD
    edu_level_code      VARCHAR(16) NOT NULL DEFAULT '',           -- '' = mọi cấp học
    program_id          INT NULL REFERENCES org_programs(id),      -- NULL = mọi hệ đào tạo
    classroom_id        INT NULL REFERENCES acad_classrooms(id),   -- Khác NULL với Biên bản họp lớp / Hồ sơ HS (Khóa ACL!)
    required_domain     VARCHAR(40) NOT NULL DEFAULT 'public_policy',
    title               VARCHAR(240) NOT NULL,
    effective_from      DATE NOT NULL
);

CREATE TABLE kb_sections (
    section_id          VARCHAR(80) PRIMARY KEY,
    doc_id              VARCHAR(64) NOT NULL REFERENCES kb_documents(doc_id) ON DELETE CASCADE,
    section_order       SMALLINT NOT NULL,
    section_heading     VARCHAR(220) NOT NULL, -- VD: 'Điều 7. Ngưỡng điểm cảnh báo học vụ và điều kiện xét khen thưởng'
    breadcrumb          VARCHAR(320) NOT NULL,
    full_parent_text    TEXT NOT NULL          -- Toàn văn Điều / Mục / Biên bản Cha (giữ đủ mọi khoản ngoại lệ!)
);

CREATE INDEX idx_iam_acc_sso ON iam_accounts(sso_subject);
CREATE INDEX idx_stu_class ON stu_profiles(school_id, homeroom_classroom_id, enrollment_status);
CREATE INDEX idx_prim_score ON acad_primary_assessments(school_id, academic_year_id, term_id, student_id);
CREATE INDEX idx_sec_score ON acad_secondary_assessments(school_id, academic_year_id, term_id, student_id);
CREATE INDEX idx_kb_doc_scope ON kb_documents(academic_year_id, is_active_version, hierarchy_tier, school_id);
