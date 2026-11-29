import asyncio
import os
import re
import shutil
import ssl
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4
from urllib.parse import urlsplit

from playwright.async_api import Error, TimeoutError as PlaywrightTimeout, async_playwright
from pywintypes import error as Win32Error
from PySide6.QtCore import QObject, Signal

from app.core.security import normalize_email
from app.core.state_machine import Platform, WorkflowError
from app.services.native_browser import PROFILE_IN_USE_EXIT, BrowserProcess
from app.services.profile_lease import ProfileLease
from tools.background_account_checker import CAPCUT_SETTINGS_URL


ACCOUNT_URL = 'https://www.capcut.com/'
PUBLIC_PRICING_URL = 'https://www.capcut.com/pricing'
SUBSCRIPTIONS = {
    Platform.WEB: 'https://www.capcut.com/',
    Platform.APPLE: 'https://apps.apple.com/account/subscriptions',
    Platform.GOOGLE: 'https://play.google.com/store/account/subscriptions',
}
HELP_URL = 'https://www.capcut.com/help/join-capcut-pro'
OFFICIAL_PAGES = {ACCOUNT_URL, CAPCUT_SETTINGS_URL, PUBLIC_PRICING_URL, HELP_URL, *SUBSCRIPTIONS.values()}
ACTIVE = {'OPENING', 'OPEN', 'HIDDEN', 'CLOSING'}
TERMINAL = {'TIMEOUT', 'CLOSED', 'ERROR', 'CRASHED'}


