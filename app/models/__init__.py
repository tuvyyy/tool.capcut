from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.state_machine import OfferState, Platform, State


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = 'accounts'
    checkout_access_status: Mapped[str] = mapped_column(String(16), default='UNKNOWN')
    checkout_access_reason: Mapped[str] = mapped_column(String(120), default='')
    session_state: Mapped[str] = mapped_column(String(24), default='PROFILE_NOT_CREATED')
    session_browser: Mapped[str] = mapped_column(String(16), default='UNKNOWN')
    session_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    auth_method: Mapped[str] = mapped_column(String(24), default='AUTO')

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default='ACTIVE')
    offer_state: Mapped[str] = mapped_column(String(24), default=OfferState.UNKNOWN)
    plan: Mapped[str] = mapped_column(String(60), default='CapCut Pro')
    platform: Mapped[str] = mapped_column(String(25), default=Platform.WEB)
    original_price: Mapped[int | None] = mapped_column(Integer)
    offer_price: Mapped[int | None] = mapped_column(Integer)
    renewal_price: Mapped[int | None] = mapped_column(Integer)
    offer_expires_on: Mapped[date | None] = mapped_column(Date)
    offer_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    offer_source: Mapped[str] = mapped_column(Text, default='')
    offer_revision: Mapped[int] = mapped_column(Integer, default=0)
    offer_currency: Mapped[str] = mapped_column(String(3), default='VND')
    offer_billing_period: Mapped[str] = mapped_column(String(16), default='UNKNOWN')
    offer_terms: Mapped[str] = mapped_column(Text, default='')
    offer_origin: Mapped[str] = mapped_column(String(16), default='LEGACY')
    offer_check_status: Mapped[str] = mapped_column(String(24), default='NOT_CHECKED')
    offer_renewal_managed: Mapped[bool] = mapped_column(Boolean, default=False)
    state: Mapped[str] = mapped_column(String(24), default=State.PENDING)
    activated_on: Mapped[date | None] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    cancel_evidence: Mapped[str] = mapped_column(Text, default='')
    cancel_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str] = mapped_column(Text, default='')
    tags: Mapped[str] = mapped_column(Text, default='')
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    profile_key: Mapped[str] = mapped_column(String(50), default=lambda: f'profile-{uuid4().hex}')
    capcut_uid: Mapped[str] = mapped_column(String(64), default='')
    renewal_status: Mapped[str] = mapped_column(String(16), default='UNVERIFIED')
    renewal_on: Mapped[date | None] = mapped_column(Date)
    renewal_checked_at: Mapped[datetime | None] = mapped_column(DateTime)


class InspectionRecord(Base):
    __tablename__ = 'account_inspections'

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'), unique=True)
    membership: Mapped[str] = mapped_column(String(12))
    plan: Mapped[str] = mapped_column(String(60))
    promotion: Mapped[str] = mapped_column(String(12))
    platform: Mapped[str] = mapped_column(String(25))
    source: Mapped[str] = mapped_column(Text)
    currency: Mapped[str | None] = mapped_column(String(3))
    period: Mapped[str | None] = mapped_column(String(16))
    original_price: Mapped[int | None] = mapped_column(Integer)
    offer_price: Mapped[int | None] = mapped_column(Integer)
    renewal_price: Mapped[int | None] = mapped_column(Integer)
    renewal_status: Mapped[str] = mapped_column(String(16))
    session_status: Mapped[str] = mapped_column(String(24), default='UNKNOWN')
    identity_level: Mapped[str] = mapped_column(String(16), default='UNKNOWN')
    observed_identity: Mapped[str] = mapped_column(String(254), default='')
    observed_name: Mapped[str] = mapped_column(String(120), default='')
    account_uid: Mapped[str] = mapped_column(String(64), default='')
    price_scope: Mapped[str] = mapped_column(String(24), default='UNKNOWN')
    expires_on: Mapped[date | None] = mapped_column(Date, default=None)
    terms: Mapped[str] = mapped_column(Text, default='')
    purchase_price: Mapped[int | None] = mapped_column(Integer)
    completeness: Mapped[str] = mapped_column(String(16), default='PARTIAL')
    started_on: Mapped[date | None] = mapped_column(Date)
    renewal_on: Mapped[date | None] = mapped_column(Date)
    purchase_platform: Mapped[str] = mapped_column(String(25), default='UNKNOWN')
    cancellation_status: Mapped[str] = mapped_column(String(16), default='UNKNOWN')
    subscription_source: Mapped[str] = mapped_column(Text, default='')
    subscription_state: Mapped[str] = mapped_column(String(16), default='UNKNOWN')
    subscription_read_status: Mapped[str] = mapped_column(String(16), default='NOT_RUN')
    checkout_read_status: Mapped[str] = mapped_column(String(24), default='NOT_RUN')
    checkout_reason: Mapped[str] = mapped_column(String(120), default='')
    checkout_details: Mapped[dict | None] = mapped_column(JSON)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class RenewalReview(Base):
    __tablename__ = 'renewal_reviews'

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'), index=True)
    status: Mapped[str] = mapped_column(String(16))
    renewal_on: Mapped[date | None] = mapped_column(Date)
    evidence: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class Payment(Base):
    __tablename__ = 'payments'
    __table_args__ = (
        Index('one_current_payment_per_account', 'account_id', unique=True,
              sqlite_where=text("status IN ('QUEUED', 'PROCESSING', 'UNKNOWN', 'PAID')")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'), index=True)
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(15), default='QUEUED')
    amount: Mapped[int] = mapped_column(Integer)
    actual_amount: Mapped[int | None] = mapped_column(Integer)
    checkout_session_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    receipt_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    subscription_id: Mapped[str | None] = mapped_column(String(255))
    offer_revision: Mapped[int] = mapped_column(Integer)
    reference: Mapped[str] = mapped_column(String(36), unique=True)
    evidence: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime)
    budget_day: Mapped[date | None] = mapped_column(Date, index=True)
    session_token: Mapped[str | None] = mapped_column(String(36))


