from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QHeaderView, QMessageBox,
                               QTableView, QVBoxLayout)

from app.core.security import normalize_email, safe_text
from app.core.state_machine import State, WorkflowError
from app.services.account_files import PRIVATE_HEADERS, load_source, preview_source, write_accounts
from app.ui.account_table import FAILURES
from app.ui.common import Form, RowsModel, button, choices, field, label, row, status


class ImportDialog(QDialog):
    def __init__(self, window, source, service):
        super().__init__(window)
        self.window = window
        self.service = service
        self.source = source
        self.records = []
        self.setWindowTitle('Xem trước tệp nhập')
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(680, 440)
        layout = QVBoxLayout(self)
        layout.addWidget(label('Ánh xạ cột và kiểm tra dữ liệu', 'sectionTitle'))
        header, self.guesses = source.mappings()
        self.header = QCheckBox('Dòng đầu là tiêu đề')
        self.header.setChecked(header)
        layout.addWidget(self.header)
        self.form = QFormLayout()
        self.selectors = [choices([]) for _ in range(3)]
        for name, widget in zip(('Email *', 'Ghi chú', 'Nhãn'), self.selectors):
            self.form.addRow(name, widget)
        layout.addLayout(self.form)
        self.header.toggled.connect(self.fill_columns)
        self.summary = label('', 'muted', True)
        layout.addWidget(self.summary)
        self.model = RowsModel(('Dòng', 'Email đã kiểm tra', 'Kết quả', 'Lý do'), self)
        table = QTableView()
        table.setModel(self.model)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        for index, width in enumerate((60, 195, 82)):
            table.setColumnWidth(index, width)
        layout.addWidget(table, 1)
        actions = row()
        actions.addStretch()
        self.preview_button = button('Xem trước', self.preview)
        self.commit_button = button('Nhập dòng hợp lệ', self.commit, True)
        actions.addWidget(button('Đóng', self.reject))
        actions.addWidget(self.preview_button)
        actions.addWidget(self.commit_button)
        layout.addLayout(actions)
        for widget in self.selectors:
            widget.currentIndexChanged.connect(self.invalidate)
        self.fill_columns()

    def fill_columns(self):
        for widget, default in zip(self.selectors, self.guesses):
            widget.blockSignals(True)
            widget.clear()
            widget.addItem('Bỏ qua', None)
            for index in range(self.source.width):
                name = self.source.headers[index] if self.header.isChecked() and index < len(self.source.headers) else ''
                private = any(fragment in name.casefold() for fragment in PRIVATE_HEADERS)
                if not private:
                    widget.addItem(f'Cột {index + 1}' + (f' · {name[:42]}' if name else ''), index)
            chosen = widget.findData(default)
            widget.setCurrentIndex(max(chosen, 0))
            widget.blockSignals(False)
        self.invalidate()

    def invalidate(self, *_):
        self.records = []
        self.commit_button.setEnabled(False)
        self.summary.setText('Xem trước để kiểm tra email trùng, trường thiếu và lỗi từng dòng.')

    def preview(self):
        mapping = tuple(widget.currentData() for widget in self.selectors)
        header = self.header.isChecked()
        self.preview_button.setEnabled(False)
        self.header.setEnabled(False)
        for widget in self.selectors:
            widget.setEnabled(False)
        self.summary.setText('Đang kiểm tra tệp…')

        def enabled():
            self.preview_button.setEnabled(True)
            self.header.setEnabled(True)
            for widget in self.selectors:
                widget.setEnabled(True)

        def show(data):
            if not self.isVisible():
                return
            enabled()
            self.records, lines = data
            self.model.replace(lines)
            valid = len(self.records)
            skipped = sum(line[2] == 'Trùng' for line in lines)
            self.summary.setText(f'{valid} hợp lệ · {skipped} trùng · {len(lines) - valid - skipped} lỗi')
            self.commit_button.setEnabled(bool(self.records))

        def failed(message):
            if self.isVisible():
                enabled()
                self.summary.setText(message)
                self.commit_button.setEnabled(False)

        self.window.background(lambda: preview_source(self.source, mapping, header, self.service.account_emails(),
                                                      self.service.demo), show, failed)

    def commit(self):
        if self.records:
            records = self.records
            self.accept()
            self.window.background(lambda: self.service.add_accounts(records, self.service.demo),
                                   lambda counts: self.window.saved(f'Đã nhập {counts[0]} · Trùng {counts[1]} · Lỗi {counts[2]}.'))


