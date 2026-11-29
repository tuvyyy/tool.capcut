from enum import StrEnum


class WorkflowError(ValueError):
    pass


class State(StrEnum):
    PENDING = 'PENDING'
    PAYMENT_PENDING = 'PAYMENT_PENDING'
    PAID = 'PAID'
    PRO_VERIFIED = 'PRO_VERIFIED'
    CANCEL_PENDING = 'CANCEL_PENDING'
    CANCEL_VERIFIED = 'CANCEL_VERIFIED'
    COMPLETED = 'COMPLETED'
    PAYMENT_FAILED = 'PAYMENT_FAILED'
    PAYMENT_UNKNOWN = 'PAYMENT_UNKNOWN'
    PRO_NOT_VERIFIED = 'PRO_NOT_VERIFIED'
    CANCEL_FAILED = 'CANCEL_FAILED'
    CANCEL_UNKNOWN = 'CANCEL_UNKNOWN'
    MANUAL_REVIEW = 'MANUAL_REVIEW'


class OfferState(StrEnum):
    UNKNOWN = 'UNKNOWN'
    NO_OFFER = 'NO_OFFER'
    OFFER_AVAILABLE = 'OFFER_AVAILABLE'
    OFFER_EXPIRED = 'OFFER_EXPIRED'
    ALREADY_PRO = 'ALREADY_PRO'
    CHECK_FAILED = 'CHECK_FAILED'


class Platform(StrEnum):
    WEB = 'CapCut Web / PC'
    APPLE = 'App Store'
    GOOGLE = 'Google Play'


TRANSITIONS = {
    State.PENDING: {State.PAYMENT_PENDING, State.PRO_VERIFIED},
    State.PAYMENT_PENDING: {State.PAID, State.PAYMENT_FAILED, State.PAYMENT_UNKNOWN},
    State.PAYMENT_UNKNOWN: {State.PAID, State.PAYMENT_FAILED, State.MANUAL_REVIEW},
    State.MANUAL_REVIEW: {State.PAID, State.PAYMENT_FAILED},
    State.PAYMENT_FAILED: {State.PAYMENT_PENDING},
    State.PAID: {State.PRO_VERIFIED, State.PRO_NOT_VERIFIED},
    State.PRO_NOT_VERIFIED: {State.PRO_VERIFIED},
    State.PRO_VERIFIED: {State.CANCEL_PENDING, State.CANCEL_VERIFIED},
    State.CANCEL_PENDING: {State.CANCEL_VERIFIED, State.CANCEL_FAILED, State.CANCEL_UNKNOWN},
    State.CANCEL_FAILED: {State.CANCEL_PENDING, State.CANCEL_VERIFIED},
    State.CANCEL_UNKNOWN: {State.CANCEL_PENDING, State.CANCEL_VERIFIED},
    State.CANCEL_VERIFIED: {State.COMPLETED, State.CANCEL_UNKNOWN},
    State.COMPLETED: {State.CANCEL_UNKNOWN},
}

VERIFIED_CANCELLATION = {State.CANCEL_VERIFIED, State.COMPLETED}


def transition(account, target: State):
    if target not in TRANSITIONS.get(account.state, set()):
        raise WorkflowError(f'Không thể chuyển từ {account.state} sang {target}.')
    if account.state == State.PENDING and target == State.PRO_VERIFIED and account.offer_state != OfferState.ALREADY_PRO:
        raise WorkflowError('Hãy xác minh tài khoản đã có Pro trong mục Ưu đãi.')
    if target in VERIFIED_CANCELLATION and not (
        account.cancel_evidence and account.cancel_verified_at and account.expires_on
    ):
        raise WorkflowError('Cần bằng chứng, thời điểm xác minh hủy và ngày hết hạn.')
    account.state = target
