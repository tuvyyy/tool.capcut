from dataclasses import dataclass

from app.core.security import normalize_email
from app.core.state_machine import WorkflowError
from app.providers.base_provider import Offer, OfferOrigin


@dataclass(frozen=True)
class AssistedOfferProvider:
    """Records a quote observed and confirmed by the user."""

    observed_email: str
    offer: Offer
    origin = OfferOrigin.ASSISTED

    def check(self, email):
        if normalize_email(self.observed_email) != normalize_email(email):
            raise WorkflowError('Email đã đối chiếu không khớp tài khoản đang xử lý.')
        return self.offer
