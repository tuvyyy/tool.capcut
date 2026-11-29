import json
from collections import Counter
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import TimeoutError as BrowserTimeout, sync_playwright

from app.core.state_machine import WorkflowError
from app.core.task_manager import TaskManager
from app.database import Database
from app.providers.inspection_provider import AccountInspection, RetryableInspectionError, VerificationRequired
from app.services.browser import Browser
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from qt_fixture import QtTestCase
from test_engine_v2 import wait_for


class FixturePage(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        cookies = SimpleCookie(self.headers.get('Cookie', ''))
        session = cookies.get('fixture_session')
        key = session.value if session else ''
        if self.path != '/account':
            self.send_error(404)
            return
        self.server.requests[key] += 1
        if key == 'retry' and self.server.requests[key] == 1:
            self.send_error(503)
            return
        result = self.server.accounts.get(key, {'verification': 'EXPIRED'})
        body = f'<script type="application/json" id="fixture-data">{json.dumps(result)}</script>'.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(body)


class LoopbackInspector:
    def __init__(self, root, origin, executable):
        self.root, self.origin, self.executable = root, origin, executable

    def open(self, playwright, account, timeout=15000):
        return playwright.chromium.launch_persistent_context(
            str(self.root / account.profile_key), executable_path=self.executable, headless=True, timeout=timeout,
            args=['--disable-background-networking'])

    def inspect(self, account, token):
        def milliseconds():
            return max(1, int(token.remaining() * 1000))

        with sync_playwright() as playwright:
            try:
                with self.open(playwright, account, milliseconds()) as context:
                    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(self.origin + '/')
                                  else route.abort())
                    page = context.pages[0]
                    response = page.goto(self.origin + '/account', wait_until='domcontentloaded', timeout=milliseconds())
                    if response.status == 503:
                        raise RetryableInspectionError
                    payload = json.loads(page.locator('#fixture-data').text_content(timeout=milliseconds()))
                    if 'verification' in payload:
                        raise VerificationRequired(payload['verification'])
                    return AccountInspection(**payload)
            except BrowserTimeout as error:
                raise TimeoutError from error


class InspectionBatchTests(QtTestCase):
    def test_one_session_then_parallel_batch_with_reused_profiles(self):
        try:
            executable = str(Browser._executable())
        except WorkflowError as error:
            self.skipTest(str(error))
        with TemporaryDirectory() as temp, ThreadingHTTPServer(('127.0.0.1', 0), FixturePage) as server:
            root = Path(temp)
            database = Database(root / 'live.sqlite3')
            workspace = Workspace(database, False)
            workspace.add_accounts([(f'{key}@example.org', '') for key in ('one', 'retry', 'needs', 'broken')])
            accounts = {a.email.split('@')[0]: a for a in workspace.accounts(False)}
            origin = f'http://127.0.0.1:{server.server_port}'
            server.requests = Counter()
            offer = dict(email=accounts['one'].email, observed_identity=accounts['one'].email,
                         membership='PRO', plan='Pro fixture', promotion='FOUND',
                         platform='CapCut Web / PC', source='Isolated fixture', currency='VND', period='MONTHLY',
                         original_price=190000, offer_price=69000, renewal_price=190000, renewal_status='ON')
            server.accounts = {
                'one': offer,
                'retry': dict(offer, email=accounts['retry'].email, observed_identity=accounts['retry'].email,
                              membership='FREE', plan='Free fixture', promotion='ABSENT',
                              currency=None, period=None, original_price=None, offer_price=None, renewal_price=None,
                              renewal_status='UNKNOWN'),
                'needs': {'verification': 'MFA'},
                'broken': dict(offer, email=accounts['broken'].email, observed_identity=accounts['broken'].email,
                               renewal_price=None),
            }
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            provider = LoopbackInspector(root / 'profiles', origin, executable)
            manager = TaskManager(provider)
            store = TaskStore(workspace)
            try:
                with sync_playwright() as playwright:
                    for key, account in accounts.items():
                        with provider.open(playwright, account) as context:
                            context.add_cookies([dict(name='fixture_session', value=key, url=origin,
                                                      expires=2_100_000_000)])

                self.assertTrue(manager.start(workspace, [accounts['one'].id], 'CHECK_OFFER', 1, 30))
                self.assertTrue(wait_for(lambda: not manager.busy, 35))
                self.assertEqual(manager.snapshot()[2], {'SUCCESS': 1})
                result = workspace.latest_inspections()[accounts['one'].id]
                self.assertEqual((result.membership, result.offer_price, result.renewal_price, result.renewal_status),
                                 ('PRO', 69000, 190000, 'ON'))

                self.assertTrue(manager.start(workspace, [a.id for a in accounts.values()], 'CHECK_OFFER', 2, 30))
                self.assertTrue(wait_for(lambda: not manager.busy, 55))
                self.assertEqual(manager.snapshot()[2], {'SUCCESS': 3, 'VERIFICATION_REQUIRED': 1})
                latest = workspace.latest_inspections()
                self.assertEqual(set(latest), {accounts['one'].id, accounts['retry'].id, accounts['broken'].id})
                self.assertIsNone(latest[accounts['broken'].id].renewal_price)
                self.assertEqual(latest[accounts['broken'].id].completeness, 'PARTIAL')
                self.assertEqual(latest[accounts['retry'].id].promotion, 'ABSENT')
                self.assertIsNone(latest[accounts['retry'].id].offer_price)
                self.assertEqual((server.requests['one'], server.requests['retry'], server.requests['needs']), (2, 2, 1))
                self.assertEqual(store.history(accounts['retry'].id)[0].attempts, 2)
                self.assertEqual(store.history(accounts['needs'].id)[0].attempts, 1)
                for account in accounts.values():
                    self.assertIsNone(workspace.account(account.id).offer_checked_at)
                    self.assertEqual(workspace.payment_history(account.id), [])
            finally:
                manager.stop()
                wait_for(lambda: not manager.busy, 35)
                server.shutdown()
                thread.join(timeout=5)
                database.engine.dispose()
