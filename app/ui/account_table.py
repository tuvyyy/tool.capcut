from dataclasses import dataclass

from PySide6.QtCore import QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView

from app.core.budget_manager import local_day
from app.core.quote import PERIODS
from app.core.state_machine import OfferState, State, VERIFIED_CANCELLATION
from app.ui.common import (RowsModel, cancellation_label, date_text, offer_state, quote_money, status,
                           subscription_label, task_status, time_text)


HEADERS = ('✓', 'STT', 'Email', 'Tài khoản', 'Ưu đãi', 'Giá mua', 'Gia hạn', 'Gói',
           'Thanh toán', 'Tự gia hạn', 'Hết hạn', 'Tác vụ', 'Kiểm tra lúc', 'Thao tác', 'Phiên Live',
           'Tên gói', 'Tiền tệ', 'Chu kỳ', 'Nguồn dữ liệu', 'Xác minh danh tính')
WIDTHS = (40, 46, 290, 100, 150, 118, 118, 114, 116, 104, 102, 145, 108, 92, 155, 104, 72, 98, 134, 144)
DEFAULT_HIDDEN_COLUMNS = frozenset({1, 3, 8, 9, 10, 12, 15, 16, 17, 18, 19})
SESSION_COLUMN = 14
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
            task_text = task[2]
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
                         'Không có ưu đãi' if result.promotion == 'ABSENT' else 'UNKNOWN')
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
        values = ('', num, account.email, acct_status, check, quote_money(price, currency),
                  quote_money(renewal, currency), subscription, status(pay_status), cancellation,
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

    def replace(self, rows):
        self.by_identifier = {line.account.id: index for index, line in enumerate(rows)}
        self.checks.intersection_update(self.by_identifier)
        super().replace(rows)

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
        if role == Qt.ItemDataRole.DisplayRole:
            return item.text[column]
        if role == Qt.ItemDataRole.CheckStateRole and column == 0:
            return Qt.CheckState.Checked if item.account.id in self.checks else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (1, 5, 6):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.BackgroundRole and item.attention and not item.account.archived and self.colors:
            return QColor(self.colors['mark'])
        if role == Qt.ItemDataRole.ForegroundRole and self.colors:
            if column == 13:
                return QColor(self.colors['accent'])
            found = (item.offer == OfferState.OFFER_AVAILABLE if item.account.demo else
                     item.inspection is not None and item.inspection.promotion == 'FOUND')
            if (column == 4 and found and not item.is_stale) or (column == 9 and item.text[column] == 'Đã tắt'):
                return QColor(self.colors['teal'])
            if (column == 9 and item.account.renewal_status == 'ON') or (column == 8 and item.account.state in FAILURES):
                return QColor(self.colors['danger'])
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == 2:
                tag = f'\nNhãn · {item.account.tags}' if item.account.tags else ''
                return item.account.email + tag
            if column == 11 and item.task:
                return f'{status(item.task[1])} · {task_status(*item.task[:2])}'
            if column == 4 and not item.account.demo:
                return (f'{item.text[column]} · {time_text(item.inspection.checked_at, True)}\n'
                        f'{getattr(item.inspection, "latest_attempt_detail", "")}' if item.inspection else
                        'Chưa có kết quả tự động cho tài khoản.')
            if column == 5 and not item.account.demo and item.inspection:
                scope = status(item.inspection.price_scope)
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


class AccountTable(QTableView):
    selection_changed = Signal()
    detail = Signal(int)

    def __init__(self):
        super().__init__()
        self.account_model = AccountModel()
        self.proxy = AccountFilter()
        self.proxy.setSourceModel(self.account_model)
        self.setModel(self.proxy)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setSortingEnabled(True)
        # SQLite already returns the initial row order. Sort only when the user picks a column.
        self.horizontalHeader().setSortIndicatorClearable(True)
        self.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(42)
        header = self.horizontalHeader()
        header.setMinimumSectionSize(32)
        header.setMinimumHeight(38)
        header.setSectionsMovable(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for index, width in enumerate(WIDTHS):
            self.setColumnWidth(index, width)
        header.moveSection(header.visualIndex(SESSION_COLUMN), 3)
        for index in DEFAULT_HIDDEN_COLUMNS:
            self.setColumnHidden(index, True)
        self.selectionModel().selectionChanged.connect(lambda *_: self.selection_changed.emit())
        self.account_model.checked.connect(self.selection_changed)
        self.doubleClicked.connect(lambda idx: self.open_detail(idx))
        self.clicked.connect(lambda idx: self.open_detail(idx) if idx.column() == 13 else None)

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
