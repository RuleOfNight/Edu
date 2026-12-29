"""Project school IAM and assignments into the column order of ai_core.permission."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import NamedTuple
from uuid import UUID

from backend.school_accounts import build_directory


class Grant(NamedTuple):
    sso_subject: str
    school_year_id: int
    school_id: int
    user_id: int
    school_name: str
    domain: str
    grant_level: str
    edu_level_code: str = ''
    program_id: int = 0
    program_name: str = ''
    grade_level_num: int = -99
    classroom_id: int = 0
    classroom_name: str = ''
    moving_group_id: str = ''
    moving_group_name: str = ''
    subject_id: int = 0
    subject_name: str = ''
    is_active: int = 1


@dataclass(frozen=True)
class Projection:
    grants: tuple[Grant, ...]
    accounts: tuple[dict, ...]


# Domain contract shared with the gradebook ETL. Unrecognized levels cannot grant access.
LEVELS = {'TH': 'PRI', 'THCS': 'SEC', 'THPT': 'SEC', 'DH': 'SEC'}
SCORES = {'PRI': 'diem_mon_th', 'SEC': 'diem_mon_thcs_thpt'}
REVIEWS = {'PRI': 'nhanxet_gvcn_th', 'SEC': 'nhanxet_gvcn_thcs_thpt'}
AI_USE = 'SKE_AI_COPILOT_USE'


def _active(row):
    return row['deleted_at'] is None and row.get('is_active', True) is True


def _index(rows):
    by_id = {}
    for row in rows:
        key = row['id']
        if key in by_id or (type(key) is int and key <= 0):
            raise ValueError('Duplicate or invalid IAM key')
        by_id[key] = row
    return by_id


def _rights(data, directory, schools, year):
    """Union live role and direct permissions by local account and program."""
    live = {key: row for key, row in _index(data['iam_permissions']).items()
            if _active(row) and row['env_enabled'] is True}
    if len({p['code'] for p in live.values()}) != len(live):
        raise ValueError('Ambiguous permission codes')
    codes = {key: p['code'] for key, p in live.items()
             if p['is_action'] == p['code'].endswith('_VIEW_ALL')}
    role_codes = defaultdict(set)
    for link in data['iam_role_permissions']:
        if _active(link) and link['permission_id'] in codes:
            role_codes[link['role_id']].add(codes[link['permission_id']])
    accounts = _index(data['iam_accounts'])
    roles = _index(data['iam_roles'])
    rights = defaultdict(lambda: defaultdict(set))
    for link in data['iam_account_roles']:
        user, role = accounts.get(link['account_id']), roles.get(link['role_id'])
        if not user or not role or not all(map(_active, (user, link, role))):
            continue
        if role['school_id'] != user['school_id'] or user['school_id'] not in schools:
            continue
        directory.append(dict(user_id=user['id'], school_id=user['school_id'],
                              sso_subject=user['sso_subject'], username=user['username'],
                              full_name=user['full_name'], role_code=role['role_code'],
                              role_label=role['name'], school_year_id=year['id'], year_label=year['label']))
        rights[user['id']][None].update(role_codes[role['id']])
    for link in data['iam_account_permissions']:
        uid = link['account_id']
        if (uid in rights and link['school_id'] == accounts[uid]['school_id']
                and _active(link) and link['permission_id'] in codes):
            rights[uid][link['scoped_program_id']].add(codes[link['permission_id']])
    return accounts, rights


def _all(codes, stem):
    return {f'SKE_{stem}_ROUTE', f'SKE_{stem}_VIEW_ALL'} <= codes


def _broad(codes):
    """Domain => permitted education families. A menu alone never implies VIEW_ALL."""
    domains = {}
    scores = {k for k in SCORES if _all(codes, f'{k}_SCORE')}
    reviews = {k for k in REVIEWS if _all(codes, f'HOMEROOM_{k}')}
    for family in scores:
        domains[SCORES[family]] = {family}
    for family in reviews:
        domains[REVIEWS[family]] = {family}
    if 'SKE_STUDENT_OVERALL_ROUTE' in codes:
        domains['diem_hs_kqht'] = scores
    if 'SKE_GRADEBOOK_PROGRESS_ROUTE' in codes:
        domains['tien_do_khoa_diem'] = scores
    if _all(codes, 'RUBRIC'):
        domains['rubric_he_daotao'] = scores
    if _all(codes, 'WEEKLY_NOTE'):
        domains['nhanxet_tuan'] = reviews
    return domains


def _wide_grants(identity, rights, programs, classrooms):
    # Evaluate each program independently. Where PROGRAM and EDU_LEVEL intersect,
    # emit only the matching classes because the database treats scope rows as a union.
    base = rights[None]
    for program, extra in rights.items():
        codes = base | extra
        if AI_USE not in codes or (program is not None and program not in programs):
            continue
        classes = [c for c in classrooms if program is None or program == c['program_id']]
        domains = _broad(codes)
        for domain, families in domains.items():
            selected = [c for c in classes if LEVELS.get(c['edu_level_code']) in families]
            if not selected:
                continue
            # A full pair of education permissions can use the native broad scope.
            # Typed domains are further constrained by score_domain/eval_domain in RLS.
            full = (len(families) == len(SCORES)
                    or (domain in SCORES.values() and all(d in domains for d in SCORES.values()))
                    or (domain in REVIEWS.values() and all(d in domains for d in REVIEWS.values())))
            if full and all(c['edu_level_code'] in LEVELS for c in classes):
                if program is None:
                    yield Grant(*identity, domain, 'SCHOOL')
                else:
                    yield Grant(*identity, domain, 'PROGRAM', program_id=program, program_name=programs[program]['name'])
            elif program is None:
                for level in {c['edu_level_code'] for c in selected}:
                    yield Grant(*identity, domain, 'EDU_LEVEL', edu_level_code=level)
            else:
                for c in selected:
                    yield Grant(*identity, domain, 'CLASS', classroom_id=c['id'], classroom_name=c['name'])


def project(data) -> Projection:
    years = [r for r in data['org_academic_years'] if r['is_current'] is True]
    if len(years) != 1 or years[0]['id'] <= 0:
        raise ValueError('Expected one active academic year')
    year = years[0]
    schools = _index(data['org_schools'])
    programs = _index(data['org_programs'])
    directory = []
    accounts, rights = _rights(data, directory, schools, year)
    if directory:
        build_directory(directory)  # Reject ambiguous usernames and invalid subjects before writing.
    classes = _index(data['acad_classrooms'])
    by_school = defaultdict(list)
    for c in classes.values():
        if _active(c) and c['academic_year_id'] == year['id'] and c['program_id'] in programs:
            by_school[c['school_id']].append(c)
    grants, identities = set(), {}
    for uid, perms in rights.items():
        a = accounts[uid]
        sid = a['school_id']
        identity = (a['sso_subject'], year['id'], sid, uid, schools[sid]['name'])
        identities[uid] = identity
        grants.update(_wide_grants(identity, perms, programs, by_school[sid]))

    profiles = _index(data['hr_faculty_profiles'])
    subjects = _index(data['acad_subjects'])
    qualified = _index(data['hr_qualified_subjects'])
    curricula = {(r['classroom_id'], r['subject_id']) for r in data['acad_class_curricula']}

    def instructor(profile_id, target, subject):
        f = profiles.get(profile_id)
        school = target['school_id']
        if (not f or not subject or not all(map(_active, (target, f, subject)))
                or f['account_id'] not in identities or f['school_id'] != school
                or accounts[f['account_id']]['school_id'] != school
                or subject['group_id'] != schools[school]['group_id']
                or target['academic_year_id'] != year['id']
                or target['edu_level_code'] != subject['edu_level_code']
                or target['edu_level_code'] not in LEVELS):
            return None
        return f['account_id']

    for link in data['acad_class_assignments']:
        c, q = classes.get(link['classroom_id']), qualified.get(link['qualified_subject_id'])
        if (not c or not q or not _active(link) or not _active(q) or link['assignment_type'] not in (1, 2)
                or c['program_id'] not in programs or q['school_id'] != c['school_id']
                or (c['id'], q['subject_id']) not in curricula):
            continue
        subject = subjects.get(q['subject_id'])
        uid = instructor(q['faculty_profile_id'], c, subject)
        if uid is None:
            continue
        codes = rights[uid][None] | rights[uid].get(c['program_id'], set())
        if AI_USE not in codes:
            continue
        family = LEVELS[c['edu_level_code']]
        target = dict(classroom_id=c['id'], classroom_name=c['name'])
        # Both assignment kinds carry a taught subject. Only type 1 is homeroom.
        if f'SKE_{family}_SCORE_ROUTE' in codes:
            grants.add(Grant(*identities[uid], SCORES[family], 'CLASS', **target,
                             subject_id=subject['id'], subject_name=subject['name']))
        if link['assignment_type'] == 1:
            for code, domain in [('SKE_STUDENT_OVERALL_ROUTE', 'diem_hs_kqht'),
                                 ('SKE_RUBRIC_ROUTE', 'rubric_he_daotao'),
                                 ('SKE_WEEKLY_NOTE_ROUTE', 'nhanxet_tuan'),
                                 (f'SKE_HOMEROOM_{family}_ROUTE', REVIEWS[family])]:
                if code in codes:
                    grants.add(Grant(*identities[uid], domain, 'CLASS', **target))

    groups = _index(data['acad_moving_groups'])
    for link in data['acad_moving_instructors']:
        group = groups.get(link['moving_group_id'])
        if not group or not _active(link):
            continue
        subject = subjects.get(group['subject_id'])
        uid = instructor(link['faculty_profile_id'], group, subject)
        family = LEVELS.get(group['edu_level_code'])
        # A moving group has no program key. Never widen a program-only grant.
        if uid is not None and {AI_USE, f'SKE_{family}_SCORE_ROUTE'} <= rights[uid][None]:
            group_id = UUID(str(group['id']))
            if group_id.int:
                grants.add(Grant(*identities[uid], SCORES[family], 'MOVING',
                                 moving_group_id=str(group_id), moving_group_name=group['name'],
                                 subject_id=subject['id'], subject_name=subject['name']))
    return Projection(tuple(sorted(grants)), tuple(directory))
