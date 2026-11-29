import csv
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QFrame, QTableView, QVBoxLayout

from app.core.offer_check import OfferCheckStatus
from app.core.security import redact
from app.core.state_machine import OfferState
from app.services.account_files import safe_csv
from app.ui.common import OFFER_ACTIONS, RowsModel, button, choices, field, label, row, status, time_text


HEADERS = ('Thời gian', 'Mã tài khoản', 'Luồng', 'Tác vụ / nhóm', 'Mức độ', 'Nội dung')
LEVELS = {'INFO': 'Thông tin', 'WARNING': 'Cảnh báo', 'ERROR': 'Lỗi'}


def display_message(event):
    message = redact(event.message)
    if event.category != 'Ưu đãi':
        return message
    prefix = 'Kiểm tra giá · '
    if message.startswith(prefix):
        finding = message[len(prefix):].rstrip('.')
        if finding in OfferCheckStatus:
            return f'{status(finding)}. {OFFER_ACTIONS.get(finding, "")}'.rstrip()
    prefix = 'Đã ghi nhận '
    if message.startswith(prefix):
        finding = message[len(prefix):].rstrip('.')
        if finding in OfferState:
            return f'Đã ghi nhận · {status(finding)}.'
    return message


def write_log(path, rows):
    target = Path(path)
    with NamedTemporaryFile(dir=target.parent, mode='w', newline='', encoding='utf-8-sig', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            writer = csv.writer(stream)
            writer.writerow(HEADERS)
            writer.writerows([safe_csv(redact(value)) for value in event] for event in rows)
        except Exception:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


class LogPanel(QFrame):
    def __init__(self, window):
        super().__init__()
        self.setObjectName('logCard')
        self.window = window
        self.events = []
        self.clear_to = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        toolbar = row(8)
        toolbar.addWidget(label('Nhật ký hoạt động', 'sectionTitle'))
        self.search = field(placeholder='Tìm trong nhật ký…')
        self.search.textChanged.connect(self.render)
        toolbar.addWidget(self.search, 1)
        self.severity = choices([('', 'Tất cả mức'), ('INFO', 'Thông tin'), ('WARNING', 'Cảnh báo'), ('ERROR', 'Lỗi')])
        self.severity.currentIndexChanged.connect(self.render)
        toolbar.addWidget(self.severity)
        self.follow = QCheckBox('Tự cuộn')
        self.follow.setChecked(True)
        self.follow.toggled.connect(lambda enabled: self.table.scrollToBottom() if enabled else None)
        toolbar.addWidget(self.follow)
        toolbar.addWidget(button('Sao chép', self.copy, ghost=True, tip='Sao chép các dòng đã chọn hoặc đang hiển thị'))
        toolbar.addWidget(button('Xuất CSV', self.export, ghost=True))
        toolbar.addWidget(button('Xóa hiển thị', self.clear, ghost=True, tip='Giữ lại lịch sử trong SQLite'))
        layout.addLayout(toolbar)
        self.table = QTableView()
        self.model = RowsModel(HEADERS, self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((150, 96, 61, 165, 90)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)
        self.setMinimumHeight(110)

    def update_events(self, force=False):
        events = self.window.workspace.activities(350)
        if force or (events and (not self.events or self.events[0].id != events[0].id)):
            self.events = events
            self.render()

    def reset(self):
        self.clear_to = 0
        self.update_events(True)

    def render(self, *_):
        query = self.search.text().strip().casefold()
        level = self.severity.currentData()
        rows = []
        for event in reversed(self.events):
            if event.id <= self.clear_to or (level and event.level != level):
                continue
            values = (time_text(event.created_at, True), str(event.account_id or '—'), event.worker_id or '—',
                      f'{event.category} · {event.task_id[:8]}' if event.task_id else event.category,
                      LEVELS.get(event.level, event.level), display_message(event))
            if query in ' '.join(values).casefold():
                rows.append(values)
        scroll = self.table.verticalScrollBar()
        previous = scroll.value()
        self.model.replace(rows)
        if self.follow.isChecked():
            self.table.scrollToBottom()
        else:
            scroll.setValue(previous)

    def selected(self):
        rows = [self.model.rows[index.row()] for index in self.table.selectionModel().selectedRows()]
        return rows or list(self.model.rows)

    def copy(self):
        QApplication.clipboard().setText('\n'.join('\t'.join(event) for event in self.selected()))

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Xuất nhật ký đã lọc', 'accre-nhat-ky.csv', 'CSV (*.csv)')
        if path:
            if not Path(path).suffix:
                path += '.csv'
            rows = self.selected()
            self.window.background(lambda: write_log(path, rows), lambda _: self.window.notice('Đã xuất nhật ký.'))

    def clear(self):
        self.clear_to = self.events[0].id if self.events else 0
        self.render()
