"""Read existing owner profiles through MainWindow/TaskManager, on copied SQLite.

No credentials, cookie values, email addresses or UIDs are included in the JSON.
No checkout or initial login is attempted. NEEDS_LOGIN requires owner setup in AccRe.
"""
import argparse
import json
import os
import sys
from pathlib import Path
from time import monotonic, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication
from app.database.storage import backup, open_scopes
from app.providers.capcut_live_provider import CapCutLiveProvider
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from app.ui.window import MainWindow


class ExistingSessionProvider(CapCutLiveProvider):
    def inspect(self, account, token):
        return self._inspect(account, token, checkout=False)


def verify(source, result_root, timeout, account_ids=None):
    if source.resolve() == result_root.resolve():
        raise ValueError('Acceptance requires a separate result directory.')
    result_root.mkdir(parents=True, exist_ok=False)
    for name in ('accre.sqlite3', 'simulation.sqlite3'):
        backup(source / name, result_root / name)
    live, simulation = open_scopes(result_root)
    scopes = {False: Workspace(live, False), True: Workspace(simulation, True)}
    workspace = scopes[False]
    accounts = [account for account in workspace.accounts(False) if account_ids is None or account.id in account_ids]
    qt = QApplication.instance() or QApplication([])
    window = MainWindow(scopes, result_root, inspector=ExistingSessionProvider(source / 'profiles'))
    window.scope.setCurrentIndex(window.scope.findData(False))
    window.show()
    try:
        if not accounts or (account_ids is not None and {account.id for account in accounts} != set(account_ids)):
            raise ValueError('Chọn hồ sơ Live đang theo dõi để nghiệm thu.')
        store = TaskStore(workspace)
        previous = {account.id: {task.id for task in store.history(account.id)} for account in accounts}
        ready = monotonic() + 10
        while window.read_job is not None and monotonic() < ready:
            qt.processEvents()
            sleep(.02)
        if not window.tasks.start(workspace, [a.id for a in accounts], 'CHECK_OFFER', 2, timeout):
            raise RuntimeError('Background Checker chưa thể bắt đầu trên bản sao SQLite.')
        deadline = monotonic() + timeout * max(1, len(accounts)) + 30
        while window.tasks.busy and monotonic() < deadline:
            qt.processEvents()
            sleep(.03)
        if window.tasks.busy:
            window.tasks.stop()
            raise TimeoutError('Acceptance worker did not finish.')
        # Allow the real async UI refresh to consume each committed result.
        window.refresh_data()
        ready = monotonic() + 10
        while (window.read_job is not None or window.reload_pending) and monotonic() < ready:
            qt.processEvents()
            sleep(.02)
        results = []
        inspections = workspace.latest_inspections()
        for original in accounts:
            account = workspace.account(original.id)
            tasks = store.history(account.id)
            task = next((task for task in tasks if task.id not in previous[account.id]), None)
            if task is None:
                raise RuntimeError('Background Checker chưa tạo tác vụ nghiệm thu mới cho hồ sơ được chọn.')
            read = inspections.get(account.id)
            with live.read() as session:
                from sqlalchemy import select
                from app.models import Activity
                stages = list(session.scalars(select(Activity.message).where(
                    Activity.task_id == task.id, Activity.category == 'Inspection stage').order_by(Activity.id)))
            row = next((r for r in window.table.account_model.rows if r.account.id == account.id), None)
            results.append(dict(account_id=account.id, session_state=account.session_state,
                browser=account.session_browser, task_status=task.status, stage=task.stage,
                failure_stage=task.failure_stage,
                elapsed_ms=int((task.updated_at-task.created_at).total_seconds()*1000),
                membership=read.membership if read else None,
                completeness=read.completeness if read else None,
                price_scope=read.price_scope if read else None,
                currency=read.currency if read else None,
                purchase_price=read.purchase_price if read else None,
                renewal_price=read.renewal_price if read else None,
                identity_level=read.identity_level if read else None,
                uid_observed=bool(read and read.account_uid), uid_bound=bool(account.capcut_uid),
                stale=bool(read and read.is_stale), checkout_access=account.checkout_access_status,
                sqlite_saved=bool(read and read.task_id == task.id),
                table_membership=row.text[7] if row else None, stages=stages))
        output = dict(scope='COPIED_SQLITE_REAL_PROFILES', timeout_seconds=timeout,
                      emergency=workspace.settings().emergency, accounts=results)
        (result_root / 'result.json').write_text(json.dumps(output, ensure_ascii=True, indent=2), encoding='utf-8')
        return output
    finally:
        window.close()
        deadline = monotonic() + 10
        while not window.browser_stopped and monotonic() < deadline:
            qt.processEvents()
            sleep(.02)
        live.engine.dispose()
        simulation.engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', type=Path,
        default=Path(os.environ['LOCALAPPDATA']) / 'AccRe' / 'CapCutManager')
    parser.add_argument('--result-root', required=True, type=Path)
    parser.add_argument('--timeout', type=int, default=25, choices=range(1, 181))
    parser.add_argument('--account-id', type=int, action='append', help='Live account ID to read. Can be repeated.')
    args = parser.parse_args()
    print(json.dumps(verify(args.data_root, args.result_root, args.timeout, args.account_id), ensure_ascii=True, indent=2))
