import logging
from pathlib import Path

from PySide6.QtCore import QByteArray, QItemSelectionModel, QSettings, Qt, QThreadPool, QTimer
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFrame, QLineEdit, QMainWindow, QMenu, QMessageBox,
                               QProgressBar, QSizePolicy, QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from app.core.offer_check import offer_payment_block
from app.core.quote import FOREIGN_QUOTE, VND
from app.core.security import redact
from app.core.state_machine import OfferState, State, WorkflowError
from app.core.task_manager import BackgroundCall, BackgroundSignals, TaskManager
from app.database.storage import backup, connection, integrity, restore
from app.providers.base_provider import PaymentResult
from app.providers.capcut_live_provider import CapCutLiveProvider
from app.services.browser import ACCOUNT_URL, TERMINAL as BROWSER_TERMINAL, Browser
from app.services.demo import seed_demo
from app.services.tasks import TERMINAL, TaskStore
from app.ui import accounts, payments, subscriptions
from app.ui.sheets import open_google_sheets
from app.services.google_sheets import load_sheet_token, push_to_sheet, validate_apps_script_url, validate_sheet_token
from app.ui.account_table import HEADERS, RECONCILE, SESSION_COLUMN, AccountTable, build_rows
from app.ui.common import Form, button, choices, field, label, money, row, status
from app.ui.logs import LogPanel
from app.ui.panels import Drawer, SessionStrip, Statistics
from app.ui.theme import apply_theme
from app.ui.workflow import NextStep, WorkflowPanel, next_step
from app.version import version_info


