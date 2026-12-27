"""Verified assignment context for the current school data source."""
from typing import Any

from backend.config import DemoPersona

HOMEROOM_DOMAINS = {
    "diem_hs_kqht",
    "nhanxet_tuan",
    "nhanxet_gvcn_th",
    "nhanxet_gvcn_thcs_thpt",
    "nhan_xet_tuan",
    "danh_gia_gvcn",
}


def _resolve_user_addressing(persona: DemoPersona) -> str:
    """Derives natural Vietnamese pronoun & salutation strictly from `(role_code, gender, full_name)`."""
    role = (persona.role_code or "").upper()
    gender = (getattr(persona, "gender", "") or "").strip().lower()
    raw_name = (persona.full_name or "").strip()
    clean_name = raw_name
    for prefix in ("TS.", "ThS.", "PGS.", "GS.", "Thầy ", "Cô ", "Anh ", "Chị ", "Ông ", "Bà "):
        if clean_name.startswith(prefix):
            clean_name = clean_name[len(prefix):].strip()
    clean_name = clean_name.split("(")[0].strip()
    given_name = clean_name.split()[-1] if clean_name else ""

    if role == "STUDENT":
        return f'xưng "mình", gọi "bạn {given_name}" (phong cách thân thiện, hỗ trợ học tập)'.strip()
    if role == "PARENT":
        honor = "Anh" if gender == "male" else ("Chị" if gender == "female" else "Phụ huynh")
        return f'xưng "em", gọi "{honor} {given_name}" (phong cách lịch sự, đồng hành cùng phụ huynh)'.strip()
    if role in ("TEACHER", "PRINCIPAL", "VICE_PRINCIPAL", "HOMEROOM_TEACHER"):
        honor = "Thầy" if gender == "male" else ("Cô" if gender == "female" else "Thầy/Cô")
        tone = "báo cáo điều hành ngắn gọn cho Ban Giám hiệu" if role in ("PRINCIPAL", "VICE_PRINCIPAL") else "hỗ trợ giảng dạy/chủ nhiệm sát học sinh"
        return f'xưng "em", gọi "{honor} {given_name}" ({tone})'
    if role in ("GROUP_DIRECTOR", "DIRECTOR", "CEO"):
        honor = "Thầy" if (gender == "male" and raw_name.startswith("Thầy")) else ("Anh" if gender == "male" else ("Chị" if gender == "female" else "Anh/Chị"))
        return f'xưng "em", gọi "{honor} {given_name}" (phong cách báo cáo điều hành tổng quan đa cơ sở/tập đoàn)'
    # ACADEMIC_STAFF, PROG_COORD, ADMIN, etc.
    if raw_name.startswith("Cô "):
        honor = "Cô"
    elif raw_name.startswith("Thầy "):
        honor = "Thầy"
    else:
        honor = "Anh" if gender == "male" else ("Chị" if gender == "female" else "Anh/Chị")
    return f'xưng "em", gọi "{honor} {given_name}" (phong cách phối hợp nghiệp vụ học vụ chuyên nghiệp)'


