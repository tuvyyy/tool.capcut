from datetime import timezone
from zoneinfo import ZoneInfo

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QVBoxLayout)

from app.core.budget_manager import local_day
from app.core.quote import VND, quote_input
from app.core.state_machine import OfferState, State, VERIFIED_CANCELLATION, WorkflowError


STATE_LABELS = {
    'SETUP_SESSION': 'Thiết lập phiên', 'PROFILE_NOT_CREATED': 'Chưa tạo hồ sơ',
    'PROFILE_CREATED': 'Đã tạo hồ sơ', 'NOT_AUTHENTICATED': 'Cần thiết lập đăng nhập',
    'NO_AUTH_SOURCE': 'Chưa có nguồn xác thực', 'INVALID_CREDENTIALS': 'Sai mật khẩu',
    'OTP_REQUIRED': 'Yêu cầu OTP / MFA', 'TECHNICAL_ERROR': 'Lỗi kỹ thuật',
    'MFA_REQUIRED': 'Yêu cầu xác thực nhiều bước', 'CAPTCHA_REQUIRED': 'Yêu cầu CAPTCHA',
    'SESSION_VALID': 'Phiên hợp lệ', 'SESSION_EXPIRED': 'Phiên hết hiệu lực',
    'PROFILE_BUSY': 'Hồ sơ đang sử dụng', 'IDENTITY_MISMATCH': 'Sai danh tính',
    'ACCESS_RESTRICTED': 'Truy cập bị hạn chế', 'SESSION_UNKNOWN': 'Chưa xác định phiên',
    'PENDING': 'Chờ xử lý', 'PAYMENT_PENDING': 'Chờ đối soát', 'PAID': 'Đã thanh toán',
    'PRO_VERIFIED': 'Đã xác minh Pro', 'CANCEL_PENDING': 'Đang chờ xác minh hủy',
    'CANCEL_VERIFIED': 'Đã xác minh hủy', 'COMPLETED': 'Hoàn tất', 'PAYMENT_FAILED': 'Thanh toán lỗi',
    'PAYMENT_UNKNOWN': 'Chưa rõ thanh toán', 'PRO_NOT_VERIFIED': 'Chưa xác minh Pro',
    'CANCEL_FAILED': 'Hủy thất bại', 'CANCEL_UNKNOWN': 'Chưa rõ trạng thái hủy', 'MANUAL_REVIEW': 'Cần kiểm tra',
    'QUEUED': 'Trong hàng đợi', 'PROCESSING': 'Đang đối soát', 'FAILED': 'Thất bại', 'UNKNOWN': 'Chưa rõ',
    'REMOVED': 'Đã bỏ khỏi hàng đợi', 'ACTIVE': 'Hoạt động', 'INACTIVE': 'Tạm ngưng', 'REVIEW': 'Cần kiểm tra',
    'NO_OFFER': 'Không ưu đãi', 'OFFER_AVAILABLE': 'Có ưu đãi', 'OFFER_EXPIRED': 'Hết hạn',
    'ALREADY_PRO': 'Đã có Pro', 'CHECK_FAILED': 'Kiểm tra lỗi', 'OPEN': 'Đang mở', 'OPENING': 'Đang khởi chạy',
    'HIDDEN': 'Đang mở nền', 'CLOSED': 'Đã đóng', 'CLOSING': 'Đang đóng', 'TIMEOUT': 'Hết thời gian',
    'CRASHED': 'Trình duyệt gặp sự cố', 'ERROR': 'Lỗi', 'RUNNING': 'Đang chạy', 'PAUSED': 'Tạm dừng',
    'SUCCESS': 'Thành công', 'CANCELLED': 'Đã dừng', 'CHECK_ACCOUNT': 'Kiểm tra dữ liệu',
    'CHECK_OFFER': 'Kiểm tra ưu đãi', 'CHECK_CHECKOUT': 'Đọc checkout',
    'RECOVERY': 'Phục hồi hàng đợi', 'STARTING': 'Đang chuẩn bị',
    'VERIFICATION_REQUIRED': 'Cần xác minh phiên', 'PROVIDER_UNAVAILABLE': 'Thiếu tích hợp',
    'IDLE': 'Sẵn sàng', 'DONE': 'Đã chạy xong', 'STOPPING': 'Đang dừng', 'STOPPED': 'Đã dừng',
    'ON': 'Đang bật', 'OFF': 'Đã tắt', 'UNVERIFIED': 'Chưa xác minh',
    'UNCHECKED': 'Chưa đối chiếu đăng nhập', 'MATCHED': 'Đã đối chiếu đúng tài khoản',
    'SIGNED_OUT': 'Người dùng báo đã đăng xuất', 'WRONG_ACCOUNT': 'Người dùng báo sai tài khoản',
    'EXPIRED': 'Người dùng báo phiên hết hiệu lực', 'REQUESTED': 'Đã yêu cầu hủy',
    'ASSISTED': 'Người dùng đối chiếu', 'SIMULATION': 'Mô phỏng', 'LEGACY': 'Dữ liệu trước V4',
    'NOT_CHECKED': 'Chưa kiểm tra', 'PUBLIC_PRICE_ONLY': 'Chỉ có giá công khai',
    'IDENTITY_UNVERIFIED': 'Chưa đối chiếu email', 'IDENTITY_MISMATCH': 'Email không khớp',
    'OFFER_FOUND': 'Có ưu đãi riêng', 'NO_OFFER_FOUND': 'Không thấy ưu đãi', 'NEEDS_MANUAL_REVIEW': 'Chưa gắn kết quả',
    'VALID': 'Phiên hợp lệ', 'NEEDS_LOGIN': 'Chưa đăng nhập', 'ACCESS_DENIED': 'Bị từ chối truy cập',
    'EXACT': 'EXACT (đầy đủ)', 'MASKED_EMAIL': 'MASKED_EMAIL (chỉ đọc)', 'MISMATCH': 'MISMATCH (không khớp)',
    'MODAL_DISPLAY': 'Giá modal (chưa phải checkout)', 'CHECKOUT_FINAL': 'Giá cuối checkout',
    'PRICE_UNKNOWN': 'Chưa xác minh giá cuối', 'CHECKOUT_RESTRICTED': 'Checkout bị hạn chế',
}

