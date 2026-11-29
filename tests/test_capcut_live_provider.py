import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace

from openpyxl import load_workbook

from app.core.state_machine import Platform, WorkflowError
from app.core.task_manager import CancellationToken, TaskCancelled, TaskManager
from app.database.storage import SCHEMA_VERSION, connection, open_scopes
from app.providers.capcut_live_provider import (
    CapCutLiveProvider,
    map_checker_output,
    parse_dom_money,
    parse_dom_period,
)
from app.providers.inspection_provider import AccountInspection, RetryableInspectionError, VerificationRequired
from app.services.account_files import HEADERS as EXPORT_HEADERS, write_accounts
from app.services.browser import Browser
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from qt_fixture import QtTestCase
from app.ui.account_table import build_rows
from test_engine_v2 import wait_for


class CapCutLiveProviderTests(QtTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.live_db, self.demo_db = open_scopes(self.root)
        self.addCleanup(self.live_db.engine.dispose)
        self.addCleanup(self.demo_db.engine.dispose)
        self.workspace = Workspace(self.live_db, False)

    def test_price_and_period_parsing_is_dynamic(self):
        self.assertEqual(parse_dom_money('180,000₫'), (180000, 'VND'))
        self.assertEqual(parse_dom_money('$9.99', 'USD'), (9990, 'USD'))
        self.assertEqual(parse_dom_money('invalid text'), (None, None))
        self.assertEqual(parse_dom_period('/month'), 'MONTHLY')
        self.assertEqual(parse_dom_period('/year'), 'YEARLY')
        self.assertEqual(parse_dom_period('', 'One month'), 'FIXED')
        self.assertIsNone(parse_dom_period(''))

    def test_map_checker_output_distinguishes_masked_email_exact_mismatch_and_modal_scope(self):
        account = SimpleNamespace(email='alpha123@gmail.com', capcut_uid='')
        masked_raw = {
            'status': 'OK',
            'authenticated': True,
            'identity': 'a***3@gmail.com',
            'display_name': 'Alpha User',
            'identity_match_type': 'MASKED_EMAIL',
            'account_uid': '9001002003004005006',
            'tier': 'FREE',
            'plan_label': 'Free',
            'price_source': 'account_upgrade_modal',
            'prices': {
                'original': '150,000₫',
                'offer': '15,000₫',
                'purchase': '15,000₫',
                'renewal': '150,000₫',
                'currency': 'VND',
                'billing_cycle': '/month',
                'terms': '15,000₫ first month, then renews at 150,000₫.',
            },
        }
        insp = map_checker_output(account, masked_raw)
        self.assertEqual(insp.identity_level, 'MASKED_EMAIL')
        self.assertEqual(insp.observed_identity, 'a***3@gmail.com')
        self.assertEqual(insp.observed_name, 'Alpha User')
        self.assertEqual(insp.account_uid, '9001002003004005006')
        self.assertEqual(insp.membership, 'FREE')
        self.assertEqual(insp.plan, 'Free')
        self.assertEqual(insp.promotion, 'FOUND')
        self.assertEqual((insp.original_price, insp.offer_price, insp.renewal_price), (150000, 15000, 150000))
        self.assertEqual((insp.currency, insp.period, insp.price_scope), ('VND', 'MONTHLY', 'MODAL_DISPLAY'))
        self.assertIsNone(insp.expires_on)
        self.assertEqual(insp.renewal_status, 'UNKNOWN')

        # Exact match
        exact_raw = dict(masked_raw, identity='alpha123@gmail.com', identity_match_type='EXACT', prices={})
        exact_raw['price_source'] = None
        exact = map_checker_output(account, exact_raw)
        self.assertEqual(exact.identity_level, 'EXACT')
        self.assertEqual(exact.price_scope, 'UNKNOWN')
        self.assertEqual(exact.promotion, 'UNKNOWN')
        for unproven in ('', masked_raw['identity']):
            with self.subTest(observed=unproven), self.assertRaises(VerificationRequired):
                map_checker_output(account, dict(exact_raw, identity=unproven))
        with self.assertRaises(VerificationRequired):
            map_checker_output(SimpleNamespace(email=masked_raw['identity'], capcut_uid=''),
                               dict(exact_raw, identity=masked_raw['identity']))

        # Stable UID mismatch must raise VerificationRequired
        bound_account = SimpleNamespace(email='alpha123@gmail.com', capcut_uid='111111111111')
        with self.assertRaises(VerificationRequired):
            map_checker_output(bound_account, masked_raw)

        # Error mappings
        for status_code, exc_type in [
            ('NEEDS_LOGIN', VerificationRequired),
            ('VERIFICATION_REQUIRED', VerificationRequired),
            ('ACCESS_DENIED', VerificationRequired),
            ('IDENTITY_MISMATCH', VerificationRequired),
            ('NAVIGATION_TIMEOUT', TimeoutError),
            ('NAVIGATION_FAILED', RetryableInspectionError),
            ('DOM_READ_FAILED', WorkflowError),
        ]:
            with self.subTest(status_code=status_code):
                with self.assertRaises(exc_type):
                    map_checker_output(account, {'status': status_code, 'http_status': 503 if status_code == 'NAVIGATION_FAILED' else 200})

    def test_profile_guards_missing_session_and_open_interactive_window(self):
        browser = Browser(self.root / 'profiles')
        provider = CapCutLiveProvider(self.root / 'profiles', browser)
        self.workspace.add_accounts([('missing@example.org', ''), ('openwin@example.org', '')])
        missing, openwin = self.workspace.accounts(False)

        token = CancellationToken(Event(), 10)
        with self.assertRaises(VerificationRequired) as ctx:
            provider.inspect(missing, token)
        self.assertEqual(ctx.exception.reason, 'PROFILE_NOT_CREATED')

        profile_dir = self.root / 'profiles' / openwin.profile_key
        profile_dir.mkdir(parents=True, exist_ok=True)
        (profile_dir / 'Local State').write_text('{}', encoding='utf-8')
        browser._state(openwin.id, 'OPEN')
        with self.assertRaisesRegex(WorkflowError, 'đang mở'):
            provider.inspect(openwin, token)

    def test_batch_queue_sqlite_uid_binding_masked_payment_block_and_export(self):
        self.workspace.add_accounts([
            ('okmasked@gmail.com', 'note-1'),
            ('expired@gmail.com', 'note-2'),
            ('slow@gmail.com', 'note-3'),
        ])
        ok_acc, exp_acc, slow_acc = self.workspace.accounts(False)

        class StubCapCutProvider:
            def inspect(self, account, token):
                token.checkpoint()
                if account.email == 'expired@gmail.com':
                    raise VerificationRequired('NEEDS_LOGIN')
                if account.email == 'slow@gmail.com':
                    raise TimeoutError('Timed out')
                return AccountInspection(
                    email=account.email,
                    membership='FREE',
                    plan='Free',
                    promotion='FOUND',
                    platform=Platform.WEB,
                    source='CapCut Web (Edge headless chỉ đọc · giá hiển thị modal, chưa phải checkout cuối)',
                    currency='VND',
                    period='MONTHLY',
                    original_price=160000,
                    offer_price=16000,
                    renewal_price=160000,
                    renewal_status='UNKNOWN',
                    session_status='VALID',
                    identity_level='MASKED_EMAIL',
                    observed_identity='o***d@gmail.com',
                    observed_name='OK Masked',
                    account_uid='777888999000',
                    price_scope='MODAL_DISPLAY',
                    expires_on=None,
                    terms='16,000₫ first month, then renews at 160,000₫.',
                )

        manager = TaskManager(StubCapCutProvider())
        self.assertTrue(manager.start(self.workspace, [ok_acc.id, exp_acc.id, slow_acc.id], 'CHECK_OFFER', 2, 15))
        self.assertTrue(wait_for(lambda: not manager.busy, 15))

        # Expired & timed-out accounts did not stop the queue
        counts = manager.snapshot()[2]
        self.assertEqual(counts, {'SUCCESS': 1, 'NEEDS_LOGIN': 1, 'FAILED': 1})

        # SQLite persisted inspection & bound capcut_uid
        inspections = self.workspace.latest_inspections()
        self.assertEqual(set(inspections), {ok_acc.id})
        saved = inspections[ok_acc.id]
        self.assertEqual(saved.identity_level, 'MASKED_EMAIL')
        self.assertEqual(saved.observed_identity, 'o***d@gmail.com')
        self.assertEqual(saved.price_scope, 'MODAL_DISPLAY')
        self.assertEqual(saved.account_uid, '777888999000')
        self.assertEqual(self.workspace.account(ok_acc.id).capcut_uid, '')
        # Masked email cannot establish the first authoritative UID binding.
        with self.live_db.write() as session:
            from app.models import Account
            session.get(Account, ok_acc.id).capcut_uid = '777888999000'

        # MASKED_EMAIL must NEVER authorize payment or populate checkout quote
        reloaded = self.workspace.account(ok_acc.id)
        self.assertIsNone(reloaded.offer_checked_at)
        self.assertIsNone(reloaded.offer_price)
        self.assertEqual(self.workspace.payment_history(ok_acc.id), [])
        with self.assertRaises(WorkflowError):
            self.workspace.begin_assisted_payment(
                ok_acc.id, ok_acc.email, True, 16000, 160000, reloaded.offer_revision,
                verify_identity=lambda _a: 0,
            )

        # Table rows display all required fields
        tasks = self.workspace.latest_tasks()
        rows = build_rows(self.workspace.accounts(False), {}, tasks, inspections)
        by_email = {row.account.email: row for row in rows}
        ok_row = by_email['okmasked@gmail.com']
        self.assertEqual(ok_row.text[7], 'Miễn phí')
        self.assertEqual(ok_row.text[10], 'UNKNOWN')
        self.assertEqual(ok_row.text[15], 'Free')
        self.assertEqual(ok_row.text[16], 'VND')
        self.assertEqual(ok_row.text[17], 'Hàng tháng')
        self.assertEqual(ok_row.text[18], 'Modal (chỉ đọc)')
        self.assertEqual(ok_row.text[19], 'MASKED_EMAIL')

        # Subsequent run with conflicting UID must be rejected as VERIFICATION_REQUIRED
        class SpoofedUidProvider:
            def inspect(self, account, token):
                token.checkpoint()
                return AccountInspection(
                    email=account.email, membership='FREE', plan='Free', promotion='ABSENT',
                    platform=Platform.WEB, source='Read-only modal',
                    session_status='VALID', identity_level='MASKED_EMAIL',
                    observed_identity='o***d@gmail.com', account_uid='999999999999',
                )

        manager2 = TaskManager(SpoofedUidProvider())
        self.assertTrue(manager2.start(self.workspace, [ok_acc.id], 'CHECK_OFFER', 1, 15))
        self.assertTrue(wait_for(lambda: not manager2.busy, 15))
        self.assertEqual(manager2.snapshot()[2], {'VERIFICATION_REQUIRED': 1})

        # Export CSV and XLSX include observed inspection fields
        csv_path = self.root / 'export.csv'
        xlsx_path = self.root / 'export.xlsx'
        accounts = self.workspace.accounts(False)
        write_accounts(csv_path, accounts, inspections, tasks)
        write_accounts(xlsx_path, accounts, inspections, tasks)
        with csv_path.open(encoding='utf-8-sig', newline='') as fh:
            parsed = list(csv.reader(fh))
        self.assertEqual(tuple(parsed[0]), EXPORT_HEADERS)
        self.assertIn('MASKED_EMAIL', parsed[1])
        self.assertIn('MODAL_DISPLAY', parsed[1])
        self.assertIn('777888999000', parsed[1])
        wb = load_workbook(xlsx_path)
        try:
            self.assertEqual(wb.active.max_column, len(EXPORT_HEADERS))
        finally:
            wb.close()

    def test_stop_cancels_running_and_queued_inspections(self):
        self.workspace.add_accounts([('stop1@example.org', ''), ('stop2@example.org', '')])
        ids = [a.id for a in self.workspace.accounts(False)]
        started = Event()

        class BlockingProvider:
            def inspect(self, _account, token):
                started.set()
                token.stopped.wait(5)
                token.checkpoint()
                raise AssertionError('Should have been cancelled')

        manager = TaskManager(BlockingProvider())
        self.assertTrue(manager.start(self.workspace, ids, 'CHECK_OFFER', 1, 15))
        self.assertTrue(started.wait(5))
        manager.stop()
        self.assertTrue(wait_for(lambda: not manager.busy, 10))
        store = TaskStore(self.workspace)
        self.assertEqual([store.history(i)[0].status for i in ids], ['CANCELLED', 'CANCELLED'])

    def test_current_schema_contains_identity_fields(self):
        with connection(self.live_db.path, True) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            acct_cols = {row[1] for row in db.execute('PRAGMA table_info(accounts)')}
            insp_cols = {row[1] for row in db.execute('PRAGMA table_info(account_inspections)')}
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertIn('capcut_uid', acct_cols)
        self.assertIn('auth_method', acct_cols)
        for col in ('session_status', 'identity_level', 'observed_identity', 'observed_name',
                    'account_uid', 'price_scope', 'expires_on', 'terms'):
            self.assertIn(col, insp_cols)
