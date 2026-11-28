"""Run repeatable desktop measurement on temporary data."""
import argparse
import ctypes
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter

from PySide6.QtCore import QEventLoop, QSettings, QTimer
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database.storage import open_scopes
from app.services.account_files import load_source, preview_source
from app.services.demo import seed_demo
from app.services.workspace import Workspace
from app.ui.window import MainWindow


def wait(predicate, seconds=18):
    if predicate():
        return
    deadline = monotonic() + seconds
    loop = QEventLoop()
    watcher = QTimer(interval=7)

    def check():
        if predicate() or monotonic() >= deadline:
            loop.quit()

    watcher.timeout.connect(check)
    watcher.start()
    loop.exec()
    watcher.stop()
    if not predicate():
        raise RuntimeError('Desktop operation did not complete.')


def create_window(root, demo, seed=True):
    databases = open_scopes(root)
    stores = {mode: Workspace(db, mode) for mode, db in zip((False, True), databases)}
    settings = QSettings(str(root / 'workspace.ini'), QSettings.Format.IniFormat)
    settings.setValue('onboarded', True)
    settings.setValue('simulation_v3', demo)
    settings.sync()
    if demo and seed:
        seed_demo(stores[True])
        stores[True].save_session(1000000000, 350000, 225000, 4, 100, 25, 'Visible')
    window = MainWindow(stores, root)
    window.show()
    wait(lambda: window.read_job is None)
    return window, databases


def shutdown(window, databases):
    wait(lambda: not window.read_job and not window.job_active)
    window.close()
    QApplication.processEvents()
    for db in databases:
        db.engine.dispose()


class ProcessMemory(ctypes.Structure):
    _fields_ = [('cb', ctypes.c_uint32), ('PageFaultCount', ctypes.c_uint32)] + [
        (key, ctypes.c_size_t) for key in ('PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage',
                                         'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage', 'QuotaNonPagedPoolUsage',
                                         'PagefileUsage', 'PeakPagefileUsage')]


def rss():
    data = ProcessMemory()
    data.cb = ctypes.sizeof(data)
    get_current = ctypes.windll.kernel32.GetCurrentProcess
    get_current.restype = ctypes.c_void_p
    measured = ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(get_current()), ctypes.byref(data), data.cb)
    if not measured:
        raise OSError('Working set measurement failed.')
    return data.WorkingSetSize / (1024 * 1024)


def benchmark(root, count):
    window, databases = create_window(root, False)
    service = window.workspace
    file = root / 'fixture.csv'
    file.write_text('Email,Tag,Notes\n' + ''.join(f'sample{n:05}@example.org,tag{n % 100},fixture\n' for n in range(count)),
                    encoding='utf-8')
    before = rss()
    ticks = []
    clock = QTimer(interval=12)
    clock.timeout.connect(lambda: ticks.append(perf_counter()))

    def perform():
        start = perf_counter()
        source = load_source(file)
        rows, preview = preview_source(source, (0, 2, 1), True, service.account_emails(), False)
        result = service.add_accounts(rows, False)
        assert len(preview) == count and result == (count, 0, 0)
        return perf_counter() - start

    results = {}
    failures = []

    def received(duration):
        results['import_s'] = duration
        results['model_start'] = perf_counter()
        window.refresh_data()

    clock.start()
    window.background(perform, received, failures.append)
    try:
        wait(lambda: bool(failures) or window.table.proxy.rowCount() == count)
    except RuntimeError as error:
        raise RuntimeError(f'Import phase={results}, busy={window.job_active}, render={bool(window.read_job)}, '
                           f'rows={window.table.proxy.rowCount()}') from error
    assert not failures, failures
    QApplication.processEvents()
    results['model_s'] = perf_counter() - results.pop('model_start')
    start = perf_counter()
    window.search.setText('tag42')
    QApplication.processEvents()
    results['filter_ms'] = (perf_counter() - start) * 1000
    results['filter_matches'] = window.table.proxy.rowCount()
    assert results['filter_matches'] == (count // 100)
    window.search.clear()
    QApplication.processEvents()
    QTest.qWait(30)
    clock.stop()
    results['timer_max_gap_ms'] = max((b - a for a, b in zip(ticks, ticks[1:])), default=0) * 1000
    results['working_set_mib'] = rss()
    results['working_set_delta_mib'] = results['working_set_mib'] - before
    results['count'] = count
    shutdown(window, databases)
    return {key: round(value, 3) for key, value in results.items()}


def layout_case(root, args):
    window, databases = create_window(root, True, seed=not args.empty)
    ratio = window.devicePixelRatioF()
    screen = window.screen()
    if args.maximized:
        window.showMaximized()
    else:
        window.resize(round(args.width / ratio), round(args.height / ratio))
    output = []
    for mode in ('Light', 'Dark'):
        window.workspace.save_advanced(20, 7, mode)
        window.apply_scope_theme()
        window.show_funds()
        QTest.qWait(80)
        spinboxes = []
        for key, widget in window.session.fields.items():
            editor = widget.findChild(QLineEdit)
            actual = editor.contentsRect().width()
            required = QFontMetrics(editor.font()).horizontalAdvance(editor.text()) + 5
            spinboxes.append((key, actual, required))
            assert actual >= required, (mode, key, actual, required)
        if not args.empty:
            assert window.table.viewport().height() >= 92
        assert window.table_count.geometry().right() <= window.table.parentWidget().width()
        assert window.logs.table.viewport().height() > 0
        output.append((mode, (window.width(), window.height()), min(w - r for _, w, r in spinboxes),
                       window.table.viewport().height()))
        window.drawer.dismiss()
        if args.screenshots:
            capture = Path(args.screenshots)
            capture.mkdir(parents=True, exist_ok=True)
            if not args.empty:
                window.table.selectRow(len(window.table.visible()) - 3)
                window.notice_timer.stop()
                window.update_controls()
            QTest.qWait(80)
            scenario = 'Empty' if args.empty else 'Simulation'
            assert window.grab().save(str(capture / f'AccRe-V3-{scenario}-{mode}.png'))
            window.drawer.dismiss()
    record = dict(scale=ratio, screen=screen.geometry().getRect(), requested=(args.width, args.height),
                  maximized=args.maximized, results=output)
    shutdown(window, databases)
    return record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--benchmark', type=int)
    parser.add_argument('--width', type=int, default=1366)
    parser.add_argument('--height', type=int, default=768)
    parser.add_argument('--maximized', action='store_true')
    parser.add_argument('--screenshots')
    parser.add_argument('--empty', action='store_true')
    args = parser.parse_args()
    qt = QApplication([])
    qt.setFont(QFont('Segoe UI', 10))
    with TemporaryDirectory(prefix='accre-qa-') as temp:
        root = Path(temp)
        result = benchmark(root, args.benchmark) if args.benchmark else layout_case(root, args)
        print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
