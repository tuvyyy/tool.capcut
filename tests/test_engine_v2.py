from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from sqlalchemy.exc import OperationalError

from app.core.state_machine import WorkflowError
from app.core.task_manager import TaskManager
from app.database import Database
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from qt_fixture import QtTestCase


def wait_for(predicate, timeout=8):
    end = monotonic() + timeout
    while monotonic() < end:
        if predicate():
            return True
        sleep(0.015)
    return predicate()


class EngineTests(QtTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Database(Path(temp.name) / 'test.sqlite3')
        self.addCleanup(db.engine.dispose)
        self.workspace = Workspace(db, False)
        self.workspace.add_accounts([(f'user{index}@example.org', '') for index in range(6)])
        self.ids = [acct.id for acct in self.workspace.accounts(False)]
        self.manager = TaskManager()
        self.addCleanup(self.cleanup)
        self.store = TaskStore(self.workspace)

    def cleanup(self):
        self.manager.stop()
        wait_for(lambda: not self.manager.busy)

    def test_one_worker_pause_resume_and_durable_status(self):
        gate, started = Event(), Event()

        def perform(_service, account, _kind, token):
            if account == self.ids[0]:
                started.set()
                gate.wait(3)
            token.checkpoint()
            return 'SUCCESS', 'OK'

        with patch.object(self.manager, 'perform', side_effect=perform):
            self.manager.start(self.workspace, self.ids[:3], 'CHECK_ACCOUNT', 1, 4)
            self.assertTrue(started.wait(2))
            self.manager.pause()
            gate.set()
            self.assertTrue(wait_for(lambda: self.store.history(self.ids[1])[0].status == 'PAUSED'))
            self.assertEqual(self.manager.snapshot()[0], 'PAUSED')
            self.manager.resume()
            self.assertTrue(wait_for(lambda: not self.manager.busy))
        self.assertEqual(self.manager.snapshot()[2], {'SUCCESS': 3})
        self.assertEqual(self.store.history(self.ids[0])[0].worker_id, 'W01')

    def test_parallel_workers_stop_cooperatively_and_payment_is_not_a_worker_action(self):
        started = Event()

        def perform(_service, _account, _kind, token):
            started.set()
            token.stopped.wait(3)
            token.checkpoint()
            return 'SUCCESS', 'OK'

        with patch.object(self.manager, 'perform', side_effect=perform):
            self.manager.start(self.workspace, self.ids, 'CHECK_ACCOUNT', 2, 4)
            self.assertTrue(started.wait(2))
            self.assertTrue(wait_for(lambda: self.manager.snapshot()[2]['RUNNING'] == 2))
            self.manager.stop()
            self.assertTrue(wait_for(lambda: not self.manager.busy))
        self.assertEqual(self.manager.snapshot()[2], {'CANCELLED': 6})
        with self.assertRaises(WorkflowError):
            self.manager.start(self.workspace, self.ids, 'PAYMENT', 1, 5)
        self.workspace.emergency(True)
        with self.assertRaisesRegex(WorkflowError, 'khẩn cấp'):
            self.manager.start(self.workspace, self.ids, 'CHECK_ACCOUNT', 1, 5)

    def test_timeout_retry_and_failure_persist(self):
        def perform(_service, account, _kind, token):
            if account == self.ids[0]:
                sleep(1.15)
                token.checkpoint()
            if account == self.ids[1]:
                if self.store.history(account)[0].attempts == 1:
                    raise OperationalError(None, None, RuntimeError())
                return 'SUCCESS', 'Recovered'
            raise WorkflowError('Lỗi kiểm tra dữ liệu.')

        with patch.object(self.manager, 'perform', side_effect=perform):
            self.manager.start(self.workspace, self.ids[:3], 'CHECK_ACCOUNT', 3, 1)
            self.assertTrue(wait_for(lambda: not self.manager.busy))
        self.assertIn('vượt thời gian', self.store.history(self.ids[0])[0].detail)
        self.assertEqual(self.store.history(self.ids[1])[0].attempts, 2)
        self.assertEqual(self.manager.snapshot()[2], {'FAILED': 2, 'SUCCESS': 1})

    def test_recover_queue_and_live_offer_reports_missing_integration(self):
        records = self.store.prepare(self.ids, 'CHECK_OFFER')
        self.store.started(records[0][0], 'W01', 1)
        self.store.set_waiting([records[1][0]], 'PAUSED')
        self.assertEqual(self.store.recover(), (1, 5))
        self.assertEqual(self.store.history(self.ids[0])[0].status, 'UNKNOWN')
        self.assertTrue(self.manager.start(self.workspace, [], '', 3, 4, recover=True))
        self.assertTrue(wait_for(lambda: not self.manager.busy))
        self.assertEqual(self.manager.snapshot()[2], {'PROVIDER_UNAVAILABLE': 5})
        self.assertEqual(self.store.history(self.ids[0])[0].status, 'UNKNOWN')
