from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from threading import Condition, Event, Thread
from time import monotonic

from PySide6.QtCore import QObject, QRunnable, Signal
from sqlalchemy.exc import OperationalError

from app.core.state_machine import State, WorkflowError
from app.providers.inspection_provider import (PROVIDER_UNAVAILABLE, InspectionProvider, RetryableInspectionError,
                                               VerificationRequired)
from app.providers.mock_provider import MockOfferProvider
from app.services.tasks import TaskStore


class BackgroundSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class BackgroundCall(QRunnable):
    def __init__(self, callback, signals):
        super().__init__()
        self.callback = callback
        self.signals = signals

    def run(self):
        try:
            self.signals.done.emit(self.callback())
        except Exception as error:
            self.signals.failed.emit(str(error) if isinstance(error, (WorkflowError, OSError)) else
                                     f'Không thể hoàn tất thao tác ({type(error).__name__}).')


class TaskCancelled(Exception):
    pass


class CancellationToken:
    def __init__(self, stopped, timeout, progress=None):
        self.stopped = stopped
        self.deadline = monotonic() + timeout
        self.progress = progress
        self.stage = ''
        self.read_completed_at = None
        self.auth_started = False

    def report(self, stage, **values):
        self.stage = stage
        if stage == 'AUTH_STARTED':
            self.auth_started = True
        if self.progress:
            self.progress(stage, **values)

    def checkpoint(self):
        if self.stopped.is_set():
            raise TaskCancelled
        if monotonic() >= self.deadline:
            raise TimeoutError

    def remaining(self):
        self.checkpoint()
        return max(0, self.deadline - monotonic())

    def read_completed(self):
        self.checkpoint()
        self.read_completed_at = monotonic()

    def check_result(self):
        if self.stopped.is_set():
            raise TaskCancelled
        # A completed, validated observation survives graceful browser cleanup.
        # Providers must mark it before their read deadline, never after cleanup.
        if self.read_completed_at is None or self.read_completed_at > self.deadline:
            self.checkpoint()


