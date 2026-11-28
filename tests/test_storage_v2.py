import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.core.state_machine import OfferState, Platform, WorkflowError
from app.database import Database
from app.database.storage import COLUMNS, backup, connection, integrity, open_scopes, restore
from app.providers.base_provider import Offer
from app.services.workspace import Workspace


class StorageTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def scopes(self):
        databases = open_scopes(self.root)
        for database in databases:
            self.addCleanup(database.engine.dispose)
        return Workspace(databases[0], False), Workspace(databases[1], True)

    def test_v1_migration_separates_data_preserves_ids_and_archive(self):
        path = self.root / 'accre.sqlite3'
        legacy = Database(path)
        old = Workspace(legacy)
        old.add_accounts([('real@example.org', 'Old note')])
        old.add_accounts([('sample@demo.example', 'Demo note')], True)
        old.apply_offer(old.accounts(True)[0].id, Offer(OfferState.OFFER_AVAILABLE, 'Pro', Platform.WEB, 90, 20, 90,
                                                       source='Fixture'))
        old.enqueue(old.accounts(True)[0].id)
        old.event('Mô phỏng', 'Legacy saved')
        legacy.engine.dispose()
        with connection(path) as src, src:
            src.execute('DROP TABLE tasks')
            for table, columns in COLUMNS.items():
                for name in columns:
                    src.execute(f'ALTER TABLE {table} DROP COLUMN {name}')
            src.execute('PRAGMA user_version=0')
        live, sim = self.scopes()
        record = live.accounts(False)[0]
        self.assertEqual((record.id, record.notes, record.profile_key), (1, 'Old note', 'account-1'))
        self.assertEqual((sim.accounts(True)[0].id, sim.accounts(True)[0].notes), (2, 'Demo note'))
        self.assertEqual(sim.payments(True)[0][0].amount, 20)
        self.assertEqual(live.accounts(True), [])
        self.assertEqual(live.activities(), [])
        self.assertTrue(list((self.root / 'backups').glob('before-schema-v2-*.sqlite3')))
        self.assertTrue(list((self.root / 'backups').glob('before-scope-split-*.sqlite3')))
        live.save_session(101, 201, 41, 2, 11, 30, 'Visible')
        self.assertEqual(sim.settings().daily_budget, 0)
        with self.assertRaises(WorkflowError):
            live.add_accounts([('no@demo.example', '')], True)
        with connection(live.db.path) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute('UPDATE accounts SET demo=1 WHERE id=1')
        live2, sim2 = self.scopes()
        self.assertEqual((len(live2.accounts(False)), len(sim2.accounts(True))), (1, 1))

    def test_backup_restore_integrity_and_financial_roll_back_guard(self):
        live, sim = self.scopes()
        live.add_accounts([('pay@example.org', '')])
        sim.add_accounts([('first@demo.example', '')], True)
        addition = self.root / 'sim-backup.sqlite3'
        backup(sim.db.path, addition)
        sim.add_accounts([('later@demo.example', '')], True)
        before = restore(sim.db, addition)
        self.assertEqual([a.email for a in sim.accounts(True)], ['first@demo.example'])
        with connection(before, True) as original:
            self.assertEqual(original.execute('SELECT count(*) FROM accounts').fetchone()[0], 2)
            integrity(original)
        with self.assertRaisesRegex(WorkflowError, 'phạm vi'):
            restore(live.db, addition)
        earlier = self.root / 'live-backup.sqlite3'
        backup(live.db.path, earlier)
        live.save_session(100, 100, 100, 1, 10, 15, 'Visible')
        live.save_advanced(10, 7, 'Light')
        account = live.accounts(False)[0]
        live.apply_offer(account.id, Offer(OfferState.OFFER_AVAILABLE, 'Pro', Platform.WEB, 100, 20, 100, source='Fixture'))
        transaction = live.enqueue(account.id)
        live.begin_payment(transaction, True, True)
        with self.assertRaisesRegex(WorkflowError, 'làm lùi'):
            restore(live.db, earlier)
        self.assertEqual(live.payment_history(account.id)[0].status, 'PROCESSING')

    def test_bulk_edit_archive_restore_and_redaction(self):
        live, _ = self.scopes()
        live.add_accounts([('alpha@example.org', ''), ('beta@example.org', '')])
        identifiers = [row.id for row in live.accounts(False)]
        live.update_accounts(identifiers, 'REVIEW', 'Nhắc lại', 'Nhãn A')
        self.assertTrue(all(row.status == 'REVIEW' and row.tags == 'Nhãn A' for row in live.accounts(False)))
        live.archive_accounts(identifiers)
        self.assertEqual(live.accounts(False), [])
        self.assertEqual(len(live.accounts(False, include_archived=True)), 2)
        live.archive_accounts(identifiers, False)
        self.assertEqual(len(live.accounts(False)), 2)
        live.event('Test', 'token=not-for-the-log', account_id=identifiers[0], worker_id='W01', task_id='fixture-1')
        entry = live.activities()[0]
        self.assertEqual(entry.message, '[đã ẩn]')
        self.assertEqual((entry.account_id, entry.worker_id, entry.task_id), (identifiers[0], 'W01', 'fixture-1'))