OFFER_ACTIONS = {
    'IDENTITY_UNVERIFIED': 'Phiên này trước đây chưa được đối chiếu email.',
    'IDENTITY_MISMATCH': 'Đăng nhập đúng tài khoản CapCut rồi đối chiếu lại email.',
    'NEEDS_MANUAL_REVIEW': 'Lượt kiểm tra cũ chưa lưu kết quả.',
    'PUBLIC_PRICE_ONLY': 'Chưa có kết quả đọc giá theo tài khoản.',
}


def status(value):
    return STATE_LABELS.get(value, value)


def task_status(value, kind):
    if value == 'SUCCESS':
        return 'Đã kiểm tra SQLite' if kind == 'CHECK_ACCOUNT' else 'Đã đọc dữ liệu'
    if value == 'FAILED' and kind == 'CHECK_OFFER':
        return 'Lỗi đọc dữ liệu'
    return status(value)


def money(value):
    return '—' if value is None else f'{value:,} ₫'.replace(',', '.')


def quote_money(value, currency):
    if value is None or currency == VND:
        return money(value)
    return f'{quote_input(value, currency)} {currency}'


def date_text(value):
    return value.strftime('%d/%m/%Y') if value else '—'


def time_text(value, full=False):
    if not value:
        return '—'
    local = value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo('Asia/Ho_Chi_Minh'))
    return local.strftime('%d/%m/%Y %H:%M:%S' if full else '%d/%m %H:%M')


