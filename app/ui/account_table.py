from dataclasses import dataclass

from PySide6.QtCore import QModelIndex, QRectF, QSortFilterProxyModel, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QTableView

from app.core.budget_manager import local_day
from app.core.quote import PERIODS
from app.core.state_machine import OfferState, State, VERIFIED_CANCELLATION
from app.ui.common import (RowsModel, cancellation_label, date_text, offer_state, quote_money, status,
                           subscription_label, task_status, time_text)


HEADERS = ('✓', 'STT', 'Email', 'Tài khoản', 'Ưu đãi', 'Giá mua', 'Gia hạn', 'Gói',
           'Thanh toán', 'Tự gia hạn', 'Hết hạn', 'Tác vụ', 'Kiểm tra lúc', 'Thao tác', 'Phiên Live',
           'Tên gói', 'Tiền tệ', 'Chu kỳ', 'Nguồn dữ liệu', 'Xác minh danh tính')
WIDTHS = (40, 44, 224, 96, 120, 88, 86, 84, 110, 102, 98, 144, 104, 86, 146, 100, 70, 96, 130, 138)
DEFAULT_HIDDEN_COLUMNS = frozenset({1, 3, 8, 9, 10, 12, 15, 16, 17, 18, 19})
SESSION_COLUMN = 14
TASK_COLUMN = 11
ACTION_COLUMN = 13
PILL_COLUMNS = frozenset({4, 7, TASK_COLUMN, SESSION_COLUMN, 19})
LIVE_STAGE_LABELS = {
    'QUEUED': 'Chờ lượt…',
    'PROFILE_RESOLVED': 'Mở hồ sơ…',
    'AUTH_STARTED': 'Đang đăng nhập…',
    'AUTH_COMPLETED': 'Xác thực xong…',
    'BROWSER_STARTED': 'Khởi chạy nền…',
    'PAGE_LOADED': 'Đang tải trang…',
    'SESSION_CHECKED': 'Kiểm tra phiên…',
    'IDENTITY_CHECKED': 'Xác minh email…',
    'MEMBERSHIP_READ': 'Đọc gói & giá…',
    'BROWSER_CLOSED': 'Lưu phiên…',
    'DATA_SAVED': 'Đang lưu…',
}
SESSION_LABELS = {'UNCHECKED': 'Chưa đối chiếu', 'MATCHED': 'Đã đối chiếu', 'SIGNED_OUT': 'Chưa đăng nhập',
                  'WRONG_ACCOUNT': 'Sai tài khoản', 'EXPIRED': 'Phiên hết hiệu lực'}
FAILURES = {State.PAYMENT_FAILED, State.PRO_NOT_VERIFIED, State.CANCEL_FAILED,
            State.PAYMENT_UNKNOWN, State.CANCEL_UNKNOWN, State.MANUAL_REVIEW}
RECONCILE = {'PROCESSING', 'UNKNOWN'}


@dataclass(slots=True)
class AccountRow:
    account: object
    payment: object
    task: tuple | None
    offer: str
    attention: bool
    text: tuple
    sort: tuple
    search: str
    inspection: object | None = None
    is_stale: bool = False


def _source_summary(result):
    if result.price_scope == 'MODAL_DISPLAY':
        return 'Modal (chỉ đọc)'
    if result.price_scope == 'CHECKOUT_FINAL':
        return 'Checkout'
    return result.source[:26] if result.source else 'UNKNOWN'


