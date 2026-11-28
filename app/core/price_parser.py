import re
import unicodedata
from dataclasses import dataclass


ALIASES = {
    '₫': 'VND', 'Đ': 'VND', 'VNĐ': 'VND', 'D': 'VND', 'US$': 'USD', 'CA$': 'CAD',
    'AU$': 'AUD', 'A$': 'AUD', 'NZ$': 'NZD', 'HK$': 'HKD', 'S$': 'SGD',
    '€': 'EUR', '£': 'GBP', '₹': 'INR', '₩': 'KRW', '฿': 'THB',
    'RP': 'IDR', 'RM': 'MYR', '₱': 'PHP', '$': None, '¥': None,
}
CODES = 'VND USD CAD AUD NZD HKD SGD EUR GBP INR KRW JPY CNY TWD THB IDR MYR PHP BRL MXN RUB CHF PLN HUF SEK NOK DKK KWD BHD OMR JOD'.split()
MARKERS = '|'.join(re.escape(token) for token in sorted((*CODES, *ALIASES), key=len, reverse=True))
UNIT = rf'(?<![A-Za-z])(?:{MARKERS})(?![A-Za-z])'
AMOUNT = r'(?:[0-9]{1,3}(?:[.,   ’\x27][0-9]{3})+|[0-9]+)(?:[.,][0-9]{1,3})?'
PRICE = re.compile(rf'(?:(?P<prefix>{UNIT})\s*(?P<leading>{AMOUNT})(?:\s*(?P<suffix_after>{UNIT})(?!\s*[0-9]))?'
                   rf'|(?<![\w.,])(?P<trailing>{AMOUNT})\s*(?P<suffix>{UNIT}))(?![0-9]|[.,][0-9])', re.I)
LABEL = re.compile(
    r'(?P<original>\b(?:original(?: price)?|regular price|standard price|list price|was|gia goc|gia niem yet)\b)'
    r'|(?P<offer>\b(?:offer price|introductory (?:price|rate)|promo(?:tional)? price|discounted price|sale price|'
    r'due today|pay today|first (?:month|year|period|billing cycle)|gia (?:uu|du) dai|gia khuyen mai|thang dau|ky dau|'
    r'nam dau|thanh toan hom nay)\b)'
    r'|(?P<renewal>\b(?:renewal price|renews(?: at)?|auto[- ]renews(?: at)?|then|thereafter|'
    r'gia gia h[ae]n|gia han(?: voi)?|sau do|cac ky tiep theo)\b)'
)
PLAN = re.compile(r'(?:(?:join|g[o6]i)\s+)?(?:capcut\s+)?(pro|standard|ultra|teams?)\b')
CADENCE = {
    'MONTHLY': re.compile(r'\b(?:monthly|per month|first month|hang thang|thang dau)\b'),
    'YEARLY': re.compile(r'\b(?:yearly|annually|per year|first year|hang nam|nam dau)\b'),
}


@dataclass(frozen=True)
class PriceCandidate:
    amount: str
    currency: str | None
    printed: str
    source: str
    role: str | None = None


def _plain(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.lower().replace('đ', 'd'))
                   if not unicodedata.combining(c))


def _money_number(text, currency):
    number = re.sub(r"[\s’']", '', text)
    if '.' in number and ',' in number:
        decimal = '.' if number.rfind('.') > number.rfind(',') else ','
        thousands = ',' if decimal == '.' else '.'
        integer, fraction = number.rsplit(decimal, 1)
        number = integer.replace(thousands, '') + '.' + fraction
    elif '.' in number or ',' in number:
        separator = '.' if '.' in number else ','
        groups = number.split(separator)
        if len(groups) > 2 or (len(groups[-1]) == 3 and currency not in {'KWD', 'BHD', 'OMR', 'JOD'}):
            if not 1 <= len(groups[0]) <= 3 or any(len(group) != 3 for group in groups[1:]):
                return None
            number = ''.join(groups)
        else:
            number = '.'.join(groups)
    if currency in {'VND', 'KRW', 'JPY', 'IDR'} and '.' in number:
        integer, fraction = number.split('.')
        return integer if not int(fraction) else None
    return number


def parse_prices(lines):
    candidates = []
    previous = ''
    for raw in lines:
        line = unicodedata.normalize('NFKC', raw).strip()
        matches = tuple(PRICE.finditer(line))
        for index, match in enumerate(matches):
            tokens = [part.upper() for part in (match['prefix'], match['suffix_after'], match['suffix']) if part]
            units = {unit for token in tokens if (unit := ALIASES.get(token, token))}
            if len(units) > 1:
                continue
            currency = next(iter(units), None)
            amount = _money_number(match['leading'] or match['trailing'], currency)
            if amount is None:
                continue
            # English Windows OCR can read the Vietnamese đ/₫ as a plain d.
            if 'D' in tokens and (not amount.isdecimal() or len(amount) < 4):
                continue
            start = matches[index - 1].end() if index else 0
            end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
            before = list(LABEL.finditer(_plain(line[start:match.start()])))
            after = LABEL.search(_plain(line[match.end():end]))
            prior_label = LABEL.fullmatch(_plain(previous).rstrip(' :'))
            role = before[-1].lastgroup if before else None
            if role is None and after and (len(matches) == 1 or after.lastgroup == 'offer'):
                role = after.lastgroup
            if role is None and len(matches) == 1 and prior_label:
                role = prior_label.lastgroup
            context = previous + ' · ' + line if prior_label and not before else line
            candidate = PriceCandidate(amount, currency, match.group().strip(), context[:180], role)
            if candidate not in candidates:
                candidates.append(candidate)
        previous = line
    return candidates


def suggested_price(candidates, role):
    matching = {(candidate.amount, candidate.currency): candidate for candidate in candidates if candidate.role == role}
    return next(iter(matching.values())) if len(matching) == 1 else None


def recognize_plan(lines):
    plans, periods = set(), set()
    for raw in lines:
        line = _plain(raw).strip()
        heading = re.sub(r'^[\s|\[\]()/]+', '', line)
        if re.match(r'^i(?:monthly|yearly)\b', heading):
            heading = heading[1:]
        match = PLAN.match(heading)
        if match and (len(heading.split()) <= 5 or heading.startswith(('capcut ', 'join ', 'goi ', 'g6i '))):
            plans.add('CapCut ' + match.group(1).title())
        if re.search(r'\b(?:credits?|tin dung)\b', heading) and not PRICE.search(raw):
            continue
        periods.update(period for period, pattern in CADENCE.items() if pattern.search(heading))
    return (next(iter(plans)) if len(plans) == 1 else '',
            next(iter(periods)) if len(periods) == 1 else None)
