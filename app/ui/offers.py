from datetime import date

from app.core.quote import PERIODS, currency_code, parse_quote_price, quote_input
from app.core.state_machine import OfferState, Platform
from app.providers.base_provider import Offer
from app.ui.common import Form, choices, field, status


def edit_offer(window, account):
    dialog = Form(window, 'Ghi nhận ưu đãi mô phỏng', account.email)
    state = choices([(value, status(value)) for value in OfferState], account.offer_state)
    platform = choices([(value, value.value) for value in Platform], account.platform)
    plan, currency = field(account.plan), field(account.offer_currency)
    currency.setMaxLength(3)
    original, price, renewal = [field(quote_input(value, account.offer_currency)) for value in
                                (account.original_price, account.offer_price, account.renewal_price)]
    expires = field(account.offer_expires_on, 'YYYY-MM-DD')
    period = choices(PERIODS.items(), account.offer_billing_period)
    terms = field(account.offer_terms, 'Đối tượng, giới hạn hoặc điều kiện hiển thị')
    source = field(account.offer_source, 'Vị trí hoặc mã tham chiếu đã che')
    for name, widget in [('Trạng thái', state), ('Nền tảng mua', platform), ('Tên gói', plan), ('Đơn vị tiền tệ', currency),
                         ('Giá gốc', original), ('Giá ưu đãi', price), ('Giá gia hạn', renewal), ('Chu kỳ', period),
                         ('Điều kiện', terms), ('Hạn ưu đãi', expires), ('Nguồn xác minh', source)]:
        dialog.fields.addRow(name, widget)

    def save():
        code = currency_code(currency.text())
        prices = [parse_quote_price(widget.text(), code) for widget in (original, price, renewal)]
        expiry = date.fromisoformat(expires.text().strip()) if expires.text().strip() else None
        offer = Offer(state.currentData(), plan.text(), platform.currentData(), *prices, expiry, source.text(),
                      code, period.currentData(), terms.text())
        window.workspace.apply_offer(account.id, offer)

    if dialog.show_for(save):
        window.saved('Đã ghi nhận ưu đãi mô phỏng.')