def offer_state(account):
    if account.offer_state == OfferState.OFFER_AVAILABLE and account.offer_expires_on and account.offer_expires_on < local_day():
        return OfferState.OFFER_EXPIRED
    return account.offer_state


def subscription_label(account):
    if account.expires_on:
        return 'Pro' if account.expires_on >= local_day() else 'Hết hạn Pro'
    if account.offer_state == OfferState.ALREADY_PRO:
        return 'Pro'
    if account.state in {State.PAID, State.PRO_NOT_VERIFIED}:
        return 'Chờ Pro'
    return 'Miễn phí'


def cancellation_label(account):
    if account.renewal_status == 'OFF' and account.state in VERIFIED_CANCELLATION and account.cancel_verified_at:
        return 'Đã tắt'
    if account.renewal_status in {'ON', 'UNKNOWN'}:
        return status(account.renewal_status)
    if account.offer_state == OfferState.ALREADY_PRO or account.state in {
        State.PAID, State.PRO_VERIFIED, State.PRO_NOT_VERIFIED, State.CANCEL_PENDING, State.CANCEL_FAILED, State.CANCEL_UNKNOWN,
    }:
        return 'Cần xác minh'
    return '—'


def label(text='', role='', wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if role:
        widget.setObjectName(role)
    return widget


def row(spacing=6):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    return layout


def button(text, callback=None, primary=False, tip='', ghost=False):
    widget = QPushButton(text)
    widget.setMinimumHeight(34)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if primary:
        widget.setProperty('primary', True)
    if ghost:
        widget.setProperty('ghost', True)
    if tip:
        widget.setToolTip(tip)
    if callback is not None:
        widget.clicked.connect(callback)
    return widget


def pill(text, tone=''):
    widget = label(text, 'pill')
    if tone:
        widget.setProperty('tone', tone)
    return widget


def choices(values, current=None):
    widget = QComboBox()
    for value, description in values:
        widget.addItem(description, value)
        if value == current:
            widget.setCurrentIndex(widget.count() - 1)
    return widget


def field(value='', placeholder=''):
    widget = QLineEdit()
    widget.setText(str(value) if value is not None else '')
    widget.setPlaceholderText(placeholder)
    widget.setClearButtonEnabled(True)
    return widget


def numeric(minimum, maximum, value=0):
    widget = QSpinBox()
    widget.setRange(minimum, maximum)
    widget.setGroupSeparatorShown(maximum >= 10000)
    widget.setValue(value)
    widget.setKeyboardTracking(False)
    widget.setMinimumHeight(28)
    widget.setMinimumWidth(widget.minimumSizeHint().width() + 8)
    return widget


class RowsModel(QAbstractTableModel):
    def __init__(self, headers, parent=None):
        super().__init__(parent)
        self.headers = headers
        self.rows = []

    def replace(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.rows[index.row()][index.column()]
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return None


class Form(QDialog):
    def __init__(self, parent, title, description=''):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(425)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        layout.addWidget(label(title, 'sectionTitle'))
        if description:
            layout.addWidget(label(description, 'muted', True))
        self.fields = QFormLayout()
        self.fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(self.fields)
        self.error = label('', 'warning', True)
        self.error.hide()
        layout.addWidget(self.error)
        self.actions = row()
        self.actions.addStretch()
        self.actions.addWidget(button('Quay lại', self.reject))
        self.submit = button('Lưu', self._submit, True)
        self.actions.addWidget(self.submit)
        layout.addLayout(self.actions)

    def show_for(self, callback, action='Lưu'):
        self.callback = callback
        self.submit.setText(action)
        result = self.exec() == QDialog.DialogCode.Accepted
        self.deleteLater()
        return result

    def _submit(self):
        try:
            self.callback()
        except (WorkflowError, ValueError, OSError) as error:
            self.error.setText(str(error))
            self.error.show()
        else:
            self.accept()
