"""Focused tests for Authentication Engine, CredentialVault, auto-handoff, and stale price separation."""

from csv import DictReader
from pathlib import Path
from subprocess import run
from sys import executable
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import MagicMock, patch

from playwright.sync_api import sync_playwright

from app.core.state_machine import Platform
from app.core.task_manager import CancellationToken, TaskManager
from app.database.storage import open_scopes
from app.providers.capcut_live_provider import CapCutLiveProvider, map_checker_output
from app.providers.inspection_provider import AccountInspection, RetryableInspectionError, VerificationRequired
from app.services.auth_engine import AuthAttemptResult, authenticate_email_password
from app.services.account_files import write_accounts
from app.services.credential_vault import CredentialVault, MemoryCredentialVault
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from app.ui.account_table import build_rows
from qt_fixture import QtTestCase
from test_engine_v2 import wait_for


class AuthEngineTests(QtTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db, self.demo = open_scopes(self.root)
        self.addCleanup(self.db.engine.dispose)
        self.addCleanup(self.demo.engine.dispose)
        self.workspace = Workspace(self.db, False)

    def test_windows_credential_vault_roundtrip_isolated_target(self):
        if not CredentialVault.available():
            self.skipTest('Windows Credential Manager unavailable')
        vault = CredentialVault(prefix='AccRe:CapCutTest:')
        key = 'account-999999'
        try:
            self.assertFalse(vault.has_credential(key, 'vault@example.org'))
            vault.store_password(key, 'vault@example.org', 's3cr3t-test-value')
            self.assertTrue(vault.has_credential(key, 'vault@example.org'))
            self.assertEqual(vault.load_password(key, 'vault@example.org'), 's3cr3t-test-value')
            self.assertIsNone(vault.load_password(key, 'other@example.org'))
        finally:
            vault.delete_credential(key)
        self.assertFalse(vault.has_credential(key, 'vault@example.org'))

    def test_check_offer_auto_authenticates_from_vault_and_hands_off_to_background_checker(self):
        self.workspace.add_accounts([('auto@example.org', '')])
        account = self.workspace.accounts(False)[0]
        vault = MemoryCredentialVault()
        vault.store_password(account.profile_key, account.email, 'owner-secret-123')
        provider = CapCutLiveProvider(self.root / 'profiles', executable=Path('msedge.exe'), vault=vault)

        runtime = MagicMock()
        context = runtime.__enter__.return_value.chromium.launch_persistent_context.return_value
        context.pages = [MagicMock()]
        expected_insp = AccountInspection(
            email=account.email, membership='FREE', plan='Free', promotion='FOUND',
            platform=Platform.WEB, source='CapCut Web modal', currency='VND', period='MONTHLY',
            original_price=222000, offer_price=22000, purchase_price=22000, renewal_price=222000,
            session_status='VALID', identity_level='EXACT', observed_identity=account.email,
            price_scope='MODAL_DISPLAY',
        )

        with patch('app.providers.capcut_live_provider.sync_playwright', return_value=runtime), \
             patch('app.services.auth_engine.authenticate_email_password',
                   return_value=AuthAttemptResult('AUTHENTICATED', 'OK')) as auth_mock, \
             patch.object(provider, '_inspect_locked', return_value=expected_insp) as inspect_mock:
            manager = TaskManager(provider)
            self.assertTrue(manager.start(self.workspace, [account.id], 'CHECK_OFFER', 1, 30))
            self.assertTrue(wait_for(lambda: not manager.busy, 15))

        self.assertEqual(manager.snapshot()[2], {'SUCCESS': 1})
        auth_mock.assert_called_once()
        inspect_mock.assert_called_once()
        context.close.assert_called_once()
        # Secret must NEVER appear in SQLite activity logs or task details
        for event in self.workspace.activities():
            self.assertNotIn('owner-secret-123', event.message)
        for task in TaskStore(self.workspace).history(account.id):
            self.assertNotIn('owner-secret-123', task.detail)
        saved = self.workspace.latest_inspections()[account.id]
        self.assertEqual((saved.membership, saved.purchase_price, saved.price_scope), ('FREE', 22000, 'MODAL_DISPLAY'))

    def test_otp_and_captcha_halt_without_bypass(self):
        self.workspace.add_accounts([('otp@example.org', '')])
        account = self.workspace.accounts(False)[0]
        vault = MemoryCredentialVault()
        vault.store_password(account.profile_key, account.email, 'owner-secret')
        provider = CapCutLiveProvider(self.root / 'profiles', executable=Path('msedge.exe'), vault=vault)
        runtime = MagicMock()
        runtime.__enter__.return_value.chromium.launch_persistent_context.return_value.pages = [MagicMock()]

        for outcome, reason, expected_reason in [
            ('MFA_REQUIRED', 'OTP_REQUIRED', 'OTP_REQUIRED'),
            ('VERIFICATION_REQUIRED', 'CAPTCHA', 'CAPTCHA'),
            ('AUTH_FAILED', 'INVALID_CREDENTIALS', 'INVALID_CREDENTIALS'),
        ]:
            with self.subTest(reason=reason):
                with patch('app.providers.capcut_live_provider.sync_playwright', return_value=runtime), \
                     patch('app.services.auth_engine.authenticate_email_password',
                           return_value=AuthAttemptResult(outcome, reason)):
                    with self.assertRaises(VerificationRequired) as ctx:
                        provider.inspect(account, CancellationToken(Event(), 20))
                    self.assertEqual(ctx.exception.reason, expected_reason)

    def test_authentication_checks_origin_and_challenge_before_credentials(self):
        for url, probe, reason in (
            ('https://other.example/login', {'has_email_input': True}, 'SECURITY'),
            ('https://www.capcut.com/login', {'has_avatar': True, 'has_captcha': True}, 'CAPTCHA'),
            ('https://www.capcut.com/login', {'has_avatar': True, 'has_mfa': True}, 'MFA'),
            ('https://www.capcut.com/login', {'has_avatar': True, 'has_otp': True}, 'OTP_REQUIRED'),
        ):
            with self.subTest(reason=reason):
                page = MagicMock(url=url)
                page.goto.return_value.status = 200
                page.evaluate.return_value = probe
                outcome = authenticate_email_password(page, 'owner@example.org', 'fixture', 2_000)
                self.assertEqual(outcome.reason, reason)
                page.locator.assert_not_called()

    def test_email_auth_selects_visible_controls_and_the_login_actions(self):
        url = 'http://127.0.0.1:12345/login'
        account_url = 'http://127.0.0.1:12345/account'
        html = '''<main>
        <button class="lv-btn-primary" onclick="document.body.dataset.wrong='yes'">Create account</button>
        <input type="email" hidden><input type="password" hidden>
        <section id="email"><input type="email" required>
          <button class="lv-btn-primary" onclick="email.hidden=true;login.hidden=false">Continue</button>
        </section>
        <section id="login" hidden><input type="password" required>
          <button class="lv-btn-primary" onclick="document.cookie='fixture_login=yes';login.hidden=true">Sign in</button>
        </section>
        </main>'''
        with patch('app.services.auth_engine.CAPCUT_LOGIN_URL', url), sync_playwright() as playwright:
            with playwright.chromium.launch(headless=True) as browser:
                page = browser.new_page()
                page.route(url, lambda route: route.fulfill(body=html, content_type='text/html'))
                page.route(account_url, lambda route: route.fulfill(content_type='text/html', body=(
                    '<div class="user-avatar">Signed in</div>' if 'fixture_login=yes' in (route.request.header_value('cookie') or '')
                    else '<button>Sign in</button>')))
                outcome = authenticate_email_password(page, 'fixture@example.org', 'fixture-password', 5_000,
                                                      session_url=account_url)
                self.assertEqual((outcome.outcome, outcome.reason), ('AUTHENTICATED', 'OK'))
                self.assertEqual(page.url, account_url)

    def test_signed_out_profile_without_vault_credential_has_explicit_outcome(self):
        self.workspace.add_accounts([('missing@example.org', '')])
        account = self.workspace.accounts(False)[0]
        profile = self.root / 'profiles' / account.profile_key
        profile.mkdir(parents=True)
        (profile / 'Local State').touch()
        provider = CapCutLiveProvider(self.root / 'profiles', executable=Path('msedge.exe'), vault=MemoryCredentialVault())
        with patch.object(provider, '_inspect_locked', side_effect=VerificationRequired('NEEDS_LOGIN')), \
                patch.object(provider.auth_engine, '_run_headless_email_auth') as login:
            manager = TaskManager(provider)
            self.assertTrue(manager.start(self.workspace, [account.id], 'CHECK_OFFER', 1, 10))
            self.assertTrue(wait_for(lambda: not manager.busy, 15))
        login.assert_not_called()
        self.assertEqual(manager.snapshot()[2], {'NEEDS_LOGIN': 1})
        self.assertTrue(TaskStore(self.workspace).history(account.id)[0].detail.startswith('NO_AUTH_SOURCE · '))

    def test_inspection_preserves_identity_when_display_name_contains_a_long_numeric_handle(self):
        reading = AccountInspection('fixture@example.org', 'FREE', 'Free', 'ABSENT', Platform.WEB,
                                    'CapCut fixture', observed_identity='fixture@example.org',
                                    observed_name='user12345678901234', account_uid='fixture_uid')
        saved = reading.checked('fixture@example.org', expected_uid='fixture_uid')
        self.assertEqual((saved.observed_name, saved.identity_level, saved.account_uid),
                         ('user[đã ẩn]', 'EXACT', 'fixture_uid'))

    def test_failed_inspection_handoff_does_not_repeat_login(self):
        self.workspace.add_accounts([('handoff@example.org', '')])
        account = self.workspace.accounts(False)[0]

        def attempt(_, token):
            token.report('AUTH_STARTED', outcome='EMAIL_PASSWORD')
            raise RetryableInspectionError('Fixture handoff interrupted')

        provider = MagicMock()
        provider.inspect.side_effect = attempt
        manager = TaskManager(provider)
        self.assertTrue(manager.start(self.workspace, [account.id], 'CHECK_OFFER', 1, 10))
        self.assertTrue(wait_for(lambda: not manager.busy, 15))
        provider.inspect.assert_called_once()
        self.assertEqual(manager.snapshot()[2], {'FAILED': 1})

    def test_restart_preserves_worker_stage_and_queued_tasks(self):
        self.workspace.add_accounts([('interrupted@example.org', ''), ('waiting@example.org', '')])
        first, second = self.workspace.accounts(False)
        script = """
from os import _exit
from pathlib import Path
from sys import argv
from app.database import Database
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
store = TaskStore(Workspace(Database(Path(argv[1])), False))
running, waiting = store.prepare([int(argv[2]), int(argv[3])], 'CHECK_OFFER')
store.started(running[0], 'W01', 1)
store.progress(running[0], running[1], 'W01', 'AUTH_STARTED', outcome='EMAIL_PASSWORD')
_exit(23)
"""
        child = run([executable, '-c', script, str(self.db.path), str(first.id), str(second.id)], timeout=15)
        self.assertEqual(child.returncode, 23)
        store = TaskStore(self.workspace)
        self.assertEqual(store.recover(), (1, 1))
        interrupted = store.history(first.id)[0]
        self.assertEqual((interrupted.status, interrupted.failure_stage, interrupted.attempts), ('UNKNOWN', 'AUTH_STARTED', 1))
        self.assertEqual(store.history(second.id)[0].status, 'QUEUED')

    def test_stale_and_unknown_latest_prices_are_never_shown_as_fresh_verified_prices(self):
        self.workspace.add_accounts([('stale@example.org', '')])
        account = self.workspace.accounts(False)[0]
        store = TaskStore(self.workspace)

        # 1. Historical read with prices
        t1 = store.prepare([account.id], 'CHECK_OFFER')[0][0]
        priced = map_checker_output(account, dict(
            status='OK', authenticated=True, identity=account.email, identity_match_type='EXACT',
            tier='FREE', plan_label='Free', price_source='account_upgrade_modal',
            prices={'original': '222,000₫', 'offer': '22,000₫', 'purchase': '22,000₫',
                    'renewal': '222,000₫', 'currency': 'VND', 'billing_cycle': '/month'},
        ))
        store.finished(t1, account.id, 'W01', 'SUCCESS', 'OK', priced)

        # 2. Newer read fails -> stale old prices must NEVER be shown on the live table
        t2 = store.prepare([account.id], 'CHECK_OFFER')[0][0]
        store.finished(t2, account.id, 'W01', 'FAILED', 'TIMEOUT · PAGE_LOADED')
        inspections = self.workspace.latest_inspections()
        row_stale = build_rows([account], {}, self.workspace.latest_tasks(), inspections)[0]
        self.assertTrue(row_stale.is_stale)
        self.assertEqual(row_stale.text[4], 'Chưa đọc tự động')
        self.assertEqual(row_stale.text[5], '—')
        self.assertEqual(row_stale.text[6], '—')
        self.assertEqual(self.workspace.dashboard(False, [account], inspections)['offers'], 0)
        path = self.root / 'observations.csv'
        write_accounts(path, [account], inspections, self.workspace.latest_tasks())
        with path.open(encoding='utf-8-sig', newline='') as csv_file:
            exported = next(DictReader(csv_file))
        self.assertEqual(exported['Độ mới dữ liệu đọc'], 'STALE')

        # 3. Newer read succeeds with purchase_price=None, renewal_price=None, price_scope=UNKNOWN
        t3 = store.prepare([account.id], 'CHECK_OFFER')[0][0]
        unpriced = map_checker_output(account, dict(
            status='PARTIAL', authenticated=True, identity=account.email, identity_match_type='EXACT',
            tier='FREE', plan_label='Free',
        ))
        store.finished(t3, account.id, 'W01', 'SUCCESS', 'PARTIAL', unpriced)
        inspections2 = self.workspace.latest_inspections()
        latest = inspections2[account.id]
        self.assertFalse(latest.is_stale)
        self.assertIsNone(latest.purchase_price)
        self.assertIsNone(latest.renewal_price)
        self.assertEqual(latest.price_scope, 'UNKNOWN')
        self.assertIsNotNone(latest.last_priced)
        self.assertEqual(latest.last_priced.purchase_price, 22000)
        row_fresh = build_rows([account], {}, self.workspace.latest_tasks(), inspections2)[0]
        # Main table MUST NOT show old 22.000 ₫ as fresh price!
        self.assertEqual(row_fresh.text[5], '—')
        self.assertEqual(row_fresh.text[6], '—')
        write_accounts(path, [account], inspections2, self.workspace.latest_tasks())
        with path.open(encoding='utf-8-sig', newline='') as csv_file:
            exported = next(DictReader(csv_file))
        self.assertEqual((exported['Độ mới dữ liệu đọc'], exported['Giá quan sát'], exported['Phạm vi giá']),
                         ('CURRENT', '', 'UNKNOWN'))

    def test_distinct_auth_and_technical_error_states_and_inline_add_account(self):
        from app.ui.common import status
        self.workspace.add_accounts([
            ('noauth@example.org', '', '', 'AUTO'),
            ('badpwd@example.org', '', '', 'EMAIL_PASSWORD'),
            ('expired@example.org', '', '', 'AUTO'),
            ('otp@example.org', '', '', 'EMAIL_PASSWORD'),
            ('tech@example.org', '', '', 'AUTO'),
        ])
        accounts = {a.email.split('@')[0]: a for a in self.workspace.accounts(False)}
        self.assertEqual(self.workspace.account_by_email('badpwd@example.org').auth_method, 'EMAIL_PASSWORD')
        vault = MemoryCredentialVault()
        self.assertEqual(vault.credential_status(accounts['badpwd'].profile_key, 'badpwd@example.org'), 'MISSING')
        vault.store_password(accounts['badpwd'].profile_key, 'badpwd@example.org', 'never-shown-secret')
        vault_state = vault.credential_status(accounts['badpwd'].profile_key, 'badpwd@example.org')
        self.assertEqual(vault_state, 'STORED')
        self.assertNotIn('never-shown-secret', vault_state)

        class Inspector:
            def inspect(_self, account, token):
                key = account.email.split('@')[0]
                if key == 'tech':
                    raise TimeoutError('network stalled')
                mapping = {
                    'noauth': 'NO_AUTH_SOURCE',
                    'badpwd': 'INVALID_CREDENTIALS',
                    'expired': 'EXPIRED',
                    'otp': 'OTP_REQUIRED',
                }
                raise VerificationRequired(mapping[key])

        manager = TaskManager(Inspector())
        manager.start(self.workspace, [a.id for a in accounts.values()], 'CHECK_OFFER', 2, 10)
        self.assertTrue(wait_for(lambda: not manager.busy, 12))

        expected_states = {
            'noauth': ('NO_AUTH_SOURCE', 'Chưa có nguồn xác thực'),
            'badpwd': ('INVALID_CREDENTIALS', 'Sai mật khẩu'),
            'expired': ('SESSION_EXPIRED', 'Phiên hết hiệu lực'),
            'otp': ('OTP_REQUIRED', 'Yêu cầu OTP / MFA'),
            'tech': ('TECHNICAL_ERROR', 'Lỗi kỹ thuật'),
        }
        for key, (state_code, label_text) in expected_states.items():
            refreshed = self.workspace.account(accounts[key].id)
            self.assertEqual(refreshed.session_state, state_code)
            self.assertEqual(status(refreshed.session_state), label_text)

    def test_capcut_default_numeric_handle_does_not_trip_card_filter(self):
        self.workspace.add_accounts([('yyup@example.org', '')])
        account = self.workspace.accounts(False)[0]
        insp = map_checker_output(account, dict(
            status='OK', authenticated=True, identity='y***p@example.org', identity_match_type='MASKED_EMAIL',
            display_name='user2300467432510', account_uid='7713509179452834868',
            tier='FREE', plan_label='Free', price_source='account_upgrade_modal',
            prices={'purchase': '222,000₫', 'currency': 'VND', 'billing_cycle': '/month'},
        ))
        self.assertEqual(insp.observed_name, 'user[đã ẩn]')
        self.assertEqual(insp.purchase_price, 222000)