class PaymentReview(Base):
    __tablename__ = 'payment_reviews'

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey('payments.id'), index=True)
    outcome: Mapped[str] = mapped_column(String(16))
    evidence: Mapped[str] = mapped_column(Text)
    amount: Mapped[int | None] = mapped_column(Integer)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class ReceiptRecord(Base):
    __tablename__ = 'billing_receipts'
    __table_args__ = (
        Index('billing_receipts_transaction', 'provider', 'transaction_id'),
        Index('billing_receipts_invoice', 'provider', 'invoice_id'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'), index=True)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey('payments.id'), index=True)
    platform: Mapped[str] = mapped_column(String(25))
    provider: Mapped[str] = mapped_column(String(60, collation='NOCASE'))
    plan: Mapped[str] = mapped_column(String(60))
    transaction_id: Mapped[str | None] = mapped_column(String(128))
    invoice_id: Mapped[str | None] = mapped_column(String(128))
    subscription_id: Mapped[str | None] = mapped_column(String(128))
    amount_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    transaction_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(12))
    evidence: Mapped[str] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    source: Mapped[str] = mapped_column(String(20), server_default='LEGACY_UNKNOWN')


class SubscriptionObservation(Base):
    __tablename__ = 'billing_subscription_observations'

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'), index=True)
    platform: Mapped[str] = mapped_column(String(25))
    plan: Mapped[str] = mapped_column(String(60))
    subscription_id: Mapped[str | None] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(12))
    renewal_status: Mapped[str] = mapped_column(String(12))
    cancellation: Mapped[str] = mapped_column(String(12))
    cancellation_timing: Mapped[str] = mapped_column(String(12))
    refunded: Mapped[bool | None] = mapped_column(Boolean)
    started_on: Mapped[date | None] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    renewal_on: Mapped[date | None] = mapped_column(Date)
    cancellation_on: Mapped[date | None] = mapped_column(Date)
    evidence: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime)


class Settings(Base):
    __tablename__ = 'settings'

    id: Mapped[int] = mapped_column(primary_key=True)
    daily_budget: Mapped[int] = mapped_column(Integer, default=0)
    session_budget: Mapped[int] = mapped_column(Integer, default=0)
    account_limit: Mapped[int] = mapped_column(Integer, default=0)
    transaction_limit: Mapped[int] = mapped_column(Integer, default=0)
    worker_limit: Mapped[int] = mapped_column(Integer, default=3)
    expiry_days: Mapped[int] = mapped_column(Integer, default=7)
    emergency: Mapped[bool] = mapped_column(Boolean, default=False)
    theme: Mapped[str] = mapped_column(String(10), default='Light')
    task_limit: Mapped[int] = mapped_column(Integer, default=100)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=25)
    browser_mode: Mapped[str] = mapped_column(String(12), default='Visible')


class Activity(Base):
    __tablename__ = 'activity'

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    category: Mapped[str] = mapped_column(String(25))
    level: Mapped[str] = mapped_column(String(12), default='INFO')
    message: Mapped[str] = mapped_column(Text)
    account_id: Mapped[int | None] = mapped_column(Integer)
    worker_id: Mapped[str | None] = mapped_column(String(20))
    task_id: Mapped[str | None] = mapped_column(String(36))


class TaskRecord(Base):
    __tablename__ = 'tasks'
    __table_args__ = (Index('task_account_order', 'account_id', 'created_at'),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    batch: Mapped[str] = mapped_column(String(36), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(18), index=True)
    worker_id: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    detail: Mapped[str] = mapped_column(Text, default='')
    stage: Mapped[str] = mapped_column(String(24), default='')
    stage_elapsed_ms: Mapped[int] = mapped_column(Integer, default=0)
    failure_stage: Mapped[str] = mapped_column(String(24), default='')
