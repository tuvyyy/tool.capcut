import json
import logging
import os
import sys
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QLockFile, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from app.database.storage import open_scopes
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from app.ui.window import MainWindow
from app.version import VERSION, version_info


def run(data_root, smoke=False, browser_smoke=False):
    qt = QApplication([sys.argv[0]])
    qt.setApplicationName('AccRe — CapCut Manager')
    qt.setApplicationVersion(VERSION)
    qt.setFont(QFont('Segoe UI', 10))
    data_root.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(data_root / 'AccRe.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if not smoke:
            QMessageBox.information(None, 'AccRe', 'Ứng dụng đang mở hoặc thư mục dữ liệu bị khóa.')
        return 1
    logs = data_root / 'logs'
    logs.mkdir(exist_ok=True)
    if not smoke:
        logging.basicConfig(filename=logs / 'app.log', encoding='utf-8', level=logging.INFO,
                            format='%(asctime)s %(levelname)s %(message)s')

    def log_uncaught(kind, value, trace):
        last = traceback.extract_tb(trace)[-1] if trace else None
        logging.error('Unhandled %s at %s', kind.__name__, f'{Path(last.filename).name}:{last.lineno}' if last else '?')

    if not smoke:
        sys.excepthook = log_uncaught
    databases = ()
    try:
        databases = open_scopes(data_root)
        workspaces = {scope: Workspace(database, scope) for scope, database in zip((False, True), databases)}
        recovered = {scope: (workspace.recover(), TaskStore(workspace).recover())
                     for scope, workspace in workspaces.items()}
        window = MainWindow(workspaces, data_root)
    except Exception as error:
        for database in databases:
            database.engine.dispose()
        logging.error('Startup failure: %s', type(error).__name__)
        if not smoke:
            from app.core.state_machine import WorkflowError
            details = str(error) if isinstance(error, WorkflowError) else f'Xem nhật ký trong {logs}.'
            QMessageBox.critical(None, 'AccRe', f'Không thể khởi động. {details}')
        raise
    window.show()
    interrupted, (tasks, queued) = recovered[window.demo]
    if interrupted or tasks or queued:
        window.notice(f'Phiên trước · {interrupted} giao dịch đối soát · {tasks} tác vụ chưa rõ · {queued} mục chờ.', True)
    smoke_result = [0]
    if browser_smoke:
        smoke_result[0] = 1
        workspace = workspaces[False]
        workspace.add_accounts([('browser-smoke@example.org', '')])
        account = workspace.accounts(False)[0]

        def browser_result(_request, success, _message):
            smoke_result[0] = 0 if success else 1
            window.close()

        window.browser.completed.connect(browser_result)
        window.browser.navigate(account, 'data:text/html,<title>AccRe local smoke</title>', visible=False, timeout=20)
        QTimer.singleShot(25000, window.close)
    elif smoke:
        from app.services.credential_vault import CredentialVault
        vault = CredentialVault(prefix='AccRe:CapCutSmoke:')
        if vault.available():
            smoke_profile = f'profile-{uuid4().hex}'
            try:
                vault.store_password(smoke_profile, 'smoke@example.org', 'smoke-check-val')
                if not vault.has_credential(smoke_profile, expected_email='smoke@example.org'):
                    smoke_result[0] = 1
                elif vault.load_password(smoke_profile, expected_email='smoke@example.org') != 'smoke-check-val':
                    smoke_result[0] = 1
            finally:
                vault.delete_credential(smoke_profile)
        QTimer.singleShot(400, window.close)
    try:
        return qt.exec() or smoke_result[0]
    finally:
        for database in databases:
            database.engine.dispose()
        lock.unlock()


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--version-info':
        if len(sys.argv) != 3:
            return 2
        Path(sys.argv[2]).write_text(json.dumps(version_info(), indent=2) + '\n', encoding='ascii')
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == '--ocr-smoke':
        return ocr_smoke(sys.argv[2:])
    if '--smoke-test' in sys.argv or '--browser-smoke' in sys.argv:
        with TemporaryDirectory(prefix='accre-smoke-') as temp:
            return run(Path(temp), smoke=True, browser_smoke='--browser-smoke' in sys.argv)
    data_root = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'AccRe' / 'CapCutManager'
    return run(data_root)


def ocr_smoke(arguments):
    from app.core.state_machine import WorkflowError
    from app.services.offer_recognition import recognize_offer_image

    if len(arguments) != 2:
        return 2
    qt = QCoreApplication([sys.argv[0]])
    try:
        reading = recognize_offer_image(arguments[0])
        output = {'language': reading.language, 'plan': reading.plan, 'period': reading.period, 'prices': [
            {'price': price.printed, 'amount': price.amount, 'currency': price.currency, 'role': price.role}
            for price in reading.candidates
        ]}
        status = 0 if reading.candidates else 1
    except WorkflowError as error:
        output, status = {'error': str(error)}, 1
    Path(arguments[1]).write_text(json.dumps(output, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    qt.quit()
    return status


if __name__ == '__main__':
    sys.exit(main())
