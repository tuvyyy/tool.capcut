"""Focused tests for Authentication Engine, CredentialVault, auto-handoff, and stale price separation."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import MagicMock, patch

from app.core.state_machine import Platform
from app.core.task_manager import CancellationToken, TaskManager
from app.database.storage import open_scopes
from app.providers.capcut_live_provider import CapCutLiveProvider, map_checker_output
from app.providers.inspection_provider import AccountInspection, RetryableInspectionError, VerificationRequired
from app.services.auth_engine import AuthAttemptResult, authenticate_email_password
from app.services.credential_vault import CredentialVault, MemoryCredentialVault
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from app.ui.account_table import build_rows
from test_engine_v2 import wait_for


class AuthEngineTests(unittest.TestCase):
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

        # 2. Newer read fails -> stale old prices must be explicitly prefixed 'Cũ · '
        t2 = store.prepare([account.id], 'CHECK_OFFER')[0][0]
        store.finished(t2, account.id, 'W01', 'FAILED', 'TIMEOUT · PAGE_LOADED')
        inspections = self.workspace.latest_inspections()
        row_stale = build_rows([account], {}, self.workspace.latest_tasks(), inspections)[0]
        self.assertTrue(row_stale.is_stale)
        self.assertTrue(row_stale.text[5].startswith('Cũ · '))
        self.assertTrue(row_stale.text[6].startswith('Cũ · '))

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
