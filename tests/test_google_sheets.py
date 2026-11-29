"""Tests for 2-way Google Sheets Apps Script sync service."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from app.core.state_machine import WorkflowError
from app.database.storage import open_scopes
from app.providers.capcut_live_provider import map_checker_output
from app.services.google_sheets import (
    build_sheet_rows,
    pull_from_sheet,
    push_to_sheet,
    sync_with_sheet,
    validate_apps_script_url,
)
from app.services.tasks import TaskStore
from app.services.workspace import Workspace


class GoogleSheetsTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db, self.demo = open_scopes(self.root)
        self.addCleanup(self.db.engine.dispose)
        self.addCleanup(self.demo.engine.dispose)
        self.workspace = Workspace(self.db, False)

    def test_url_validation_accepts_only_https_google_apps_script(self):
        valid = 'https://script.google.com/macros/s/AKfycbxTest123/exec'
        self.assertEqual(validate_apps_script_url(valid), valid)
        for bad in (
            '',
            'http://script.google.com/macros/s/AKfycbxTest123/exec',
            'https://evil.example.com/macros/s/AKfycbxTest123/exec',
            'https://script.google.com/home',
            'http://127.0.0.1:8080/macros/s/test/exec',
        ):
            with self.assertRaises(WorkflowError):
                validate_apps_script_url(bad)

    def test_two_way_sync_pulls_new_emails_pushes_fresh_only_and_never_sends_secrets(self):
        self.workspace.add_accounts([('fresh@example.org', 'ok', 'vip'), ('stale@example.org', '', '')])
        accs = {a.email: a for a in self.workspace.accounts(False)}
        store = TaskStore(self.workspace)

        # Fresh Pro account
        t1 = store.prepare([accs['fresh@example.org'].id], 'CHECK_OFFER')[0][0]
        store.finished(t1, accs['fresh@example.org'].id, 'W01', 'SUCCESS', 'OK', map_checker_output(
            accs['fresh@example.org'], dict(
                status='OK', authenticated=True, identity='f***h@example.org', identity_match_type='MASKED_EMAIL',
                tier='PRO', plan_label='Pro', account_uid='7674801741979911188',
            )))

        # Stale account (previous priced read, latest failed -> must NOT push old 22.000 ₫)
        t2 = store.prepare([accs['stale@example.org'].id], 'CHECK_OFFER')[0][0]
        store.finished(t2, accs['stale@example.org'].id, 'W01', 'SUCCESS', 'OK', map_checker_output(
            accs['stale@example.org'], dict(
                status='OK', authenticated=True, identity='stale@example.org', identity_match_type='EXACT',
                tier='FREE', plan_label='Free', price_source='account_upgrade_modal',
                prices={'purchase': '22,000₫', 'renewal': '222,000₫', 'currency': 'VND', 'billing_cycle': '/month'},
            )))
        t3 = store.prepare([accs['stale@example.org'].id], 'CHECK_OFFER')[0][0]
        store.finished(t3, accs['stale@example.org'].id, 'W01', 'FAILED', 'TIMEOUT')

        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                received.append(body)
                if body.get('token') != 'shared-tok':
                    resp = {'ok': False, 'error': 'INVALID_TOKEN'}
                elif body.get('action') == 'pull':
                    resp = {
                        'ok': True,
                        'rows': [
                            {'email': 'fromsheet@example.org', 'tags': 'sheet', 'notes': 'new', 'password': 'must-ignore'},
                            {'email': 'fresh@example.org', 'tags': 'dup', 'notes': ''},
                            {'email': 'bad@demo.example', 'tags': '', 'notes': ''},
                        ],
                    }
                else:
                    resp = {'ok': True, 'updated': 1, 'created': len(body.get('rows', [])) - 1}
                raw = json.dumps(resp).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def close_server():
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

        self.addCleanup(close_server)
        url = f'http://127.0.0.1:{server.server_address[1]}/macros/s/test/exec'

        with patch('app.services.google_sheets.validate_apps_script_url', side_effect=lambda u: u):
            with self.assertRaises(WorkflowError):
                pull_from_sheet(url, self.workspace, token='wrong-tok')

            result = sync_with_sheet(url, self.workspace, token='shared-tok')

        self.assertEqual(result['pulled']['added'], 1)
        self.assertEqual(result['pulled']['duplicates'], 1)
        self.assertEqual(result['pulled']['invalid'], 1)
        self.assertIsNotNone(self.workspace.account_by_email('fromsheet@example.org'))

        push_payload = [req for req in received if req.get('action') == 'push'][-1]
        by_email = {row['email']: row for row in push_payload['rows']}
        self.assertEqual(by_email['fresh@example.org']['membership'], 'Pro')
        self.assertEqual(by_email['fresh@example.org']['capcut_uid'], '7674801741979911188')
        # Stale account must NEVER leak old 22.000 ₫ to Google Sheets
        self.assertEqual(by_email['stale@example.org']['purchase_price'], '—')
        self.assertEqual(by_email['stale@example.org']['membership'], 'Chưa xác minh')
        self.assertNotIn('must-ignore', json.dumps(push_payload))


if __name__ == '__main__':
    unittest.main()
