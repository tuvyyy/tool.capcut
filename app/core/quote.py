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
class LiveCheckoutQuote:
    plan: str
    total: int
    currency: str
    period: str
    renewal: int | None = None
    tax: int | None = None
    fees: int | None = None
    terms: str = ''
    reference: str | None = None

    def checked(self):
        from app.core.security import safe_text
        from app.providers.billing_receipt import billing_identifier

        amounts = (self.total, *(value for value in (self.renewal, self.tax, self.fees) if value is not None))
        limit = 1_000_000_000 if self.currency == VND else 9_999_999_999_999
        if (self.plan != 'CapCut Pro' or currency_code(self.currency) != self.currency
                or self.period not in {'WEEKLY', 'MONTHLY', 'YEARLY', 'FIXED'}
                or any(type(amount) is not int or not 0 <= amount <= limit for amount in amounts)
                or any(value is not None and value > self.total for value in (self.tax, self.fees))
                or (self.tax or 0) + (self.fees or 0) > self.total):
            raise WorkflowError('Báo giá cuối thiếu hoặc có trường không nhất quán.')
        safe_text(self.terms, 300)
        billing_identifier(self.reference)
        return self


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