def build_rows(accounts, payments, tasks, inspections=None):
    rows = []
    inspections = inspections or {}
    for num, account in enumerate(accounts, 1):
        offer = offer_state(account)
        result = inspections.get(account.id) if not account.demo else None
        check = status(offer) if account.demo else 'Chưa đọc tự động'
        payment = payments.get(account.id)
        pay_status = payment.status if payment is not None else '—'
        task = tasks.get(account.id)
        stale = bool(result and (getattr(result, 'is_stale', False) or
                     (task and task[1] in {'CHECK_OFFER', 'CHECK_CHECKOUT', 'SETUP_SESSION'} and task[0] != 'SUCCESS')))
        cancellation = cancellation_label(account)
        attention = cancellation in {'Cần xác minh', 'Đang bật', 'Chưa rõ'} or pay_status in RECONCILE or account.state in FAILURES
        checked = max(filter(None, (account.checked_at, account.offer_checked_at, account.renewal_checked_at)), default=None)
        task_text = task_status(*task[:2]) if task else '—'
        if task and task[0] == 'RUNNING' and len(task) > 2 and task[2]:
            task_text = LIVE_STAGE_LABELS.get(task[2], 'Đang xử lý…')
        elif task and task[0] == 'QUEUED':
            task_text = 'Chờ lượt…'
        subscription = subscription_label(account)
        price, renewal, currency = account.offer_price, account.renewal_price, account.offer_currency
        expires = account.expires_on
        plan_name = account.plan if account.demo else 'UNKNOWN'
        currency_display = currency if account.demo else 'UNKNOWN'
        period_display = PERIODS.get(account.offer_billing_period, 'UNKNOWN') if account.demo else 'UNKNOWN'
        source_display = status(account.offer_origin) if account.demo else 'UNKNOWN'
        identity_display = '—' if account.demo else 'UNKNOWN'
        if not account.demo:
            subscription = 'Chưa xác minh'
            price = renewal = checked = expires = None
            if result:
                check = ('Có ưu đãi' if result.promotion == 'FOUND' else
                         'Không có ưu đãi' if result.promotion == 'ABSENT' else
                         'Đã có Pro' if result.membership in {'PRO', 'ULTRA', 'TEAMS'} else
                         'Chưa thấy ưu đãi')
                subscription = {'FREE': 'Miễn phí', 'PRO': 'Pro', 'STANDARD': 'Standard',
                                'TEAMS': 'Teams', 'ULTRA': 'Ultra'}.get(result.membership, 'UNKNOWN')
                observed_price = result.purchase_price if result.purchase_price is not None else result.offer_price
                price, renewal, currency, checked = observed_price, result.renewal_price, result.currency, result.checked_at
                expires = result.expires_on
                plan_name = result.plan or 'UNKNOWN'
                currency_display = result.currency or 'UNKNOWN'
                period_display = PERIODS.get(result.period, 'UNKNOWN') if result.period else 'UNKNOWN'
                source_display = _source_summary(result)
                identity_display = result.identity_level or 'UNKNOWN'
                if result.renewal_status in {'ON', 'OFF'}:
                    cancellation = status(result.renewal_status)
                if stale:
                    check = f'Dữ liệu cũ · {check}'
                    source_display = f'Cũ · {source_display}'
        expires_text = date_text(expires) if expires else ('UNKNOWN' if not account.demo and result else '—')
        acct_status = 'Lưu trữ' if account.archived else status(account.status)
        price_text = quote_money(price, currency)
        renewal_text = quote_money(renewal, currency)
        if not account.demo and stale:
            if price is not None:
                price_text = f'Cũ · {price_text}'
            if renewal is not None:
                renewal_text = f'Cũ · {renewal_text}'
        values = ('', num, account.email, acct_status, check, price_text,
                  renewal_text, subscription, status(pay_status), cancellation,
                  expires_text, task_text, time_text(checked), 'Chi tiết ›', '',
                  plan_name, currency_display, period_display, source_display, identity_display)
        sort_values = ('', num, account.email, acct_status, str(check),
                       (currency or '', -1 if price is None else price),
                       (currency or '', -1 if renewal is None else renewal),
                       subscription, status(pay_status),
                       cancellation, expires.isoformat() if expires else '', task_text,
                       checked.isoformat() if checked else '', '', '',
                       plan_name, currency_display, period_display, source_display, identity_display)
        search = f'{account.email} {account.notes} {account.tags} {plan_name} {identity_display}'.casefold()
        rows.append(AccountRow(account, payment, task, offer, attention, values, sort_values, search, result, stale))
    return rows


