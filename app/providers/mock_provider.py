from datetime import timedelta

from app.core.budget_manager import local_day
from app.core.state_machine import OfferState, Platform
from app.providers.base_provider import Offer, OfferOrigin, PaymentResult


class MockOfferProvider:
    origin = OfferOrigin.SIMULATION

    def check(self, email):
        if not email.endswith('@demo.example'):
            raise ValueError('Nguồn mô phỏng chỉ áp dụng cho tài khoản mẫu.')
        return Offer(OfferState.OFFER_AVAILABLE, 'CapCut Pro', Platform.WEB,
                     222_000, 22_000, 222_000, local_day() + timedelta(days=7), 'Nguồn mô phỏng',
                     billing_period='MONTHLY', terms='Dữ liệu giả lập cho kỳ đầu.')


class MockPaymentProvider:
    def __init__(self, outcome='PAID'):
        self.outcome = outcome

    def pay(self, reference, amount):
        evidence = f'Mô phỏng {self.outcome} · {reference[:8]}'
        return PaymentResult(self.outcome, evidence, amount if self.outcome == 'PAID' else None)
