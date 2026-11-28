import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

from app.database import Database
from app.services.account_files import load_source, preview_source, read_accounts, write_accounts
from app.core.state_machine import WorkflowError
from app.services.workspace import Workspace


class FileTests(unittest.TestCase):
    def test_read_and_export_all_supported_formats(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = Database(root / 'file-tests.sqlite3')
            try:
                workspace = Workspace(db)
                input_path = root / 'source.csv'
                input_path.write_text('Email;Ghi chú;Password\n  ACCOUNT@example.org;Thử nghiệm;never-write-this\n'
                                      'account@EXAMPLE.org;trùng;x\ninvalid;ghi chú;y\n', encoding='utf-8-sig')
                self.assertEqual(workspace.add_accounts(read_accounts(input_path)), (1, 1, 1))
                account, = workspace.accounts(False)
                self.assertEqual(account.notes, 'Thử nghiệm')
                for suffix in ['txt', 'csv', 'xlsx']:
                    with self.subTest(suffix=suffix):
                        output = root / f'accounts.{suffix}'
                        write_accounts(output, [account])
                        self.assertEqual(read_accounts(output), [('account@example.org', '' if suffix == 'txt' else 'Thử nghiệm')])
                for database_file in root.glob('file-tests.sqlite3*'):
                    self.assertNotIn(b'never-write-this', database_file.read_bytes())
            finally:
                db.engine.dispose()

    def test_spreadsheet_formula_is_exported_as_text(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            db = Database(root / 'file-tests.sqlite3')
            try:
                workspace = Workspace(db)
                workspace.add_accounts([('a@example.org', '=1+1')])
                output = root / 'export.xlsx'
                write_accounts(output, workspace.accounts(False))
                workbook = load_workbook(output)
                try:
                    cell = workbook.active['K2']
                    self.assertEqual((cell.value, cell.data_type), ('=1+1', 's'))
                finally:
                    workbook.close()
            finally:
                db.engine.dispose()

    def test_import_preview_reports_line_numbers_and_masks_unmapped_credentials(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            file = root / 'bad.csv'
            file.write_text('Email,Tags,Note,Password\nAlpha@example.org,one,ok,hidden\n'
                            'alpha@example.org,two,,hidden\n,missing,,hidden\nnot-email,missing,,hidden\n'
                            'new@example.org,,,hidden\n', encoding='utf-8')
            source = load_source(file)
            header, mappings = source.mappings()
            records, result = preview_source(source, mappings, header, {'new@example.org': True}, False)
            self.assertEqual(records, [('alpha@example.org', 'ok', 'one')])
            self.assertEqual([(line[0], line[2]) for line in result],
                             [(2, 'Hợp lệ'), (3, 'Trùng'), (4, 'Lỗi'), (5, 'Lỗi'), (6, 'Trùng')])
            self.assertNotIn('hidden', str(result))
            with self.assertRaisesRegex(WorkflowError, 'xác thực'):
                preview_source(source, (0, 3, None), True, {}, False)

    def test_malformed_csv_is_reported_without_guessing_values(self):
        with TemporaryDirectory() as temp:
            file = Path(temp) / 'bad.csv'
            file.write_text('Email,Notes\nvalid@example.org,ok\n"x@example.org"invalid,no\n', encoding='utf-8')
            crafted = load_source(file)
            self.assertEqual(crafted.errors[0][0], 3)
            rows, preview = preview_source(crafted, (0, 1, None), True, {}, False)
            self.assertEqual(rows, [('valid@example.org', 'ok', '')])
            self.assertEqual(preview[-1][2], 'Lỗi')
