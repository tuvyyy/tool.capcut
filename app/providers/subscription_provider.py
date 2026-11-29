"""Normalize explicitly labelled subscription observations without changing a subscription."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Protocol

from app.core.budget_manager import local_day
from app.core.security import normalize_email, required_evidence, safe_text
from app.core.state_machine import Platform, WorkflowError
from app.models import utc_now
from app.providers.billing_receipt import billing_identifier


class SubscriptionStatus(StrEnum):
    ACTIVE = 'ACTIVE'
    EXPIRED = 'EXPIRED'
    ENDED = 'ENDED'
    UNKNOWN = 'UNKNOWN'


class RenewalStatus(StrEnum):
    ON = 'ON'
    OFF = 'OFF'
    UNKNOWN = 'UNKNOWN'


class CancellationStatus(StrEnum):
    NONE = 'NONE'
    REQUESTED = 'REQUESTED'
    SCHEDULED = 'SCHEDULED'
    EFFECTIVE = 'EFFECTIVE'
    FAILED = 'FAILED'
    UNKNOWN = 'UNKNOWN'


class CancellationTiming(StrEnum):
    PERIOD_END = 'PERIOD_END'
    IMMEDIATE = 'IMMEDIATE'
    UNKNOWN = 'UNKNOWN'


class SubscriptionSource(StrEnum):
    SANDBOX_PROVIDER = 'SANDBOX_PROVIDER'
    USER_OBSERVED = 'USER_OBSERVED'
    CAPCUT_LIVE = 'CAPCUT_LIVE'


@dataclass(frozen=True)
class SubscriptionSnapshot:
    account_email: str
    platform: Platform
    plan: str
    status: SubscriptionStatus
    renewal_status: RenewalStatus
    cancellation: CancellationStatus
    evidence: str
    observed_at: datetime
    subscription_id: str | None = None
    started_on: date | None = None
    expires_on: date | None = None
    renewal_on: date | None = None
    cancellation_on: date | None = None
    cancellation_timing: CancellationTiming = CancellationTiming.UNKNOWN
    refunded: bool | None = None

    def checked(self):
        if (not isinstance(self.platform, Platform) or self.status not in SubscriptionStatus
                or self.renewal_status not in RenewalStatus or self.cancellation not in CancellationStatus
                or self.cancellation_timing not in CancellationTiming
                or normalize_email(self.account_email) != self.account_email or not safe_text(self.plan, 60)):
            raise WorkflowError('Cần đúng tài khoản, nền tảng, tên gói và trạng thái đã quan sát.')
        if self.observed_at.tzinfo is not None or self.observed_at > utc_now():
            raise WorkflowError('Thời điểm quan sát không hợp lệ.')
        if self.refunded is not None and type(self.refunded) is not bool:
            raise WorkflowError('Tình trạng hoàn tiền không hợp lệ.')
        billing_identifier(self.subscription_id)
        required_evidence(self.evidence)
        day = local_day(self.observed_at.replace(tzinfo=timezone.utc))
        dates = (self.started_on, self.expires_on, self.renewal_on, self.cancellation_on)
        if any(value is not None and type(value) is not date for value in dates):
            raise WorkflowError('Ngày quan sát không hợp lệ.')
        if self.started_on and (self.started_on > day or any(value and value < self.started_on for value in dates[1:])):
            raise WorkflowError('Ngày kích hoạt không khớp các mốc thời gian của gói.')
        if ((self.status == SubscriptionStatus.ACTIVE and self.expires_on and self.expires_on < day)
                or (self.status in {SubscriptionStatus.EXPIRED, SubscriptionStatus.ENDED}
                    and self.expires_on and self.expires_on > day)):
            raise WorkflowError('Ngày hết hạn không khớp trạng thái đã quan sát.')
        if self.renewal_on and self.renewal_status != RenewalStatus.ON:
            raise WorkflowError('Chỉ ghi ngày gia hạn khi nguồn cho biết gia hạn đang bật.')
        if self.cancellation in {CancellationStatus.SCHEDULED, CancellationStatus.EFFECTIVE}:
            if self.renewal_status != RenewalStatus.OFF or not self.cancellation_on:
                raise WorkflowError('Cần bằng chứng đã tắt gia hạn và ngày hủy hiển thị trên nền tảng.')
            if self.cancellation == CancellationStatus.SCHEDULED and (
                    self.status != SubscriptionStatus.ACTIVE or self.cancellation_timing != CancellationTiming.PERIOD_END
                    or self.cancellation_on < day or not self.expires_on or self.cancellation_on != self.expires_on):
                raise WorkflowError('Cần gói đang hoạt động và ngày hủy khớp ngày hết kỳ.')
            if self.cancellation == CancellationStatus.EFFECTIVE and (
                    self.status not in {SubscriptionStatus.EXPIRED, SubscriptionStatus.ENDED}
                    or self.cancellation_on > day or (self.expires_on and self.cancellation_on != self.expires_on)):
                raise WorkflowError('Cần bằng chứng gói đã kết thúc vào ngày hủy.')
        elif self.cancellation_on or self.cancellation_timing != CancellationTiming.UNKNOWN:
            raise WorkflowError('Chỉ ghi ngày hủy khi nền tảng xác nhận lịch hủy hoặc hủy đã có hiệu lực.')
        return self


@dataclass(frozen=True)
class SubscriptionTarget:
    subscription_id: str
    reference: str
    email: str
    plan: str
    platform: Platform


class SubscriptionProvider(Protocol):
    @property
    def test_mode(self) -> bool: ...

    def observe_subscription(self, target: SubscriptionTarget) -> SubscriptionSnapshot: ...

    def disable_renewal(self, subscription_id: str, reference: str) -> None: ...


def _iso_day(values, name):
    try:
        return date.fromisoformat(values[name])
    except (KeyError, TypeError, ValueError):
        return None


def parse_subscription_fields(values):
    platform_labels = {'capcut web / pc': Platform.WEB, 'capcut web': Platform.WEB, 'capcut pc': Platform.WEB,
                       'app store': Platform.APPLE, 'google play': Platform.GOOGLE}
    platform = platform_labels.get(str(values.get('purchase_platform', '')).casefold(), 'UNKNOWN')
    cancellation = str(values.get('cancellation_status', '')).strip().upper()
    state = str(values.get('state', '')).strip().upper()

    return {
        'started_on': _iso_day(values, 'started_on'),
        'expires_on': _iso_day(values, 'expires_on'),
        'renewal_on': _iso_day(values, 'renewal_on'),
        'purchase_platform': platform,
        'cancellation_status': cancellation if cancellation in {
            'ACTIVE', 'SCHEDULED', 'CANCELLED', 'EXPIRED'} else 'UNKNOWN',
        'subscription_source': str(values.get('source') or '')[:300],
        'subscription_state': state if state in ('NONE_ACTIVE', 'ACTIVE', 'EXPIRED') else 'UNKNOWN',
        'subscription_read_status': values.get('read_status', 'PARTIAL'),
    }


def capcut_subscription_snapshot(email, plan, membership, values, fields, renewal):
    if membership not in {'PRO', 'STANDARD', 'ULTRA', 'TEAMS'}:
        return None
    status = SubscriptionStatus(fields['subscription_state']) if fields['subscription_state'] in {
        'ACTIVE', 'EXPIRED'} else SubscriptionStatus.UNKNOWN
    cancellation = CancellationStatus.UNKNOWN
    timing = CancellationTiming.UNKNOWN
    effective = _iso_day(values, 'cancellation_on')
    raw_cancel = str(values.get('cancellation_status', '')).strip().casefold()
    if (raw_cancel in {'scheduled', 'cancels at period end', 'hủy cuối kỳ'} and renewal == 'OFF'
            and status == SubscriptionStatus.ACTIVE and effective and effective == fields['expires_on']):
        cancellation, timing = CancellationStatus.SCHEDULED, CancellationTiming.PERIOD_END
    elif (raw_cancel in {'cancelled', 'canceled', 'cancelled immediately', 'canceled immediately', 'đã hủy', 'hủy ngay'}
          and renewal == 'OFF' and effective and status == SubscriptionStatus.EXPIRED):
        cancellation, status = CancellationStatus.EFFECTIVE, SubscriptionStatus.ENDED
        if raw_cancel in {'cancelled immediately', 'canceled immediately', 'hủy ngay'}:
            timing = CancellationTiming.IMMEDIATE
    elif raw_cancel == 'active' and renewal == 'ON':
        cancellation = CancellationStatus.NONE
    refunded = {'refunded': True, 'đã hoàn tiền': True, 'not refunded': False}.get(
        str(values.get('refund_status', '')).casefold())
    # Platform describes the evidence source when the billing platform is not displayed.
    purchase = fields['purchase_platform']
    source = 'CapCut Web · ' + ('nền tảng mua chưa hiển thị' if purchase == 'UNKNOWN' else 'trang gói hiện tại')
    identifier = values.get('subscription_id') or None
    try:
        identifier = billing_identifier(identifier)
    except WorkflowError:
        identifier = None
    snapshot = SubscriptionSnapshot(email, Platform.WEB if purchase == 'UNKNOWN' else Platform(purchase),
        plan if plan != 'Pro' else 'CapCut Pro', status, RenewalStatus(renewal), cancellation, source, utc_now(),
        subscription_id=identifier, started_on=fields['started_on'], expires_on=fields['expires_on'],
        renewal_on=fields['renewal_on'] if renewal == 'ON' else None,
        cancellation_on=effective if cancellation in {CancellationStatus.SCHEDULED, CancellationStatus.EFFECTIVE} else None,
        cancellation_timing=timing, refunded=refunded)
    try:
        return snapshot.checked()
    except WorkflowError:
        # Keep the AccountInspection when the billing display has contradictory dates.
        return None