class AccountModel(RowsModel):
    checked = Signal()

    def __init__(self):
        super().__init__(HEADERS)
        self.checks = set()
        self.colors = {}
        self.by_identifier = {}
        self.sessions = {}
        self.live_tasks = {}
        self.spinner_angle = 0
        self.hovered_row = -1

    def replace(self, rows):
        self.by_identifier = {line.account.id: index for index, line in enumerate(rows)}
        self.checks.intersection_update(self.by_identifier)
        super().replace(rows)

    def set_live_tasks(self, mapping):
        normalized = {k: tuple(v) for k, v in (mapping or {}).items()}
        if normalized == self.live_tasks:
            return any(v[0] == 'RUNNING' for v in self.live_tasks.values())
        changed_ids = set(self.live_tasks) | set(normalized)
        self.live_tasks = normalized
        for identifier in changed_ids:
            row_idx = self.by_identifier.get(identifier)
            if row_idx is not None:
                self.dataChanged.emit(
                    self.index(row_idx, 0),
                    self.index(row_idx, len(HEADERS) - 1),
                    [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.BackgroundRole],
                )
        return any(v[0] == 'RUNNING' for v in self.live_tasks.values())

    def row_live_state(self, source_row):
        if 0 <= source_row < len(self.rows):
            live = self.live_tasks.get(self.rows[source_row].account.id)
            if live and live[0] in {'RUNNING', 'QUEUED'}:
                return live[0]
        return ''

    def live_task_text(self, item):
        live = self.live_tasks.get(item.account.id)
        if live:
            state = live[0]
            stage = live[2] if len(live) > 2 else ''
            if state == 'RUNNING':
                return LIVE_STAGE_LABELS.get(stage, 'Đang xử lý…')
            if state == 'QUEUED':
                return 'Chờ lượt…'
        return item.text[TASK_COLUMN]

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsUserCheckable if index.isValid() and index.column() == 0 else flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if index.isValid() and index.column() == 0 and role == Qt.ItemDataRole.CheckStateRole:
            identifier = self.rows[index.row()].account.id
            if value in (Qt.CheckState.Checked, Qt.CheckState.Checked.value):
                self.checks.add(identifier)
            else:
                self.checks.discard(identifier)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
            self.checked.emit()
            return True
        return False

    def set_checks(self, identifiers, enabled):
        action = self.checks.update if enabled else self.checks.difference_update
        action(identifiers)
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0), [Qt.ItemDataRole.CheckStateRole])
        self.checked.emit()

    def set_session(self, identifier, state, identity):
        self.sessions[identifier] = (state, identity)
        row = self.by_identifier.get(identifier)
        if row is not None and not self.rows[row].account.demo:
            index = self.index(row, SESSION_COLUMN)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole])

    def session_text(self, item, tooltip=False):
        if item.account.demo:
            return '—'
        state, identity = self.sessions.get(item.account.id, ('CLOSED', 'UNCHECKED'))
        if state == 'OPEN':
            return status(identity) if tooltip else SESSION_LABELS[identity]
        if state == 'CLOSED':
            if (item.account.id not in self.sessions or item.account.session_checked_at is not None) and \
                    item.account.session_state not in {'SESSION_UNKNOWN', 'SESSION_VALID'}:
                return status(item.account.session_state)
            if (item.task and item.task[0] == 'VERIFICATION_REQUIRED' and not (
                    item.task[1] == 'CHECK_CHECKOUT' and item.account.checkout_access_status == 'RESTRICTED')):
                return 'Cần xác minh phiên (tác vụ nền)' if tooltip else 'Cần xác minh phiên'
            if item.inspection and getattr(item.inspection, 'session_status', 'UNKNOWN') != 'UNKNOWN':
                if item.is_stale:
                    return 'Phiên đọc trước · dữ liệu cũ'
                label = status(item.inspection.session_status)
                return f'{label} · {time_text(item.inspection.checked_at, True)}' if tooltip else label
        return status(state)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        item = self.rows[index.row()]
        column = index.column()
        if column == SESSION_COLUMN and role in {Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole}:
            return self.session_text(item, role == Qt.ItemDataRole.ToolTipRole)
        if column == TASK_COLUMN and role == Qt.ItemDataRole.DisplayRole:
            return self.live_task_text(item)
        if role == Qt.ItemDataRole.DisplayRole:
            return item.text[column]
        if role == Qt.ItemDataRole.CheckStateRole and column == 0:
            return Qt.CheckState.Checked if item.account.id in self.checks else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (1, 5, 6):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.BackgroundRole and self.colors:
            if self.row_live_state(index.row()) == 'RUNNING':
                return QColor(self.colors.get('running_bg', self.colors['selected']))
            if item.attention and not item.account.archived:
                return QColor(self.colors['mark'])
        if role == Qt.ItemDataRole.ForegroundRole and self.colors:
            if column == 13:
                return QColor(self.colors['accent'])
            if column == 2:
                return QColor(self.colors['ink'])
            found = (item.offer == OfferState.OFFER_AVAILABLE if item.account.demo else
                     item.inspection is not None and item.inspection.promotion == 'FOUND')
            if column == 5:
                if item.text[column] == '—':
                    return QColor(self.colors['muted'])
                if item.is_stale:
                    return QColor(self.colors['warn'])
                return QColor(self.colors['teal'] if found else self.colors['ink'])
            if column == 6:
                return QColor(self.colors['muted'])
            if (column == 4 and found and not item.is_stale) or (column == 9 and item.text[column] == 'Đã tắt'):
                return QColor(self.colors['teal'])
            if (column == 9 and item.account.renewal_status == 'ON') or (column == 8 and item.account.state in FAILURES):
                return QColor(self.colors['danger'])
        if role == Qt.ItemDataRole.FontRole and column in (2, 5):
            font = QFont()
            if column == 5 and item.text[column] != '—':
                font.setWeight(QFont.Weight.DemiBold)
            elif column == 2:
                font.setWeight(QFont.Weight.Medium)
            return font
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == 2:
                tag = f'\nNhãn · {item.account.tags}' if item.account.tags else ''
                return item.account.email + tag
            if column == TASK_COLUMN:
                live = self.live_tasks.get(item.account.id)
                if live and live[0] == 'RUNNING':
                    stage = live[2] if len(live) > 2 else ''
                    return f'{status(live[1])} · {LIVE_STAGE_LABELS.get(stage, "Đang xử lý…")}'
                if live and live[0] == 'QUEUED':
                    return f'{status(live[1])} · Đang chờ đến lượt xử lý'
                if item.task:
                    return f'{status(item.task[1])} · {task_status(*item.task[:2])}'
            if column == 4 and not item.account.demo:
                return (f'{item.text[column]} · {time_text(item.inspection.checked_at, True)}\n'
                        f'{getattr(item.inspection, "latest_attempt_detail", "")}' if item.inspection else
                        'Chưa có kết quả tự động cho tài khoản.')
            if column == 5 and not item.account.demo and item.inspection:
                read = item.inspection
                scope = status(read.price_scope)
                if item.is_stale:
                    return f'{item.text[column]} · Dữ liệu cũ ({time_text(read.checked_at, True)})\nLượt kiểm tra gần nhất chưa xác minh lại giá.'
                last_priced = getattr(read, 'last_priced', None)
                if last_priced is not None and item.text[column] == '—':
                    prev = quote_money(last_priced.purchase_price if last_priced.purchase_price is not None else last_priced.offer_price,
                                       last_priced.currency)
                    return f'Lượt mới nhất chưa đọc được giá ({scope}).\nLịch sử cũ ({time_text(last_priced.checked_at, True)}): {prev}'
                return f'{item.text[column]} · {scope}'
            if column == 18 and not item.account.demo and item.inspection:
                return f'{item.inspection.source}\nPhạm vi giá: {status(item.inspection.price_scope)}'
            if column == 19 and not item.account.demo and item.inspection:
                read = item.inspection
                parts = [status(read.identity_level)]
                if read.observed_identity:
                    parts.append(f'Quan sát: {read.observed_identity}')
                if read.observed_name:
                    parts.append(f'Tên: {read.observed_name}')
                if read.account_uid:
                    parts.append(f'CapCut UID: {read.account_uid}')
                if read.identity_level == 'MASKED_EMAIL':
                    parts.append('Chỉ dùng đọc — không dùng làm căn cứ thanh toán.')
                return '\n'.join(parts)
            return str(item.text[column])
        return None


