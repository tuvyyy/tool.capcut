from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Protocol

from app.core.quote import CheckoutQuote, VND
from app.core.state_machine import OfferState, Platform
from app.providers.billing_receipt import PaymentReceipt


class OfferOrigin(StrEnum):
    ASSISTED = 'ASSISTED'
    SIMULATION = 'SIMULATION'
    LEGACY = 'LEGACY'


@dataclass(frozen=True)
class Offer:
    state: OfferState
    plan: str
    platform: Platform
    original_price: int | None = None
    price: int | None = None
    renewal_price: int | None = None
    expires_on: date | None = None
    source: str = ''
    currency: str = VND
    billing_period: str = 'UNKNOWN'
    terms: str = ''


class OfferProvider(Protocol):
    @property
    def origin(self) -> OfferOrigin: ...

    def check(self, email: str) -> Offer: ...


@dataclass(frozen=True)
class PaymentResult:
    outcome: str
    evidence: str
    amount: int | None = None
    receipt_id: str | None = None
    subscription_id: str | None = None
    receipt: PaymentReceipt | None = None


class PaymentProvider(Protocol):
    def pay(self, reference: str, amount: int) -> PaymentResult: ...


class CheckoutProvider(Protocol):
    @property
    def test_mode(self) -> bool: ...

    def quote(self, session_id: str) -> CheckoutQuote: ...

    def receipt(self, session_id: str, reference: str, email: str, plan: str,
                amount: int, currency: str) -> PaymentResult: ...
