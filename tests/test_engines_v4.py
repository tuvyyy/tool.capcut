from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from app.core.budget_manager import local_day
from app.core.offer_check import OfferCheckStatus as Check, account_offer_status
from app.core.quote import parse_quote_price, quote_input
from app.core.state_machine import OfferState, Platform, State, WorkflowError
from app.database.storage import V4_COLUMNS, V5_COLUMNS, backup, connection, open_scopes, restore
from app.providers.assisted_provider import AssistedOfferProvider
from app.providers.base_provider import Offer, OfferOrigin, PaymentResult
from app.providers.mock_provider import MockOfferProvider
from app.services.browser import Browser
from app.services.workspace import Workspace
from live_checkout_fixture import save_checkout
from qt_fixture import QtTestCase


class V4EngineTests(QtTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        live, demo = open_scopes(self.root)
        self.addCleanup(live.engine.dispose)
        self.addCleanup(demo.engine.dispose)
        self.workspace = Workspace(live, False)
        self.workspace.add_accounts([('first@example.org', ''), ('second@example.org', '')])
        self.first, self.second = self.workspace.accounts(False)
        self.workspace.save_settings(200000, 200000, 100000, 10, 2, 7, 'Light')
        self.day = local_day()
        self.browser = Browser(self.root / 'profiles')
        self.offer = Offer(OfferState.OFFER_AVAILABLE, 'CapCut Pro', Platform.WEB, 90000, 22000, 90000,
                           source='Provider fixture', billing_period='MONTHLY', terms='First billing period')

    def verify(self, account, email=None):
        self.browser._state(account.id, 'OPEN')
        token = self.browser.observation_token(account.id)
        return self.browser.attest_identity(account, 'EMAIL', email or account.email, token)

    def quote(self, account, offer=None, finding=Check.OFFER_FOUND, manages=True):
        self.verify(account)
        self.workspace.observe_offer_check(account.id, Check.NEEDS_MANUAL_REVIEW)
        self.workspace.refresh_offer(account.id, AssistedOfferProvider(account.email, offer or self.offer),
                                     finding=finding, renewal_managed=manages, verify_identity=self.browser.require_verified)
        return self.workspace.account(account.id)

    def reserve(self, account, **changes):
        observation = save_checkout(self.workspace, self.workspace.account(account.id))
        values = dict(observed_email=account.email, confirmed=True, approved_amount=account.offer_price,
                      approved_renewal=account.renewal_price, approved_revision=account.offer_revision,
                      verify_identity=self.browser.require_verified, checkout_inspection_id=observation.id)
        return self.workspace.begin_assisted_payment(account.id, **(values | changes))

    def test_assisted_provider_uses_account_and_preserves_foreign_quote(self):
        with self.assertRaises(WorkflowError):
            self.workspace.refresh_offer(self.first.id, MockOfferProvider())
        self.verify(self.first)
        self.workspace.observe_offer_check(self.first.id, Check.NEEDS_MANUAL_REVIEW)
        with self.assertRaisesRegex(WorkflowError, 'Email'):
            self.workspace.refresh_offer(self.first.id, AssistedOfferProvider(self.second.email, self.offer),
                                         finding=Check.OFFER_FOUND, verify_identity=self.browser.require_verified)
        self.assertIsNone(self.workspace.account(self.first.id).offer_checked_at)
        foreign = replace(self.offer, currency='USD', price=parse_quote_price('5,99', 'USD'),
                          original_price=12990, renewal_price=12990)
        account = self.quote(self.first, foreign)
        self.assertIsNotNone(account.offer_checked_at)
        self.assertEqual((account.offer_origin, account.offer_currency, account.offer_billing_period, account.offer_terms),
                         (OfferOrigin.ASSISTED, 'USD', 'MONTHLY', 'First billing period'))
        self.assertEqual(quote_input(account.offer_price, account.offer_currency), '5.99')
        with self.assertRaisesRegex(WorkflowError, 'ngoại tệ'):
            self.reserve(account)
        self.assertEqual(self.workspace.payment_history(account.id), [])

    def test_price_identity_revision_and_budget_fail_atomically(self):
        account = self.quote(self.first)
        with self.assertRaises(WorkflowError):
            self.reserve(account, observed_email=self.second.email)
        with self.assertRaisesRegex(WorkflowError, 'Giá trên nền tảng'):
            self.reserve(account, approved_renewal=99000)
        updated = self.quote(account, replace(self.offer, terms='Different condition'))
        self.assertGreater(updated.offer_revision, account.offer_revision)
        with self.assertRaisesRegex(WorkflowError, 'điều khoản'):
            self.reserve(account)
        self.workspace.save_settings(1, 1, 1, 10, 2, 7, 'Light')
        with self.assertRaises(WorkflowError):
            self.reserve(updated)
        self.assertEqual(self.workspace.payment_history(updated.id), [])

    def test_recovery_receipt_history_and_renewal_gate(self):
        account = self.quote(self.first)
        other = self.quote(self.second)
        payment = self.reserve(account)
        for duplicate in (account, other):
            with self.assertRaises(WorkflowError):
                self.reserve(duplicate)
        self.assertEqual(self.workspace.recover(), 1)
        self.assertEqual(self.workspace.dashboard(False)['held'], 22000)
        with self.assertRaises(WorkflowError):
            self.workspace.resolve_assisted_payment(payment.id, PaymentResult('PAID', 'Receipt masked', 21000), other.email)
        self.workspace.resolve_assisted_payment(payment.id, PaymentResult('PAID', 'Receipt masked', 21000), account.email)
        reviews = self.workspace.payment_reviews(account.id)
        self.assertEqual([(r.outcome, r.amount) for r in reviews], [('PAID', 21000), ('UNKNOWN', None), ('PROCESSING', 22000)])
        self.assertEqual(self.workspace.dashboard(False)['spent'], 21000)
        expiry = self.day + timedelta(days=30)
        self.workspace.subscription(account.id, State.PRO_VERIFIED, activated=self.day, expires=expiry)
        self.workspace.review_renewal(account.id, 'ON', expiry + timedelta(days=1), 'Renewal date on provider')
        self.workspace.subscription(account.id, State.CANCEL_PENDING, 'Cancellation request sent')
        self.assertEqual(self.workspace.account(account.id).renewal_status, 'ON')
        self.assertEqual(self.workspace.renewal_history(account.id)[0].status, 'REQUESTED')
        with self.assertRaises(WorkflowError):
            self.reserve(other)
        self.assertEqual(self.workspace.payment_history(other.id), [])
        self.workspace.subscription(account.id, State.CANCEL_VERIFIED, 'Provider shows renewal disabled')
        updated = self.workspace.account(account.id)
        self.assertEqual((updated.renewal_status, updated.expires_on, updated.renewal_on), ('OFF', expiry, None))
        self.assertEqual(self.reserve(other).status, 'PROCESSING')

    def test_v3_snapshot_staging_preserves_data_and_protects_v4_history(self):
        account = self.quote(self.first)
        source = backup(self.workspace.db.path, self.root / 'v3.sqlite3')
        with connection(source) as db, db:
            db.execute('DROP TABLE payment_reviews')
            for column in V4_COLUMNS | V5_COLUMNS:
                db.execute(f'ALTER TABLE accounts DROP COLUMN {column}')
            db.execute('PRAGMA user_version=3')
        restore(self.workspace.db, source)
        legacy = self.workspace.account(account.id)
        self.assertEqual((legacy.email, legacy.offer_price, legacy.offer_origin), (account.email, account.offer_price, 'LEGACY'))
        self.assertEqual(legacy.offer_check_status, Check.NOT_CHECKED)
        with connection(source, True) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (3,))
        payment = self.reserve(self.quote(legacy))
        self.workspace.resolve_assisted_payment(payment.id, PaymentResult('FAILED', 'Confirmed no charge'), account.email)
        regression = backup(self.workspace.db.path, self.root / 'without-history.sqlite3')
        with connection(regression) as db, db:
            db.execute('DELETE FROM payment_reviews')
        with self.assertRaisesRegex(WorkflowError, 'làm lùi'):
            restore(self.workspace.db, regression)
        self.assertEqual(len(self.workspace.payment_reviews(account.id)), 2)

    def test_identity_observation_is_scoped_to_open_profile(self):
        browser = Browser(self.root / 'profiles')
        account = SimpleNamespace(id=77, email='account@example.org')
        self.assertIsNone(browser.loop)
        with self.assertRaises(WorkflowError):
            browser.observation_token(account.id)
        browser._state(account.id, 'OPEN')
        token = browser.observation_token(account.id)
        self.assertEqual(browser.attest_identity(account, 'EMAIL', 'ACCOUNT@example.org', token), 'MATCHED')
        self.assertEqual(browser.attest_identity(account, 'EXPIRED', '', browser.observation_token(account.id)), 'EXPIRED')
        browser._state(account.id, 'CLOSED')
        self.assertEqual(browser.identity_state(account.id), 'UNCHECKED')
        browser._state(account.id, 'OPEN')
        with self.assertRaises(WorkflowError):
            browser.attest_identity(account, 'EMAIL', account.email, token)
        self.assertEqual(browser.attest_identity(account, 'SIGNED_OUT', '', browser.observation_token(account.id)), 'SIGNED_OUT')

    def test_public_and_identity_do_not_confirm_an_account_offer(self):
        account = self.first
        self.assertEqual(account.offer_check_status, Check.NOT_CHECKED)
        self.workspace.observe_offer_check(account.id, Check.PUBLIC_PRICE_ONLY)
        self.assertEqual(self.verify(account, 'f***@example.org'), 'UNCHECKED')
        self.assertEqual(self.verify(account, self.second.email), 'WRONG_ACCOUNT')
        self.workspace.observe_offer_check(account.id, Check.NEEDS_MANUAL_REVIEW)
        with self.assertRaises(WorkflowError):
            self.workspace.refresh_offer(account.id, AssistedOfferProvider(account.email, self.offer),
                                         finding=Check.OFFER_FOUND, verify_identity=self.browser.require_verified)
        self.assertEqual(self.verify(account), 'MATCHED')
        pending = self.workspace.account(account.id)
        self.assertIsNone(pending.offer_checked_at)
        self.assertIsNone(pending.offer_price)
        self.assertEqual(pending.offer_check_status, Check.NEEDS_MANUAL_REVIEW)
        self.assertEqual(self.workspace.dashboard(False)['offers'], 0)

    def test_record_no_offer_expiry_and_missing_renewal(self):
        normal = replace(self.offer, state=OfferState.NO_OFFER, price=None, renewal_price=None)
        absent = self.quote(self.first, normal, finding=Check.NO_OFFER_FOUND)
        self.assertEqual(absent.offer_check_status, Check.NO_OFFER_FOUND)
        self.assertIsNotNone(absent.offer_checked_at)
        with self.assertRaises(WorkflowError):
            self.quote(self.second, replace(self.offer, renewal_price=None))
        self.assertEqual(self.workspace.account(self.second.id).offer_check_status, Check.NEEDS_MANUAL_REVIEW)
        expired = self.quote(self.second, replace(self.offer, expires_on=self.day - timedelta(days=1)))
        self.assertEqual(account_offer_status(expired), Check.OFFER_EXPIRED)
        with self.assertRaisesRegex(WorkflowError, 'hết hạn'):
            self.reserve(expired)

    def test_assisted_payment_needs_live_session_and_renewal_management_plan(self):
        record = self.quote(self.first, manages=False)
        with self.assertRaisesRegex(WorkflowError, 'tắt gia hạn'):
            self.reserve(record)
        record = self.quote(self.first)
        self.browser._state(record.id, 'CLOSED')
        self.browser._state(record.id, 'OPEN')
        with self.assertRaises(WorkflowError):
            self.reserve(record)
        self.assertEqual(self.workspace.payment_history(record.id), [])
        self.verify(record)
        self.assertEqual(self.reserve(record).status, 'PROCESSING')
