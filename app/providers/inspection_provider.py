from dataclasses import dataclass, replace
from datetime import date
import re
from typing import Protocol

from app.core.quote import LiveCheckoutQuote, PERIODS, VND, currency_code
from app.core.security import normalize_email, redact, required_evidence, safe_text
from app.core.state_machine import Platform, WorkflowError
from app.providers.billing_receipt import PaymentReceipt
from app.providers.subscription_provider import SubscriptionSnapshot
from tools.background_account_checker import evaluate_identity


PROVIDER_UNAVAILABLE = 'Chưa có nguồn tích hợp được phép để đọc giá theo tài khoản CapCut.'
IDENTITY_LEVELS = {'EXACT', 'MASKED_EMAIL', 'MISMATCH', 'UNKNOWN'}
SESSION_STATUSES = {'VALID', 'NEEDS_LOGIN', 'EXPIRED', 'VERIFICATION_REQUIRED', 'ACCESS_DENIED', 'UNKNOWN'}
PRICE_SCOPES = {'MODAL_DISPLAY', 'CHECKOUT_FINAL', 'UNKNOWN'}


def _clean_uid(value):
    uid = str(value or '').strip()
    if not uid:
        return ''
    if len(uid) > 64 or not re.fullmatch(r'[A-Za-z0-9_-]{4,64}', uid):
        raise WorkflowError('ID tài khoản không hợp lệ.')
    return uid


