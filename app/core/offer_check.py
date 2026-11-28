from enum import StrEnum

from app.core.budget_manager import local_day
from app.core.state_machine import OfferState, Platform


class OfferCheckStatus(StrEnum):
    NOT_CHECKED = 'NOT_CHECKED'
    PUBLIC_PRICE_ONLY = 'PUBLIC_PRICE_ONLY'
    IDENTITY_UNVERIFIED = 'IDENTITY_UNVERIFIED'
    IDENTITY_MISMATCH = 'IDENTITY_MISMATCH'
    OFFER_FOUND = 'OFFER_FOUND'
    NO_OFFER_FOUND = 'NO_OFFER_FOUND'
    OFFER_EXPIRED = 'OFFER_EXPIRED'
    NEEDS_MANUAL_REVIEW = 'NEEDS_MANUAL_REVIEW'


OBSERVED_OFFERS = {
    OfferCheckStatus.OFFER_FOUND: OfferState.OFFER_AVAILABLE,
    OfferCheckStatus.NO_OFFER_FOUND: OfferState.NO_OFFER,
    OfferCheckStatus.OFFER_EXPIRED: OfferState.OFFER_EXPIRED,
}


def account_offer_status(account):
    status = account.offer_check_status
    if status == OfferCheckStatus.OFFER_FOUND and account.offer_expires_on and account.offer_expires_on < local_day():
        return OfferCheckStatus.OFFER_EXPIRED
    return status


def offer_payment_block(account):
    if account_offer_status(account) == OfferCheckStatus.OFFER_EXPIRED:
        return 'Ưu đãi đã hết hạn. Hãy kiểm tra lại từ Upgrade.'
    if account_offer_status(account) != OfferCheckStatus.OFFER_FOUND or account.offer_state != OfferState.OFFER_AVAILABLE:
        return 'Cần ghi nhận ưu đãi riêng từ Upgrade trên tài khoản đã đối chiếu.'
    if account.offer_price is None or account.renewal_price is None:
        return 'Cần xác minh cả giá ưu đãi và giá gia hạn.'
    if not account.offer_renewal_managed or account.platform not in set(Platform):
        return 'Cần xác định nơi quản lý và tắt gia hạn trên nền tảng mua.'
    return ''
