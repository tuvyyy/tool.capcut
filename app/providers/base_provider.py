from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Protocol

from app.core.quote import VND
from app.core.state_machine import OfferState, Platform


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


class PaymentProvider(Protocol):
    def pay(self, reference: str, amount: int) -> PaymentResult: ...