class AccountFilter(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.query = ''
        self.criterion = ''
        self.renewal = ''
        self.today = local_day()

    def filter_rows(self, query, criterion, renewal=''):
        modern = hasattr(self, 'endFilterChange')
        if modern:
            self.beginFilterChange()
        self.query, self.criterion = query.strip().casefold(), criterion
        self.renewal = renewal
        self.today = local_day()
        if modern:
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row, _parent):
        item = self.sourceModel().rows[source_row]
        if self.query and self.query not in item.search:
            return False
        if self.criterion == 'archived':
            return item.account.archived
        if item.account.archived:
            return False
        if self.renewal:
            account = item.account
            if self.renewal == 'due':
                if not (account.renewal_status == 'ON' and account.renewal_on and
                        0 <= (account.renewal_on - self.today).days <= self.expiry_days):
                    return False
            elif account.renewal_status != self.renewal:
                return False
            elif self.renewal == 'UNVERIFIED' and item.text[9] != 'Cần xác minh':
                return False
        match self.criterion:
            case 'attention':
                return item.attention
            case 'offer':
                return (item.offer == OfferState.OFFER_AVAILABLE if item.account.demo else
                        item.inspection is not None and item.inspection.promotion == 'FOUND')
            case 'unchecked':
                return (item.account.checked_at is None and item.account.offer_checked_at is None if item.account.demo
                        else item.inspection is None)
            case 'pro':
                return item.text[7] == 'Pro'
            case 'unpaid':
                return not item.payment or item.payment.status != 'PAID'
            case 'renewal_review':
                return item.text[9] in {'Cần xác minh', 'Đang bật', 'Chưa rõ'}
            case 'completed':
                return item.account.state == State.COMPLETED
            case 'failed':
                return item.account.state in FAILURES or bool(item.task and item.task[0] == 'FAILED')
            case 'expiry':
                return bool(item.account.expires_on and 0 <= (item.account.expires_on - self.today).days <= self.expiry_days)
            case _:
                return True

    def lessThan(self, left, right):
        model = self.sourceModel()
        rows = model.rows
        column = left.column()
        if column == SESSION_COLUMN:
            return model.session_text(rows[left.row()]) < model.session_text(rows[right.row()])
        return rows[left.row()].sort[column] < rows[right.row()].sort[column]

    expiry_days = 7


