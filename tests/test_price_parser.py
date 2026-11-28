import unittest

from app.core.price_parser import parse_prices, recognize_plan, suggested_price


class PriceParserTests(unittest.TestCase):
    def test_reads_explicit_vietnamese_currency_and_price_roles(self):
        prices = parse_prices(('Giá gốc: 199.000 ₫', 'Giá ưu đãi VND 69,000',
                               'Giá gia hạn', '199.000 VNĐ', 'Tiết kiệm 65%'))
        self.assertEqual([(p.amount, p.currency, p.role) for p in prices],
                         [('199000', 'VND', 'original'), ('69000', 'VND', 'offer'), ('199000', 'VND', 'renewal')])

    def test_first_period_then_renewal_and_decimal_currency(self):
        prices = parse_prices(('EUR 4,99 for the first month, then EUR 19,99 per month',))
        self.assertEqual([(p.amount, p.currency, p.role) for p in prices],
                         [('4.99', 'EUR', 'offer'), ('19.99', 'EUR', 'renewal')])

    def test_two_plan_prices_leave_roles_and_dollar_currency_unassigned(self):
        prices = parse_prices(('$19.99', 'Monthly', '$179.99', 'Yearly', 'Expires on 2026/05/04', '1200 monthly credits'))
        self.assertEqual([(p.amount, p.currency) for p in prices], [('19.99', None), ('179.99', None)])
        self.assertIsNone(suggested_price(prices, 'offer'))
        self.assertIsNone(suggested_price(prices, 'renewal'))

    def test_ambiguous_renewal_is_not_preselected(self):
        prices = parse_prices(('Renewal price USD 19.99', 'Renewal price USD 29.99', 'Offer price US$9.99'))
        self.assertIsNone(suggested_price(prices, 'renewal'))
        self.assertEqual(suggested_price(prices, 'offer').amount, '9.99')

    def test_english_ocr_transcription_of_vietnamese_prices(self):
        prices = parse_prices(('Giå göc: 199.000 d', 'Giå du däi: 69.000 d', 'Giå gia hen: 199.000 d', '30 d'))
        self.assertEqual([(p.amount, p.currency, p.role) for p in prices],
                         [('199000', 'VND', 'original'), ('69000', 'VND', 'offer'), ('199000', 'VND', 'renewal')])

    def test_plan_and_period_require_unambiguous_labels(self):
        self.assertEqual(recognize_plan(('Join Pro', '1200 monthly credits', '$19.99', 'IMonthly',
                                         '$179.99', '[Yearly')), ('CapCut Pro', None))
        self.assertEqual(recognize_plan(('CapCut Pro', 'CapCut Ultra', 'Annual credits')), ('', None))
        self.assertEqual(recognize_plan(('G6i CapCut Pro hång thång', 'Giå du däi: 69.000 d')),
                         ('CapCut Pro', 'MONTHLY'))