def import_file(window):
    path, _ = QFileDialog.getOpenFileName(window, 'Nhập tài khoản', '', 'Danh sách (*.txt *.csv *.xlsx)')
    if not path:
        return
    service = window.workspace

    def opened(source):
        window.import_dialog = ImportDialog(window, source, service)
        window.import_dialog.open()
        window.import_dialog.preview()

    window.background(lambda: load_source(path), opened)


def add_account(window):
    description = 'Simulation dùng địa chỉ @demo.example.' if window.demo else 'Nhập email tài khoản bạn được phép quản lý.'
    dialog = Form(window, 'Thêm tài khoản', description)
    email, notes, tags = field(placeholder='email@example.com'), field(), field()
    dialog.fields.addRow('Email', email)
    dialog.fields.addRow('Nhãn', tags)
    dialog.fields.addRow('Ghi chú', notes)

    def save():
        address = normalize_email(email.text())
        if window.demo != address.endswith('@demo.example'):
            raise WorkflowError('Email không thuộc chế độ đang mở.')
        _, duplicate, _ = window.workspace.add_accounts([
            (address, safe_text(notes.text()), safe_text(tags.text(), 160))], window.demo)
        if duplicate:
            raise WorkflowError('Email đã tồn tại. Nếu đã lưu trữ, có thể khôi phục trong bảng.')

    if dialog.show_for(save, 'Thêm'):
        window.saved('Đã thêm tài khoản. Mở Chi tiết → Thiết lập phiên đăng nhập cho tài khoản mới.'
                     if not window.demo else 'Đã thêm tài khoản.')


def edit_accounts(window, records):
    single = records[0] if len(records) == 1 else None
    dialog = Form(window, 'Sửa tài khoản', single.email if single else f'Chỉnh sửa {len(records)} tài khoản.')
    values = [(value, status(value)) for value in ('ACTIVE', 'INACTIVE', 'REVIEW')]
    if single is None:
        values.insert(0, (None, 'Giữ trạng thái hiện tại'))
    account_status = choices(values, single.status if single else None)
    tags, note = field(single.tags if single else ''), field(single.notes if single else '')
    update_tags, update_note = QCheckBox('Thay nhãn đã có'), QCheckBox('Thay ghi chú đã có')
    dialog.fields.addRow('Trạng thái', account_status)
    for name, widget, option in [('Nhãn', tags, update_tags), ('Ghi chú', note, update_note)]:
        if single is None:
            widget.setEnabled(False)
            option.toggled.connect(widget.setEnabled)
            dialog.fields.addRow(option)
        dialog.fields.addRow(name, widget)

    def save():
        window.workspace.update_accounts([record.id for record in records], account_status.currentData(),
                                         note.text() if note.isEnabled() else None,
                                         tags.text() if tags.isEnabled() else None)
    if dialog.show_for(save):
        window.saved('Đã cập nhật tài khoản.')


def delete_accounts(window, records):
    archived = not all(record.archived for record in records)
    service = window.workspace
    if archived:
        answer = QMessageBox.question(window, 'Lưu trữ tài khoản',
                                      f'Bỏ {len(records)} mục khỏi danh sách đang làm việc? Có thể khôi phục từ bộ lọc Đã lưu trữ.',
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
    window.background(lambda: service.archive_accounts([record.id for record in records], archived),
                      lambda _: window.saved('Đã lưu trữ lựa chọn.' if archived else 'Đã khôi phục lựa chọn.'))


def export_accounts(window, kind):
    if kind == 'selected':
        items = window.table.selected()
    elif kind == 'success':
        items = [item for item in window.table.account_model.rows if item.account.state == State.COMPLETED and
                 item.payment and item.payment.status == 'PAID' and item.account.cancel_verified_at]
    elif kind == 'failed':
        items = [item for item in window.table.account_model.rows if item.account.state in FAILURES or
                 (item.task and item.task[0] == 'FAILED')]
    else:
        items = window.table.visible()
    if not items:
        window.notice('Danh sách xuất đang trống.', True)
        return
    path, chosen = QFileDialog.getSaveFileName(window, 'Xuất tài khoản', 'accre-tai-khoan',
                                               'Excel (*.xlsx);;CSV (*.csv);;Văn bản (*.txt)')
    if not path:
        return
    if not Path(path).suffix:
        path += chosen[chosen.index('*.') + 1:-1]
    records = [item.account for item in items]
    inspections = {item.account.id: item.inspection for item in items if item.inspection is not None}
    tasks = {item.account.id: item.task for item in items if item.task is not None}
    window.background(lambda: write_accounts(path, records, inspections, tasks),
                      lambda _: window.saved(f'Đã xuất {len(records)} tài khoản.'))
