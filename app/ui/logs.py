import csv
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFrame, QMenu, QStyle, QStyledItemDelegate,
                               QTableView, QVBoxLayout)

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


class LogDelegate(QStyledItemDelegate):
    """Render colored severity pills and clean muted timestamps in the log table."""

    def __init__(self, panel, parent=None):
        super().__init__(parent)
        self.panel = panel

    def paint(self, painter, option, index):
        colors = self.panel.colors
        column = index.column()
        if not colors or column not in (0, 4):
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor(colors['selected']))
        elif option.features & option.ViewItemFeature.Alternate:
            painter.fillRect(option.rect, QColor(colors['alt']))
        else:
            painter.fillRect(option.rect, QColor(colors['surface']))

        text = str(index.data(Qt.ItemDataRole.DisplayRole) or '')
        if column == 0:
            # Show concise HH:MM:SS in compact side mode, full timestamp in wide bottom mode
            shown = text.split()[-1] if self.panel.compact_mode and ' ' in text else text
            font = QFont(option.font)
            font.setPixelSize(11)
            painter.setFont(font)
            painter.setPen(QColor(colors['muted']))
            painter.drawText(option.rect.adjusted(6, 4, -4, -4), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, shown)
            painter.restore()
            return

        tone_map = {
            'Thông tin': (colors.get('badge_bg', '#eff6ff'), colors.get('badge_fg', '#1d4ed8')),
            'Cảnh báo': (colors.get('mark', '#fffbeb'), colors.get('warn', '#b45309')),
            'Lỗi': (colors.get('danger_bg', '#fef2f2'), colors.get('danger', '#dc2626')),
        }
        bg_hex, fg_hex = tone_map.get(text, (colors.get('neutral_bg', '#f1f5f9'), colors.get('muted', '#64748b')))
        font = QFont(option.font)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        pill_h = 20
        pill_w = min(option.rect.width() - 8, painter.fontMetrics().horizontalAdvance(text) + 14)
        pill_rect = QRectF(option.rect.x() + 4, option.rect.y() + 5, pill_w, pill_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg_hex))
        painter.drawRoundedRect(pill_rect, 10, 10)
        painter.setPen(QColor(fg_hex))
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


class LogPanel(QFrame):
    def __init__(self, window):
        super().__init__()
        self.setObjectName('logCard')
        self.window = window
        self.events = []
        self.clear_to = 0
        self.colors = {}
        self.compact_mode = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = row(4)
        header.addWidget(label('Nhật ký', 'sectionTitle'))
        self.count_label = label('0', 'pill')
        header.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch()
        self.layout_button = button('Đặt dưới', self.window.toggle_log_layout, ghost=True,
                                    tip='Chuyển nhật ký sang ngang phía dưới hoặc tách 2 cột cạnh bảng')
        header.addWidget(self.layout_button)
        actions = button('Thao tác', ghost=True, tip='Sao chép, xuất CSV hoặc xóa hiển thị nhật ký')
        actions_menu = QMenu(actions)
        actions_menu.addAction('Sao chép nhật ký', self.copy)
        actions_menu.addAction('Xuất nhật ký ra CSV', self.export)
        actions_menu.addAction('Xóa hiển thị nhật ký', self.clear)
        actions.setMenu(actions_menu)
        header.addWidget(actions)
        layout.addLayout(header)

        filters = row(6)
        self.search = field(placeholder='Tìm trong nhật ký…')
        self.search.setProperty('role', 'search')
        self.search.textChanged.connect(self.render)
        filters.addWidget(self.search, 1)
        self.severity = choices([('', 'Tất cả mức'), ('INFO', 'Thông tin'), ('WARNING', 'Cảnh báo'), ('ERROR', 'Lỗi')])
        self.severity.currentIndexChanged.connect(self.render)
        filters.addWidget(self.severity)
        self.follow = QCheckBox('Tự cuộn')
        self.follow.setChecked(True)
        self.follow.toggled.connect(lambda enabled: self.table.scrollToBottom() if enabled else None)
        filters.addWidget(self.follow)
        layout.addLayout(filters)

        self.table = QTableView()
        self.model = RowsModel(HEADERS, self)
        self.table.setModel(self.model)
        self.table.setItemDelegate(LogDelegate(self, self.table))
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.set_compact_mode(True)
        layout.addWidget(self.table, 1)
        self.setMinimumWidth(300)
        self.setMinimumHeight(170)

    def set_colors(self, colors):
        self.colors = colors
        self.table.viewport().update()

    def set_compact_mode(self, compact):
        self.compact_mode = compact
        self.layout_button.setText('Đặt dưới' if compact else 'Tách 2 cột')
        for col in (1, 2, 3):
            self.table.setColumnHidden(col, compact)
        if compact:
            self.table.setColumnWidth(0, 68)
            self.table.setColumnWidth(4, 78)
        else:
            for column, width in enumerate((145, 76, 56, 150, 86)):
                self.table.setColumnWidth(column, width)
        self.table.resizeRowsToContents()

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
        self.count_label.setText(str(len(rows)))
        self.table.resizeRowsToContents()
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
