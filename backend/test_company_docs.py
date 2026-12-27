"""Offline checks for document scope, disk synchronization, parsing and edit conflicts."""
import asyncio
import io
import json
import os
import stat
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from backend import company_docs as store
from backend.company_docs import CompanyDocuments
from backend.company_index import TEXT_LIMIT


def _pdf():
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    pdf = PdfWriter()
    page = pdf.add_blank_page(200, 200)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                             NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    content = DecodedStreamObject()
    content.set_data(b'BT /F1 12 Tf 20 30 Td (travel payment) Tj ET')
    page[NameObject('/Contents')] = content
    buffer = io.BytesIO()
    pdf.write(buffer)
    return buffer.getvalue()


class StoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.env = patch.dict(os.environ, MCP_DOCS_DIR='', MCP_SCHEMA_CONFIG='')
        self.env.start()
        self.addCleanup(self.env.stop)
        self.store = CompanyDocuments(self.root)
        self.scope = ('school', 'gv_thilan')

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def test_visibility(self):
        self.write('school/shared.md', 'thông báo phúc khảo')
        self.write('retail/shop.md', 'thông báo bán lẻ')
        self.write('school/gv_thilan/lan.md', 'thông báo riêng của Lan')
        self.write('school/gd_minhtri/tri.md', 'thông báo riêng của Trí')
        self.write('school/gv_thilan/extra/never.md', 'thông báo lồng')
        self.write('school/.env.md', 'thông báo ẩn')
        self.write('school/omit.xls', 'thông báo excel')
        self.write('root.md', 'thông báo gốc')
        local = self.store.status(*self.scope)
        self.assertEqual([(d['source'], d['editable']) for d in local['files']],
                         [('shared.md', True), ('lan.md', False)])
        self.assertEqual({'tri.md', 'shared.md'}, {
            d['source'] for d in self.store.search('school', 'gd_minhtri', 'thong bao')['hits']})
        self.assertEqual(['shop.md'], [d['source'] for d in self.store.status('retail', 'gv_thilan')['files']])
        with self.assertRaises(FileNotFoundError):
            self.store.read(*self.scope, 'lan.md')
        self.assertNotIn(str(self.root), json.dumps(local))

    def test_production_disables_both_demos(self):
        self.write('school/secret.txt', 'secret')
        self.write('retail/secret.txt', 'secret')
        self.write('org_alpha/alpha.txt', 'secret')
        self.write('org_beta/beta.txt', 'secret')
        for key in ('MCP_SCHEMA_CONFIG', 'MCP_DOCS_DIR'):
            with patch.dict(os.environ, {key: str(self.root)}):
                production = CompanyDocuments() if key == 'MCP_DOCS_DIR' else self.store
                for space in ('school', 'retail'):
                    self.assertFalse(production.status(space, 'gv_thilan')['editable'])
                    self.assertFalse(production.search(space, 'gv_thilan', 'secret')['hits'])
                    with self.assertRaises(ValueError):
                        production.save(space, 'gv_thilan', 'leak.md', 'demo')
                scope = ('org_alpha', 'verified@tenant')
                self.assertEqual(['alpha.txt'], [d['source'] for d in production.status(*scope)['files']])
                with self.assertRaises(ValueError):
                    production.read(*scope, 'alpha.txt')
                with self.assertRaises(ValueError):
                    production.save(*scope, 'news.md', 'demo')
                with self.assertRaises(ValueError):
                    production.status('org_alpha', '')

    def test_stale_data_removed_after_change_failure_or_delete(self):
        path = self.write('school/policy.md', 'old policy')
        before = self.store.status(*self.scope)
        stamp = path.stat().st_mtime_ns
        path.write_bytes(b'new policy')
        os.utime(path, ns=(stamp, stamp))
        second = self.store.search(*self.scope, 'new policy')
        self.assertNotEqual(before['revision'], second['revision'])
        self.assertNotEqual(before['files'][0]['version'], second['hits'][0]['version'])
        self.assertFalse(self.store.search(*self.scope, 'old policy')['hits'])
        with patch.object(store, '_read_stable', side_effect=PermissionError):
            self.assertFalse(self.store.search(*self.scope, 'new policy')['hits'])
            self.assertEqual(1, self.store.status(*self.scope)['skipped'])
        self.assertTrue(self.store.search(*self.scope, 'new policy')['hits'])
        path.write_bytes(b'\x80bad')
        self.store.refresh()
        self.assertFalse(self.store.search(*self.scope, 'policy')['hits'])
        self.assertEqual(1, self.store.status(*self.scope)['skipped'])
        path.unlink()
        state = self.store.status(*self.scope)
        self.assertFalse(state['files'])
        self.assertNotEqual(second['revision'], state['revision'])
        self.assertFalse(state['skipped'])

    def test_edit_race_and_readback(self):
        initial = self.store.save(*self.scope, 'Đăng ký.md', 'chung')
        with self.assertRaises(FileExistsError):
            self.store.save(*self.scope, 'Đăng ký.md', 'ghi đè')
        def edit(index):
            try:
                return self.store.save(*self.scope, 'Đăng ký.md', f'Phiên {index}', version=initial['version'])
            except FileExistsError:
                return None
        with ThreadPoolExecutor(8) as executor:
            winners = list(filter(None, executor.map(edit, range(8))))
        self.assertEqual(1, len(winners))
        result = self.store.read(*self.scope, 'Đăng ký.md')
        self.assertTrue(result.pop('text').startswith('Phiên '))
        self.assertEqual(result, winners[0])
        self.assertEqual(1, len(list((self.root / 'school').iterdir())))
        (self.root / 'school' / 'Đăng ký.md').unlink()
        with self.assertRaises(FileExistsError):
            self.store.save(*self.scope, 'Đăng ký.md', 'later', version=result['version'])

    def test_reject_names_content_and_scope(self):
        for bad in ('nul.md', 'con.txt', '../secret.md', 'C:\\foo.txt', 'x:bar.md', '~temp.txt', '.hidden.txt',
                    ' a.txt', 'a.md ', 'folder/sub.md', 'file.docx', 'image.png', 'é' * 126 + '.md'):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                self.store.save(*self.scope, bad, 'content')
        for text in ('', '  ', 'abc\0', 'ê' * TEXT_LIMIT, '\ud800'):
            with self.assertRaises(ValueError):
                self.store.save(*self.scope, 'demo.txt', text)
        for bad in ('../', 'some', 'org_', 'org_upperCase', 'org_..', 'orga', 'con'):
            with self.assertRaises(ValueError):
                self.store.status(bad, 'x')
        with self.assertRaises(ValueError):
            self.store.status('retail', '../../')

    def test_limits_and_links(self):
        other = self.write('elsewhere/private.md', 'never index this')
        self.write('school/big.txt', 'a' * (TEXT_LIMIT + 1))
        os.link(other, self.root / 'school' / 'linked.md')
        self.assertFalse(self.store.status(*self.scope)['files'])
        self.assertEqual(1, self.store.status(*self.scope)['skipped'])
        with self.assertRaises(FileExistsError):
            self.store.save(*self.scope, 'linked.md', 'overwrite')
        self.assertEqual('never index this', other.read_text())
        fake = type('Info', (), {'st_mode': stat.S_IFREG, 'st_nlink': 1,
                                 'st_file_attributes': stat.FILE_ATTRIBUTE_REPARSE_POINT})
        self.assertFalse(store._ordinary(fake))

    def test_phrase_rank_cutoff_and_boundaries(self):
        self.write('school/first.md', 'x' * 644 + ' đổi trả hàng trong 7 ngày.')
        self.write('school/second.md', 'Trả lời câu hỏi và đổi mã số nhân viên.')
        question = 'Cho tôi biết thời hạn đổi trả hàng bao lâu?'
        found = self.store.search(*self.scope, question, limit=1)['hits']
        self.assertEqual('first.md', found[0]['source'])
        self.assertLessEqual(len(found[0]['snippet']), 650)
        self.assertIn('đổi trả hàng', found[0]['snippet'])
        for text in ('cho tôi biết', 'zzzz', 'chinh sach huy hop dong', '7'):
            self.assertFalse(self.store.search(*self.scope, text)['hits'])
        self.assertTrue(self.store.search(*self.scope, 'doi tra hang')['hits'])

    def test_generic_terms_do_not_route_to_wrong_policy(self):
        self.write('school/guide.md', '# Phúc khảo điểm\nThời hạn 5 ngày sau kỳ kiểm tra của học sinh.')
        self.write('retail/returns.md', '# Chính sách đổi trả\nĐến chi nhánh mua hàng trong 7 ngày.')
        for query in ('Đổi trả mấy ngày?', 'Thời hạn đổi trả và doanh thu từng chi nhánh?',
                      'Số lượng học sinh lớp 5A'):
            self.assertFalse(self.store.search(*self.scope, query)['hits'])
        self.assertFalse(self.store.search('retail', 'x', 'Tổng doanh thu theo chi nhánh?')['hits'])
        self.assertTrue(self.store.search(*self.scope, 'Tổng số học sinh và quy trình phúc khảo?')['hits'])

    def test_word_and_pdf(self):
        buf = io.BytesIO()
        with ZipFile(buf, 'w') as doc:
            doc.writestr('word/document.xml', '<w:document xmlns:w="word"><w:p><w:r>'
                         '<w:t>Phụ cấp đi lại</w:t></w:r></w:p></w:document>')
        self.write('school/policy.docx', buf.getvalue())
        self.write('school/policy.pdf', _pdf())
        self.write('school/bad.docx', b'broken')
        self.write('school/bad.pdf', b'broken')
        status = self.store.status(*self.scope)
        self.assertEqual(2, status['skipped'])
        self.assertEqual(2, len(status['files']))
        self.assertFalse(any(d['editable'] for d in status['files']))
        self.assertEqual('policy.docx', self.store.search(*self.scope, 'phu cap')['hits'][0]['source'])
        self.assertEqual('policy.pdf', self.store.search(*self.scope, 'travel payment')['hits'][0]['source'])


class PollTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, MCP_DOCS_DIR='', MCP_SCHEMA_CONFIG='')
        env.start()
        self.addCleanup(env.stop)
        self.store = CompanyDocuments(self.root, interval=0.02)
        self.addAsyncCleanup(self.store.stop)

    async def test_background_sync_without_reads(self):
        school = self.root / 'school'
        school.mkdir()
        target = school / 'guide.txt'
        await self.store.start()
        task = self.store._task
        await self.store.start()
        self.assertIs(task, self.store._task)

        async def observe(expected):
            for _ in range(100):
                await asyncio.sleep(0.02)
                with self.store._lock:
                    snapshot = self.store._folders[school]
                if [doc.text for doc in snapshot.entries] == expected:
                    return snapshot.revision
            self.fail('polling did not see the expected directory state')

        target.write_text('a')
        first = await observe(['a'])
        target.write_text('b')
        self.assertGreater(await observe(['b']), first)
        target.unlink()
        self.assertGreater(await observe([]), first + 1)
        await self.store.stop()
        self.assertTrue(task.done())

    async def test_shutdown_drains_active_refresh(self):
        await self.store.start()
        running = threading.Event()
        release = threading.Event()

        def blocked_refresh():
            running.set()
            release.wait(5)

        with patch.object(self.store, 'refresh', blocked_refresh):
            self.assertTrue(await asyncio.to_thread(running.wait, 2))
            stopping = asyncio.create_task(self.store.stop())
            try:
                await asyncio.sleep(0.03)
                self.assertFalse(stopping.done())
            finally:
                release.set()
                await stopping
            self.assertIsNone(self.store._task)

    async def test_demo_seed_once(self):
        (self.root / 'data').mkdir()
        base = self.root / 'examples' / 'mcp_schema' / 'company_docs'
        for space, name in [('school', 'huong-dan.md'), ('retail', 'doi-tra.md')]:
            (base / space).mkdir(parents=True)
            (base / space / name).write_text('demo')
        with patch.object(store.config, 'BASE_DIR', self.root):
            docs = CompanyDocuments()
            await docs.start()
            await docs.stop()
            target = self.root / 'data' / 'company_docs' / 'school' / 'huong-dan.md'
            self.assertEqual('demo', target.read_text())
            target.unlink()
            await docs.start()
            await docs.stop()
            self.assertFalse(target.exists())
