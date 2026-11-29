import subprocess
import sys
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QLockFile

from app.core.budget_manager import BUDGET_LOCK, local_day
from app.core.state_machine import OfferState, Platform, State, WorkflowError
from app.database.storage import V3_COLUMNS, backup, connection, open_scopes, restore
from app.models import Account, utc_now
from app.providers.base_provider import Offer
from app.providers.mock_provider import MockPaymentProvider
from app.services.workspace import Workspace
from app.ui.account_table import build_rows
from app.ui.workflow import next_step
from live_checkout_fixture import begin_live_payment, prepare_live_payment, save_checkout


class V3WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        database, sim = open_scopes(self.root)
        self.addCleanup(database.engine.dispose)
        self.addCleanup(sim.engine.dispose)
        self.live, self.sim = Workspace(database, False), Workspace(sim, True)
        self.today = local_day()
        self.offer = Offer(OfferState.OFFER_AVAILABLE, 'CapCut Pro', Platform.WEB, 90, 20, 90,
                           self.today + timedelta(days=7), 'Nguồn kiểm thử')

    def add(self, workspace, who):
        mailbox = f'{who}@' + ('demo.example' if workspace.demo else 'example.org')
        workspace.add_accounts([(mailbox, '')], workspace.demo)
        return next(a for a in workspace.accounts(workspace.demo) if a.email == mailbox).id

    def enable_budget(self, workspace):
        workspace.save_settings(200, 150, 100, 10, 2, 7, 'Light')

    def test_zero_budget_blocks_live_even_for_zero_price(self):
        account, _ = prepare_live_payment(self.live, self.add(self.live, 'zero'))
        self.live.save_advanced(2, 7, 'Light')
        purchase = self.live.enqueue(account.id)
        zero = save_checkout(self.live, self.live.account(account.id), total='0 VND')
        with self.assertRaisesRegex(WorkflowError, 'Chỉ chấp nhận đúng 22.000 VND'):
            begin_live_payment(self.live, account, zero, queued_id=purchase, approved_amount=0)
        quote = save_checkout(self.live, self.live.account(account.id))
        with self.assertRaisesRegex(WorkflowError, 'chưa thiết lập ngân sách'):
            begin_live_payment(self.live, account, quote, queued_id=purchase)
        data = self.live.dashboard(False)
        self.assertEqual((data['budget_lock'], data['held'], data['pending']), (BUDGET_LOCK, 0, 1))
        item = build_rows(self.live.accounts(False), self.live.latest_payments(False),
                          self.live.latest_tasks(), self.live.latest_inspections())[0]
        self.assertEqual(next_step(item, 1, data).disabled, BUDGET_LOCK)

    def test_checkout_snapshot_rejects_renewal_change_with_same_intro_price(self):
        self.enable_budget(self.live)
        old, _ = prepare_live_payment(self.live, self.add(self.live, 'quote'))
        account, quote = prepare_live_payment(self.live, old.id, renewal=95000)
        queued = self.live.enqueue(account.id)
        with self.assertRaisesRegex(WorkflowError, 'điều khoản đã thay đổi'):
            begin_live_payment(self.live, account, quote, queued_id=queued, approved_revision=old.offer_revision)
        self.assertEqual(self.live.dashboard(False)['held'], 0)

    def test_new_renewal_date_and_later_reactivation_relock_payment(self):
        self.enable_budget(self.sim)
        account = self.add(self.sim, 'renew')
        other = self.add(self.sim, 'later')
        for identifier in (account, other):
            self.sim.apply_offer(identifier, self.offer)
        self.sim.mock_payment(self.sim.enqueue(account), True, MockPaymentProvider())
        expiry = self.today + timedelta(days=15)
        self.sim.subscription(account, State.PRO_VERIFIED, activated=self.today, expires=expiry)
        self.sim.subscription(account, State.CANCEL_PENDING)
        with self.assertRaises(WorkflowError):
            self.sim.subscription(account, State.CANCEL_VERIFIED, 'OTP: 123456')
        self.sim.subscription(account, State.CANCEL_VERIFIED, 'Màn hình hiển thị tự gia hạn đã tắt')
        self.sim.subscription(account, State.COMPLETED)
        self.assertEqual(self.sim.dashboard(True)['renewal_blocks'], 0)
        self.sim.review_renewal(account, 'ON', self.today + timedelta(days=2), 'Đã đối chiếu mục gia hạn')
        changed = self.sim.account(account)
        self.assertEqual((changed.state, changed.renewal_status, changed.expires_on), (State.CANCEL_PENDING, 'ON', expiry))
        self.sim.review_renewal(account, 'ON', self.today + timedelta(days=5), 'Ngày mới trên trang quản lý')
        self.assertEqual(self.sim.account(account).renewal_on, self.today + timedelta(days=5))
        self.assertEqual([review.status for review in self.sim.renewal_history(account)], ['ON', 'ON', 'OFF', 'REQUESTED'])
        self.assertEqual(self.sim.dashboard(True)['risk'], 90)
        queued = self.sim.enqueue(other)
        with self.assertRaisesRegex(WorkflowError, 'xác minh tắt gia hạn'):
            self.sim.mock_payment(queued, True, MockPaymentProvider())
        self.sim.review_renewal(account, 'UNKNOWN')
        self.assertIsNone(self.sim.account(account).renewal_on)
        self.assertEqual(self.sim.dashboard(True)['renewal_blocks'], 1)

    def test_v2_backup_restores_via_staging_without_altering_original(self):
        identifier = self.add(self.sim, 'legacy')
        self.enable_budget(self.sim)
        self.sim.apply_offer(identifier, self.offer)
        self.sim.mock_payment(self.sim.enqueue(identifier), True, MockPaymentProvider())
        self.sim.subscription(identifier, State.PRO_VERIFIED, activated=self.today, expires=self.today + timedelta(days=8))
        # Legacy v2 kept cancellation evidence on the account, before renewal_reviews existed.
        with self.sim.db.write() as session:
            account = session.get(Account, identifier)
            account.state, account.cancel_evidence = State.CANCEL_VERIFIED, 'Bằng chứng cũ đã che'
            account.cancel_verified_at = account.renewal_checked_at = utc_now()
            account.renewal_status = 'OFF'
        snapshot = backup(self.sim.db.path, self.root / 'v2-copy.sqlite3')
        with connection(snapshot) as db, db:
            db.execute('DROP TABLE renewal_reviews')
            for column in V3_COLUMNS:
                db.execute(f'ALTER TABLE accounts DROP COLUMN {column}')
            db.execute('PRAGMA user_version=2')
        self.add(self.sim, 'newer')
        safety = restore(self.sim.db, snapshot)
        restored = self.sim.account(identifier)
        self.assertEqual((restored.renewal_status, restored.cancel_evidence), ('OFF', 'Bằng chứng cũ đã che'))
        self.assertTrue(safety.exists())
        self.assertEqual(len(self.sim.accounts(True)), 1)
        with connection(snapshot, True) as old:
            self.assertEqual(old.execute('PRAGMA user_version').fetchone()[0], 2)

    def test_second_instance_returns_locked_without_opening_data(self):
        lock = QLockFile(str(self.root / 'AccRe.lock'))
        lock.setStaleLockTime(0)
        self.assertTrue(lock.tryLock(0))
        try:
            result = subprocess.run([sys.executable, '-c',
                'from main import run; from pathlib import Path; import sys; raise SystemExit(run(Path(sys.argv[1]), smoke=True))',
                str(self.root)], timeout=15, capture_output=True)
            self.assertEqual(result.returncode, 1, result.stderr.decode(errors='ignore'))
        finally:
            lock.unlock()

    def test_existing_pro_with_no_receipt_does_not_show_payment_complete(self):
        account = self.add(self.live, 'legacy-pro')
        self.live.apply_offer(account, replace(self.offer, state=OfferState.ALREADY_PRO))
        item = build_rows(self.live.accounts(False), {}, {})[0]
        step = next_step(item, 1, self.live.dashboard(False))
        self.assertEqual((step.index, step.action, step.unconfirmed), (4, 'subscription_step', (3,)))
