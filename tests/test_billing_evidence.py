from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.core.budget_manager import local_day
from app.core.offer_check import OfferCheckStatus
from app.core.state_machine import OfferState, Platform, State, WorkflowError
from app.database.storage import SCHEMA_VERSION, backup, connection, open_scopes, restore
from app.models import Account, InspectionRecord, utc_now
from app.providers.base_provider import Offer, OfferOrigin
from app.providers.billing_receipt import ReceiptSource, parse_receipt
from app.providers.capcut_live_provider import map_checker_output
from app.providers.subscription_provider import (CancellationStatus, CancellationTiming, RenewalStatus,
                                                 SubscriptionSnapshot, SubscriptionStatus)
from app.services.payment_reconciliation import PaymentReconciliation
from app.services.subscription_engine import SubscriptionEngine
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from live_checkout_fixture import begin_live_payment, save_checkout


class BillingEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        live, demo = open_scopes(self.root)
        self.addCleanup(live.engine.dispose)
        self.addCleanup(demo.engine.dispose)
        self.workspace = Workspace(live, False)
        self.payments = PaymentReconciliation(self.workspace)
        self.subscriptions = SubscriptionEngine(self.workspace)
        self.workspace.add_accounts([('first@example.org', ''), ('second@example.org', '')])
        self.first, self.second = self.workspace.accounts(False)

    def fixture(self, **changes):
        values = dict(account_email=self.first.email, platform=Platform.WEB, provider='CapCut Web', plan='CapCut Pro',
                      transaction_id='txn_fixture', invoice_id='invoice_fixture', subscription_id='subscription_fixture',
                      amount_minor=22000, currency='VND', transaction_at=utc_now().isoformat(timespec='seconds') + 'Z',
                      status='PAID', evidence='Mã hóa đơn đã đối chiếu')
        return json.dumps(values | changes)

    def prepare_offer(self):
        self.workspace.save_settings(300000, 300000, 100000, 5, 1, 7, 'Light')
        self.workspace.observe_offer_check(self.first.id, OfferCheckStatus.NEEDS_MANUAL_REVIEW)
        offer = Offer(OfferState.OFFER_AVAILABLE, 'CapCut Pro', Platform.WEB, 90000, 22000, 90000,
                      source='Provider fixture', billing_period='MONTHLY')
        self.workspace.apply_offer(self.first.id, offer, OfferOrigin.ASSISTED, self.first.email,
                                   finding=OfferCheckStatus.OFFER_FOUND, renewal_managed=True,
                                   verify_identity=lambda _: None)
        return self.workspace.account(self.first.id)

    def reserve(self):
        current = self.prepare_offer()
        return begin_live_payment(self.workspace, current, save_checkout(self.workspace, current))

    def test_observed_checkout_reserves_exact_total_and_reconciles_matching_invoice(self):
        account = self.prepare_offer()
        store = TaskStore(self.workspace)
        baseline = dict(status='OK', authenticated=True, identity_match_type='EXACT', identity=account.email,
                        account_uid='uid_fixture', tier='FREE', plan_label='Free')

        def save(kind, **data):
            task_id, _, _ = store.prepare([account.id], kind)[0]
            inspection = map_checker_output(self.workspace.account(account.id), baseline | data)
            self.assertEqual(store.finished(task_id, account.id, 'test', 'SUCCESS', 'fixture', inspection), 'SUCCESS')
            return self.workspace.latest_inspections()[account.id]

        fields = dict(total='22000 VND', currency='VND', renewal='90000 VND', tax='1000 VND',
                      plan='Pro', period='Monthly', reference='checkout-fixture')
        checkout = dict(status='CANDIDATE', fields=fields)
        unknown = save('CHECK_CHECKOUT', checkout=checkout | {'fields': fields | {'total': '23000 VND or 25000 VND'}})
        self.assertEqual((unknown.price_scope, unknown.checkout_read_status), ('UNKNOWN', 'PRICE_UNKNOWN'))
        verified = save('CHECK_CHECKOUT', checkout=checkout)
        self.assertEqual((verified.price_scope, verified.purchase_price, verified.checkout_details['tax']),
                         ('CHECKOUT_FINAL', 22000, 1000))
        with self.assertRaises(WorkflowError):
            self.workspace.begin_assisted_payment(account.id, account.email, True, 23000, 90000,
                account.offer_revision, verify_identity=lambda _: None, checkout_inspection_id=verified.id)
        payment = self.workspace.begin_assisted_payment(account.id, account.email, True, 22000, 90000,
            account.offer_revision, verify_identity=lambda _: None, checkout_inspection_id=verified.id)
        self.assertEqual((payment.amount, payment.status), (22000, 'PROCESSING'))
        receipt = dict(plan='Pro', status='Paid', total='22000 VND', transaction_id='accre-txn',
                       invoice_id='accre-invoice', subscription_id='capcut-contract',
                       transaction_at=utc_now().isoformat() + 'Z', reference='checkout-fixture')
        save('CHECK_OFFER', billing_receipts=[receipt | {'total': '24000 VND'}])
        self.assertEqual(self.workspace.dashboard(False)['held'], 22000)
        save('CHECK_OFFER', billing_receipts=[receipt, receipt | {'transaction_id': 'second-txn'}])
        self.assertEqual(self.workspace.dashboard(False)['held'], 22000)
        self.assertEqual(self.payments.history(account.id), [])
        save('CHECK_OFFER', billing_receipts=[receipt])
        self.assertEqual(self.workspace.account(account.id).state, State.PAID)
        self.assertEqual(self.payments.history(account.id)[0].source, ReceiptSource.PROVIDER_VERIFIED)
        day, expiry = local_day(), local_day() + timedelta(days=19)
        save('CHECK_OFFER', tier='PRO', plan_label='Pro', subscription=dict(
            state='ACTIVE', renewal_status='OFF', started_on=day.isoformat(), expires_on=expiry.isoformat(),
            cancellation_status='SCHEDULED', cancellation_on=expiry.isoformat(), purchase_platform='CapCut Web',
            subscription_id='capcut-contract'))
        self.assertEqual(self.workspace.account(account.id).state, State.CANCEL_VERIFIED)
        self.assertEqual(self.subscriptions.history(account.id)[0].source, 'CAPCUT_LIVE')

    def test_live_payment_requires_exact_vnd_total_from_current_final_checkout(self):
        account = self.prepare_offer()
        for total in (21999, 22001, 23000, 222000):
            with self.subTest(total=total):
                quote = save_checkout(self.workspace, self.workspace.account(account.id), total=f'{total} VND')
                with self.assertRaisesRegex(WorkflowError, 'Chỉ chấp nhận đúng 22.000 VND'):
                    begin_live_payment(self.workspace, account, quote, approved_amount=total)
                self.assertEqual(self.workspace.payment_history(account.id), [])
        foreign = save_checkout(self.workspace, self.workspace.account(account.id), total='22', renewal='90', currency='USD')
        self.assertEqual((foreign.price_scope, foreign.purchase_price, foreign.currency), ('CHECKOUT_FINAL', 22000, 'USD'))
        with self.assertRaisesRegex(WorkflowError, 'ngoại tệ'):
            begin_live_payment(self.workspace, account, foreign)
        stale = save_checkout(self.workspace, self.workspace.account(account.id))
        with self.workspace.db.write() as session:
            session.get(InspectionRecord, stale.id).checked_at = utc_now() - timedelta(minutes=6)
        with self.assertRaisesRegex(WorkflowError, 'đã cũ'):
            begin_live_payment(self.workspace, account, stale)
        with self.assertRaisesRegex(WorkflowError, 'CHECKOUT_FINAL'):
            begin_live_payment(self.workspace, account, stale, checkout_inspection_id=None)
        queued = self.workspace.enqueue(account.id)
        with self.assertRaisesRegex(WorkflowError, 'CHECKOUT_FINAL'):
            self.workspace.begin_payment(queued, True, True, 22000, account.offer_revision)
        self.assertEqual(self.workspace.dashboard(False)['held'], 0)
        current = save_checkout(self.workspace, self.workspace.account(account.id))
        store = TaskStore(self.workspace)
        attempt, _, _ = store.prepare([account.id], 'CHECK_CHECKOUT')[0]
        store.finished(attempt, account.id, 'fixture', 'FAILED', 'Local fixture timeout')
        with self.assertRaisesRegex(WorkflowError, 'không còn là kết quả kiểm tra mới nhất'):
            begin_live_payment(self.workspace, account, current, queued_id=queued)
        current = save_checkout(self.workspace, self.workspace.account(account.id))
        with self.workspace.db.write() as session:
            session.get(Account, account.id).offer_expires_on = local_day() - timedelta(days=1)
        with self.assertRaisesRegex(WorkflowError, 'Ưu đãi đã hết hạn'):
            begin_live_payment(self.workspace, account, current, queued_id=queued)
        with self.workspace.db.write() as session:
            session.get(Account, account.id).offer_expires_on = None
        with self.assertRaisesRegex(WorkflowError, 'Cần xác nhận'):
            begin_live_payment(self.workspace, account, current, queued_id=queued, confirmed=False)
        payment = begin_live_payment(self.workspace, account, current, queued_id=queued)
        self.assertEqual((payment.amount, payment.status, account.renewal_price), (22000, 'PROCESSING', 90000))

    def test_partial_external_pro_read_records_observation_without_financial_transition(self):
        store = TaskStore(self.workspace)
        task_id, _, _ = store.prepare([self.first.id], 'CHECK_OFFER')[0]
        inspection = map_checker_output(self.first, dict(status='OK', authenticated=True, identity='f***t@example.org',
            identity_match_type='MASKED_EMAIL', account_uid='observed-uid', tier='PRO', plan_label='Pro',
            subscription=dict(state='UNKNOWN', renewal_status='UNKNOWN', source='CapCut Web current plan')))
        self.assertEqual(store.finished(task_id, self.first.id, 'test', 'SUCCESS', 'fixture', inspection), 'SUCCESS')
        current = self.workspace.account(self.first.id)
        observed = self.subscriptions.history(self.first.id)[0]
        self.assertEqual(current.state, State.PENDING)
        self.assertFalse(current.capcut_uid)
        self.assertEqual((observed.plan, observed.status, observed.renewal_status, observed.source),
                         ('CapCut Pro', SubscriptionStatus.UNKNOWN, RenewalStatus.UNKNOWN, 'CAPCUT_LIVE'))

    def test_import_requires_confirmation_and_rejects_sensitive_or_ambiguous_data(self):
        receipt = parse_receipt(self.fixture())
        with self.assertRaises(WorkflowError):
            self.payments.import_receipt(self.first.id, receipt)
        for changes in (dict(cvv='123'), dict(otp='123456'), dict(evidence='OTP: 123456'),
                        dict(invoice_id='4111111111111111'), dict(transaction_at='2024-10-01T01:02:03'),
                        dict(amount_minor=True), dict(platform=Platform.GOOGLE), dict(status=['PAID'])):
            with self.subTest(changes=changes), self.assertRaises(WorkflowError):
                parse_receipt(self.fixture(**changes))
        repeated = self.fixture().replace('"status": "PAID"', '"status": "PENDING", "status": "PAID"')
        with self.assertRaises(WorkflowError):
            parse_receipt(repeated)
        self.assertEqual(self.payments.history(self.first.id), [])

    def test_external_receipt_import_is_atomic_and_idempotent_across_threads(self):
        receipt = parse_receipt(self.fixture(platform=Platform.APPLE, provider='App Store', currency='USD', amount_minor=599))
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.payments.import_receipt(self.first.id, receipt, confirmed=True).id,
                                       range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.payments.history(self.first.id)[0].source, ReceiptSource.USER_SUPPLIED)
        with self.assertRaises(WorkflowError):
            self.payments.import_receipt(self.second.id, replace(receipt, account_email=self.second.email), confirmed=True)
        self.assertEqual(self.workspace.account(self.first.id).state, State.PENDING)
        self.assertEqual(self.workspace.dashboard(False)['spent'], 0)
        self.assertEqual(len(self.payments.history(self.first.id)), 1)

    def test_held_payment_requires_matching_paid_receipt_and_preserves_refund_history(self):
        payment = self.reserve()
        self.assertEqual(self.workspace.recover(), 1)
        pending = parse_receipt(self.fixture(status='PENDING'))
        for changes in (dict(amount_minor=23000), dict(currency='USD'), dict(plan='CapCut Ultra'),
                        dict(transaction_at=payment.started_at - timedelta(days=1))):
            with self.subTest(changes=changes), self.assertRaises(WorkflowError):
                self.payments.import_receipt(self.first.id, replace(pending, **changes), confirmed=True, payment_id=payment.id)
        self.payments.import_receipt(self.first.id, pending, confirmed=True, payment_id=payment.id)
        self.assertEqual(self.workspace.dashboard(False)['held'], 22000)
        with self.assertRaises(WorkflowError):
            self.payments.import_receipt(self.first.id, replace(pending, transaction_id='different', invoice_id='different'),
                                         confirmed=True, payment_id=payment.id)
        paid = replace(pending, status='PAID')
        self.payments.import_receipt(self.first.id, paid, confirmed=True)
        self.assertEqual(self.workspace.dashboard(False)['held'], 22000)
        for _ in range(2):
            self.payments.import_receipt(self.first.id, paid, confirmed=True, payment_id=payment.id)
        refunded = replace(paid, status='REFUNDED', evidence='Hoàn toàn bộ theo hóa đơn gốc')
        self.payments.import_receipt(self.first.id, refunded, confirmed=True)
        self.assertEqual(self.workspace.account(self.first.id).state, State.PAID)
        self.assertEqual(self.workspace.dashboard(False)['spent'], 22000)
        self.assertEqual([record.status for record in self.payments.history(self.first.id)], ['REFUNDED', 'PAID', 'PENDING'])
        self.assertEqual(sum(r.outcome == 'PAID' for r in self.workspace.payment_reviews(self.first.id)), 1)

    def test_store_observations_track_existing_subscriptions_without_purchase(self):
        today = local_day()
        base = SubscriptionSnapshot(self.first.email, Platform.APPLE, 'CapCut Pro', SubscriptionStatus.ACTIVE,
                                    RenewalStatus.ON, CancellationStatus.REQUESTED, 'Đã gửi yêu cầu trên App Store', utc_now())
        self.subscriptions.observe_platform(self.first.id, base, confirmed=True)
        scheduled = replace(base, renewal_status=RenewalStatus.OFF, cancellation=CancellationStatus.SCHEDULED,
                            cancellation_timing=CancellationTiming.PERIOD_END, cancellation_on=today + timedelta(days=15),
                            evidence='App Store hiển thị gói còn hiệu lực tới hết kỳ', observed_at=utc_now())
        with self.assertRaises(WorkflowError):
            self.subscriptions.observe_platform(self.first.id, scheduled, confirmed=True)
        self.subscriptions.observe_platform(self.first.id, replace(scheduled, expires_on=scheduled.cancellation_on), confirmed=True)
        ended = replace(base, platform=Platform.GOOGLE, status=SubscriptionStatus.ENDED, renewal_status=RenewalStatus.OFF,
                        cancellation=CancellationStatus.EFFECTIVE, cancellation_timing=CancellationTiming.IMMEDIATE,
                        cancellation_on=today, refunded=True, evidence='Google Play xác nhận chấm dứt ngay và hoàn tiền',
                        observed_at=utc_now())
        self.subscriptions.observe_platform(self.first.id, ended, confirmed=True)
        observations = self.subscriptions.history(self.first.id)
        self.assertEqual([row.cancellation for row in observations], ['EFFECTIVE', 'SCHEDULED', 'REQUESTED'])
        self.assertIsNone(observations[0].expires_on)
        self.assertTrue(observations[0].refunded)
        self.assertIsNone(observations[-1].renewal_on)
        self.assertEqual(self.workspace.payment_history(self.first.id), [])

    def test_verified_cancellation_must_match_linked_subscription_and_can_reopen_on_renewal(self):
        payment = self.reserve()
        self.payments.import_receipt(self.first.id, parse_receipt(self.fixture()), confirmed=True, payment_id=payment.id)
        today = local_day()
        expiry = today + timedelta(days=7)
        base = SubscriptionSnapshot(self.first.email, Platform.WEB, 'CapCut Pro', SubscriptionStatus.ACTIVE, RenewalStatus.OFF,
                                   CancellationStatus.SCHEDULED, 'Quản lý gói hiển thị lịch hủy', utc_now(),
                                   'different_subscription', today, expiry, cancellation_on=expiry,
                                   cancellation_timing=CancellationTiming.PERIOD_END)
        self.subscriptions.observe_platform(self.first.id, base, confirmed=True)
        self.assertEqual(self.workspace.account(self.first.id).state, State.PAID)
        matching = replace(base, subscription_id='subscription_fixture', observed_at=utc_now())
        self.subscriptions.observe_platform(self.first.id, matching, confirmed=True)
        self.assertEqual(self.workspace.account(self.first.id).state, State.CANCEL_VERIFIED)
        self.assertFalse(self.workspace.queue_block(False))
        self.subscriptions.observe_platform(self.first.id, replace(matching, renewal_status=RenewalStatus.ON,
            cancellation=CancellationStatus.NONE, cancellation_on=None, cancellation_timing=CancellationTiming.UNKNOWN,
            evidence='Nền tảng hiển thị đã bật gia hạn', observed_at=utc_now()), confirmed=True)
        self.assertEqual(self.workspace.account(self.first.id).state, State.CANCEL_UNKNOWN)
        self.assertTrue(self.workspace.queue_block(False))

    def test_v11_backup_without_billing_tables_cannot_erase_new_live_receipts(self):
        legacy = backup(self.workspace.db.path, self.root / 'v11-before-billing.sqlite3')
        with connection(legacy) as db, db:
            db.execute('DROP TABLE billing_receipts')
            db.execute('DROP TABLE billing_subscription_observations')
            db.execute('ALTER TABLE accounts DROP COLUMN auth_method')
            db.execute('PRAGMA user_version=11')
        restore(self.workspace.db, legacy)
        self.payments.import_receipt(self.first.id, parse_receipt(self.fixture()), confirmed=True)
        with self.assertRaises(WorkflowError):
            restore(self.workspace.db, legacy)
        with connection(legacy, True) as source, connection(self.workspace.db.path, True) as active:
            self.assertEqual(source.execute('PRAGMA user_version').fetchone(), (11,))
            self.assertEqual(active.execute('PRAGMA user_version').fetchone(), (SCHEMA_VERSION,))
            self.assertEqual(active.execute('SELECT count(*) FROM billing_receipts').fetchone(), (1,))

    def test_v12_backups_create_missing_billing_tables_and_preserve_auth_and_hold(self):
        self.workspace.set_auth_method(self.first.id, 'EMAIL_PASSWORD')
        payment = self.reserve()
        self.workspace.emergency(True)
        source = backup(self.workspace.db.path, self.root / 'auth-v12.sqlite3')
        with connection(source) as db, db:
            db.execute('DROP TABLE billing_receipts')
            db.execute('DROP TABLE billing_subscription_observations')
        restore(self.workspace.db, source)
        self.assertEqual(self.workspace.account(self.first.id).auth_method, 'EMAIL_PASSWORD')
        self.assertEqual(self.workspace.account(self.first.id).profile_key, self.first.profile_key)
        self.assertEqual(self.workspace.payment_history(self.first.id)[0].id, payment.id)
        self.assertEqual(self.workspace.dashboard(False)['held'], 22000)
        self.assertTrue(self.workspace.settings().emergency)
        self.assertEqual(self.payments.history(self.first.id), [])
        self.assertEqual(self.subscriptions.history(self.first.id), [])

    def test_existing_receipt_tables_get_source_without_discarding_evidence(self):
        from app.database import Database

        receipt = parse_receipt(self.fixture())
        record = self.payments.import_receipt(self.first.id, receipt, confirmed=True)
        source = backup(self.workspace.db.path, self.root / 'billing-v11.sqlite3')
        with connection(source) as db, db:
            db.execute('ALTER TABLE billing_receipts DROP COLUMN source')
            db.execute('ALTER TABLE accounts DROP COLUMN auth_method')
            db.execute('PRAGMA user_version=11')
        migrated = Database(source)
        self.addCleanup(migrated.engine.dispose)
        history = PaymentReconciliation(Workspace(migrated, False))
        preserved, = history.history(self.first.id)
        self.assertEqual((preserved.id, preserved.evidence, preserved.source),
                         (record.id, receipt.evidence, ReceiptSource.LEGACY_UNKNOWN))
        verified_backup = backup(migrated.path, self.root / 'migrated.sqlite3')
        history.import_receipt(self.first.id, receipt, confirmed=True)
        with self.assertRaises(WorkflowError):
            restore(migrated, verified_backup)

    def test_restore_keeps_security_guards_and_auth_preference(self):
        from app.models import Account

        older = backup(self.workspace.db.path, self.root / 'before-security.sqlite3')
        self.workspace.emergency(True)
        with self.assertRaisesRegex(WorkflowError, 'dừng khẩn cấp'):
            restore(self.workspace.db, older)
        self.workspace.emergency(False)
        self.workspace.set_auth_method(self.first.id, 'EMAIL_PASSWORD')
        with self.assertRaisesRegex(WorkflowError, 'phương thức xác thực'):
            restore(self.workspace.db, older)
        with self.workspace.db.write() as session:
            account = session.get(Account, self.second.id)
            account.capcut_uid = 'restricted_fixture'
        before_restriction = backup(self.workspace.db.path, self.root / 'before-restriction.sqlite3')
        self.workspace.record_checkout_restriction(self.second.id, 'restricted_fixture', 'Verified fixture restriction')
        with self.assertRaisesRegex(WorkflowError, 'hạn chế checkout'):
            restore(self.workspace.db, before_restriction)