def build_scope_note(scope: Any, persona: DemoPersona) -> str:
    """Supply the verified assignments. Resolve individual class names on demand."""
    schools: dict[int, str] = {}
    broad_grants: list[str] = []
    homeroom_classes: dict[int, str] = {}
    subject_pairs: list[str] = []
    moving_groups: list[str] = []

    for g in getattr(scope, "grants", ()) or ():
        if g.school_id:
            schools[g.school_id] = g.school_name or str(g.school_id)
        if g.grant_level in ("GROUP", "SCHOOL"):
            lbl = f"Toàn cơ sở {g.school_id}"
            if lbl not in broad_grants:
                broad_grants.append(lbl)
        elif g.grant_level == "EDU_LEVEL" and g.edu_level_code:
            lbl = f"Cấp {g.edu_level_code} (trường {g.school_id})"
            if lbl not in broad_grants:
                broad_grants.append(lbl)
        elif g.grant_level == "PROGRAM" and g.program_id:
            lbl = f"Hệ {g.program_name or g.program_id} (program_id={g.program_id})"
            if lbl not in broad_grants:
                broad_grants.append(lbl)
        elif g.grant_level == "MOVING" and g.moving_group_id:
            lbl = f"Moving {g.moving_group_name or g.moving_group_id} (subject_id={g.subject_id} {g.subject_name})"
            if lbl not in moving_groups:
                moving_groups.append(lbl)
        elif g.grant_level == "CLASS" and g.classroom_id:
            if g.domain in HOMEROOM_DOMAINS:
                homeroom_classes[g.classroom_id] = g.classroom_name or str(g.classroom_id)
            elif g.subject_id:
                lbl = f"Lớp {g.classroom_name} (classroom_id={g.classroom_id}) môn {g.subject_name} (subject_id={g.subject_id})"
                if lbl not in subject_pairs:
                    subject_pairs.append(lbl)

    school_txt = ", ".join(f"{sid}:{sname}" for sid, sname in sorted(schools.items()))
    gender_lbl = {"male": "Nam", "female": "Nữ"}.get((getattr(persona, "gender", "") or "").lower(), "Không rõ")
    addressing = _resolve_user_addressing(persona)
    parts = [
        f"Hồ sơ: {persona.full_name} | Vai trò: {persona.role_code} ({persona.role_label}) | Giới tính: {gender_lbl}",
        f"Cách xưng hô chuẩn: {addressing}",
        f"Năm học hiện tại: school_year_id={scope.school_year_id} | Học kỳ mặc định: term_id={scope.default_term_id} | Cơ sở: {school_txt}",
    ]
    if broad_grants:
        tail = f" ... và còn {len(broad_grants) - 8} nhánh quyền rộng khác (danh sách rút gọn)" if len(broad_grants) > 8 else ""
        parts.append("Quyền rộng: " + "; ".join(broad_grants[:8]) + tail)
    if homeroom_classes:
        parts.append("Chủ nhiệm: " + ", ".join(f"{cn} (classroom_id={cid})" for cid, cn in sorted(homeroom_classes.items())))
    if subject_pairs:
        tail = (
            f" ... và còn {len(subject_pairs) - 10} lớp–môn khác (danh sách đầy đủ trong get_my_scope)"
            if len(subject_pairs) > 10
            else ""
        )
        parts.append("Giảng dạy bộ môn: " + "; ".join(subject_pairs[:10]) + tail)
    if moving_groups:
        tail = f" ... và còn {len(moving_groups) - 4} nhóm Moving khác" if len(moving_groups) > 4 else ""
        parts.append("Nhóm Moving: " + "; ".join(moving_groups[:4]) + tail)

    return "\n".join(parts)


def candidate_table(tool_steps: list[dict[str, Any]]) -> dict[str, Any] | None:
    fe_payload = None
    for s in reversed(tool_steps):
        if s.get("_suppress_ui_table") or s.get("is_error"):
            continue
        if s.get("tool_name") == "find_entities" and isinstance(s.get("structured"), dict):
            fe_payload = s["structured"]
            break
    if fe_payload and fe_payload.get("students") and fe_payload.get("disambiguation_needed"):
        cands = fe_payload["students"]
        return {
            "tool_name": "find_entities (Hierarchical Disambiguation)",
            "columns": ["student_id", "student_name", "student_display_tag", "edu_level_code", "classroom_name", "school_name", "simd_score"],
            "rows": [
                {
                    "student_id": c["student_id"],
                    "student_name": c["student_name"],
                    "student_display_tag": c["student_display_tag"],
                    "edu_level_code": c.get("edu_level_code", ""),
                    "classroom_name": c["classroom_name"],
                    "school_name": c["school_name"],
                    "simd_score": c["simd_score"],
                }
                for c in cands
            ],
            "row_count": len(cands),
            "scope_notice": "Gỡ trùng học sinh/sinh viên động theo cây tổ chức liên cấp bằng ClickHouse C++ SIMD (0 quét bảng Fact).",
            "compiled_sql_clickhouse": "ai_mcp.v_search_students_simd",
            "db_user": "mcp_query_runner",
            "engine_mode": "ClickHouse 25.8 C++ SIMD",
            "spotlight_tag": "",
            "injection_alerts": [],
            "dlp_alerts": [],
            "branch_split": {"ui_branch_rows": len(cands), "llm_branch_rows": len(cands)},
        }
    return None