class TaskManager(QObject):
    changed = Signal()
    finished = Signal()
    failed = Signal(str)
    READ_KINDS = {'CHECK_ACCOUNT', 'CHECK_OFFER', 'CHECK_CHECKOUT'}

    def __init__(self, inspector: InspectionProvider | None = None):
        super().__init__()
        self.condition = Condition()
        self.state = 'IDLE'
        self.stopped = Event()
        self.queue = deque()
        self.controls = deque()
        self.counts = Counter()
        self.latest = {}
        self.kind = ''
        self.inspector = inspector
        self._thread = None

    @property
    def busy(self):
        with self.condition:
            return self.state in {'STARTING', 'RUNNING', 'PAUSED', 'STOPPING'}

    def snapshot(self):
        with self.condition:
            return self.state, self.kind, dict(self.counts), dict(self.latest)

    def start(self, workspace, identifiers, kind, workers, timeout, recover=False):
        if kind in {'CHECK_CHECKOUT', 'SETUP_SESSION'} and not recover and len(set(identifiers)) != 1:
            raise WorkflowError('Chọn một tài khoản cho tác vụ này.')
        if not recover and kind not in self.READ_KINDS | {'SETUP_SESSION'}:
            raise WorkflowError('Hàng đợi worker chỉ nhận tác vụ kiểm tra.')
        if not 1 <= workers <= 12 or not 1 <= timeout <= 180:
            raise WorkflowError('Số worker hoặc timeout nằm ngoài giới hạn.')
        if workspace.settings().emergency:
            raise WorkflowError('Dừng khẩn cấp đang bật.')
        if not recover and kind == 'CHECK_OFFER' and workspace.demo is False and self.inspector is None:
            raise WorkflowError(PROVIDER_UNAVAILABLE)
        with self.condition:
            if self.busy or (not identifiers and not recover):
                return False
            self.state, self.kind = 'STARTING', 'RECOVERY' if recover else kind
            self.counts.clear()
            self.latest.clear()
            self.controls.clear()
            self.stopped.clear()
            self._thread = Thread(target=self._coordinate,
                                  args=(workspace, list(dict.fromkeys(identifiers)), kind, workers, timeout, recover),
                                  name='AccRe task queue')
            self._thread.start()
        self.changed.emit()
        return True

    def join(self):
        if self._thread is not None:
            self._thread.join()

    def _coordinate(self, workspace, identifiers, kind, workers, timeout, recover):
        store = TaskStore(workspace)
        rows = []
        try:
            rows = store.prepare(identifiers, kind, recover)
            task_ids = [task for task, _, _ in rows]
            with self.condition:
                self.queue = deque(rows)
                self.counts['QUEUED'] = len(rows)
                self.latest = {account: ('QUEUED', operation) for _, account, operation in rows}
                if not self.stopped.is_set():
                    self.state = 'RUNNING'
            self.changed.emit()
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='AccRe') as pool:
                futures = [pool.submit(self._worker, workspace, store, f'W{index + 1:02}', timeout)
                           for index in range(min(workers, len(rows)))]
                try:
                    while futures and not all(future.done() for future in futures):
                        with self.condition:
                            if not self.controls:
                                self.condition.wait(0.12)
                            controls = list(self.controls)
                            self.controls.clear()
                        for control in controls:
                            store.set_waiting(task_ids, control)
                    for future in futures:
                        future.result()
                except Exception:
                    self.stop()
                    raise
            if self.stopped.is_set():
                store.set_waiting(task_ids, 'CANCELLED')
            counts = store.state_for(task_ids)
            with self.condition:
                self.counts = Counter(counts)
                if self.stopped.is_set():
                    self.latest = {a: ('CANCELLED' if value[0] == 'QUEUED' else value[0], *value[1:])
                                   for a, value in self.latest.items()}
            if not rows and not self.stopped.is_set():
                self.failed.emit('Chưa có tác vụ phù hợp hoặc các mục đã nằm trong hàng phục hồi.')
        except Exception:
            # A DB or worker failure leaves durable records available to reconcile on startup.
            try:
                store.abandon_running([row[0] for row in rows])
                store.set_waiting([row[0] for row in rows], 'CANCELLED')
                durable = workspace.latest_tasks()
                with self.condition:
                    self.latest = {account: durable.get(account, value) for account, value in self.latest.items()}
                    self.counts = Counter(value[0] for value in self.latest.values())
            except OperationalError:
                with self.condition:
                    self.latest = {account: ('UNKNOWN', *value[1:]) if value[0] == 'RUNNING' else value
                                   for account, value in self.latest.items()}
                    self.counts = Counter(value[0] for value in self.latest.values())
            self.failed.emit('Hàng đợi gặp lỗi. Kiểm tra các tác vụ đã ghi nhận trước khi chạy lại.')
        finally:
            with self.condition:
                self.queue.clear()
                self.state = 'STOPPED' if self.stopped.is_set() else 'DONE'
            self.changed.emit()
            self.finished.emit()

    def _worker(self, workspace, store, worker_id, timeout):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.state != 'PAUSED' or self.stopped.is_set())
                if self.stopped.is_set() or not self.queue:
                    return
                identifier, account, kind = self.queue.popleft()
                self.counts['QUEUED'] -= 1
                self.counts['RUNNING'] += 1
                self.latest[account] = 'RUNNING', kind
            def progress(stage, **values):
                store.progress(identifier, account, worker_id, stage, **values)
                with self.condition:
                    self.latest[account] = ('RUNNING', kind, stage)
                self.changed.emit()
            effective_timeout = timeout
            if kind == 'SETUP_SESSION':
                effective_timeout = max(timeout, 120)
            elif kind == 'CHECK_OFFER' and workspace.demo is False:
                try:
                    acct = workspace.account(account)
                    if getattr(acct, 'auth_method', 'AUTO') == 'OWNER_INTERACTIVE':
                        effective_timeout = max(timeout, 120)
                    elif (getattr(acct, 'session_state', '') != 'SESSION_VALID'
                          and getattr(self.inspector, 'vault', None) is not None
                          and self.inspector.vault.has_credential(acct.profile_key, expected_email=acct.email)):
                        effective_timeout = max(timeout, 60)
                except WorkflowError:
                    pass
            token = CancellationToken(self.stopped, effective_timeout, progress)
            status, detail, *inspection = self._execute(workspace, store, identifier, account, kind, worker_id, token)
            if status == 'SUCCESS' and inspection:
                token.report('DATA_SAVED')
            status = store.finished(identifier, account, worker_id, status, detail, *inspection,
                                    failure_stage=getattr(token, 'failure_stage', '') or token.stage)
            with self.condition:
                self.counts['RUNNING'] -= 1
                self.counts[status] += 1
                self.latest[account] = status, kind
                self.condition.notify_all()
            self.changed.emit()

    def _execute(self, workspace, store, identifier, account, kind, worker_id, token):
        try:
            for attempt in (1, 2):
                token.checkpoint()
                store.started(identifier, worker_id, attempt)
                try:
                    result = self.perform(workspace, account, kind, token)
                    token.check_result()
                    return result
                except (OperationalError, RetryableInspectionError):
                    if attempt == 2 or kind not in self.READ_KINDS or kind == 'CHECK_CHECKOUT' or token.auth_started:
                        raise
                    token.stopped.wait(0.12)
        except TaskCancelled:
            return 'CANCELLED', 'Tác vụ đã dừng tại bước kiểm tra.'
        except TimeoutError as error:
            stage = getattr(token, 'failure_stage', '') or token.stage or 'WORKER'
            return 'FAILED', f'TIMEOUT · {stage} · {str(error) or "Tác vụ vượt thời gian cho phép."}'
        except VerificationRequired as error:
            if error.reason in {'NEEDS_LOGIN', 'PROFILE_NOT_CREATED', 'EXPIRED', 'NO_AUTH_SOURCE'}:
                status = 'NEEDS_LOGIN'
            elif error.reason == 'INVALID_CREDENTIALS':
                status = 'FAILED'
            else:
                status = 'VERIFICATION_REQUIRED'
            return status, f'{error.reason} · {error}'
        except RetryableInspectionError as error:
            return 'FAILED', f'SOURCE_UNAVAILABLE · {str(error) or "Nguồn dữ liệu tạm thời gián đoạn."}'
        except WorkflowError as error:
            return 'FAILED', str(error)
        except Exception as error:
            return 'FAILED', f'UNEXPECTED_ERROR · {type(error).__name__}'

    def perform(self, workspace, identifier, kind, token):
        token.checkpoint()
        if kind == 'CHECK_ACCOUNT':
            return 'SUCCESS', workspace.audit_account(identifier)
        if kind in {'CHECK_OFFER', 'CHECK_CHECKOUT', 'SETUP_SESSION'}:
            account = workspace.account(identifier)
            if not account.demo:
                if self.inspector is None:
                    return 'PROVIDER_UNAVAILABLE', PROVIDER_UNAVAILABLE
                if account.archived or account.status != 'ACTIVE':
                    return 'CANCELLED', 'Tài khoản đã ngừng theo dõi.'
                expected_uid = getattr(account, 'capcut_uid', '') or ''
                method = {'CHECK_CHECKOUT': 'inspect_checkout', 'SETUP_SESSION': 'setup_session'}.get(kind, 'inspect')
                reader = getattr(self.inspector, method, None)
                if reader is None:
                    return 'PROVIDER_UNAVAILABLE', 'Nguồn chưa hỗ trợ tác vụ đọc được chọn.'
                observation = reader(account, token).checked(account.email, expected_uid=expected_uid)
                detail = (
                    'Đã đọc dữ liệu tài khoản (email bị che — chỉ đọc, không dùng thanh toán).'
                    if observation.identity_level == 'MASKED_EMAIL'
                    else 'Đã đọc dữ liệu tài khoản từ nguồn tích hợp.'
                )
                if observation.completeness == 'PARTIAL':
                    detail += ' Kết quả một phần.'
                if observation.read_detail:
                    detail += f' {observation.read_detail}.'
                if kind == 'CHECK_CHECKOUT':
                    detail += f' Checkout {observation.checkout_read_status}.'
                return 'SUCCESS', detail, observation
            if kind in {'CHECK_CHECKOUT', 'SETUP_SESSION'}:
                return 'PROVIDER_UNAVAILABLE', 'Tác vụ này đọc giao diện checkout CapCut Live.'
            if account.state not in {State.PENDING, State.PAYMENT_FAILED}:
                raise WorkflowError('Ưu đãi đã gắn với quy trình thanh toán.')
            token.checkpoint()
            workspace.refresh_offer(account.id, MockOfferProvider())
            return 'SUCCESS', 'Đã ghi nhận giá từ nguồn mô phỏng.'
        return 'PROVIDER_UNAVAILABLE', 'Tác vụ chưa có nguồn tích hợp.'

    def pause(self):
        with self.condition:
            if self.state == 'RUNNING':
                self.state = 'PAUSED'
                self.controls.append('PAUSED')
                self.condition.notify_all()
        self.changed.emit()

    def resume(self):
        with self.condition:
            if self.state == 'PAUSED':
                self.state = 'RUNNING'
                self.controls.append('QUEUED')
                self.condition.notify_all()
        self.changed.emit()

    def stop(self):
        with self.condition:
            if self.busy:
                self.state = 'STOPPING'
                self.stopped.set()
                self.condition.notify_all()
        self.changed.emit()
