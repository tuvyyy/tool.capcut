import re
from decimal import Decimal

from app.core.state_machine import WorkflowError


VND = 'VND'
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
