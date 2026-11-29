from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.core.state_machine import WorkflowError
from app.models import Payment, Settings


def local_day(moment=None):
    zone = ZoneInfo('Asia/Ho_Chi_Minh')
    return (datetime.now(zone) if moment is None else moment.astimezone(zone)).date()


RESERVED = ('PROCESSING', 'UNKNOWN', 'PAID')
BUDGET_LOCK = 'Thanh toán đang bị khóa vì chưa thiết lập ngân sách.'


def budget_lock(settings):
    if min(settings.daily_budget, settings.session_budget, settings.account_limit) <= 0:
        return BUDGET_LOCK
    if settings.transaction_limit <= 0:
        return 'Thanh toán đang bị khóa vì số giao dịch tối đa mỗi ngày là 0.'
    return ''


def totals(session, *criteria):
    amount = func.coalesce(Payment.actual_amount, Payment.amount)
    return session.execute(
        select(func.coalesce(func.sum(amount), 0), func.count(Payment.id)).where(*criteria)
    ).one()


def authorize(session, payment, session_token, day):
    settings = session.get(Settings, 1)
    if settings.emergency:
        raise WorkflowError('Dừng khẩn cấp đang bật.')
    reason = budget_lock(settings)
    if reason:
        raise WorkflowError(reason)
    scope = (Payment.demo == payment.demo, Payment.status.in_(RESERVED))
    daily, _ = totals(session, *scope, Payment.budget_day == day)
    _, count = totals(session, Payment.demo == payment.demo, Payment.budget_day == day)
    current, _ = totals(session, *scope, Payment.session_token == session_token)
    if payment.amount > settings.account_limit:
        raise WorkflowError('Giá vượt giới hạn trên một tài khoản.')
    if daily + payment.amount > settings.daily_budget:
        raise WorkflowError('Vượt ngân sách ngày.')
    if current + payment.amount > settings.session_budget:
        raise WorkflowError('Vượt ngân sách phiên ứng dụng.')
    if count >= settings.transaction_limit:
        raise WorkflowError('Đã đạt số giao dịch tối đa trong ngày.')
