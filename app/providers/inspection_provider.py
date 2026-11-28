from dataclasses import dataclass, replace
from typing import Protocol

from app.core.quote import PERIODS, VND, currency_code
from app.core.security import normalize_email, required_evidence, safe_text
from app.core.state_machine import Platform, WorkflowError


PROVIDER_UNAVAILABLE = 'Chưa có nguồn tích hợp được phép để đọc giá theo tài khoản CapCut.'


class VerificationRequired(Exception):
    MESSAGES = {
        'CAPTCHA': 'CapCut yêu cầu CAPTCHA.',
        'MFA': 'CapCut yêu cầu xác thực nhiều bước.',
        'EXPIRED': 'Phiên đăng nhập đã hết hạn.',
        'SECURITY': 'Phiên yêu cầu xác minh hoặc không đúng tài khoản.',
    }

    def __init__(self, reason):
        super().__init__(self.MESSAGES[reason])


class RetryableInspectionError(Exception):
    """An explicitly transient read failure eligible for one retry."""


@dataclass(frozen=True)
class AccountInspection:
    email: str
    membership: str
    plan: str
    promotion: str
    platform: Platform
    source: str
    currency: str | None = None
    period: str | None = None
    original_price: int | None = None
    offer_price: int | None = None
    renewal_price: int | None = None
    renewal_status: str = 'UNKNOWN'

    def checked(self, expected_email):
        email = normalize_email(self.email)
        if email != normalize_email(expected_email):
            raise VerificationRequired('SECURITY')
        prices = (self.original_price, self.offer_price, self.renewal_price)
        if self.membership not in {'FREE', 'PRO'} or self.promotion not in {'FOUND', 'ABSENT'}:
            raise WorkflowError('Nguồn dữ liệu chưa xác nhận gói hoặc trạng thái ưu đãi.')
        if not safe_text(self.plan, 60) or self.renewal_status not in {'ON', 'OFF', 'UNKNOWN'}:
            raise WorkflowError('Thiếu tên gói hoặc trạng thái gia hạn không hợp lệ.')
        Platform(self.platform)
        required_evidence(self.source)
        if self.period not in (None, *(period for period in PERIODS if period != 'UNKNOWN')):
            raise WorkflowError('Chu kỳ thanh toán không hợp lệ.')
        if self.currency is not None and currency_code(self.currency) != self.currency:
            raise WorkflowError('Mã tiền tệ không hợp lệ.')
        if any(price is not None for price in prices) and self.currency is None:
            raise WorkflowError('Thiếu tiền tệ của giá đã đọc.')
        limit = 1_000_000_000 if self.currency == VND else 9_999_999_999_999
        if any(price is not None and (type(price) is not int or not 0 <= price <= limit) for price in prices):
            raise WorkflowError('Số tiền đã đọc không hợp lệ.')
        if self.promotion == 'FOUND' and (self.period is None or None in prices):
            raise WorkflowError('Nguồn dữ liệu chưa trả đủ giá gốc, giá ưu đãi, giá gia hạn và chu kỳ.')
        if self.promotion == 'ABSENT' and self.offer_price is not None:
            raise WorkflowError('Nguồn dữ liệu báo có giá ưu đãi nhưng trạng thái không khớp.')
        return replace(self, email=email)


class InspectionProvider(Protocol):
    def inspect(self, account, token) -> AccountInspection:
        """Read one account with its own authorized session and honor the cancellation deadline."""
