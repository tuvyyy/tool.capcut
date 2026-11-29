"""Normalized receipt fields. Store the selected fields, never the source document."""

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import json
import re

from app.core.quote import currency_code
from app.core.security import normalize_email, required_evidence, safe_text
from app.core.state_machine import Platform, WorkflowError
from app.models import utc_now


RECEIPT_STATUSES = {'PENDING', 'PAID', 'FAILED', 'REFUNDED', 'UNKNOWN'}
STORE_PROVIDERS = {Platform.APPLE: 'App Store', Platform.GOOGLE: 'Google Play'}


class ReceiptSource(StrEnum):
    USER_SUPPLIED = 'USER_SUPPLIED'
    PROVIDER_VERIFIED = 'PROVIDER_VERIFIED'
    LEGACY_UNKNOWN = 'LEGACY_UNKNOWN'


def billing_identifier(value):
    if value is None:
        return None
    if (not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', value)
            or value.lower().startswith(('cs_live_', 'sk_', 'rk_', 'pk_', 'eyj'))):
        raise WorkflowError('Mã hóa đơn, giao dịch hoặc gói không hợp lệ. Dùng mã tham chiếu đã che.')
    return safe_text(value, 128)


@dataclass(frozen=True)
class PaymentReceipt:
    account_email: str
    platform: Platform
    provider: str
    plan: str
    amount_minor: int
    currency: str
    transaction_at: datetime | None  # Naive UTC for storage.
    status: str
    evidence: str
    transaction_id: str | None = None
    invoice_id: str | None = None
    subscription_id: str | None = None

    def checked(self):
        if not isinstance(self.platform, Platform) or self.status not in RECEIPT_STATUSES:
            raise WorkflowError('Nền tảng mua hoặc trạng thái biên nhận không hợp lệ.')
        provider = safe_text(self.provider, 60)
        if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._-]*', provider)
                or provider != STORE_PROVIDERS.get(self.platform, provider) or not safe_text(self.plan, 60)):
            raise WorkflowError('Cần tên gói và nhà cung cấp khớp nền tảng mua.')
        if type(self.amount_minor) is not int or not 0 <= self.amount_minor <= 999_999_999_999:
            raise WorkflowError('Số tiền phải là số nguyên không âm theo đơn vị nhỏ nhất của tiền tệ.')
        if currency_code(self.currency) != self.currency or normalize_email(self.account_email) != self.account_email:
            raise WorkflowError('Email CapCut hoặc mã tiền tệ chưa được chuẩn hóa.')
        if self.transaction_at is not None and (self.transaction_at.tzinfo is not None or self.transaction_at > utc_now()):
            raise WorkflowError('Thời điểm giao dịch không hợp lệ.')
        if not (self.transaction_id or self.invoice_id):
            raise WorkflowError('Cần mã giao dịch hoặc mã hóa đơn.')
        for identifier in (self.transaction_id, self.invoice_id, self.subscription_id):
            billing_identifier(identifier)
        required_evidence(self.evidence)
        return self


def _unique_fields(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise WorkflowError('Biên nhận JSON có trường trùng tên.')
    return values


def parse_receipt(text):
    if len(text) > 32_768:
        raise WorkflowError('Tệp biên nhận JSON vượt quá 32 KiB.')
    try:
        data = json.loads(text, object_pairs_hook=_unique_fields)
        if type(data) is not dict or set(data) - PaymentReceipt.__dataclass_fields__.keys():
            raise ValueError
        stamp = data['transaction_at']
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', stamp):
            raise ValueError
        data['transaction_at'] = datetime.fromisoformat(stamp).astimezone(timezone.utc).replace(tzinfo=None)
        data['platform'] = Platform(data['platform'])
        data['account_email'] = normalize_email(data['account_email'])
        data['currency'] = currency_code(data['currency'])
        if any(not isinstance(data[key], str) for key in ('provider', 'plan', 'status', 'evidence')):
            raise ValueError
        for key in ('provider', 'plan', 'status', 'evidence'):
            data[key] = data[key].strip()
        return PaymentReceipt(**data).checked()
    except WorkflowError:
        raise
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError):
        raise WorkflowError('Biên nhận JSON thiếu trường, sai định dạng hoặc thiếu múi giờ giao dịch.') from None