class Browser(QObject):
    changed = Signal(int, str, str)
    completed = Signal(str, bool, str)
    stopped = Signal()

    def __init__(self, profile_root):
        super().__init__()
        self.profile_root = Path(profile_root)
        self.loop = None
        self.thread = None
        self.playwright = None
        self.startup_lock = None
        self.contexts = {}
        self.profile_leases = {}
        self.native = {}
        self.identity = {}
        self.identity_context = {}
        self.revisions = {}
        self.account_locks = {}
        self.requests = set()
        self.monitors = set()
        self.states = {}
        self.lock = Lock()
        self.closing = False

    def state(self, identifier):
        with self.lock:
            return self.states.get(identifier, 'CLOSED')

    @property
    def active(self):
        with self.lock:
            return any(state in ACTIVE for state in self.states.values())

    def sessions(self):
        with self.lock:
            return {identifier: state for identifier, state in self.states.items() if state in ACTIVE}

    def identity_state(self, identifier):
        with self.lock:
            return self.identity.get(identifier, 'UNCHECKED')

    def observation_token(self, identifier):
        with self.lock:
            if self.states.get(identifier) != 'OPEN':
                raise WorkflowError('Mở cửa sổ CapCut của tài khoản trước khi đối chiếu đăng nhập.')
            return self.revisions.get(identifier, 0)

    def attest_identity(self, account, observation, email, token):
        finding = observation
        context = None
        if observation == 'EMAIL':
            if any(marker in email for marker in ('*', '•', '●', '…', '...')):
                finding = 'UNCHECKED'
            else:
                finding = 'MATCHED' if normalize_email(email) == normalize_email(account.email) else 'WRONG_ACCOUNT'
                if finding == 'MATCHED':
                    context = account.email, getattr(account, 'profile_key', '')
        self.report_identity(account.id, finding, token, context)
        return finding

    def report_identity(self, identifier, finding, token=None, context=None):
        if finding not in {'MATCHED', 'UNCHECKED', 'SIGNED_OUT', 'WRONG_ACCOUNT', 'EXPIRED'}:
            raise WorkflowError('Kết quả kiểm tra tài khoản không hợp lệ.')
        with self.lock:
            if self.states.get(identifier) != 'OPEN':
                raise WorkflowError('Mở cửa sổ CapCut của tài khoản trước khi ghi kết quả đăng nhập.')
            if token is not None and token != self.revisions.get(identifier, 0):
                raise WorkflowError('Hồ sơ đã chuyển trang hoặc mở lại. Hãy mở lại bước đối chiếu.')
            self.identity[identifier] = finding
            self.identity_context[identifier] = context
            self.revisions[identifier] = self.revisions.get(identifier, 0) + 1
        self.changed.emit(identifier, 'OPEN', '')

    def require_verified(self, account, token=None):
        owned = self.native.get(account.id)
        with self.lock:
            current_token = self.revisions.get(account.id, 0)
            valid = (not self.closing and self.states.get(account.id) == 'OPEN' and
                     self.identity.get(account.id) == 'MATCHED' and
                     self.identity_context.get(account.id) == (account.email, getattr(account, 'profile_key', '')) and
                     (token is None or token == current_token))
        try:
            has_window = owned is None or bool(owned.windows())
        except Win32Error:
            has_window = False
        if not valid or not has_window:
            raise WorkflowError('Mở hồ sơ CapCut và đối chiếu lại email đầy đủ của tài khoản.')
        return current_token

    def focus(self, identifier):
        owned = self.native.get(identifier)
        if self.state(identifier) != 'OPEN' or owned is None or not owned.focus():
            raise WorkflowError('Cửa sổ của hồ sơ này đã đóng hoặc không thể đưa lên trước.')

    def _state(self, identifier, status, message=''):
        with self.lock:
            self.states[identifier] = status
            if status in TERMINAL:
                self.identity.pop(identifier, None)
                self.identity_context.pop(identifier, None)
                self.revisions[identifier] = self.revisions.get(identifier, 0) + 1
        self.changed.emit(identifier, status, message)

    def _ensure_loop(self):
        if self.loop is None:
            self.loop = asyncio.new_event_loop()
            self.thread = Thread(target=self._serve, name='AccRe browser', daemon=True)
            self.thread.start()

    def _serve(self):
        asyncio.set_event_loop(self.loop)
        self.startup_lock = asyncio.Lock()
        self.loop.run_forever()
        self.loop.run_until_complete(self.loop.shutdown_asyncgens())
        self.loop.close()
        self.stopped.emit()

    def navigate(self, account, url=ACCOUNT_URL, *, visible=True, timeout=25):
        if self.closing:
            raise WorkflowError('Phiên trình duyệt đang đóng.')
        if account.demo or account.archived:
            raise WorkflowError('Hồ sơ trình duyệt dùng cho tài khoản Live đang theo dõi.')
        key = account.profile_key
        if not re.fullmatch(r'(account-\d+|profile-[a-f0-9]{32})', key):
            raise WorkflowError('Khóa hồ sơ trình duyệt không hợp lệ.')
        address = urlsplit(url)
        if url not in OFFICIAL_PAGES and not (address.scheme == 'data' or (
                address.scheme == 'http' and address.hostname in {'127.0.0.1', 'localhost', '::1'})):
            raise WorkflowError('Chỉ mở địa chỉ chính thức đã cấu hình hoặc fixture cục bộ.')
        request = str(uuid4())
        with self.lock:
            if self.states.get(account.id) in {'OPENING', 'CLOSING'}:
                raise WorkflowError('Hồ sơ đang mở hoặc đóng. Chờ thao tác hiện tại hoàn tất.')
            self.identity.pop(account.id, None)
            self.identity_context.pop(account.id, None)
            self.states[account.id] = 'OPENING'
            self.revisions[account.id] = self.revisions.get(account.id, 0) + 1
        self._ensure_loop()
        self.changed.emit(account.id, 'OPENING', 'Đang mở hồ sơ trình duyệt.')
        asyncio.run_coroutine_threadsafe(
            self._navigate(request, account.id, key, url, visible or url in OFFICIAL_PAGES, timeout,
                           getattr(account, 'session_browser', 'UNKNOWN')), self.loop)
        return request

    def probe(self, timeout):
        if self.closing:
            raise WorkflowError('Phiên trình duyệt đang đóng.')
        identifier = str(uuid4())
        self._ensure_loop()
        asyncio.run_coroutine_threadsafe(self._probe(identifier, timeout), self.loop)
        return identifier

    async def _probe(self, identifier, timeout):
        operation = asyncio.current_task()
        self.requests.add(operation)
        try:
            async with asyncio.timeout(timeout):
                _, stream = await asyncio.open_connection('www.capcut.com', 443, ssl=ssl.create_default_context())
                stream.close()
                await stream.wait_closed()
            self.completed.emit(identifier, True, 'Kết nối TLS tới www.capcut.com thành công. Hãy xác minh tài khoản trên trình duyệt.')
        except (OSError, TimeoutError):
            self.completed.emit(identifier, False, 'Không xác nhận được kết nối TLS trực tiếp tới www.capcut.com.')
        finally:
            self.requests.discard(operation)

    async def _runtime(self):
        async with self.startup_lock:
            if self.playwright is None:
                self.playwright = await async_playwright().start()
            return self.playwright

    async def _navigate(self, request, identifier, key, url, visible, timeout, preferred='UNKNOWN'):
        operation = asyncio.current_task()
        self.requests.add(operation)
        try:
            async with self.account_locks.setdefault(identifier, asyncio.Lock()):
                try:
                    async with asyncio.timeout(timeout):
                        if url in OFFICIAL_PAGES:
                            await self._open_native(identifier, key, url, preferred)
                        else:
                            await self._load_page(identifier, key, url, visible, timeout, preferred)
                except (TimeoutError, PlaywrightTimeout):
                    await self._error(identifier, 'TIMEOUT', request,
                                      'Hết thời gian mở trang. Kiểm tra kết nối và đối soát nếu đã mở checkout.')
                except WorkflowError as error:
                    await self._error(identifier, 'ERROR', request, str(error))
                except (Error, OSError, Win32Error):
                    await self._error(identifier, 'ERROR', request, 'Không mở được hồ sơ. Kiểm tra Edge/Chrome và phiên đang mở.')
                else:
                    if self.state(identifier) == 'CLOSING':
                        self.completed.emit(request, False, 'Đã yêu cầu đóng hồ sơ.')
                        return
                    mode = 'OPEN' if visible else 'HIDDEN'
                    self._state(identifier, mode, 'Hồ sơ đang mở.' if visible else 'Kết nối nền đã mở trang.')
                    message = ('Đã mở cửa sổ. Hãy kiểm tra nội dung trên trang chính thức.' if url in OFFICIAL_PAGES else
                               'Đã mở fixture trong hồ sơ riêng.')
                    self.completed.emit(request, True, message)
        except asyncio.CancelledError:
            if identifier not in self.native and identifier not in self.contexts:
                self._state(identifier, 'CLOSED')
            self.completed.emit(request, False, 'Đã dừng yêu cầu mở trình duyệt.')
            raise
        except Exception:
            await self._error(identifier, 'ERROR', request, 'Gặp lỗi khi mở phiên trình duyệt.')
        finally:
            self.requests.discard(operation)

    async def _load_page(self, identifier, key, url, visible, timeout, preferred='UNKNOWN'):
        package = await self._runtime()
        current = self.contexts.get(identifier)
        if current and current[1] != visible:
            await self._close_context(identifier)
            current = None
        if not current:
            executable = self._executable(preferred) if preferred in {'msedge', 'chrome'} else self._executable()
            self.profile_root.mkdir(parents=True, exist_ok=True)
            lease = ProfileLease(self.profile_root / key)
            lease.__enter__()
            try:
                context = await package.chromium.launch_persistent_context(
                    self.profile_root / key, executable_path=executable, headless=not visible,
                    chromium_sandbox=True, timeout=timeout * 1000)
            except BaseException:
                lease.close()
                raise
            self.profile_leases[identifier] = lease
            self.contexts[identifier] = (context, visible)
            context.on('close', lambda *_: self._context_closed(identifier, context, lease))
            context.on('page', lambda page: self._watch(identifier, context, page))
            for page in context.pages:
                self._watch(identifier, context, page)
        else:
            context = current[0]
        page = next((page for page in context.pages if not page.is_closed()), None)
        if page is None:
            page = await context.new_page()
        await page.goto(url, wait_until='domcontentloaded', timeout=timeout * 1000)
        if visible:
            await page.bring_to_front()

    async def _open_native(self, identifier, key, url, preferred='UNKNOWN'):
        if identifier in self.contexts:
            await self._close_context(identifier)
        owned = self.native.get(identifier)
        if owned and owned.poll() is None:
            owned.open_page(url)
            return
        if owned:
            await self._close_context(identifier)
        self.profile_root.mkdir(parents=True, exist_ok=True)
        executable = self._executable(preferred) if preferred in {'msedge', 'chrome'} else self._executable()
        owned = BrowserProcess(executable, self.profile_root / key, url)
        self.native[identifier] = owned
        retry_delays = iter((0.35, 0.75))
        while not owned.windows():
            code = owned.poll()
            if code is None:
                await asyncio.sleep(0.15)
                continue
            delay = next(retry_delays, None)
            if code != PROFILE_IN_USE_EXIT or delay is None or owned.active():
                raise WorkflowError(f'Cửa sổ hồ sơ không mở được (mã {code}). Đóng phiên cũ nếu đang chạy bên ngoài AccRe.')
            # The job is empty and AccRe still owns the lease during the retry.
            await asyncio.sleep(delay)
            owned.relaunch(url)
        self._monitor(self._watch_native(identifier, owned))

    def _monitor(self, operation):
        task = asyncio.create_task(operation)
        self.monitors.add(task)
        task.add_done_callback(self.monitors.discard)

    async def _watch_native(self, identifier, owned):
        while self.native.get(identifier) is owned:
            await asyncio.sleep(0.5)
            if self.native.get(identifier) is not owned:
                return
            code = owned.poll()
            if code is not None:
                await self._close_if_native(identifier, owned, 'CLOSED' if code == 0 else 'CRASHED')
                return
            if not owned.windows() and self.state(identifier) == 'OPEN':
                await self._close_if_native(identifier, owned)
                return

    async def _close_if_native(self, identifier, owned, terminal='CLOSED'):
        async with self.account_locks.setdefault(identifier, asyncio.Lock()):
            if self.native.get(identifier) is owned:
                await self._close_context(identifier, terminal)

    async def _error(self, identifier, status, request, message):
        if self.state(identifier) == 'CRASHED':
            status = 'CRASHED'
        await self._close_context(identifier, status)
        self._state(identifier, status, message)
        self.completed.emit(request, False, message)

    def _watch(self, identifier, context, page):
        page.on('crash', lambda *_: self._page_crashed(identifier, context))
        page.on('close', lambda *_: self._page_closed(identifier, context))

    def _page_crashed(self, identifier, context):
        current = self.contexts.get(identifier)
        if current and current[0] is context:
            self._state(identifier, 'CRASHED', 'Trình duyệt gặp sự cố. Hãy kiểm tra kết quả giao dịch nếu có.')
            self._monitor(self._close_if_current(identifier, context, terminal='CRASHED'))

    def _page_closed(self, identifier, context):
        current = self.contexts.get(identifier)
        if current and current[0] is context and not any(not page.is_closed() for page in context.pages):
            self._monitor(self._close_if_current(identifier, context))

    async def _close_if_current(self, identifier, context, terminal='CLOSED'):
        async with self.account_locks.setdefault(identifier, asyncio.Lock()):
            current = self.contexts.get(identifier)
            if current and current[0] is context:
                await self._close_context(identifier, terminal)

    def _context_closed(self, identifier, context, lease=None):
        if lease:
            lease.close()
            if self.profile_leases.get(identifier) is lease:
                self.profile_leases.pop(identifier, None)
        current = self.contexts.get(identifier)
        if current and current[0] is context:
            self.contexts.pop(identifier, None)
            self._state(identifier, 'CLOSED', 'Cửa sổ trình duyệt đã đóng.')

    def close(self, identifier):
        if self.loop and not self.closing:
            with self.lock:
                if self.states.get(identifier) not in ACTIVE - {'CLOSING'}:
                    return
                self.states[identifier] = 'CLOSING'
            self.changed.emit(identifier, 'CLOSING', 'Đang đóng hồ sơ.')
            asyncio.run_coroutine_threadsafe(self._close_one(identifier), self.loop)

    def close_all(self):
        for identifier in self.sessions():
            self.close(identifier)

    async def _close_one(self, identifier):
        operation = asyncio.current_task()
        self.requests.add(operation)
        try:
            async with self.account_locks.setdefault(identifier, asyncio.Lock()):
                await self._close_context(identifier)
        finally:
            self.requests.discard(operation)

    async def _close_context(self, identifier, terminal='CLOSED'):
        owned = self.native.pop(identifier, None)
        if owned:
            self._state(identifier, 'CLOSING')
            try:
                owned.request_close()
                for _ in range(30):
                    if not owned.active():
                        break
                    await asyncio.sleep(0.15)
                if owned.active():
                    owned.terminate_remaining()
                    for _ in range(15):
                        if not owned.active():
                            break
                        await asyncio.sleep(0.15)
                if owned.active():
                    terminal = 'ERROR'
            except (OSError, RuntimeError, Win32Error):
                terminal = 'ERROR'
            finally:
                owned.dispose()
        current = self.contexts.pop(identifier, None)
        if current:
            self._state(identifier, 'CLOSING')
            try:
                await asyncio.wait_for(current[0].close(), 8)
            except (Error, TimeoutError):
                terminal = 'ERROR'
        self._state(identifier, terminal, 'Đã đóng hồ sơ.' if terminal == 'CLOSED' else 'Hồ sơ cần kiểm tra.')

    def shutdown(self):
        if self.closing:
            return
        self.closing = True
        if self.loop is None:
            self.stopped.emit()
            return
        asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop)

    async def _shutdown(self):
        try:
            for request in list(self.requests):
                request.cancel()
            await asyncio.gather(*self.requests, return_exceptions=True)
            await asyncio.gather(*(self._close_context(identifier) for identifier in set(self.contexts) | set(self.native)),
                                 return_exceptions=True)
            if self.monitors:
                await asyncio.gather(*self.monitors, return_exceptions=True)
            if self.playwright:
                await asyncio.wait_for(self.playwright.stop(), 8)
            for lease in self.profile_leases.values():
                lease.close()
            self.profile_leases.clear()
        finally:
            self.loop.call_soon(self.loop.stop)

    @staticmethod
    def _executable(preferred=None):
        for exe, relative in [('msedge.exe', 'Microsoft/Edge/Application/msedge.exe'),
                              ('chrome.exe', 'Google/Chrome/Application/chrome.exe')]:
            if preferred in {'msedge', 'chrome'} and exe != preferred + '.exe':
                continue
            path = shutil.which(exe)
            if path:
                return Path(path)
            for key in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
                root = os.environ.get(key)
                if root and (candidate := Path(root) / relative).is_file():
                    return candidate
        raise WorkflowError('Cần Microsoft Edge hoặc Google Chrome để mở hồ sơ riêng.')
