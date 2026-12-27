"""Trust boundary of schema suggestions, administrator policy and saved choices."""
import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException

from .access import Settings
from .data import Source
from .review import ImportErrorDDL, compile_reviewed, sensitive_name, validate_proposals
from .schema_import import inspect_schema
from .test_join_sources import context


DDL = '''
CREATE TABLE stores(org TEXT, code TEXT, zone TEXT, other TEXT, PRIMARY KEY (org, code));
CREATE TABLE orders(org TEXT, id INTEGER, site TEXT, bill TEXT, ship TEXT, quantity INTEGER,
                    price_vnd REAL, created_on DATE, email TEXT, customer_id INTEGER,
                    PRIMARY KEY (org, id), FOREIGN KEY (org, bill) REFERENCES stores(org, code));
'''
TWO_FKS = DDL.replace('stores(org, code));', 'stores(org, code), FOREIGN KEY (org, ship) REFERENCES stores(org, code));')


class ReviewCases(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.catalogs = {'shop': inspect_schema(DDL, 'sqlite')}
        self.resource = dict(source_id='shop', table='orders', tenant_column='org', dimensions=['bill'],
                             metric='sum', value='quantity', unit='sản phẩm', date_column='created_on',
                             label='Sản lượng', grain='Mỗi đơn hàng', keywords=['sản lượng'],
                             lookups={'area': {'table': 'stores', 'column': 'zone'}})
        self.option = dict(title='Số sản phẩm', resource=self.resource)
        self.proposal = dict(id='units', question='', options=[self.option])
        tenants = dict(orders='org', stores='org')
        self.raw = dict(proposals=[self.proposal], tenant_columns={'shop': tenants})
        self.source = dict(database='test.sqlite', tenant_columns=dict(tenants), scope_columns={'orders': ['site']})
        self.profile = dict(tenant_id='ours', issuer='test', audience='test', keys={'test': 'public.pem'},
                            sources={'shop': self.source})

    def validate(self):
        return validate_proposals(self.catalogs, self.raw)

    def compile(self, choices=None):
        return compile_reviewed(self.catalogs, self.raw, choices if choices is not None else {}, self.profile, self.root)

    def test_clear_auto_selection_and_offline_scope(self):
        before = deepcopy((self.catalogs, self.raw, self.profile))
        with patch('sqlite3.connect', side_effect=AssertionError('Opened a database')):
            normalized = self.validate()
            self.assertEqual(normalized, validate_proposals(self.catalogs, normalized))
            self.assertEqual(normalized['proposals'][0]['question'], '')
            config = self.compile()
        self.assertEqual(before, (self.catalogs, self.raw, self.profile))
        resource = Settings.model_validate(config).resources['units']
        self.assertEqual(resource.scope_columns, ['site'])
        self.assertEqual(resource.dimensions['site'], 'string')
        self.assertNotIn('site', resource.columns)
        self.assertEqual(resource.dimension_domains, {})
        self.assertEqual(config['sources']['shop'], {'source': 'sqlite', 'database': 'test.sqlite'})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_uncertain_formula_unit_and_time_require_a_decision(self):
        self.proposal['confidence'] = 1
        for extra, changes, reason in [(', requested_quantity INTEGER', {}, 'công thức'),
                                       (', paid_on DATE', {}, 'ngày'),
                                       ('', {'unit': 'USD', 'value': 'price_vnd'}, 'đơn vị')]:
            self.catalogs['shop'] = inspect_schema(DDL.replace('created_on DATE', 'created_on DATE' + extra), 'sqlite')
            self.resource.update(changes)
            with self.subTest(reason), self.assertRaises(ImportErrorDDL):
                self.assertIn(reason, self.validate()['proposals'][0]['question'])
                self.compile()
            self.assertIn('units', self.compile({'units': 1})['resources'])

    def test_every_option_including_unselected_variants_is_checked(self):
        for changes in [{'value': 'id'}, {'value': 'customer_id'}, {'value': 'bill'}, {'value': 'missing'},
                        {'table': 'not_allowed'}, {'source_id': 'different'}, {'metric': 'document', 'value': 'bill'},
                        {'date_column': 'bill'}, {'date_column': 'quantity'}, {'dimensions': ['org']},
                        {'dimensions': ['email']}, {'dimensions': ['price_vnd']}, {'tenant_column': 'site'},
                        {'sql': 'SELECT private_string'}, {'scope_columns': []}, {'label': '../private_string.sql'},
                        {'dimension_domains': {'area': 'all'}}, {'database': 'private_string.sqlite'},
                        {'lookups': {'x': {'table': 'stores', 'column': 'zone', 'via': [['org', 'bill']]}}},
                        {'lookups': {'x': {'table': 'stores', 'column': 'zone', 'path': []}}}]:
            invalid = deepcopy(self.option)
            invalid['resource'].update(changes)
            self.proposal['options'] = [self.option, invalid]
            with self.subTest(changes=changes), self.assertRaises(ImportErrorDDL) as error:
                self.compile({'units': 1})
            self.assertNotIn('private_string', str(error.exception))

    def test_choice_and_profile_cannot_inject_resources(self):
        for choices in ({'missing': 1}, {'units': 2}, {'units': -1}, {'units': True}, {'units': 0}):
            with self.subTest(choices=choices), self.assertRaises(ImportErrorDDL):
                self.compile(choices)
        self.profile['resources'] = {'extra': self.resource}
        with self.assertRaises(ImportErrorDDL):
            self.compile()
        del self.profile['resources']
        self.raw['proposals'].append(dict(self.proposal))
        with self.assertRaises(ImportErrorDDL):
            self.validate()
        self.raw['proposals'][1]['id'] = 'other'
        self.assertEqual(set(self.compile({'other': 0})['resources']), {'units'})

    def test_tenants_and_scope_require_profile_approval(self):
        for change in [{'scope_columns': {}}, {'scope_columns': {'orders': []}},
                       {'scope_columns': {'orders': ['area']}}, {'scope_columns': {'orders': ['org']}},
                       {'scope_columns': {'orders': ['site', 'site']}}, {'scope_columns': {'orders': ['quantity']}},
                       {'tenant_columns': {'stores': 'org'}}, {'tenant_columns': {'orders': 'org'}},
                       {'tenant_columns': {'orders': 'site', 'stores': 'org'}},
                       {'tenant_columns': {'orders': 'org', 'stores': 'other'}}, {'database': '../outside.db'}]:
            self.profile['sources']['shop'] = {**self.source, **change}
            with self.subTest(change=change), self.assertRaises(ImportErrorDDL):
                self.compile()
        self.profile['sources']['shop'] = self.source
        self.profile['keys'] = {'k': '../outside.pem'}
        with self.assertRaises(ImportErrorDDL):
            self.compile()

    def test_domain_by_physical_column_or_resource(self):
        self.source['column_domains'] = {'stores': {'zone': 'region'}, 'orders': {'bill': 'billing'}}
        domains = self.compile()['resources']['units']['dimension_domains']
        self.assertEqual(domains, {'area': 'region', 'bill': 'billing'})
        self.profile['domains'] = {'units': {'area': 'conflict'}}
        with self.assertRaises(ImportErrorDDL):
            self.compile()
        del self.source['column_domains']
        self.assertEqual(self.compile()['resources']['units']['dimension_domains'], {'area': 'conflict'})

    def test_fk_variants_are_real_discriminators_with_live_results(self):
        self.catalogs['shop'] = inspect_schema(TWO_FKS, 'sqlite')
        self.raw = self.validate()
        proposal, = self.raw['proposals']
        self.assertIn('khóa ngoại', proposal['question'])
        self.assertEqual([o['resource']['lookups']['area']['via'] for o in proposal['options']],
                         [[['org', 'bill']], [['org', 'ship']]])
        self.assertEqual(self.raw, self.validate())
        with self.assertRaises(ImportErrorDDL):
            self.compile()
        with closing(sqlite3.connect(self.root / 'test.sqlite')) as db, db:
            db.executescript(TWO_FKS + '''
                INSERT INTO stores VALUES ('ours','B','Hà Nội',NULL),('ours','S','Huế',NULL),('other','S','HCM',NULL);
                INSERT INTO orders (org,id,site,bill,ship,quantity) VALUES
                  ('ours',1,'A','B','S',10),('ours',2,'N','B','S',200),('other',1,'A','B','S',900);
            ''')
        for index, name in enumerate(['Hà Nội', 'Huế'], 1):
            config = Settings.model_validate(self.compile({'units': index}))
            runtime = Source(config, config_dir=self.root)
            runtime.check()
            self.assertEqual(runtime.read(context('units'), 'units', by='area')['rows'], [[name, 10]])
            with self.assertRaises(HTTPException):
                runtime.read(context('units', bill=['B']), 'units', by='area')
        proposal['options'].pop()
        with self.assertRaises(ImportErrorDDL):
            self.validate()

    def test_masked_identifiers(self):
        for name in ('accountPassword', 'email', 'api_key', 'accessToken', 'CCCD', 'Điện thoại', 'Mật khẩu'):
            self.assertTrue(sensitive_name(name), name)
        for name in ('factory_id', 'sku', 'net_cost_vnd', 'code'):
            self.assertFalse(sensitive_name(name), name)

    def test_scoped_lookup_requires_bound_fk(self):
        self.source['scope_columns']['stores'] = ['code']
        with self.assertRaisesRegex(ImportErrorDDL, 'scope_columns'):
            self.compile()
        self.source['scope_columns']['orders'].append('bill')
        self.assertEqual(self.compile()['resources']['units']['scope_columns'], ['site', 'bill'])

    def test_quantity_in_currency_is_not_clear(self):
        self.resource['unit'] = 'VND'
        self.assertIn('đơn vị', self.validate()['proposals'][0]['question'])

    def test_multi_source_same_domain_on_physical_column(self):
        self.catalogs['ops'] = self.catalogs['shop']
        self.raw['tenant_columns']['ops'] = self.raw['tenant_columns']['shop']
        second = deepcopy(self.proposal)
        second['id'] = 'units_ops'
        second['options'][0]['resource']['source_id'] = 'ops'
        self.raw['proposals'].append(second)
        self.source['column_domains'] = {'stores': {'zone': 'region'}}
        self.profile['sources']['ops'] = {**self.source, 'database': 'second.sqlite'}
        cfg = Settings.model_validate(self.compile())
        self.assertEqual(cfg.resources['units_ops'].source_id, 'ops')
        for res in cfg.resources.values():
            self.assertEqual(res.dimension_domains, {'area': 'region'})


# Portable subset of the school DDL. The standalone package excludes the demo database.
SCHOOL_DDL = '''
CREATE TABLE org_groups (id INT PRIMARY KEY);
CREATE TABLE org_schools (id INT PRIMARY KEY, group_id INT REFERENCES org_groups(id));
CREATE TABLE org_academic_years (id INT PRIMARY KEY, label TEXT, email TEXT);
CREATE TABLE acad_subjects (id INT PRIMARY KEY, group_id INT REFERENCES org_groups(id), name TEXT);
CREATE TABLE acad_classrooms (id INT PRIMARY KEY, school_id INT REFERENCES org_schools(id), name TEXT);
CREATE TABLE stu_profiles (id INT PRIMARY KEY, school_id INT REFERENCES org_schools(id),
    homeroom_classroom_id INT REFERENCES acad_classrooms(id));
CREATE TABLE acad_secondary_assessments (id BIGSERIAL PRIMARY KEY, school_id INT REFERENCES org_schools(id),
    subject_id INT REFERENCES acad_subjects(id), academic_year_id INT REFERENCES org_academic_years(id),
    student_id INT REFERENCES stu_profiles(id), term_id INT, term_average NUMERIC(4,1));
CREATE TABLE acad_homeroom_reviews (id BIGSERIAL PRIMARY KEY, school_id INT REFERENCES org_schools(id),
    classroom_id INT REFERENCES acad_classrooms(id), academic_year_id INT REFERENCES org_academic_years(id),
    student_id INT REFERENCES stu_profiles(id), term_id INT);
'''


class SchoolReviewCases(unittest.TestCase):
    def setUp(self):
        self.catalogs = {'main': inspect_schema(SCHOOL_DDL, 'postgres')}
        self.item = dict(source_id='main', table='acad_secondary_assessments', tenant_column='school_id',
                         dimensions=['subject_id', 'academic_year_id', 'term_id'],
                         dimension_labels={'subject_name': 'Môn học', 'academic_year_label': 'Năm học'},
                         lookups={'subject_name': dict(table='acad_subjects', column='name'),
                                  'academic_year_label': dict(table='org_academic_years', column='label')},
                         metric='avg', value='term_average', unit='điểm', label='Điểm học kỳ',
                         grain='Học sinh, môn, kỳ', keywords=['điểm học kỳ'])
        self.option = dict(title='Điểm học kỳ', resource=self.item)
        self.proposal = dict(id='grade', question='', options=[self.option])
        tenants = dict(acad_secondary_assessments='school_id', acad_subjects='group_id',
                       acad_homeroom_reviews='school_id', acad_classrooms='school_id', stu_profiles='school_id')
        self.raw = dict(proposals=[self.proposal], tenant_columns={'main': tenants})
        self.source = dict(database='school', tenant_columns={'acad_secondary_assessments': 'school_id'},
                           scope_columns={'acad_secondary_assessments': ['student_id']})
        self.profile = dict(tenant_id='101', issuer='test', audience='test', keys={'test': 'public.pem'},
                            sources={'main': self.source})

    def review(self):
        original = deepcopy(self.raw)
        reviewed = validate_proposals(self.catalogs, self.raw)
        self.assertEqual(self.raw, original)
        self.assertEqual(reviewed, validate_proposals(self.catalogs, reviewed))
        return reviewed

    def test_root_codes_require_confirmation_and_never_grant_lookup_access(self):
        reviewed = self.review()
        proposal, = reviewed['proposals']
        for text in ('từng dòng có điểm', 'bỏ qua NULL', 'theo học sinh', 'trọng số', 'chọn 0',
                     'subject_id (khác phạm vi tenant)', 'academic_year_id (chưa khai báo tenant)'):
            self.assertIn(text, proposal['question'])
        item = proposal['options'][0]['resource']
        self.assertEqual(item['lookups'], {})
        self.assertEqual(item['dimension_labels'], {})
        self.assertEqual(item['dimensions'], self.item['dimensions'])
        with self.assertRaises(ImportErrorDDL):
            compile_reviewed(self.catalogs, reviewed, {}, self.profile, Path.cwd())
        chosen = {'grade': 1}
        cfg = compile_reviewed(self.catalogs, reviewed, chosen, self.profile, Path.cwd())
        res = Settings.model_validate(cfg).resources['grade']
        self.assertEqual(res.lookups, {})
        self.assertEqual(res.tenant_type, 'integer')
        self.assertEqual(res.scope_columns, ['student_id'])
        self.assertNotIn('student_id', res.columns)
        self.source['scope_columns'].clear()
        with self.assertRaisesRegex(ImportErrorDDL, 'scope_columns'):
            compile_reviewed(self.catalogs, reviewed, chosen, self.profile, Path.cwd())

    def test_missing_tenant_does_not_hide_forged_lookups(self):
        for changes in [dict(column='email'), dict(column='made_up'), dict(via=[['academic_year_id']]),
                        dict(table='org_schools', column='group_id'), dict(table='unknown'),
                        dict(table='acad_subjects', column='group_id')]:
            self.item['lookups'] = {'year': dict({'table': 'org_academic_years', 'column': 'label'}, **changes)}
            self.item['dimension_labels'] = {}
            with self.subTest(changes=changes), self.assertRaises(ImportErrorDDL):
                self.review()
        self.item.update(lookups={'year': dict(table='org_academic_years', column='label')}, dimensions=['term_id'])
        with self.assertRaisesRegex(ImportErrorDDL, 'FK'):
            self.review()

    def test_only_class_label_is_retained_with_all_possible_routes(self):
        self.item.update(table='acad_homeroom_reviews', dimensions=['classroom_id', 'academic_year_id', 'term_id'],
                         dimension_labels={'classroom_name': 'Lớp'}, metric='count_distinct', value='student_id',
                         label='Số học sinh được đánh giá', unit='học sinh')
        self.item['lookups'].pop('subject_name')
        self.item['lookups']['classroom_name'] = dict(table='acad_classrooms', column='name')
        reviewed = self.review()
        proposal, = reviewed['proposals']
        self.assertIn('khóa ngoại', proposal['question'])
        self.assertIn('academic_year_id', proposal['question'])
        lookups = [option['resource']['lookups'] for option in proposal['options']]
        self.assertTrue(all(set(lookup) == {'classroom_name'} for lookup in lookups))
        self.assertCountEqual([lookup['classroom_name']['via'] for lookup in lookups],
                              [[['classroom_id']], [['student_id'], ['homeroom_classroom_id']]])
        with self.assertRaises(ImportErrorDDL):
            compile_reviewed(self.catalogs, reviewed, {'grade': 1}, self.profile, Path.cwd())

    def test_secondary_scope_and_average_cannot_be_hidden_by_model_question(self):
        self.proposal['question'] = 'Bạn có muốn dùng KPI này?'
        self.item.update(lookups={}, dimension_labels={}, label='Điểm trung bình THCS', unit='')
        question = self.review()['proposals'][0]['question']
        for text in ('chưa lọc riêng THCS', 'bỏ qua NULL', self.proposal['question']):
            self.assertIn(text, question)
        self.item.update(metric='count', value='id', label='Số lượt đánh giá THCS')
        self.proposal['question'] = ''
        question = self.review()['proposals'][0]['question']
        self.assertIn('chưa lọc riêng THCS', question)
        self.assertNotIn('AVG', question)