def app_mark():
    image = QPixmap(48, 48)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    fill = QLinearGradient(4, 2, 43, 46)
    fill.setColorAt(0, QColor('#7d83ff'))
    fill.setColorAt(1, QColor('#4b4dcf'))
    painter.setBrush(fill)
    painter.drawRoundedRect(2, 2, 44, 44, 12, 12)
    painter.setPen(QPen(QColor('#ffffff'), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(24, 13, 14, 34)
    painter.drawLine(24, 13, 34, 34)
    painter.drawLine(17.5, 27.5, 30.5, 27.5)
    painter.end()
    return image


class MainWindow(QMainWindow):
    def __init__(self, workspaces, data_root, inspector=None):
        super().__init__()
        self.workspaces, self.data_root = workspaces, Path(data_root)
        self.preferences = QSettings(str(self.data_root / 'workspace.ini'), QSettings.Format.IniFormat)
        self.browser = Browser(self.data_root / 'profiles')
        provider = inspector if inspector is not None else CapCutLiveProvider(self.data_root / 'profiles', self.browser)
        self.tasks = TaskManager(provider)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.read_signals = BackgroundSignals(self)
        self.read_signals.done.connect(self.present_data, Qt.ConnectionType.QueuedConnection)
        self.read_signals.failed.connect(self.read_failed, Qt.ConnectionType.QueuedConnection)
        self.job_signals = BackgroundSignals(self)
        self.job_signals.done.connect(self.job_done, Qt.ConnectionType.QueuedConnection)
        self.job_signals.failed.connect(self.job_failed, Qt.ConnectionType.QueuedConnection)
        self.job = self.read_job = None
        self.reload_pending = self.rendering = self.closing = self.browser_stopped = False
        self.restoring = False
        self.browser_requests = {}
        self.checkout_windows = set()
        self.renewal_notified = set()
        self.summary = {}
        self.last_counts = None
        self.scope_epoch = 0
        self.setWindowTitle('AccRe — CapCut Manager V4')
        self.setWindowIcon(QIcon(app_mark()))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1400, 820)
        self.setMinimumSize(940, 560)

        root = QWidget()
        root.setObjectName('stage')
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(10)
        outer.addWidget(self.make_header())
        self.scope_index = self.scope.currentIndex()
        self.stats = Statistics(self)
        outer.addWidget(self.stats)
        self.session = SessionStrip(self)
        self.session.setParent(root)
        self.session.hide()
        self.workflow = WorkflowPanel(self)
        self.hint = self.workflow.message
        outer.addWidget(self.workflow)
        self.risk_hint = label('', 'warningStrip', True)
        self.risk_hint.hide()
        outer.addWidget(self.risk_hint)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)
        self.splitter.addWidget(self.make_accounts())
        self.logs = LogPanel(self)
        self.splitter.addWidget(self.logs)
        self.splitter.setStretchFactor(0, 7)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes([1040, 360])
        self.logs_button.setChecked(True)
        outer.addWidget(self.splitter, 1)
        self.drawer = Drawer(self)
        self.drawer.setParent(root)
        self.notice_timer = QTimer(self, interval=4500, singleShot=True)
        self.notice_timer.timeout.connect(self.clear_notice)
        self.poller = QTimer(self, interval=290)
        self.poller.timeout.connect(self.poll)
        self.tasks.changed.connect(self.poll, Qt.ConnectionType.QueuedConnection)
        self.tasks.finished.connect(self.task_finished, Qt.ConnectionType.QueuedConnection)
        self.tasks.failed.connect(self.task_failed, Qt.ConnectionType.QueuedConnection)
        self.browser.changed.connect(self.browser_changed, Qt.ConnectionType.QueuedConnection)
        self.browser.completed.connect(self.browser_completed, Qt.ConnectionType.QueuedConnection)
        self.browser.stopped.connect(self.on_browser_stopped, Qt.ConnectionType.QueuedConnection)
        self.scope.currentIndexChanged.connect(self.on_scope_change)
        self.restore_layout()
        self.apply_scope_theme()
        self.refresh_data()
        self.logs.reset()
        self.poller.start()
        if not self.preferences.value('onboarded', False, bool):
            self.preferences.setValue('onboarded', True)

    @property
    def demo(self):
        return bool(self.scope.currentData())

    @property
    def workspace(self):
        return self.workspaces[self.demo]

    @property
    def job_active(self):
        return self.job is not None

    def make_header(self):
        header = QFrame()
        header.setObjectName('top')
        line = row(10)
        line.setContentsMargins(16, 9, 12, 9)
        mark = label()
        mark.setPixmap(app_mark().scaled(34, 34, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        line.addWidget(mark)
        line.addWidget(label('AccRe', 'brand'))
        release_badge = QToolButton()
        release_badge.setObjectName('version')
        release_badge.setText('V4.3')
        release_badge.setAccessibleName('Thông tin phiên bản')
        release_badge.setToolTip('Xem commit và SHA-256 của EXE đang chạy')
        release_badge.clicked.connect(self.show_version)
        line.addWidget(release_badge)
        line.addSpacing(6)
        self.health = label('●  Sẵn sàng', 'topStatus')
        line.addWidget(self.health)
        line.addStretch()
        self.scope = choices([(False, 'Tài khoản thật'), (True, 'Mô phỏng')],
                             self.preferences.value('simulation_v3', False, bool))
        self.scope.setAccessibleName('Chế độ dữ liệu')
        self.scope.setToolTip('Hai chế độ dùng cơ sở dữ liệu riêng.')
        self.scope.hide()
        line.addWidget(self.scope)
        self.sheets_button = button('Google Sheet', self.show_google_sheets, ghost=True,
                                    tip='Đồng bộ 2 chiều email và kết quả kiểm tra với Google Sheets')
        line.addWidget(self.sheets_button)
        self.sessions_button = button('Phiên', self.show_sessions, ghost=True, tip='Xem và đóng cửa sổ CapCut đang mở')
        line.addWidget(self.sessions_button)
        self.logs_button = button('Nhật ký', self.toggle_logs, ghost=True, tip='Ẩn hoặc hiện bảng nhật ký hoạt động')
        self.logs_button.setCheckable(True)
        line.addWidget(self.logs_button)
        line.addWidget(button('Cài đặt', self.show_settings, ghost=True))
        line.addWidget(button('Hướng dẫn', self.show_help, ghost=True))
        header.setLayout(line)
        return header

    def toggle_logs(self, checked=None):
        visible = (not self.logs.isVisible()) if checked is None else bool(checked)
        self.logs.setVisible(visible)
        self.logs_button.setChecked(visible)
        if visible:
            if self.splitter.orientation() == Qt.Orientation.Horizontal:
                self.splitter.setSizes([max(620, int(self.width() * 0.68)), max(340, int(self.width() * 0.30))])
            else:
                self.splitter.setSizes([max(260, int(self.height() * 0.56)), max(220, int(self.height() * 0.40))])

    def toggle_log_layout(self):
        horizontal = self.splitter.orientation() == Qt.Orientation.Horizontal
        if horizontal:
            self.splitter.setOrientation(Qt.Orientation.Vertical)
            self.logs.set_compact_mode(False)
            self.splitter.setSizes([max(260, int(self.height() * 0.55)), max(230, int(self.height() * 0.42))])
        else:
            self.splitter.setOrientation(Qt.Orientation.Horizontal)
            self.logs.set_compact_mode(True)
            self.splitter.setSizes([max(620, int(self.width() * 0.68)), max(340, int(self.width() * 0.30))])

    def make_accounts(self):
        pane = QFrame()
        pane.setObjectName('surfaceCard')
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(8)
        self.actions = {}

        self.account_heading = QWidget()
        self.account_heading_layout = row(6)
        self.account_heading_layout.setContentsMargins(0, 0, 0, 0)
        self.account_heading_layout.addWidget(label('Tài khoản', 'sectionTitle'))
        self.account_heading_layout.addStretch()
        self.actions['export'] = button('Xuất', self.export_menu, ghost=True, tip='Xuất CSV / Excel / TXT')
        self.account_columns = button('Cột', self.columns, ghost=True, tip='Ẩn hoặc hiện thêm cột kỹ thuật')
        self.account_heading_layout.addWidget(self.actions['export'])
        self.account_heading_layout.addWidget(self.account_columns)
        self.account_heading.setLayout(self.account_heading_layout)
        layout.addWidget(self.account_heading)

        primary = row(8)
        self.account_toolbar = primary
        self.start = button('Bắt đầu', self.start_tasks, True)
        primary.addWidget(self.start)
        self.kind = choices([(None, 'Chọn tác vụ'), ('CHECK_ACCOUNT', 'Kiểm tra dữ liệu'),
                             ('CHECK_OFFER', 'Kiểm tra hàng loạt'),
                             ('CHECK_CHECKOUT', 'Đọc checkout Live (một tài khoản)')],
                            'CHECK_OFFER' if not self.demo else None)
        self.kind.currentIndexChanged.connect(self.update_execution)
        self.kind.setToolTip('Chạy cho dòng đã chọn hoặc toàn bộ tài khoản đang hoạt động.')
        self.kind.setMinimumWidth(160)
        primary.addWidget(self.kind)
        primary.addStretch()
        for key, text, callback in [('import', 'Nhập tệp', self.choose_import),
                                    ('add', '+ Thêm', lambda: accounts.add_account(self))]:
            self.actions[key] = button(text, callback)
            primary.addWidget(self.actions[key])
        layout.addLayout(primary)

        filters = row(8)
        self.search = field(placeholder='Tìm email, nhãn, ghi chú…')
        self.search.setProperty('role', 'search')
        self.search.setMinimumWidth(160)
        filters.addWidget(self.search, 1)
        self.filter = choices([('', 'Tất cả trạng thái'), ('unchecked', 'Chưa kiểm tra'), ('offer', 'Có ưu đãi'),
                               ('pro', 'Đã lên Pro'), ('unpaid', 'Chưa thanh toán'), ('attention', 'Cần xử lý'),
                               ('renewal_review', 'Cần xác minh hủy'), ('expiry', 'Sắp hết hạn'),
                               ('completed', 'Hoàn tất'), ('failed', 'Có lỗi'), ('archived', 'Đã lưu trữ')], '')
        filters.addWidget(self.filter)
        self.renewal_filter = choices([('', 'Gia hạn'), ('ON', 'Đang bật'), ('UNVERIFIED', 'Chưa xác minh'),
                                       ('OFF', 'Đã tắt'), ('due', 'Sắp gia hạn'), ('UNKNOWN', 'Chưa rõ')], '')
        self.renewal_filter.setToolTip('Lọc theo tình trạng tự gia hạn.')
        filters.addWidget(self.renewal_filter)
        layout.addLayout(filters)

        # Contextual selection bar (shown only when 1+ rows are selected)
        self.selection_bar = QFrame()
        self.selection_bar.setObjectName('selectionBar')
        sel_row = row(6)
        sel_row.setContentsMargins(10, 6, 10, 6)
        self.selection_label = label('0 đã chọn', 'bodyValue')
        sel_row.addWidget(self.selection_label)
        sel_row.addSpacing(4)
        for key, text, callback, detail in (
            ('edit', 'Sửa', self.edit_selection, 'Chỉnh sửa trạng thái, nhãn hoặc ghi chú'),
            ('subscription', 'Mở CapCut', self.open_subscription, 'Mở trang tài khoản chính thức trong hồ sơ riêng'),
            ('offer', 'Giá mô phỏng', self.check_offer, 'Lấy giá mẫu trong chế độ Mô phỏng'),
            ('check', 'Kiểm tra', lambda: self.start_tasks('CHECK_ACCOUNT', selection_only=True), 'Kiểm tra email và dữ liệu SQLite'),
            ('checkout', 'Thanh toán', self.checkout, 'Xác nhận giá và giữ ngân sách trước khi mua'),
            ('reconcile', 'Đối soát', self.reconcile, 'Ghi kết quả từ biên nhận thanh toán'),
            ('verify', 'Xác minh hủy', self.verify_selection, 'Xác minh Pro, tắt gia hạn và hoàn tất'),
            ('delete', 'Lưu trữ', self.delete_selection, 'Lưu trữ hoặc khôi phục tài khoản'),
        ):
            self.actions[key] = button(text, callback, tip=detail)
            self.actions[key].setMinimumHeight(29)
            sel_row.addWidget(self.actions[key])
        sel_row.addStretch()
        self.selection_bar.setLayout(sel_row)
        self.selection_bar.hide()
        layout.addWidget(self.selection_bar)

        # Main accounts table / empty state
        self.table = AccountTable()
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.table.selection_changed.connect(self.update_controls)
        self.table.detail.connect(self.show_detail)
        self.search.textChanged.connect(self.apply_filter)
        self.filter.currentIndexChanged.connect(self.apply_filter)
        self.renewal_filter.currentIndexChanged.connect(self.apply_filter)
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.table)
        self.table_stack.addWidget(self.make_empty())
        self.table_stack.setCurrentIndex(1)
        layout.addWidget(self.table_stack, 1)

        # Slim execution & status footer
        footer = row(8)
        self.check_all = QCheckBox('Chọn tất cả')
        self.check_all.setToolTip('Chọn các dòng đang hiển thị theo bộ lọc.')
        self.check_all.clicked.connect(self.toggle_all)
        footer.addWidget(self.check_all)
        self.table_count = label('0 dòng', 'muted')
        footer.addWidget(self.table_count)
        footer.addSpacing(8)
        self.pause = button('Tạm dừng', self.tasks.pause)
        self.resume = button('Tiếp tục', self.tasks.resume)
        self.stop = button('Dừng', self.tasks.stop)
        self.recover_button = button('Khôi phục hàng', self.recover_tasks, tip='Tiếp tục tác vụ kiểm tra đã lưu.')
        for control in (self.pause, self.resume, self.stop, self.recover_button):
            control.hide()
            footer.addWidget(control)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(96)
        self.progress.setAccessibleName('Tiến độ tác vụ')
        self.progress.hide()
        footer.addWidget(self.progress)
        self.execution_text = label('Sẵn sàng', 'muted')
        self.execution_text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.execution_text, 1)
        self.emergency_button = button('Dừng khẩn cấp', self.toggle_emergency)
        self.emergency_button.setObjectName('emergency')
        footer.addWidget(self.emergency_button)
        layout.addLayout(footer)
        return pane

    def make_empty(self):
        frame = QFrame()
        frame.setObjectName('empty')
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(7)
        layout.addStretch()
        alignment = Qt.AlignmentFlag.AlignHCenter
        self.empty_heading = label('Chưa có tài khoản nào.', 'emptyTitle')
        layout.addWidget(self.empty_heading, alignment=alignment)
        self.empty_description = label('Nhập một danh sách email hoặc thử quy trình với dữ liệu mẫu.', 'muted')
        layout.addWidget(self.empty_description, alignment=alignment)
        actions = row(8)
        actions.addStretch()
        self.empty_import = button('Nhập danh sách', self.choose_import, True)
        self.empty_add = button('Thêm tài khoản', lambda: accounts.add_account(self))
        self.empty_demo = button('Thử dữ liệu mô phỏng', self.load_demo)
        self.empty_help = button('Hướng dẫn nhanh', self.show_help)
        self.empty_reset = button('Xóa bộ lọc', self.reset_filters, True)
        for control in (self.empty_import, self.empty_add, self.empty_demo, self.empty_help, self.empty_reset):
            actions.addWidget(control)
        self.empty_demo.hide()
        actions.addStretch()
        self.empty_reset.hide()
        layout.addLayout(actions)
        layout.addStretch()
        return frame

    def restore_layout(self):
        header = self.table.horizontalHeader()
        for key, method in [('geometry', self.restoreGeometry), ('columns_v8', header.restoreState),
                            ('splitter_v7', self.splitter.restoreState)]:
            value = self.preferences.value(key, QByteArray(), QByteArray)
            if value:
                method(value)
        header.setSectionResizeMode(0, header.ResizeMode.Fixed)
        header.setStretchLastSection(True)

    def persist_layout(self):
        self.preferences.setValue('geometry', self.saveGeometry())
        self.preferences.setValue('columns_v8', self.table.horizontalHeader().saveState())
        self.preferences.setValue('splitter_v7', self.splitter.saveState())
        self.preferences.setValue('simulation_v3', self.demo)
        self.preferences.sync()

    def apply_scope_theme(self):
        colors = apply_theme(self.workspace.settings().theme)
        self.table.account_model.colors = colors
        self.table.viewport().update()
        self.logs.set_colors(colors)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'account_heading'):
            compact = event.size().height() < 740
            if compact != self.account_heading.isHidden():
                toolbar = self.account_toolbar if compact else self.account_heading_layout
                toolbar.addWidget(self.actions['export'])
                toolbar.addWidget(self.account_columns)
                self.account_heading.setVisible(not compact)
                contents = self.centralWidget().layout()
                vertical_margin = 8 if compact else 12
                contents.setContentsMargins(16, vertical_margin, 16, vertical_margin)
                contents.setSpacing(7 if compact else 10)
        if hasattr(self, 'drawer'):
            self.position_drawer()

    def position_drawer(self):
        width = min(460, max(360, int(self.centralWidget().width() * 0.42)))
        self.drawer.setGeometry(self.centralWidget().width() - width, 66, width, self.centralWidget().height() - 80)
        self.drawer.raise_()

    def show_settings(self):
        self.drawer.settings()
        self.position_drawer()

    def show_help(self):
        self.drawer.help()
        self.position_drawer()

    def show_version(self):
        info = version_info()
        commit = info['commit'] or 'Chưa có mã commit build'
        sha256 = info['sha256'] or 'Chưa xác định được mã SHA-256 của EXE'
        dialog = QMessageBox(self)
        dialog.setWindowTitle('Thông tin phiên bản')
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                       Qt.TextInteractionFlag.TextSelectableByKeyboard)
        dialog.setText(f"AccRe {info['version']}\n\nCommit build\n{commit}\n\nSHA-256 của EXE\n{sha256}")
        dialog.exec()

    def show_funds(self):
        self.drawer.finances()
        self.position_drawer()

    def show_sessions(self):
        self.drawer.browser_sessions()
        self.position_drawer()

    def show_google_sheets(self):
        open_google_sheets(self)

    def auto_push_google_sheet(self):
        if self.demo or self.closing or self.job_active:
            return
        if not self.preferences.value('google_sheet_auto_push', True, bool):
            return
        raw_url = str(self.preferences.value('google_sheet_url', '', str) or '').strip()
        if not raw_url:
            return
        try:
            url = validate_apps_script_url(raw_url)
            token = validate_sheet_token(load_sheet_token())
        except WorkflowError:
            return
        workspace = self.workspaces[False]
        self.background(
            lambda: push_to_sheet(url, workspace, token=token),
            lambda res: self.notice(f"Đã tự động đẩy {res['pushed']} tài khoản lên Google Sheet."),
            lambda msg: self.notice(f'Tự động đồng bộ Google Sheet lỗi: {msg}', True),
        )

    def show_detail(self, identifier):
        item = self.table.item(identifier)
        if item:
            self.drawer.details(item)
            self.position_drawer()

    def on_scope_change(self, *_):
        if self.tasks.busy or self.job_active:
            self.scope.blockSignals(True)
            self.scope.setCurrentIndex(self.scope_index)
            self.scope.blockSignals(False)
            self.notice('Đợi công việc hiện tại hoàn tất trước khi đổi chế độ.', True)
            return
        self.scope_index = self.scope.currentIndex()
        self.scope_epoch += 1
        self.summary = {}
        self.table.account_model.checks.clear()
        self.table.clearSelection()
        self.table.account_model.replace([])
        self.drawer.dismiss()
        self.kind.setCurrentIndex(self.kind.findData(None if self.demo else 'CHECK_OFFER'))
        self.apply_filter()
        self.session.load()
        self.apply_scope_theme()
        self.logs.reset()
        self.last_counts = None
        self.refresh_data()
        self.poll()

    def refresh_data(self):
        if self.closing:
            return
        if self.read_job:
            self.reload_pending = True
            return
        workspace, demo, epoch = self.workspace, self.demo, self.scope_epoch

        def fetch():
            entries = workspace.accounts(demo, include_archived=True)
            inspections = workspace.latest_inspections() if not demo else None
            statistics = workspace.dashboard(demo, [item for item in entries if not item.archived], inspections)
            model_rows = build_rows(entries, workspace.latest_payments(demo), workspace.latest_tasks(),
                                    inspections)
            return epoch, statistics, model_rows, TaskStore(workspace).pending_count(), workspace.settings().expiry_days

        self.read_job = BackgroundCall(fetch, self.read_signals)
        self.pool.start(self.read_job)

    def present_data(self, result):
        epoch, stats, model_rows, pending, days = result
        if not self.closing and epoch == self.scope_epoch:
            current = self.table.selected()
            ids = {item.account.id for item in current} if not self.table.account_model.checks else set()
            self.rendering = True
            self.summary = stats
            self.pending = pending
            self.table.proxy.expiry_days = days
            self.stats.show_metrics(stats)
            self.table.account_model.replace(model_rows)
            if ids:
                for identifier in ids:
                    source = self.table.account_model.by_identifier.get(identifier)
                    if source is not None:
                        index = self.table.proxy.mapFromSource(self.table.account_model.index(source, 0))
                        if index.isValid():
                            self.table.selectionModel().select(index, QItemSelectionModel.SelectionFlag.Select |
                                                              QItemSelectionModel.SelectionFlag.Rows)
            self.rendering = False
            risk = stats.get('renewal_blocks', 0)
            finance_alert = stats.get('block') or (stats.get('budget_lock') if not self.demo and stats.get('total') else '')
            self.risk_hint.setText('Dừng khẩn cấp đang bật. Bấm Gỡ dừng khẩn cấp để chủ động khôi phục.'
                                  if stats.get('emergency') else
                                  f'{risk} tài khoản đã thanh toán đang chờ xác minh tắt gia hạn. Giao dịch mới đang bị khóa.'
                                  if risk else finance_alert or '')
            self.risk_hint.setVisible(bool(stats.get('emergency') or risk or finance_alert))
            if risk and self.demo not in self.renewal_notified:
                self.renewal_notified.add(self.demo)
                self.notice(f'Kiểm tra {risk} gói đã thanh toán đang chờ xác minh hủy gia hạn.', True)
            self.update_controls()
            if self.drawer.kind == 'detail':
                self.show_detail(self.drawer.identifier)
            elif self.drawer.kind == 'funds':
                self.drawer.update_funds(stats)
        self.finish_read()

    def read_failed(self, message):
        if not self.closing:
            self.notice(message, True)
        self.finish_read()

    def finish_read(self):
        self.read_job = None
        if self.reload_pending:
            self.reload_pending = False
            self.refresh_data()
        if self.closing:
            self.close()

    def apply_filter(self, *_):
        self.table.proxy.filter_rows(self.search.text(), self.filter.currentData(), self.renewal_filter.currentData())
        self.update_controls()

    def reset_filters(self):
        self.search.clear()
        self.filter.setCurrentIndex(0)
        self.renewal_filter.setCurrentIndex(0)

    def toggle_all(self, checked):
        self.table.account_model.set_checks([item.account.id for item in self.table.visible()], checked)
        if not checked:
            self.table.clearSelection()

    def update_controls(self):
        if self.rendering or self.closing:
            return
        selected = self.table.selected()
        one = selected[0] if len(selected) == 1 else None
        active = [item for item in selected if not item.account.archived]
        state = one.account.state if one else None
        payment = one.payment if one else None
        ready = not self.job_active
        identity = self.browser.identity_state(one.account.id) if one and not self.demo else 'UNCHECKED'
        account_id = one.account.id if one and not self.demo else None
        browser_state = self.browser.state(account_id) if account_id is not None else 'CLOSED'
        browser_open = browser_state == 'OPEN'
        step = next_step(one, self.summary.get('total', 0), self.summary, identity, browser_open)
        locked = (self.summary.get('emergency') or self.summary.get('block') or self.summary.get('budget_lock') or
                  (step.disabled if step.action == 'checkout' else ''))
        offer_ready = one and one.offer == OfferState.OFFER_AVAILABLE and one.account.status == 'ACTIVE'
        checkout_gate = ''
        if offer_ready:
            if one.account.offer_currency != VND:
                checkout_gate = FOREIGN_QUOTE
            elif not self.demo:
                checkout_gate = offer_payment_block(one.account)
                if not checkout_gate and (not browser_open or identity != 'MATCHED'):
                    checkout_gate = 'Mở CapCut và đối chiếu đúng tài khoản trước khi thanh toán.'
        switches = {
            'import': ready, 'add': ready, 'edit': ready and bool(selected), 'delete': ready and bool(selected),
            'check': ready and bool(active) and not self.tasks.busy and not self.summary.get('emergency'),
            'offer': ready and bool(active) and ((self.demo and not self.tasks.busy and not self.summary.get('emergency')) or
                                                (not self.demo and one and state in {State.PENDING, State.PAYMENT_FAILED})),
            'checkout': ready and not locked and not checkout_gate and offer_ready and not one.account.archived and
                        not (payment and payment.status == 'QUEUED' and payment.offer_revision != one.account.offer_revision) and
                        state in {State.PENDING, State.PAYMENT_FAILED} and not (payment and payment.status in RECONCILE | {'PAID'}),
            'reconcile': ready and payment and payment.status in RECONCILE and
                         (self.demo or self.browser.state(one.account.id) != 'OPENING'),
            'subscription': ready and not self.demo and one and not one.account.archived,
            'verify': ready and one and subscriptions.subscription_actions(one.account, one.payment),
            'export': ready and bool(self.table.account_model.rows),
        }
        reasons = {
            'edit': 'Chọn ít nhất một dòng để sửa.', 'delete': 'Chọn dòng cần lưu trữ hoặc khôi phục.',
            'check': 'Chọn tài khoản đang theo dõi. Tác vụ chỉ chạy khi worker sẵn sàng và dừng khẩn cấp đã gỡ.',
            'offer': 'Chọn một tài khoản đang theo dõi và chưa có giao dịch đang xử lý.',
            'checkout': str(locked or checkout_gate or
                            'Chọn một tài khoản có giá hợp lệ. Nếu giá đã đổi, bỏ mục chờ trong chi tiết trước.'),
            'reconcile': 'Chọn một tài khoản có giao dịch đang đối soát và đợi cửa sổ mở xong.',
            'subscription': 'Chọn một tài khoản thật đang theo dõi để mở trang chính thức.',
            'verify': 'Chọn một tài khoản có bước xác minh gói hoặc gia hạn đang chờ.',
            'export': 'Cần ít nhất một tài khoản để xuất.',
        }
        enabled_tips = {'checkout': 'Xác nhận giá và giữ ngân sách trước khi mở trang chính thức.',
                        'check': 'Kiểm tra dữ liệu lưu trong SQLite trên máy.',
                        'offer': 'Mở hồ sơ và xem giá qua Upgrade của tài khoản.'}
        for key, enabled in switches.items():
            self.actions[key].setEnabled(bool(enabled))
            self.actions[key].setToolTip(enabled_tips.get(key, self.actions[key].text()) if enabled else
                                         'Đợi thao tác tệp hoàn tất.' if not ready else reasons.get(key, 'Chọn dòng phù hợp.'))
        self.actions['offer'].setVisible(self.demo)
        self.actions['subscription'].setVisible(not self.demo)
        self.selection_bar.setVisible(bool(selected))
        if selected:
            self.selection_label.setText(f'{len(selected):,} đã chọn')
        mapped = {'subscription_step': 'verify', 'account_session': 'subscription'}
        if not step.disabled and step.action and not switches.get(mapped.get(step.action, step.action), ready):
            reason = reasons.get(mapped.get(step.action, step.action), 'Đợi thao tác hiện tại hoàn tất.')
            step = NextStep(step.index, step.action, step.detail, reason, step.unconfirmed)
        self.next = step
        self.workflow.show_step(step)
        self.actions['delete'].setText('Khôi phục' if selected and not active else 'Lưu trữ')
        count = self.table.proxy.rowCount()
        total = self.summary.get('total', 0)
        self.table_count.setText(f'{count:,} dòng · {len(selected):,} đã chọn')
        self.table_count.setToolTip(f'{total:,} tài khoản đang theo dõi trong chế độ này.')
        self.table_stack.setCurrentIndex(0 if count else 1)
        filtered = bool(self.search.text() or self.filter.currentData() or self.renewal_filter.currentData())
        self.empty_heading.setText('Không có tài khoản phù hợp.' if filtered else 'Chưa có tài khoản nào.')
        self.empty_description.setText('Đổi điều kiện để hiển thị thêm tài khoản.' if filtered else
                                       'Bấm + Thêm hoặc đồng bộ từ Google Sheet để bắt đầu kiểm tra tài khoản thật.')
        for control in (self.empty_import, self.empty_add, self.empty_help):
            control.setVisible(not filtered)
            control.setEnabled(ready)
        self.empty_demo.hide()
        self.empty_reset.setVisible(filtered)
        self.check_all.setEnabled(bool(count))
        self.check_all.setChecked(bool(count) and count == len(selected) and bool(self.table.account_model.checks))
        self.scope.setEnabled(ready and not self.tasks.busy)
        self.scope.setToolTip('Đợi tác vụ hoặc thao tác tệp hoàn tất trước khi đổi chế độ.'
                              if not self.scope.isEnabled() else 'Hai chế độ dùng cơ sở dữ liệu riêng.')
        if not self.notice_timer.isActive():
            self.show_hint(one)
        self.update_execution()

    def show_hint(self, item=None):
        content = self.next.disabled if self.next.action and self.next.disabled else self.next.detail
        self.hint.setText(content)
        risk = self.summary.get('risk', 0)
        unknown = self.summary.get('unknown_risk', 0)
        self.hint.setToolTip(f'{content}\nNgân sách ngày còn lại {money(self.summary.get("remaining"))}'
                             f' · Nguy cơ gia hạn {money(risk)} · {unknown} mục thiếu giá VND.')

    def continue_work(self):
        step = self.next
        if step.disabled or not step.action:
            return
        item = self.single()
        if step.action == 'batch_offer':
            self.start_tasks('CHECK_OFFER')
        elif step.action == 'account_session' and item:
            self.run(lambda: self.open_offer_browser(item.account))
        elif step.action == 'confirm_identity' and item:
            self.confirm_identity(item.account)
        elif step.action == 'details' and item:
            self.show_detail(item.account.id)
        elif step.action == 'subscription_step' and item:
            subscriptions.verify_subscription(self, item)
        else:
            self.actions[step.action].click()

    def notice(self, message, error=False):
        if self.closing:
            return
        text = redact(message)
        self.hint.setText(('Cần kiểm tra · ' if error else '') + text)
        self.hint.setToolTip(text)
        self.notice_timer.start()

    def clear_notice(self):
        self.update_controls()

    def saved(self, message):
        self.refresh_data()
        self.logs.update_events()
        self.notice(message)

    def run(self, callback, message=None):
        if self.restoring:
            self.notice('Đợi khôi phục cơ sở dữ liệu hoàn tất.', True)
            return None
        try:
            result = callback()
        except (WorkflowError, ValueError, OSError) as error:
            self.notice(str(error), True)
            return None
        except Exception as error:
            logging.error('Action error %s', type(error).__name__)
            self.notice('Không thể hoàn tất thao tác. Xem nhật ký kỹ thuật.', True)
            return None
        if message:
            self.saved(message)
        return result

    def background(self, action, success, failure=None):
        if self.job_active or self.closing:
            self.notice('Đợi thao tác tệp hiện tại hoàn tất.', True)
            return
        self.job_callbacks = success, failure
        self.job = BackgroundCall(action, self.job_signals)
        self.update_controls()
        self.pool.start(self.job)

    def job_done(self, result):
        success, _ = self.job_callbacks
        self.job = None
        if not self.closing:
            self.update_controls()
            success(result)
        else:
            self.close()

    def job_failed(self, message):
        _, failure = self.job_callbacks
        self.job = None
        if not self.closing:
            self.update_controls()
            failure(message) if failure else self.notice(message, True)
        else:
            self.close()

    def choose_import(self):
        accounts.import_file(self)

    def edit_records(self, records):
        if records:
            accounts.edit_accounts(self, records)

    def edit_selection(self):
        self.edit_records([item.account for item in self.table.selected()])

    def delete_selection(self):
        selected = [item.account for item in self.table.selected()]
        if not self.demo and any(self.browser.state(account.id) in {'OPEN', 'HIDDEN', 'OPENING', 'CLOSING'} for account in selected):
            self.notice('Đóng hồ sơ trình duyệt trước khi lưu trữ tài khoản.', True)
            return
        if selected:
            accounts.delete_accounts(self, selected)

    def columns(self):
        menu = QMenu(self)
        for index, caption in enumerate(HEADERS[1:], 1):
            action = menu.addAction(caption)
            action.setCheckable(True)
            action.setChecked(not self.table.isColumnHidden(index))
            action.toggled.connect(lambda checked, column=index: self.table.setColumnHidden(column, not checked))
        menu.exec(self.sender().mapToGlobal(self.sender().rect().bottomLeft()))

    def context_menu(self, point):
        index = self.table.indexAt(point)
        if not index.isValid():
            return
        item = self.table.item_at(index)
        menu = QMenu(self)
        menu.addAction('Chi tiết tài khoản', lambda: self.show_detail(item.account.id))
        if not item.account.demo and not item.account.archived:
            menu.addAction('Thiết lập xác thực', lambda: self.configure_auth(item.account))
        menu.addAction('Sửa tài khoản', lambda: self.edit_records([item.account]))
        menu.addAction('Sao chép email', lambda: QApplication.clipboard().setText(item.account.email))
        menu.addAction('Chọn dòng', lambda: self.table.account_model.set_checks([item.account.id], True))
        menu.exec(self.table.viewport().mapToGlobal(point))

    def export_menu(self):
        menu = QMenu(self)
        for key, title in [('selected', 'Đã chọn'), ('success', 'Hoàn tất'), ('failed', 'Có lỗi'), ('shown', 'Đang hiển thị')]:
            menu.addAction(title, lambda checked=False, kind=key: accounts.export_accounts(self, kind))
        control = self.actions['export']
        menu.exec(control.mapToGlobal(control.rect().bottomLeft()))

    def single(self):
        rows = self.table.selected()
        return rows[0] if len(rows) == 1 else None

    def checkout(self):
        item = self.single()
        if item:
            self.run(lambda: (self.session.commit(), payments.open_checkout(self, item)))

    def reconcile(self):
        item = self.single()
        if item:
            payments.reconcile(self, item)
            self.auto_push_google_sheet()

    def open_subscription(self):
        item = self.single()
        if item:
            self.run(lambda: subscriptions.open_subscription(self, item.account))

    def verify_selection(self):
        item = self.single()
        if item:
            self.verify_item(item)

    def verify_item(self, item):
        subscriptions.verify_subscription(self, item)
        self.auto_push_google_sheet()

    def check_offer(self):
        self.start_tasks('CHECK_OFFER', selection_only=self.demo)

    def open_offer_browser(self, account):
        state = self.browser.state(account.id)
        if state == 'OPEN':
            self.browser.focus(account.id)
        elif state not in {'OPENING', 'CLOSING'}:
            return self.navigate_browser(account, ACCOUNT_URL, interactive=True)

    def auth_summary_text(self, account):
        method_labels = {
            'AUTO': 'Tự động (phiên sẵn có / Credential Manager)',
            'EMAIL_PASSWORD': 'Email + Mật khẩu (Credential Manager)',
            'OWNER_INTERACTIVE': 'Đăng nhập trực tiếp qua trình duyệt',
        }
        method = getattr(account, 'auth_method', 'AUTO') or 'AUTO'
        vault = getattr(self.tasks.inspector, 'vault', None)
        state = vault.credential_status(account.profile_key, expected_email=account.email) if vault else 'UNAVAILABLE'
        vault_text = {
            'STORED': 'Windows Credential Manager: Đã có thông tin xác thực (ẩn mật khẩu)',
            'MISSING': 'Windows Credential Manager: Chưa có thông tin xác thực',
            'UNAVAILABLE': 'Windows Credential Manager: Không khả dụng',
        }[state]
        return f'Xác thực: {method_labels.get(method, method)} · {vault_text}'

    def configure_auth(self, account):
        vault = getattr(self.tasks.inspector, 'vault', None)
        state = vault.credential_status(account.profile_key, expected_email=account.email) if vault else 'UNAVAILABLE'
        has_pwd = state == 'STORED'
        form = Form(
            self,
            'Thiết lập xác thực',
            f'{account.email}\nMật khẩu (nếu nhập) chỉ lưu trong Windows Credential Manager — không hiển thị lại và không lưu vào SQLite, CSV hay nhật ký.',
        )
        vault_badge = label(
            {
                'STORED': 'Đã tồn tại thông tin xác thực (không hiển thị mật khẩu)',
                'MISSING': 'Chưa có thông tin xác thực trong Windows Credential Manager',
                'UNAVAILABLE': 'Windows Credential Manager không khả dụng trên hệ thống này',
            }[state],
            'muted', True,
        )
        method_box = choices([
            ('AUTO', 'Tự động (dùng phiên sẵn có hoặc mật khẩu đã lưu)'),
            ('EMAIL_PASSWORD', 'Email + Mật khẩu (tự đăng nhập nền qua Credential Manager)'),
            ('OWNER_INTERACTIVE', 'Đăng nhập trực tiếp qua trình duyệt (Google / MFA / QR)'),
        ], getattr(account, 'auth_method', 'AUTO') or 'AUTO')
        pwd_input = field(placeholder='Nhập mật khẩu mới để lưu/cập nhật (để trống nếu giữ nguyên)')
        pwd_input.setEchoMode(QLineEdit.EchoMode.Password)
        clear_pwd = QCheckBox('Xóa thông tin xác thực đã lưu trong Windows Credential Manager')
        clear_pwd.setEnabled(has_pwd)
        form.fields.addRow('Credential Manager', vault_badge)
        form.fields.addRow('Phương thức', method_box)
        form.fields.addRow('Mật khẩu CapCut', pwd_input)
        if has_pwd:
            form.fields.addRow('', clear_pwd)

        def sync_inputs(*_):
            can_pwd = state != 'UNAVAILABLE' and method_box.currentData() in {'AUTO', 'EMAIL_PASSWORD'} and not clear_pwd.isChecked()
            pwd_input.setEnabled(can_pwd)
            if not can_pwd:
                pwd_input.clear()

        method_box.currentIndexChanged.connect(sync_inputs)
        clear_pwd.toggled.connect(sync_inputs)
        sync_inputs()

        def save():
            chosen = method_box.currentData()
            secret = pwd_input.text() if pwd_input.isEnabled() else ''
            if clear_pwd.isChecked() and vault is not None:
                vault.delete_credential(account.profile_key)
                still_has_pwd = False
            elif secret:
                if vault is None or not vault.available():
                    raise WorkflowError('Windows Credential Manager không khả dụng.')
                vault.store_password(account.profile_key, account.email, secret)
                still_has_pwd = True
            else:
                still_has_pwd = has_pwd
            secret = ''
            if chosen == 'EMAIL_PASSWORD' and not still_has_pwd:
                raise WorkflowError('Nhập mật khẩu để lưu vào Windows Credential Manager cho chế độ Email + Mật khẩu.')
            self.workspace.set_auth_method(account.id, chosen)

        if form.show_for(save, 'Lưu xác thực'):
            self.saved('Đã lưu cấu hình xác thực an toàn.')

    def setup_account_session(self, account):
        def start():
            if self.tasks.start(self.workspace, [account.id], 'SETUP_SESSION', 1, 180):
                self.notice('Đăng nhập đúng tài khoản trong cửa sổ thiết lập. AccRe tự xác minh, lưu phiên và đọc lại trong nền.')
            else:
                raise WorkflowError('Đợi tác vụ đang chạy trước khi thiết lập phiên.')
        self.run(start)

    def navigate_browser(self, account, url, payment_id=None, interactive=False):
        values = self.session.values()
        request = self.browser.navigate(account, url, visible=interactive or values['browser_mode'] == 'Visible',
                                        timeout=values['timeout_seconds'])
        self.browser_requests[request] = (self.workspace, account.id, payment_id)
        if payment_id:
            self.checkout_windows.add(account.id)
        self.notice('Đang mở hồ sơ trình duyệt…')
        self.update_controls()
        return request

    def probe_connection(self, account):
        request = self.browser.probe(self.session.values()['timeout_seconds'])
        self.browser_requests[request] = (self.workspaces[False], account.id, None)
        self.notice('Đang kiểm tra kết nối TLS tới CapCut…')

    def confirm_identity(self, account):
        try:
            token = self.browser.observation_token(account.id)
        except WorkflowError as error:
            self.notice(str(error), True)
            return
        form = Form(self, 'Đối chiếu đăng nhập', f'Mở hồ sơ CapCut của {account.email} và đọc email trên trang chính thức.')
        observation = choices([('EMAIL', 'CapCut đang hiển thị email'), ('SIGNED_OUT', 'CapCut yêu cầu đăng nhập'),
                               ('EXPIRED', 'Phiên trước đó đã hết hiệu lực')])
        visible_email = field(placeholder='Nhập email đầy đủ, theo đúng trang CapCut')
        form.fields.addRow('Quan sát', observation)
        form.fields.addRow('Email hiển thị', visible_email)
        observation.currentIndexChanged.connect(lambda *_: visible_email.setEnabled(observation.currentData() == 'EMAIL'))

        def save():
            self.report_browser_identity(account, observation.currentData(), visible_email.text(), token)

        if form.show_for(save, 'Lưu đối chiếu'):
            finding = self.browser.identity_state(account.id)
            self.update_controls()
            self.notice('Cần email đầy đủ để đối chiếu.' if finding == 'UNCHECKED' else status(finding), finding != 'MATCHED')
            self.refresh_data()

    def report_browser_identity(self, account, observation, email, token):
        finding = self.browser.attest_identity(account, observation, email, token)
        service = self.workspaces[False]
        if finding != 'MATCHED' and account.id in self.checkout_windows:
            service.checkout_interrupted(account.id, 'Tài khoản hoặc phiên đăng nhập chưa khớp. Cần đối soát.')
        service.event('Đăng nhập', status(finding), account_id=account.id)
        self.refresh_data()
        self.update_controls()
        return finding

    def browser_changed(self, account_id, state, _message):
        self.table.account_model.set_session(account_id, self.browser.state(account_id),
                                             self.browser.identity_state(account_id))
        if account_id in self.checkout_windows and state in BROWSER_TERMINAL:
            self.checkout_windows.discard(account_id)
            if self.workspaces[False].checkout_interrupted(account_id, 'Cửa sổ thanh toán đã kết thúc. Cần đối soát.'):
                self.refresh_data()
        if self.closing:
            return
        if self.drawer.kind == 'browser':
            self.drawer.update_browser_sessions()
        if not self.demo and self.drawer.kind == 'detail' and self.drawer.identifier == account_id:
            self.show_detail(account_id)
        self.update_controls()

    def browser_completed(self, request, success, message):
        info = self.browser_requests.pop(request, None)
        if info:
            service, account_id, payment_id = info
            if payment_id and not success:
                try:
                    service.resolve_payment(payment_id, PaymentResult('UNKNOWN', 'Không xác nhận được phiên checkout. Cần đối soát.'))
                except WorkflowError:
                    pass
            try:
                service.event('Trình duyệt', message, 'INFO' if success else 'WARNING', account_id=account_id)
            except Exception as error:
                logging.error('Browser audit write failed: %s', type(error).__name__)
        if not self.closing:
            self.refresh_data()
            self.notice(message, not success)

    def start_tasks(self, kind=False, selection_only=False):
        def start():
            operation = kind if isinstance(kind, str) else self.kind.currentData()
            if operation is None:
                raise WorkflowError('Chọn tác vụ trước khi bắt đầu.')
            values = self.session.commit()
            if operation == 'CHECK_OFFER' and not self.demo:
                identifiers = [account.id for account in self.workspace.accounts(False) if account.status == 'ACTIVE']
            else:
                candidates = self.table.selected()
                if not candidates and not selection_only:
                    candidates = self.table.visible()
                identifiers = [item.account.id for item in candidates if not item.account.archived][:values['task_limit']]
            if not identifiers:
                raise WorkflowError('Danh sách không có tài khoản hợp lệ cho tác vụ.')
            if not self.tasks.start(self.workspace, identifiers, operation, values['worker_limit'], values['timeout_seconds']):
                raise WorkflowError('Chọn tài khoản phù hợp hoặc đợi tác vụ trước hoàn tất.')
            self.notice(f'Đang chuẩn bị {len(identifiers)} tác vụ · {status(operation)}.')
        self.run(start)

    def recover_tasks(self):
        def start():
            values = self.session.commit()
            if not self.tasks.start(self.workspace, [], '', values['worker_limit'], values['timeout_seconds'], recover=True):
                raise WorkflowError('Đợi đợt đang chạy hoàn tất.')
        self.run(start)

    def update_execution(self):
        state, kind, counts, latest = self.tasks.snapshot()
        busy = self.tasks.busy
        self.table.set_live_tasks(latest if busy else {})
        batch = not self.demo and self.kind.currentData() == 'CHECK_OFFER'
        no_accounts = not self.summary.get('total') if batch else (
            self.table.proxy.rowCount() == 0 or self.filter.currentData() == 'archived')
        start_block = ('Đợi công việc hiện tại hoàn tất.' if busy or self.job_active else
                       'Dừng khẩn cấp đang bật. Bấm Gỡ dừng khẩn cấp để khôi phục.' if self.summary.get('emergency') else
                       'Chọn tác vụ trước khi bắt đầu.' if self.kind.currentData() is None else
                       'Danh sách chưa có tài khoản đang theo dõi.' if no_accounts else '')
        self.start.setEnabled(not start_block)
        emergency = bool(self.summary.get('emergency'))
        self.emergency_button.setText('Gỡ dừng khẩn cấp' if emergency else 'Dừng khẩn cấp')
        self.emergency_button.setToolTip('Khôi phục theo thao tác của người dùng. Ngân sách vẫn được kiểm tra riêng.'
                                        if emergency else 'Dừng phân công tác vụ và khóa giao dịch mới.')
        self.start.setToolTip(start_block or ('Kiểm tra các tài khoản Live đang hoạt động.' if batch else
                                             'Chạy tác vụ cho các tài khoản đang chọn hoặc đang hiển thị.'))
        self.pause.setEnabled(state == 'RUNNING')
        self.pause.setVisible(busy and state == 'RUNNING')
        self.pause.setToolTip('Chỉ tạm dừng khi tác vụ đang chạy.')
        self.resume.setEnabled(state == 'PAUSED')
        self.resume.setVisible(busy and state == 'PAUSED')
        self.resume.setToolTip('Chỉ tiếp tục một đợt đã tạm dừng.')
        self.stop.setEnabled(busy and state != 'STOPPING')
        self.stop.setVisible(busy)
        self.stop.setToolTip('Cần có đợt tác vụ đang xử lý.')
        self.kind.setEnabled(not busy)
        self.recover_button.setVisible(bool(getattr(self, 'pending', 0)) and not busy)
        self.recover_button.setEnabled(not self.summary.get('emergency') and not self.job_active)
        total = sum(counts.values())
        terminal = sum(counts.get(key, 0) for key in TERMINAL)
        manual = sum(counts.get(key, 0) for key in ('MANUAL_REVIEW', 'UNKNOWN', 'VERIFICATION_REQUIRED', 'NEEDS_LOGIN'))
        self.progress.setValue(round(100 * terminal / total) if total else 0)
        self.progress.setVisible(busy)
        activity = (f'{status(kind)} · ' if kind else '') + status(state)
        short = f'{counts.get("SUCCESS", 0)}/{total} xong' + (
            f' · {counts.get("FAILED", 0)} lỗi' if counts.get('FAILED', 0) else ''
        ) + (f' · {manual} cần kiểm tra' if manual else '')
        self.execution_text.setText(f'{status(kind)} · {short}' if total else activity)
        self.execution_text.setToolTip(f'{activity}\n{total} tổng / {counts.get("RUNNING", 0)} chạy / {counts.get("SUCCESS", 0)} xong'
                                      f' / {counts.get("FAILED", 0)} lỗi / {manual} rà soát / {counts.get("CANCELLED", 0)} đã dừng'
                                      f' / {counts.get("PROVIDER_UNAVAILABLE", 0)} thiếu tích hợp')
        tone = 'danger' if self.summary.get('emergency') else ('busy' if busy or self.job_active else '')
        if self.health.property('tone') != tone:
            self.health.setProperty('tone', tone)
            self.health.style().unpolish(self.health)
            self.health.style().polish(self.health)
        self.health.setText('●  Dừng khẩn cấp' if self.summary.get('emergency') else
                            '●  Đang xử lý tệp' if self.job_active else f'●  {activity}' if busy else '●  Sẵn sàng')

    def poll(self):
        if self.closing:
            return
        state, _, counts, latest = self.tasks.snapshot()
        self.table.set_live_tasks(latest if self.tasks.busy else {})
        marker = (self.scope_epoch, state, counts, latest)
        if marker != self.last_counts:
            self.last_counts = marker
            self.refresh_data()
        self.update_controls()
        self.logs.update_events()

    def task_failed(self, message):
        self.notice(message, True)

    def task_finished(self):
        self.table.set_live_tasks({})
        if self.closing:
            self.close()
        else:
            self.refresh_data()
            self.update_controls()
            self.auto_push_google_sheet()

    def load_demo(self):
        if self.tasks.busy or self.job_active:
            self.notice('Đợi công việc hiện tại hoàn tất trước khi nạp mẫu.', True)
            return
        if not self.demo:
            self.scope.setCurrentIndex(self.scope.findData(True))
        service = self.workspace
        self.drawer.dismiss()
        self.background(lambda: seed_demo(service), lambda number: self.saved(f'Đã nạp {number} tài khoản mẫu.'))

    def toggle_emergency(self):
        if self.workspace.settings().emergency:
            self.clear_emergency()
        else:
            self.enable_emergency()

    def enable_emergency(self):
        def stop():
            self.tasks.stop()
            for service in self.workspaces.values():
                service.emergency(True)
            for account_id in tuple(self.checkout_windows):
                self.workspaces[False].checkout_interrupted(account_id, 'Đã dừng khẩn cấp khi cửa sổ thanh toán đang mở.')
                self.browser.close(account_id)
            self.summary['emergency'] = True
            self.update_controls()
        self.run(stop, 'Đã khóa checkout mới và dừng phân công tác vụ.')

    def clear_emergency(self):
        def clear():
            for service in self.workspaces.values():
                service.emergency(False)
            self.summary['emergency'] = False
            self.refresh_data()
        self.run(clear, 'Đã gỡ dừng khẩn cấp.')

    def backup_data(self):
        source = self.workspace.db.path
        path, _ = QFileDialog.getSaveFileName(self, 'Sao lưu SQLite', f'accre-{self.scope.currentText().lower()}.sqlite3',
                                               'Cơ sở dữ liệu (*.sqlite3)')
        if path:
            target = Path(path)
            if not target.suffix:
                target = target.with_suffix('.sqlite3')
            protected = {Path(str(service.db.path) + suffix).resolve() for service in self.workspaces.values()
                         for suffix in ('', '-wal', '-shm', '-journal')}
            if target.resolve() in protected:
                self.notice('Chọn tệp khác hai cơ sở dữ liệu đang dùng và các tệp phụ trợ.', True)
                return
            self.background(lambda: backup(source, target), lambda _: self.notice('Đã sao lưu và kiểm tra tính toàn vẹn.'))

    def restore_data(self):
        if self.tasks.busy or self.browser.active or self.browser_requests or self.job_active:
            self.notice('Dừng tác vụ và đóng các hồ sơ trình duyệt trước khi khôi phục.', True)
            return
        path, _ = QFileDialog.getOpenFileName(self, 'Khôi phục SQLite', '', 'Cơ sở dữ liệu (*.sqlite3)')
        if not path:
            return
        if QMessageBox.question(self, 'Khôi phục cơ sở dữ liệu', 'Khôi phục phạm vi đang mở? AccRe sẽ lưu bản sao trước khi thay dữ liệu.',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        service = self.workspace
        self.restoring = True

        def apply():
            saved = restore(service.db, path)
            service.recover()
            TaskStore(service).recover()
            return saved

        def loaded(saved):
            self.restoring = False
            self.session.load()
            self.apply_scope_theme()
            self.logs.reset()
            self.show_settings()
            self.saved(f'Đã khôi phục. Bản sao trước khi sửa · {saved.name}')

        def failed(message):
            self.restoring = False
            self.notice(message, True)

        self.background(apply, loaded, failed)

    def check_data(self):
        path = self.workspace.db.path

        def verify():
            with connection(path, True) as db:
                integrity(db)
        self.background(verify, lambda _: self.notice('SQLite và các khóa ngoại đều hợp lệ.'))

    def on_browser_stopped(self):
        self.browser_stopped = True
        if self.closing:
            self.close()

    def closeEvent(self, event):
        if not self.closing:
            self.closing = True
            self.persist_layout()
            self.poller.stop()
            self.notice_timer.stop()
            self.table.set_live_tasks({})
            self.tasks.stop()
            if self.browser.loop is None:
                self.browser_stopped = True
            else:
                self.browser.shutdown()
        if self.job or self.read_job or self.tasks.busy or not self.browser_stopped:
            self.health.setText('●  Đang đóng phiên…')
            event.ignore()
        else:
            # Completion signals can arrive while the emitting thread is still returning.
            self.tasks.join()
            if self.browser.thread is not None:
                self.browser.thread.join()
            self.pool.waitForDone()
            super().closeEvent(event)