def _pill_tone(column, text):
    """Map column + Vietnamese/enum text to semantic pill tone."""
    t = str(text or '').strip()
    if not t or t == '—':
        return None
    if column == SESSION_COLUMN:
        if any(k in t for k in ('hợp lệ', 'Đã đối chiếu')):
            return 'success'
        if any(k in t for k in ('Sai tài khoản', 'Sai mật khẩu', 'hết hiệu lực', 'từ chối', 'Lỗi kỹ thuật', 'hạn chế')):
            return 'danger'
        if any(k in t for k in ('Cần ', 'Chưa ', 'Yêu cầu', 'cũ')):
            return 'warn'
        return 'neutral'
    if column == 4:  # Ưu đãi
        if t == 'Có ưu đãi':
            return 'success'
        if t == 'Đã có Pro':
            return 'pro'
        if t.startswith('Dữ liệu cũ') or t == 'Hết hạn':
            return 'warn'
        if t == 'Kiểm tra lỗi':
            return 'danger'
        return 'neutral'
    if column == 7:  # Gói
        if t in {'Pro', 'Ultra', 'Teams', 'Standard'}:
            return 'pro'
        if t == 'Miễn phí':
            return 'free'
        if 'Hết hạn' in t:
            return 'danger'
        return 'neutral'
    if column == TASK_COLUMN:  # Tác vụ
        if any(k in t for k in ('Đã đọc', 'Đã kiểm tra', 'Thành công')):
            return 'success'
        if any(k in t for k in ('Đang ', 'Mở hồ sơ', 'Khởi chạy', 'Kiểm tra phiên', 'Xác minh email', 'Đọc gói', 'Lưu phiên', 'Xác thực xong', 'hàng đợi', 'chuẩn bị')):
            return 'info'
        if t.startswith('Chờ lượt'):
            return 'queued'
        if any(k in t for k in ('Lỗi', 'Thất bại', 'Thiếu')):
            return 'danger'
        if any(k in t for k in ('Chưa đăng nhập', 'xác minh', 'Tạm dừng', 'Chưa rõ')):
            return 'warn'
        return 'neutral'
    if column == 19:  # Xác minh danh tính
        if t == 'EXACT':
            return 'success'
        if t == 'MASKED_EMAIL':
            return 'warn'
        if t == 'MISMATCH':
            return 'danger'
        return 'neutral'
    return None


