"""Isolated onboarding/browser fixtures, distinct from CapCut Live acceptance."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import MagicMock, patch

from playwright.sync_api import sync_playwright

from app.core.task_manager import CancellationToken, TaskManager
from app.database.storage import SCHEMA_VERSION, connection, migrate_schema, open_scopes
from app.providers.capcut_live_provider import CapCutLiveProvider
from app.providers.inspection_provider import VerificationRequired
from app.services.inspection_progress import InspectionProgress
from app.services.profile_lease import ProfileLease
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from tools.background_account_checker import read_capcut_account_ui, empty_steps
from qt_fixture import QtTestCase
from test_engine_v2 import wait_for


class OnboardingTests(QtTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db, demo = open_scopes(self.root)
        self.addCleanup(self.db.engine.dispose)
        self.addCleanup(demo.engine.dispose)
        self.workspace = Workspace(self.db, False)
        self.store = TaskStore(self.workspace)

    def test_v10_migration_keeps_existing_data_and_locks(self):
        path = self.root / 'v10.sqlite3'
        with connection(path) as db, db:
            db.execute('CREATE TABLE accounts(id INTEGER PRIMARY KEY, profile_key TEXT, capcut_uid TEXT, checkout_access_status TEXT)')
            db.execute("INSERT INTO accounts VALUES(3,'profile-existing','uid-existing','RESTRICTED')")
            db.execute('CREATE TABLE tasks(id TEXT PRIMARY KEY, status TEXT)')
            db.execute("INSERT INTO tasks VALUES('original','SUCCESS')")
            db.execute('PRAGMA user_version=10')
        migrate_schema(path)
        migrate_schema(path)
        with connection(path, True) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(db.execute('SELECT * FROM accounts').fetchone(),
                (3, 'profile-existing', 'uid-existing', 'RESTRICTED', 'SESSION_UNKNOWN', 'UNKNOWN', None, 'AUTO'))
            self.assertEqual(db.execute('SELECT * FROM tasks').fetchone(), ('original', 'SUCCESS', '', 0, ''))

    def test_completed_read_survives_cleanup_but_late_read_and_stop_do_not(self):
        token = CancellationToken(Event(), 10)
        token.read_completed()
        token.deadline = token.read_completed_at + .01
        with patch('app.core.task_manager.monotonic', return_value=token.deadline + 2):
            token.check_result()
            with self.assertRaises(TimeoutError):
                token.read_completed()
        token.stopped.set()
        from app.core.task_manager import TaskCancelled
        with self.assertRaises(TaskCancelled):
            token.check_result()

    def test_separate_session_failures_finish_and_keep_phase(self):
        self.workspace.add_accounts([(name + '@example.org', '') for name in ('valid', 'new', 'expired', 'wrong', 'restricted')])
        accounts = self.workspace.accounts(False)
        self.assertEqual(len({a.profile_key for a in accounts}), 5)
        class Inspector:
            def inspect(_self, account, token):
                token.report('SESSION_CHECKED', elapsed_ms=7)
                reasons = dict(new='NEEDS_LOGIN', expired='EXPIRED', wrong='SECURITY', restricted='HTTP_403')
                key = account.email.split('@')[0]
                if key in reasons:
                    token.failure_stage = 'SESSION_CHECKED' if key != 'wrong' else 'IDENTITY_CHECKED'
                    raise VerificationRequired(reasons[key])
                from app.providers.capcut_live_provider import map_checker_output
                return map_checker_output(account, dict(status='PARTIAL', authenticated=True,
                    identity=account.email, identity_match_type='EXACT', tier='FREE'))
        manager = TaskManager(Inspector())
        manager.start(self.workspace, [a.id for a in accounts], 'CHECK_OFFER', 3, 10)
        self.assertTrue(wait_for(lambda: not manager.busy, 12))
        self.assertEqual([self.workspace.account(a.id).session_state for a in accounts],
            ['SESSION_VALID', 'NOT_AUTHENTICATED', 'SESSION_EXPIRED', 'IDENTITY_MISMATCH', 'ACCESS_RESTRICTED'])
        self.assertEqual(manager.snapshot()[2], {'SUCCESS': 1, 'NEEDS_LOGIN': 2, 'VERIFICATION_REQUIRED': 2})
        for account in accounts[1:]:
            task = self.store.history(account.id)[0]
            self.assertNotEqual(task.status, 'RUNNING')
            self.assertIn(task.failure_stage, {'SESSION_CHECKED', 'IDENTITY_CHECKED'})
            self.assertEqual(task.attempts, 1)
        self.assertEqual(self.store.history(accounts[0].id)[0].stage, 'DATA_SAVED')

    def test_save_failure_leaves_no_running_tasks(self):
        self.workspace.add_accounts([('save@example.org', '')])
        identifier = self.workspace.accounts(False)[0].id
        manager = TaskManager()
        with patch.object(TaskStore, 'finished', side_effect=RuntimeError('fixture')):
            manager.start(self.workspace, [identifier], 'CHECK_ACCOUNT', 1, 5)
            self.assertTrue(wait_for(lambda: not manager.busy, 7))
        self.assertEqual(self.store.history(identifier)[0].status, 'UNKNOWN')
        self.assertEqual(self.store.history(identifier)[0].detail, 'WORKER_ABORTED')
        self.assertEqual(manager.snapshot()[2], {'UNKNOWN': 1})

    def test_timeout_keeps_identity_phase_after_cleanup(self):
        self.workspace.add_accounts([('timeout@example.org', '')])
        identifier = self.workspace.accounts(False)[0].id
        class Inspector:
            def inspect(_self, account, token):
                token.report('IDENTITY_CHECKED')
                token.failure_stage = token.stage
                token.report('BROWSER_CLOSED', outcome='OK', elapsed_ms=12)
                raise TimeoutError('fixture timeout')
        manager = TaskManager(Inspector())
        manager.start(self.workspace, [identifier], 'CHECK_OFFER', 1, 5)
        self.assertTrue(wait_for(lambda: not manager.busy, 7))
        task = self.store.history(identifier)[0]
        self.assertEqual(task.failure_stage, 'IDENTITY_CHECKED')
        self.assertIn('TIMEOUT', task.detail)
        self.assertIn('IDENTITY_CHECKED', task.detail)
        self.assertEqual(task.attempts, 1)

    def test_setup_closes_before_headless_reuse_same_profile_and_browser(self):
        self.workspace.add_accounts([('setup@example.org', '')])
        account = self.workspace.accounts(False)[0]
        provider = CapCutLiveProvider(self.root / 'profiles', executable=Path('msedge.exe'))
        runtime = MagicMock()
        context = runtime.__enter__.return_value.chromium.launch_persistent_context.return_value
        page = MagicMock()
        page.is_closed.return_value = False
        page.url = 'https://www.capcut.com/my-edit'
        page.evaluate.return_value = {'has_avatar': True}
        context.pages = [page]
        raw = dict(status='PARTIAL', authenticated=True, identity=account.email,
                   identity_match_type='EXACT', tier='FREE')
        original = provider._inspect_locked
        def headless(a, token, profile, **kwargs):
            context.close.assert_called_once()
            with self.assertRaisesRegex(Exception, 'PROFILE_BUSY'):
                with ProfileLease(profile):
                    pass
            return original(a, token, profile, **kwargs)
        with patch('app.providers.capcut_live_provider.sync_playwright', return_value=runtime), \
             patch('app.providers.capcut_live_provider.read_capcut_account_ui', return_value=raw), \
             patch.object(provider, '_inspect_locked', side_effect=headless):
            result = provider.setup_session(account, CancellationToken(Event(), 100))
        calls = runtime.__enter__.return_value.chromium.launch_persistent_context.call_args_list
        self.assertEqual([c.kwargs['headless'] for c in calls], [False, True])
        self.assertEqual(calls[0].args, calls[1].args)
        self.assertEqual(calls[0].kwargs['executable_path'], calls[1].kwargs['executable_path'])
        self.assertEqual(result.membership, 'FREE')
        with ProfileLease(self.root / 'profiles' / account.profile_key):
            pass

    def test_real_browser_public_redirect_and_missing_dom_are_distinct(self):
        with sync_playwright() as p, p.chromium.launch(headless=True) as browser:
            for public in (True, False):
                with self.subTest(public=public):
                    page = browser.new_page()
                    def respond(route):
                        if public and route.request.url.endswith('/account'):
                            route.fulfill(body="<script>location.replace('/')</script>", content_type='text/html')
                        else:
                            route.fulfill(body='<main>Public content</main>', content_type='text/html')
                    page.route('http://127.0.0.1:12345/**', respond)
                    stages = []
                    token = CancellationToken(Event(), 10, lambda stage, **values: stages.append((stage, values)))
                    raw = read_capcut_account_ui(page, 'http://127.0.0.1:12345/account', 'new@example.org',
                        2000, InspectionProgress(empty_steps(), token))
                    self.assertEqual(raw['status'], 'NEEDS_LOGIN' if public else 'IDENTITY_NOT_VISIBLE')
                    self.assertEqual(raw['failed_step'], 'SESSION_VALID')
                    self.assertTrue(any(s == 'SESSION_CHECKED' and v['outcome'] == 'FAILED' for s, v in stages))
                    page.close()

    def test_real_browser_waits_for_ssr_overlay_without_forcing_click(self):
        html = '''<div id="ssr-root" data-ssr-detached="1" style="position:fixed;inset:0;z-index:999;background:white">
            <button class="user-avatar">SSR</button></div>
            <button class="user-avatar" onclick="document.querySelector('.email').textContent='fixture@example.org'">Account</button>
            <div class="email detail-item"></div>
            <script>setTimeout(() => document.getElementById('ssr-root').remove(), 650)</script>'''
        with sync_playwright() as p, p.chromium.launch(headless=True) as browser:
            page = browser.new_page()
            page.route('http://127.0.0.1:12345/**', lambda route: route.fulfill(body=html, content_type='text/html'))
            start = monotonic()
            raw = read_capcut_account_ui(page, 'http://127.0.0.1:12345/account', 'fixture@example.org', 2500, empty_steps())
            self.assertIn(raw['status'], {'OK', 'PARTIAL'})
            self.assertEqual(raw['identity'], 'fixture@example.org')
            self.assertGreater(monotonic() - start, .6)


if __name__ == '__main__':
    unittest.main()