class VerificationRequired(Exception):
    MESSAGES = {
        'CHECKOUT_RESTRICTED': 'CHECKOUT_RESTRICTED · CapCut đã hạn chế checkout của tài khoản này.',
        'CAPTCHA': 'CapCut yêu cầu CAPTCHA.',
        'MFA': 'CapCut yêu cầu xác thực nhiều bước (MFA/OTP).',
        'OTP_REQUIRED': 'CapCut yêu cầu mã xác minh email/OTP — cần chủ tài khoản nhập trực tiếp.',
        'INVALID_CREDENTIALS': 'Mật khẩu lưu trong Windows Credential Manager không được CapCut chấp nhận.',
        'NO_AUTH_SOURCE': 'Chưa có phiên hợp lệ và chưa thiết lập mật khẩu (Windows Credential Manager) hoặc đăng nhập phiên.',
        'EXPIRED': 'Phiên đăng nhập đã hết hạn.',
        'NEEDS_LOGIN': 'Hồ sơ chưa đăng nhập hoặc phiên đã đăng xuất.',
        'PROFILE_NOT_CREATED': 'Chưa tạo hồ sơ. Dùng Thiết lập xác thực hoặc Đăng nhập phiên để bắt đầu.',
        'ACCESS_DENIED': 'CapCut từ chối truy cập hoặc giới hạn tần suất (403/429).',
        'HTTP_403': 'Nguồn tài khoản trả HTTP 403.',
        'HTTP_429': 'Nguồn tài khoản trả HTTP 429.',
        'SECURITY': 'Phiên yêu cầu xác minh hoặc không đúng tài khoản.',
    }

    def __init__(self, reason):
        self.reason = reason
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
    session_status: str = 'VALID'
    identity_level: str = 'EXACT'
    observed_identity: str = ''
    observed_name: str = ''
    account_uid: str = ''
    price_scope: str = 'UNKNOWN'
    expires_on: date | None = None
    terms: str = ''
    purchase_price: int | None = None
    completeness: str = 'PARTIAL'
    started_on: date | None = None
    renewal_on: date | None = None
    purchase_platform: str = 'UNKNOWN'
    cancellation_status: str = 'UNKNOWN'
    subscription_source: str = ''
    subscription_state: str = 'UNKNOWN'
    subscription_read_status: str = 'NOT_RUN'
    checkout_read_status: str = 'NOT_RUN'
    checkout_reason: str = ''
    read_detail: str = ''
    checkout_quote: LiveCheckoutQuote | None = None
    subscription_observation: SubscriptionSnapshot | None = None
    billing_receipts: tuple[tuple[str | None, PaymentReceipt], ...] = ()

    def checked(self, expected_email, expected_uid=''):
        expected = normalize_email(expected_email)
        email = normalize_email(self.email)
        if self.identity_level not in IDENTITY_LEVELS:
            raise WorkflowError('Mức độ xác minh danh tính không hợp lệ.')
        if self.session_status not in SESSION_STATUSES:
            raise WorkflowError('Trạng thái phiên đọc không hợp lệ.')
        if self.price_scope not in PRICE_SCOPES:
            raise WorkflowError('Phạm vi giá quan sát không hợp lệ.')
        if self.identity_level == 'MISMATCH':
            raise VerificationRequired('SECURITY')
        if self.identity_level == 'EXACT':
            if email != expected:
                raise VerificationRequired('SECURITY')
            observed_identity = str(self.observed_identity or '').strip()
            if evaluate_identity(observed_identity, expected) != (True, 'EXACT'):
                raise VerificationRequired('SECURITY')
            observed_identity = expected
        elif self.identity_level == 'MASKED_EMAIL':
            if email != expected:
                raise VerificationRequired('SECURITY')
            observed_identity = safe_text(self.observed_identity, 254)
            matched, match_type = evaluate_identity(observed_identity, expected)
            if not matched or match_type != 'MASKED_EMAIL':
                raise VerificationRequired('SECURITY')
        else:
            if email != expected:
                raise VerificationRequired('SECURITY')
            observed_identity = safe_text(self.observed_identity, 254)

        account_uid = _clean_uid(self.account_uid)
        expected_uid = _clean_uid(expected_uid)
        if expected_uid and account_uid and account_uid != expected_uid:
            raise VerificationRequired('SECURITY')
        if expected_uid and not account_uid:
            raise VerificationRequired('SECURITY')
        if self.identity_level == 'UNKNOWN' or self.session_status != 'VALID':
            raise VerificationRequired('SECURITY')

        prices = (self.original_price, self.offer_price, self.renewal_price, self.purchase_price)
        if self.membership not in {'FREE', 'STANDARD', 'PRO', 'ULTRA', 'TEAMS', 'UNKNOWN'} or self.promotion not in {'FOUND', 'ABSENT', 'UNKNOWN'}:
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
        if self.completeness not in {'COMPLETE', 'PARTIAL'}:
            raise WorkflowError('Mức độ đầy đủ dữ liệu không hợp lệ.')
        if self.subscription_state not in {'NONE_ACTIVE', 'ACTIVE', 'EXPIRED', 'UNKNOWN'}:
            raise WorkflowError('Trạng thái subscription đọc được không hợp lệ.')
        if self.subscription_state == 'NONE_ACTIVE' and self.membership != 'FREE':
            raise WorkflowError('Kết quả gói và subscription không nhất quán.')
        if self.subscription_read_status not in {'PASS', 'PARTIAL', 'FAILED', 'NOT_RUN'}:
            raise WorkflowError('Trạng thái đọc subscription không hợp lệ.')
        if self.checkout_read_status not in {
                'NOT_RUN', 'PASS', 'PARTIAL', 'FAILED', 'ACCESS_DENIED', 'CHECKOUT_RESTRICTED', 'PRICE_UNKNOWN',
                'VERIFICATION_REQUIRED', 'NEEDS_LOGIN', 'NOT_VISIBLE'}:
            raise WorkflowError('Trạng thái đọc checkout chưa được kiểm chứng.')
        if self.price_scope == 'CHECKOUT_FINAL' or self.checkout_read_status == 'PASS' or self.checkout_quote:
            if (self.checkout_quote is None or self.price_scope != 'CHECKOUT_FINAL' or self.checkout_read_status != 'PASS'
                    or self.identity_level != 'EXACT' or not account_uid or self.platform != Platform.WEB
                    or (self.purchase_price, self.currency, self.period, self.renewal_price) != (
                        self.checkout_quote.total, self.checkout_quote.currency, self.checkout_quote.period,
                        self.checkout_quote.renewal)):
                raise WorkflowError('Báo giá checkout cuối cần đúng danh tính, UID và số tiền đã đọc.')
            self.checkout_quote.checked()
        if self.subscription_observation:
            if self.subscription_observation.account_email != expected:
                raise VerificationRequired('SECURITY')
            self.subscription_observation.checked()
        if self.billing_receipts and (self.identity_level != 'EXACT' or not account_uid):
            raise VerificationRequired('SECURITY')
        for _, receipt in self.billing_receipts:
            if receipt.account_email != expected:
                raise VerificationRequired('SECURITY')
            receipt.checked()
        if self.purchase_platform not in {'UNKNOWN', *(p.value for p in Platform)}:
            raise WorkflowError('Nền tảng mua không hợp lệ.')
        if self.cancellation_status not in {'UNKNOWN', 'ACTIVE', 'SCHEDULED', 'CANCELLED', 'EXPIRED'}:
            raise WorkflowError('Trạng thái hủy không hợp lệ.')
        for value in (self.started_on, self.expires_on, self.renewal_on):
            if value is not None and type(value) is not date:
                raise WorkflowError('Ngày subscription không hợp lệ.')
        if self.started_on and self.expires_on and self.started_on > self.expires_on:
            raise WorkflowError('Ngày bắt đầu sau ngày hết hạn.')
        if self.promotion == 'ABSENT' and self.offer_price is not None:
            raise WorkflowError('Nguồn dữ liệu báo có giá ưu đãi nhưng trạng thái không khớp.')
        return replace(
            self,
            email=email,
            observed_identity=observed_identity,
            observed_name=safe_text(redact(self.observed_name), 120),
            account_uid=account_uid,
            terms=safe_text(self.terms, 300),
            checkout_reason=safe_text(self.checkout_reason, 120),
            read_detail=safe_text(self.read_detail, 300),
        )


class InspectionProvider(Protocol):
    def inspect(self, account, token) -> AccountInspection:
        """Read one account with its own authorized session and honor the cancellation deadline."""