def _tone_palette(colors, tone):
    mapping = {
        'success': (colors.get('success_bg', '#ecfdf5'), colors.get('teal', '#059669'), colors.get('success_border', '#a7f3d0')),
        'warn': (colors.get('mark', '#fffbeb'), colors.get('warn', '#b45309'), colors.get('warn_border', '#fde68a')),
        'danger': (colors.get('danger_bg', '#fef2f2'), colors.get('danger', '#dc2626'), colors.get('danger_border', '#fecaca')),
        'info': (colors.get('badge_bg', '#eff6ff'), colors.get('badge_fg', '#1d4ed8'), colors.get('badge_border', '#bfdbfe')),
        'queued': (colors.get('neutral_bg', '#f8fafc'), colors.get('accent', '#2563eb'), colors.get('badge_border', '#bfdbfe')),
        'pro': (colors.get('pro_bg', '#f5f3ff'), colors.get('pro_fg', '#7c3aed'), colors.get('pro_border', '#ddd6fe')),
        'free': (colors.get('free_bg', '#f1f5f9'), colors.get('free_fg', '#334155'), colors.get('free_border', '#e2e8f0')),
        'neutral': (colors.get('neutral_bg', '#f8fafc'), colors.get('neutral_fg', '#64748b'), colors.get('neutral_border', '#e2e8f0')),
    }
    return mapping.get(tone, (colors.get('neutral_bg', '#f8fafc'), colors.get('ink', '#0f172a'), colors.get('line', '#e2e8f0')))


