import unittest
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from app.core.budget_manager import local_day
from app.core.state_machine import OfferState, Platform, State, WorkflowError
from app.database import Database
from app.providers.base_provider import Offer, PaymentResult
from app.providers.mock_provider import MockPaymentProvider
from app.services.workspace import Workspace
from live_checkout_fixture import begin_live_payment, prepare_live_payment


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'test.sqlite3'
        database = Database(self.path)
        self.addCleanup(database.engine.dispose)
        self.workspace = Workspace(database)
        self.limits()
        self.today = local_day()
        self.offer = Offer(OfferState.OFFER_AVAILABLE, 'CapCut Pro', Platform.WEB, 100, 20, 100,
                           self.today + timedelta(days=1), 'Giá mô phỏng từ trang đăng ký')

    def limits(self, daily=100, session=100, account=100, count=5):
        self.workspace.save_settings(daily, session, account, count, 4, 7, 'Light')

    def prepare(self, name='a', *, demo=True):
        domain = 'demo.example' if demo else 'example.org'
        email = f'{name}@{domain}'
        self.assertEqual(self.workspace.add_accounts([(email, '')], demo), (1, 0, 0))
        account = next(a for a in self.workspace.accounts(demo) if a.email == email)
        self.workspace.apply_offer(account.id, self.offer)
        return account.id

    def run_mock(self, payment_id, outcome='PAID'):
        self.workspace.mock_payment(payment_id, True, MockPaymentProvider(outcome))

    def state(self, account_id):
        return next(a.state for a in self.workspace.accounts(True) if a.id == account_id)

    def verify_pro(self, identifier):
        self.workspace.subscription(identifier, State.PRO_VERIFIED, activated=self.today,
                                    expires=self.today + timedelta(days=7))

    def cancel(self, identifier):
        self.verify_pro(identifier)
        self.workspace.subscription(identifier, State.CANCEL_PENDING)
        self.workspace.subscription(identifier, State.CANCEL_VERIFIED, evidence='Gói hiển thị hết hạn ngày đã ghi nhận')

    def test_duplicate_queue_and_charge(self):
        account = self.prepare()
        payment = self.workspace.enqueue(account)
        with self.assertRaises(WorkflowError):
            self.workspace.enqueue(account)
        self.run_mock(payment)
        self.cancel(account)
        self.workspace.subscription(account, State.COMPLETED)
        with self.assertRaises(WorkflowError):
            self.workspace.enqueue(account)
        with self.assertRaises(WorkflowError):
            self.run_mock(payment)
        self.assertEqual(len(self.workspace.payments(True)), 1)

    def test_concurrent_starts_hold_only_one_payment(self):
        payments = [self.workspace.enqueue(self.prepare(name)) for name in ['a', 'b']]
        barrier = Barrier(2)

        def start(identifier):
            barrier.wait(timeout=3)
            try:
                self.workspace.begin_payment(identifier, True, False)
                return True
            except WorkflowError:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(start, payments)), [False, True])
        self.assertCountEqual([p.status for p, _ in self.workspace.payments(True)], ['PROCESSING', 'QUEUED'])

    def test_price_change_requires_fresh_queue_entry(self):
        account = self.prepare()
        payment = self.workspace.enqueue(account)
        self.workspace.apply_offer(account, replace(self.offer, price=35))
        with self.assertRaisesRegex(WorkflowError, 'đã thay đổi'):
            self.run_mock(payment)
        self.workspace.remove_queued(payment)
        fresh_payment = self.workspace.enqueue(account)
        self.run_mock(fresh_payment)
        self.assertEqual(self.workspace.payments(True)[0][0].actual_amount, 35)

    def test_offer_expired_or_account_inactive(self):
        account = self.prepare()
        payment = self.workspace.enqueue(account)
        self.workspace.apply_offer(account, replace(self.offer, expires_on=self.today - timedelta(days=1)))
        with self.assertRaisesRegex(WorkflowError, 'hết hạn'):
            self.run_mock(payment)
        self.workspace.apply_offer(account, self.offer)
        self.workspace.update_accounts([account], 'INACTIVE')
        with self.assertRaisesRegex(WorkflowError, 'chưa sẵn sàng'):
            self.run_mock(payment)

    def test_all_budget_limits_and_manual_confirmation(self):
        payment = self.workspace.enqueue(self.prepare())
        checks = [({'account': 19}, 'giới hạn'), ({'daily': 19}, 'ngân sách ngày'),
                  ({'session': 19}, 'ngân sách phiên'), ({'count': 0}, 'số giao dịch')]
        for config, error in checks:
            with self.subTest(config=config):
                self.limits(**config)
                with self.assertRaisesRegex(WorkflowError, error):
                    self.run_mock(payment)
        self.limits(daily=20, session=20, account=20, count=1)
        with self.assertRaisesRegex(WorkflowError, 'xác nhận'):
            self.workspace.begin_payment(payment, False, False)
        self.run_mock(payment)
        self.assertEqual(self.workspace.dashboard(True)['remaining'], 0)

    def test_daily_and_session_aggregate_spending(self):
        account = self.prepare()
        self.run_mock(self.workspace.enqueue(account))
        self.cancel(account)
        queued = self.workspace.enqueue(self.prepare('next'))
        for settings, expected in [({'daily': 39}, 'ngân sách ngày'), ({'session': 39}, 'ngân sách phiên')]:
            self.limits(**settings)
            with self.assertRaisesRegex(WorkflowError, expected):
                self.run_mock(queued)

    def test_failed_payment_requires_explicit_retry_and_counts_attempt(self):
        account = self.prepare()
        first = self.workspace.enqueue(account)
        self.run_mock(first, 'FAILED')
        self.assertEqual(self.state(account), State.PAYMENT_FAILED)
        with self.assertRaises(WorkflowError):
            self.run_mock(first)
        new_payment = self.workspace.enqueue(account)
        self.limits(count=1)
        with self.assertRaisesRegex(WorkflowError, 'số giao dịch'):
            self.run_mock(new_payment)
        self.limits(count=2)
        self.run_mock(new_payment)
        self.assertEqual(self.state(account), State.PAID)

    def test_network_failure_blocks_replay_and_other_payments(self):
        class Offline:
            def pay(self, *_):
                raise ConnectionError

        account = self.prepare()
        payment = self.workspace.enqueue(account)
        other = self.workspace.enqueue(self.prepare('b'))
        self.workspace.mock_payment(payment, True, Offline())
        self.assertEqual(self.state(account), State.PAYMENT_UNKNOWN)
        self.assertEqual(self.workspace.dashboard(True)['remaining'], 80)
        with self.assertRaisesRegex(WorkflowError, 'đối soát'):
            self.run_mock(other)
        with self.assertRaises(WorkflowError):
            self.workspace.enqueue(account)
        self.workspace.resolve_payment(payment, PaymentResult('REVIEW', 'Cần kiểm tra biên nhận'))
        self.assertEqual(self.state(account), State.MANUAL_REVIEW)
        self.workspace.resolve_payment(payment, PaymentResult('FAILED', 'Đã đối chiếu, không có giao dịch'))
        self.assertEqual(self.workspace.dashboard(True)['remaining'], 100)
        self.run_mock(other)

    def test_paid_not_pro_and_cancellation_failures_block_queue(self):
        account = self.prepare()
        self.run_mock(self.workspace.enqueue(account))
        other = self.workspace.enqueue(self.prepare('b'))
        self.workspace.subscription(account, State.PRO_NOT_VERIFIED)
        with self.assertRaisesRegex(WorkflowError, 'xác minh tắt gia hạn'):
            self.run_mock(other)
        with self.assertRaises(WorkflowError):
            self.workspace.subscription(account, State.COMPLETED)
        self.verify_pro(account)
        self.workspace.subscription(account, State.CANCEL_PENDING)
        self.workspace.subscription(account, State.CANCEL_FAILED)
        self.workspace.subscription(account, State.CANCEL_PENDING)
        self.workspace.subscription(account, State.CANCEL_UNKNOWN)
        with self.assertRaisesRegex(WorkflowError, 'xác minh tắt gia hạn'):
            self.run_mock(other)
        self.workspace.subscription(account, State.CANCEL_PENDING)
        with self.assertRaisesRegex(WorkflowError, 'bằng chứng'):
            self.workspace.subscription(account, State.CANCEL_VERIFIED)
        self.workspace.subscription(account, State.CANCEL_VERIFIED, 'Màn hình hiển thị đã tắt gia hạn')
        self.workspace.subscription(account, State.COMPLETED)
        saved = self.workspace.accounts(True)[0]
        self.assertTrue(saved.cancel_evidence and saved.cancel_verified_at and saved.expires_on)
        self.assertEqual(self.workspace.dashboard(True)['expiring'], 1)
        self.run_mock(other)

    def test_restart_recovers_processing_and_retains_other_queued_payments(self):
        payment = self.workspace.enqueue(self.prepare())
        queued = self.workspace.enqueue(self.prepare('queued'))
        self.workspace.begin_payment(payment, True, False)
        self.workspace.emergency(True)
        self.workspace.db.engine.dispose()
        new_db = Database(self.path)
        self.addCleanup(new_db.engine.dispose)
        reopened = Workspace(new_db)
        self.assertEqual(reopened.recover(), 1)
        self.assertEqual(reopened.recover(), 0)
        self.assertTrue(reopened.settings().emergency)
        self.assertEqual({p.id: p.status for p, _ in reopened.payments(True)}, {payment: 'UNKNOWN', queued: 'QUEUED'})
        reopened.emergency(False)
        with self.assertRaises(WorkflowError):
            reopened.begin_payment(queued, True, False)
        reopened.resolve_payment(payment, PaymentResult('FAILED', 'Đã xác nhận không thanh toán'))
        reopened.mock_payment(queued, True, MockPaymentProvider())

    def test_abrupt_process_exit_preserves_payment_reservation(self):
        payment = self.workspace.enqueue(self.prepare())
        program = '''
import os, sys
from pathlib import Path
from app.database import Database
from app.services.workspace import Workspace
workspace = Workspace(Database(Path(sys.argv[1])))
workspace.begin_payment(int(sys.argv[2]), True, False)
os._exit(23)
'''
        stopped = subprocess.run([sys.executable, '-c', program, str(self.path), str(payment)], timeout=12)
        self.assertEqual(stopped.returncode, 23)
        reopened = Workspace(self.workspace.db)
        self.assertEqual(reopened.recover(), 1)
        self.assertEqual(reopened.payments(True)[0][0].status, 'UNKNOWN')
        self.assertEqual(reopened.dashboard(True)['remaining'], 80)

    def test_demo_neither_charges_nor_blocks_manual_scope(self):
        self.limits(daily=100000, session=100000, account=100000)
        demo = self.workspace.enqueue(self.prepare())
        account, quote = prepare_live_payment(self.workspace, self.prepare('manual', demo=False))
        real = self.workspace.enqueue(account.id)
        with self.assertRaises(WorkflowError):
            self.workspace.begin_payment(demo, True, True)
        with self.assertRaises(WorkflowError):
            self.run_mock(real)
        self.run_mock(demo)
        begin_live_payment(self.workspace, account, quote, queued_id=real)
        self.workspace.resolve_payment(real, PaymentResult('PAID', 'Đối soát mã giao dịch đã che', 22001))
        self.assertEqual(self.workspace.dashboard(False)['spent'], 22001)
        self.assertEqual(self.workspace.dashboard(True)['spent'], 20)

    def test_existing_pro_can_track_expiry_without_a_new_payment(self):
        account = self.prepare()
        self.workspace.apply_offer(account, replace(self.offer, state=OfferState.ALREADY_PRO))
        with self.assertRaises(WorkflowError):
            self.workspace.enqueue(account)
        self.cancel(account)
        with self.assertRaisesRegex(WorkflowError, 'đã đối soát'):
            self.workspace.subscription(account, State.COMPLETED)
        self.assertEqual(self.workspace.dashboard(True)['expiring'], 1)
        self.assertEqual(self.workspace.payments(True), [])

    def test_two_workers_cannot_reconcile_the_same_receipt(self):
        identifier = self.workspace.enqueue(self.prepare())
        self.workspace.begin_payment(identifier, True, False)
        barrier = Barrier(2)

        def reconcile(_):
            barrier.wait(timeout=3)
            try:
                self.workspace.resolve_payment(identifier, PaymentResult('PAID', 'Biên nhận đã che', 20))
                return True
            except WorkflowError:
                return False

        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(sorted(workers.map(reconcile, range(2))), [False, True])
        self.assertEqual(self.workspace.dashboard(True)['spent'], 20)

    def test_pro_without_expiry_cannot_advance(self):
        account = self.prepare()
        self.run_mock(self.workspace.enqueue(account))
        with self.assertRaisesRegex(WorkflowError, 'hết hạn'):
            self.workspace.subscription(account, State.PRO_VERIFIED, activated=self.today)
        self.assertEqual(self.state(account), State.PAID)


if __name__ == '__main__':
    unittest.main()
