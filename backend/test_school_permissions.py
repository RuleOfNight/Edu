"""Negative authorization and publication tests with isolated synthetic IAM records."""
from unittest import TestCase
from unittest.mock import Mock, patch

from backend.permission_policy import project
from backend.permission_source import COLUMNS, source_database
from backend import school_permissions as sync


class PolicyTests(TestCase):
    def setUp(self):
        self.rows = {table: [] for table in COLUMNS}
        self.add('org_academic_years', is_current=True, label='current')
        self.add('org_schools', group_id=1, name='school')
        self.add('org_programs', name='program')
        self.add('org_programs', name='other')
        self.add('iam_accounts', school_id=1, sso_subject='subject', username='local', full_name='Name', is_active=True)
        self.add('iam_roles', school_id=1, role_code='ADMIN', name='Admin', is_active=True, is_legacy_admin_flag=True)
        self.add('iam_account_roles', account_id=1, role_id=1, is_active=True)
        self.add('hr_faculty_profiles', school_id=1, account_id=1)
        for key, (level, program) in enumerate([('TH', 1), ('THPT', 1), ('TH', 2)], 1):
            self.add('acad_classrooms', school_id=1, program_id=program, academic_year_id=1,
                     edu_level_code=level, name=f'class{key}')
            self.add('acad_subjects', group_id=1, edu_level_code=level, name=f'subject{key}')
            self.add('acad_class_curricula', classroom_id=key, subject_id=key)
            self.add('hr_qualified_subjects', faculty_profile_id=1, school_id=1, subject_id=key)
        self.add('acad_class_assignments', classroom_id=1, qualified_subject_id=1, assignment_type=1)
        self.add('acad_class_assignments', classroom_id=2, qualified_subject_id=2, assignment_type=2)
        self.allow('AI_COPILOT_USE', 'PRI_SCORE_ROUTE', 'SEC_SCORE_ROUTE', 'STUDENT_OVERALL_ROUTE',
                   'WEEKLY_NOTE_ROUTE', 'HOMEROOM_PRI_ROUTE', 'HOMEROOM_SEC_ROUTE', 'RUBRIC_ROUTE')

    def add(self, table, **fields):
        rows = self.rows[table]
        row = dict(id=len(rows) + 1, deleted_at=None)
        row.update(fields)
        rows.append(row)
        return row

    def allow(self, *items, program=None):
        for code in items:
            permission = self.add('iam_permissions', code='SKE_' + code, env_enabled=True,
                                  is_action=code.endswith('_VIEW_ALL'))
            if program is None:
                self.add('iam_role_permissions', role_id=1, permission_id=permission['id'], is_active=True)
            else:
                self.add('iam_account_permissions', school_id=1, account_id=1, scoped_program_id=program,
                         permission_id=permission['id'], is_active=True)

    def grants(self):
        return project(self.rows).grants

    def test_homeroom_and_subject_pairs_only(self):
        grants = self.grants()
        self.assertEqual({(g.classroom_id, g.subject_id) for g in grants if g.subject_id}, {(1, 1), (2, 2)})
        self.assertEqual({(g.classroom_id, g.domain) for g in grants if not g.subject_id},
                         {(1, d) for d in ['diem_hs_kqht', 'nhanxet_tuan', 'nhanxet_gvcn_th', 'rubric_he_daotao']})
        self.assertEqual({g.grant_level for g in grants}, {'CLASS'})
        self.rows['acad_class_curricula'].clear()
        self.assertFalse(self.grants())

    def test_soft_delete_or_inactive_at_each_link(self):
        for table in ('iam_accounts', 'iam_roles', 'iam_account_roles', 'iam_permissions',
                      'iam_role_permissions', 'hr_faculty_profiles', 'hr_qualified_subjects',
                      'acad_classrooms', 'acad_subjects', 'acad_class_assignments'):
            for flag in ('deleted_at', 'env_enabled', 'is_active'):
                row = self.rows[table][0]
                if flag in row:
                    with self.subTest(table=table, flag=flag), patch.dict(row, {flag: 1 if flag == 'deleted_at' else False}):
                        self.assertFalse(any(g.classroom_id == 1 for g in self.grants()))

    def test_tenant_year_and_invalid_relations(self):
        for table, field in [('iam_roles', 'school_id'), ('hr_faculty_profiles', 'school_id'),
                             ('hr_qualified_subjects', 'school_id'), ('acad_subjects', 'group_id'),
                             ('acad_classrooms', 'academic_year_id'), ('acad_classrooms', 'school_id'),
                             ('acad_class_assignments', 'assignment_type')]:
            with self.subTest(table=table), patch.dict(self.rows[table][0], {field: 999}):
                self.assertFalse(any(g.classroom_id == 1 for g in self.grants()))
        self.add('org_academic_years', label='other', is_current=True)
        with self.assertRaises(ValueError):
            self.grants()

    def test_explicit_route_and_action_limit_secondary_scope(self):
        self.rows['acad_class_assignments'].clear()
        self.allow('SEC_SCORE_VIEW_ALL', 'HOMEROOM_SEC_VIEW_ALL', 'GRADEBOOK_PROGRESS_ROUTE')
        grants = self.grants()
        self.assertEqual({g.edu_level_code for g in grants}, {'THPT'})
        self.assertEqual({g.domain for g in grants}, {'diem_hs_kqht', 'diem_mon_thcs_thpt',
                                                      'nhanxet_gvcn_thcs_thpt', 'tien_do_khoa_diem'})
        self.rows['iam_permissions'][2]['env_enabled'] = False
        self.assertEqual({g.domain for g in self.grants()}, {'nhanxet_gvcn_thcs_thpt'})

    def test_program_intersections_do_not_union_across_dimensions(self):
        self.rows['acad_class_assignments'].clear()
        self.allow('PRI_SCORE_VIEW_ALL', program=1)
        self.allow('SEC_SCORE_VIEW_ALL', program=2)
        self.assertEqual({(g.grant_level, g.classroom_id) for g in self.grants()}, {('CLASS', 1)})
        for flag, value in [('is_active', False), ('deleted_at', 1), ('school_id', 2), ('scoped_program_id', 0)]:
            with patch.dict(self.rows['iam_account_permissions'][0], {flag: value}):
                self.assertFalse(self.grants())
        self.rows['iam_account_permissions'][1]['scoped_program_id'] = 1
        self.assertEqual({(g.grant_level, g.program_id) for g in self.grants()}, {('PROGRAM', 1)})

    def test_moving_requires_active_exact_instructor(self):
        self.rows['acad_class_assignments'].clear()
        group = self.add('acad_moving_groups', id='5e94d7e4-5bb2-4b76-85b8-01940d6ca676', school_id=1,
                         academic_year_id=1, edu_level_code='TH', subject_id=3, name='moving')
        self.assertFalse(self.grants())
        link = self.add('acad_moving_instructors', faculty_profile_id=1, moving_group_id=group['id'])
        self.assertEqual([(g.moving_group_id, g.subject_id) for g in self.grants()], [(group['id'], 3)])
        for row in (link, group):
            with patch.dict(row, deleted_at=1):
                self.assertFalse(self.grants())
        group['school_id'] = 2
        self.assertFalse(self.grants())

    def test_empty_bootstrap_and_revoke(self):
        service = sync.SchoolPermissions()
        engine = Mock()
        db = 'school_full_test'
        state = ('input', 'old', 'policy')
        live = ()

        def publish(owner, reader, expected, before, database):
            nonlocal live
            self.assertEqual((database, before), (db, state))
            live = expected
            return state, None

        with (patch.object(sync, 'source_database', return_value=db), patch.object(sync, '_state', side_effect=lambda *_: state),
              patch.object(sync, '_rows', side_effect=lambda *_: live), patch.object(sync, '_security'),
              patch.object(sync, 'read_source', return_value=self.rows) as read,
              patch.object(sync, '_publish', side_effect=publish) as write):
            first = service.refresh(engine)
            self.assertEqual(live, self.grants())
            self.assertEqual(service.refresh(engine), first)
            read.assert_called_once()
            state = ('changed', 'old', 'policy')
            self.rows['iam_permissions'][0]['env_enabled'] = False
            self.assertNotEqual(first, service.refresh(engine))
            self.assertFalse(live)
            self.assertEqual(write.call_count, 2)
            state = ('offline', 'old', 'policy')
            read.side_effect = OSError
            with self.assertRaises(OSError):
                service.refresh(engine)
            with self.assertRaises(RuntimeError):
                service.account_rows()

    def test_rollback_and_inconsistent_snapshot(self):
        owner = Mock()
        expected = self.grants()
        with (patch.object(sync, '_security', return_value='valid'), patch.object(sync, '_rows', return_value=expected),
              patch.object(sync, 'source_database', return_value='db'), patch.object(sync, '_state') as state):
            state.return_value = ('changed', 'before', 'policy')
            with self.assertRaises(RuntimeError):
                sync._publish(owner, Mock(), expected, ('source', 'before', 'policy'), 'db')
            self.assertFalse(any(call.args == (sync._EXCHANGE,) for call in owner.command.call_args_list))
            state.side_effect = [('source', 'before', 'policy'), ('source', 'after', 'invalid')]
            with self.assertRaises(RuntimeError):
                sync._publish(owner, Mock(), expected, ('source', 'before', 'policy'), 'db')
            self.assertEqual(sum(call.args == (sync._EXCHANGE,) for call in owner.command.call_args_list), 2)

    def test_explicit_source_no_fallback(self):
        with patch.dict('os.environ', MCP_PERMISSION_SOURCE='postgres', MCP_SCHOOL_DATABASE='invalid'):
            self.assertIsNone(source_database())
        with patch.dict('os.environ', MCP_PERMISSION_SOURCE='untrusted'):
            with self.assertRaises(ValueError):
                source_database()