class AccountDelegate(QStyledItemDelegate):
    """Draw modern row states, animated per-row spinners, bordered status pills, and action chips."""

    def __init__(self, model, proxy, parent=None):
        super().__init__(parent)
        self.account_model = model
        self.proxy = proxy

    def _source_row(self, index):
        return self.proxy.mapToSource(index).row() if self.proxy is not None else index.row()

    def _fill_row_bg(self, painter, option, index, colors):
        src_row = self._source_row(index)
        live = self.account_model.row_live_state(src_row)
        if live == 'RUNNING':
            bg = colors.get('running_bg', colors['selected'])
        elif option.state & QStyle.StateFlag.State_Selected:
            bg = colors['selected']
        elif src_row == self.account_model.hovered_row:
            bg = colors['hover']
        elif option.features & option.ViewItemFeature.Alternate:
            bg = colors['alt']
        else:
            bg = colors['surface']
        painter.fillRect(option.rect, QColor(bg))
        # Crisp hairline row divider
        painter.setPen(QPen(QColor(colors.get('row_line', colors['line'])), 1.0))
        y = option.rect.bottom()
        painter.drawLine(option.rect.left(), y, option.rect.right(), y)
        # Vibrant left accent strip on the first column when this account is actively processing
        if live == 'RUNNING' and index.column() == 0:
            painter.fillRect(QRectF(option.rect.x(), option.rect.y() + 2, 3.0, option.rect.height() - 4),
                             QColor(colors['accent']))
        return live, src_row == self.account_model.hovered_row

    def paint(self, painter, option, index):
        colors = self.account_model.colors
        if not colors:
            super().paint(painter, option, index)
            return
        column = index.column()
        if column == 0:
            self._paint_checkbox(painter, option, index, colors)
            return
        if column == ACTION_COLUMN:
            self._paint_action_chip(painter, option, index, colors)
            return
        if column in PILL_COLUMNS:
            text = str(index.data(Qt.ItemDataRole.DisplayRole) or '')
            tone = _pill_tone(column, text)
            if tone:
                self._paint_pill(painter, option, index, text, tone, colors)
                return
        # Standard text cell with unified hover / running background + hairline divider
        painter.save()
        self._fill_row_bg(painter, option, index, colors)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or '')
        fg = index.data(Qt.ItemDataRole.ForegroundRole)
        font = index.data(Qt.ItemDataRole.FontRole) or option.font
        align = index.data(Qt.ItemDataRole.TextAlignmentRole)
        if align is None:
            align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        painter.setFont(font)
        painter.setPen(fg if isinstance(fg, QColor) else QColor(colors['ink']))
        text_rect = option.rect.adjusted(10, 0, -10, 0)
        elided = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(10, text_rect.width()))
        painter.drawText(text_rect, align, elided)
        painter.restore()

    def _paint_checkbox(self, painter, option, index, colors):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._fill_row_bg(painter, option, index, colors)
        checked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
        size = 17
        rect = QRectF(
            option.rect.x() + (option.rect.width() - size) / 2,
            option.rect.y() + (option.rect.height() - size) / 2,
            size,
            size,
        )
        if checked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors['accent']))
            painter.drawRoundedRect(rect, 4.5, 4.5)
            pen = QPen(QColor(colors['onaccent']), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            x, y = rect.x(), rect.y()
            painter.drawLine(int(x + 4), int(y + 9), int(x + 7.2), int(y + 12.2))
            painter.drawLine(int(x + 7.2), int(y + 12.2), int(x + 13), int(y + 5.2))
        else:
            painter.setPen(QPen(QColor(colors['line_strong']), 1.5))
            painter.setBrush(QColor(colors['surface']))
            painter.drawRoundedRect(rect, 4.5, 4.5)
        painter.restore()

    def _paint_action_chip(self, painter, option, index, colors):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _, hovered = self._fill_row_bg(painter, option, index, colors)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or 'Chi tiết ›')
        font = QFont(option.font)
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        chip_w = min(max(62, option.rect.width() - 14), 76)
        chip_h = 26
        chip_rect = QRectF(
            option.rect.x() + (option.rect.width() - chip_w) / 2,
            option.rect.y() + (option.rect.height() - chip_h) / 2,
            chip_w,
            chip_h,
        )
        if hovered or (option.state & QStyle.StateFlag.State_Selected):
            painter.setBrush(QColor(colors['badge_bg']))
            painter.setPen(QPen(QColor(colors.get('badge_border', colors['selected_border'])), 1.0))
            painter.drawRoundedRect(chip_rect, 7, 7)
            painter.setPen(QColor(colors['accent']))
        else:
            painter.setBrush(QColor(colors['surface']))
            painter.setPen(QPen(QColor(colors['line']), 1.0))
            painter.drawRoundedRect(chip_rect, 7, 7)
            painter.setPen(QColor(colors['muted']))
        painter.drawText(chip_rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def _paint_pill(self, painter, option, index, text, tone, colors):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        live, _ = self._fill_row_bg(painter, option, index, colors)
        is_running_task = index.column() == TASK_COLUMN and live == 'RUNNING'
        show_dot = index.column() == SESSION_COLUMN or (index.column() == TASK_COLUMN and live == 'QUEUED')
        if is_running_task:
            tone = 'info'
        bg_hex, fg_hex, border_hex = _tone_palette(colors, tone)
        font = QFont(option.font)
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        icon_pad = 18 if is_running_task else (12 if show_dot else 0)
        max_w = max(32, option.rect.width() - 16)
        elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(16, max_w - 20 - icon_pad))
        pill_w = min(max_w, metrics.horizontalAdvance(elided) + 20 + icon_pad)
        pill_h = 26
        pill_rect = QRectF(
            option.rect.x() + 8,
            option.rect.y() + (option.rect.height() - pill_h) / 2,
            pill_w,
            pill_h,
        )
        painter.setBrush(QColor(bg_hex))
        painter.setPen(QPen(QColor(border_hex), 1.0))
        painter.drawRoundedRect(pill_rect, 13, 13)

        if is_running_task:
            # Smooth animated circular arc spinner inside the Task pill
            spin_size = 12
            spin_rect = QRectF(pill_rect.x() + 8, pill_rect.y() + (pill_h - spin_size) / 2, spin_size, spin_size)
            track = QColor(fg_hex)
            track.setAlpha(55)
            painter.setPen(QPen(track, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawEllipse(spin_rect)
            painter.setPen(QPen(QColor(fg_hex), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(spin_rect, -self.account_model.spinner_angle * 16, -240 * 16)
            text_rect = QRectF(pill_rect.x() + 24, pill_rect.y(), pill_w - 30, pill_h)
            painter.setPen(QColor(fg_hex))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        elif show_dot:
            dot_size = 6
            dot_rect = QRectF(pill_rect.x() + 9, pill_rect.y() + (pill_h - dot_size) / 2, dot_size, dot_size)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(fg_hex))
            painter.drawEllipse(dot_rect)
            text_rect = QRectF(pill_rect.x() + 19, pill_rect.y(), pill_w - 25, pill_h)
            painter.setPen(QColor(fg_hex))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        else:
            painter.setPen(QColor(fg_hex))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, elided)
        painter.restore()


class AccountTable(QTableView):
    selection_changed = Signal()
    detail = Signal(int)

    def __init__(self):
        super().__init__()
        self.account_model = AccountModel()
        self.proxy = AccountFilter()
        self.proxy.setSourceModel(self.account_model)
        self.setModel(self.proxy)
        self.setItemDelegate(AccountDelegate(self.account_model, self.proxy, self))
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setMouseTracking(True)
        self.setSortingEnabled(True)
        # SQLite already returns the initial row order. Sort only when the user picks a column.
        self.horizontalHeader().setSortIndicatorClearable(True)
        self.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(48)
        header = self.horizontalHeader()
        header.setMinimumSectionSize(36)
        header.setMinimumHeight(40)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionsMovable(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for index, width in enumerate(WIDTHS):
            self.setColumnWidth(index, width)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setStretchLastSection(True)
        header.moveSection(header.visualIndex(SESSION_COLUMN), 3)
        for index in DEFAULT_HIDDEN_COLUMNS:
            self.setColumnHidden(index, True)
        self._spinner_timer = QTimer(self, interval=70)
        self._spinner_timer.timeout.connect(self._tick_spinner)
        self.selectionModel().selectionChanged.connect(lambda *_: self.selection_changed.emit())
        self.account_model.checked.connect(self.selection_changed)
        self.doubleClicked.connect(lambda idx: self.open_detail(idx))
        self.clicked.connect(lambda idx: self.open_detail(idx) if idx.column() == ACTION_COLUMN else None)

    def set_live_tasks(self, mapping):
        has_running = self.account_model.set_live_tasks(mapping)
        if has_running and not self._spinner_timer.isActive():
            self._spinner_timer.start()
        elif not has_running and self._spinner_timer.isActive():
            self._spinner_timer.stop()

    def _tick_spinner(self):
        if not any(v[0] == 'RUNNING' for v in self.account_model.live_tasks.values()):
            self._spinner_timer.stop()
            return
        self.account_model.spinner_angle = (self.account_model.spinner_angle + 24) % 360
        self.viewport().update()

    def mouseMoveEvent(self, event):
        idx = self.indexAt(event.position().toPoint())
        src_row = self.proxy.mapToSource(idx).row() if idx.isValid() else -1
        if src_row != self.account_model.hovered_row:
            self.account_model.hovered_row = src_row
            self.viewport().update()
        if idx.isValid() and idx.column() == ACTION_COLUMN:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.account_model.hovered_row != -1:
            self.account_model.hovered_row = -1
            self.viewport().update()
        self.unsetCursor()
        super().leaveEvent(event)

    def open_detail(self, index):
        if index.isValid():
            self.detail.emit(self.item_at(index).account.id)

    def item_at(self, index):
        return self.account_model.rows[self.proxy.mapToSource(index).row()]

    def visible(self):
        return [self.item_at(self.proxy.index(i, 0)) for i in range(self.proxy.rowCount())]

    def selected(self):
        checks = self.account_model.checks
        if checks:
            selected = [row for row in self.visible() if row.account.id in checks]
            if selected:
                return selected
        indexes = self.selectionModel().selectedRows()
        return [self.item_at(index) for index in indexes]

    def item(self, identifier):
        index = self.account_model.by_identifier.get(identifier)
        return self.account_model.rows[index] if index is not None else None
