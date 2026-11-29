import asyncio
import os
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from app.core.state_machine import WorkflowError
from app.services.browser import Browser
from qt_fixture import QtTestCase


class LocalPage(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/slow':
            sleep(2)
        if self.path in {'/save-session', '/confirm-session', '/read-session'}:
            self.server.observed_cookies.append((self.path, self.headers.get('Cookie', '')))
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        if self.path == '/save-session':
            self.send_header('Set-Cookie', 'fixture_session=account51; Max-Age=600; Path=/; HttpOnly')
        self.end_headers()
        try:
            page = b'<title>AccRe Test</title><p>Local browser fixture</p>'
            if self.path == '/save-session':
                page += b'<img src="/confirm-session" alt="">'
            self.wfile.write(page)
        except OSError:
            pass

    def log_message(self, *_):
        pass


class BrowserTests(QtTestCase):
    def wait(self, predicate, timeout=15):
        limit = monotonic() + timeout
        while monotonic() < limit:
            if predicate():
                return
            sleep(0.025)
        self.fail('Không nhận được trạng thái phiên mong đợi.')

    def test_local_browser_profiles_keep_storage_separate(self):
        try:
            executable = Browser._executable()
        except WorkflowError as error:
            self.skipTest(str(error))
        with ThreadingHTTPServer(('127.0.0.1', 0), LocalPage) as server, TemporaryDirectory() as temp, sync_playwright() as playwright:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f'http://127.0.0.1:{server.server_port}'
                root = Path(temp)
                for profile, expected in [('one', None), ('two', None), ('one', 'account-one')]:
                    context = playwright.chromium.launch_persistent_context(
                        root / profile, executable_path=executable, chromium_sandbox=True, headless=True,
                    )
                    try:
                        page = context.pages[0]
                        page.goto(url)
                        self.assertEqual(page.title(), 'AccRe Test')
                        self.assertEqual(page.evaluate("localStorage.getItem('fixture')"), expected)
                        if profile == 'one':
                            page.evaluate("localStorage.setItem('fixture', 'account-one')")
                    finally:
                        context.close()
            finally:
                server.shutdown()
                thread.join(timeout=3)

    def test_browser_manager_close_timeout_crash_and_shutdown(self):
        try:
            Browser._executable()
        except WorkflowError as error:
            self.skipTest(str(error))
        with ThreadingHTTPServer(('127.0.0.1', 0), LocalPage) as server, TemporaryDirectory() as temp:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = Browser(Path(temp))
            account = SimpleNamespace(id=9, archived=False, demo=False, profile_key='account-9')
            url = f'http://127.0.0.1:{server.server_port}'
            try:
                browser.navigate(account, url, visible=False)
                self.wait(lambda: browser.state(9) == 'HIDDEN')

                async def manually_close():
                    for page in browser.contexts[9][0].pages:
                        if not page.is_closed():
                            await page.close()
                asyncio.run_coroutine_threadsafe(manually_close(), browser.loop).result(8)
                self.wait(lambda: browser.state(9) == 'CLOSED')
                browser.navigate(account, url, visible=False)
                self.wait(lambda: browser.state(9) == 'HIDDEN')
                browser.navigate(account, url + '/slow', visible=False, timeout=1)
                self.wait(lambda: browser.state(9) == 'TIMEOUT')
                self.assertFalse(browser.active)
                browser.navigate(account, url, visible=False)
                self.wait(lambda: browser.state(9) == 'HIDDEN')

                async def crash_fixture():
                    context = browser.contexts[9][0]
                    session = await context.new_cdp_session(context.pages[0])
                    try:
                        await asyncio.wait_for(session.send('Page.crash'), 2.5)
                    except Exception:
                        pass
                asyncio.run_coroutine_threadsafe(crash_fixture(), browser.loop).result(8)
                self.wait(lambda: browser.state(9) == 'CRASHED' and not browser.contexts)
                browser.navigate(account, url, visible=False)
                self.wait(lambda: browser.state(9) == 'HIDDEN')
            finally:
                browser.shutdown()
                if browser.thread:
                    browser.thread.join(timeout=15)
                server.shutdown()
                thread.join(timeout=3)
            self.assertFalse(browser.thread.is_alive())
            self.assertFalse(browser.active)

    @unittest.skipUnless(os.name == 'nt' and os.environ.get('ACCRE_INTERACTIVE_BROWSER_TEST') == '1',
                         'Set ACCRE_INTERACTIVE_BROWSER_TEST=1 to open the isolated Windows fixture windows.')
    def test_native_windows_profile_reopen_and_close_all(self):
        try:
            Browser._executable()
        except WorkflowError as error:
            self.skipTest(str(error))
        with ThreadingHTTPServer(('127.0.0.1', 0), LocalPage) as server, TemporaryDirectory() as temp:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = Browser(Path(temp))
            accounts = [SimpleNamespace(id=i, archived=False, demo=False, profile_key=f'account-{i}') for i in (51, 52)]
            url = f'http://127.0.0.1:{server.server_port}'
            server.observed_cookies = []
            save_url, read_url = url + '/save-session', url + '/read-session'
            try:
                with (patch('app.services.browser.OFFICIAL_PAGES', {save_url, read_url}),
                      patch.object(browser, '_state', wraps=browser._state) as states):
                    browser.navigate(accounts[0], save_url)
                    browser.navigate(accounts[1], read_url)
                    self.wait(lambda: set(browser.sessions().values()) == {'OPEN'} and len(browser.sessions()) == 2)
                    self.wait(lambda: ('/confirm-session', 'fixture_session=account51') in server.observed_cookies and
                                      ('/read-session', '') in server.observed_cookies)
                    owned = browser.native[51]
                    browser.focus(51)
                    self.assertIs(browser.native[51], owned)
                    self.assertEqual(len(browser.sessions()), 2)
                    browser.report_identity(51, 'MATCHED')
                    browser.native[51].request_close()
                    self.wait(lambda: browser.state(51) == 'CLOSED')
                    self.assertEqual(browser.identity_state(51), 'UNCHECKED')
                    browser.navigate(accounts[0], read_url)
                    self.wait(lambda: browser.state(51) not in {'OPENING', 'CLOSING'}, timeout=35)
                    self.assertEqual(browser.state(51), 'OPEN', str(states.call_args_list[-4:]))
                    self.wait(lambda: ('/read-session', 'fixture_session=account51') in server.observed_cookies)
                    self.assertTrue((Path(temp) / 'account-51' / 'Default').is_dir())
                    browser.close_all()
                    self.wait(lambda: not browser.active)
                    self.assertFalse(browser.native)
            finally:
                browser.shutdown()
                if browser.thread:
                    browser.thread.join(timeout=15)
                server.shutdown()
                thread.join(timeout=3)
            self.assertFalse(browser.thread.is_alive())
