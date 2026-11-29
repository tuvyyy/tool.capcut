from dataclasses import dataclass
from datetime import datetime, timezone
import re
from decimal import Decimal

from app.core.state_machine import WorkflowError


VND = 'VND'
OBSERVED_PRICE_SCOPES = {'MODAL_DISPLAY', 'CHECKOUT_FINAL'}
FOREIGN_QUOTE = 'Báo giá dùng ngoại tệ. Hạn mức và thanh toán trong AccRe chỉ áp dụng cho VND.'
PERIODS = {
    'UNKNOWN': 'Chưa ghi nhận',
    'MONTHLY': 'Hàng tháng',
    'YEARLY': 'Hàng năm',
    'WEEKLY': 'Hàng tuần',
    'FIXED': 'Trả một lần',
    'OTHER': 'Theo điều kiện ưu đãi',
}


def currency_code(value):
    code = str(value).strip().upper()
    if not re.fullmatch(r'[A-Z]{3}', code):
        raise WorkflowError('Nhập mã tiền tệ gồm ba chữ cái, ví dụ VND hoặc USD.')
    return code


def parse_quote_price(value, currency):
    value = value.strip()
    if not value:
        return None
    pattern = r'[0-9]{1,10}' if currency == VND else r'[0-9]{1,10}(?:[.,][0-9]{1,3})?'
    if not re.fullmatch(pattern, value):
        raise WorkflowError('Nhập giá VND bằng số nguyên, hoặc giá ngoại tệ với tối đa ba số thập phân.')
    return int(Decimal(value.replace(',', '.')) * (1 if currency == VND else 1000))


def quote_amount(value, currency):
    if value is None or currency == VND:
        return value
    return Decimal(value).scaleb(-3)


def quote_input(value, currency):
    amount = quote_amount(value, currency)
    if amount is None:
        return ''
    if currency == VND:
        return str(amount)
    return format(amount, 'f').rstrip('0').rstrip('.')


def inspection_amounts(observation):
    if observation.price_scope not in OBSERVED_PRICE_SCOPES:
        return None, None, None
    purchase = observation.purchase_price if observation.purchase_price is not None else observation.offer_price
    return observation.original_price, purchase, observation.renewal_price


@dataclass(frozen=True)
class CheckoutQuote:
    session_id: str
    reference: str
    email: str
    plan: str
    total: int
    renewal: int
    currency: str
    expires_at: datetime
    scope: str = 'CHECKOUT_FINAL'
    billing_period: str = 'UNKNOWN'

    def checked(self, account, payment):
        if not account.demo:
            raise WorkflowError('Checkout provider thử nghiệm chỉ nhận tài khoản mô phỏng.')
        if (self.scope != 'CHECKOUT_FINAL' or self.email != account.email or self.plan != account.plan
                or self.reference != payment.reference or self.currency != account.offer_currency
                or self.total != payment.amount or self.renewal != account.renewal_price
                or self.billing_period != account.offer_billing_period
                or not self.session_id or type(self.total) is not int or type(self.renewal) is not int
                or min(self.total, self.renewal) < 0):
            raise WorkflowError('Báo giá cuối không khớp tài khoản, gói, tiền tệ hoặc số tiền đã duyệt.')
        if self.expires_at.tzinfo is None or self.expires_at <= datetime.now(timezone.utc):
            raise WorkflowError('Báo giá checkout đã hết hạn.')
        return self
