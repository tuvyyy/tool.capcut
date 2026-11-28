import re

from app.core.state_machine import WorkflowError


SENSITIVE = re.compile(
    r'\b(?:cvv|cvc|otp)\s*[:=]?\s*\d{3,}\b|'
    r'\b(?:mật khẩu|password|cookie|authorization|(?:access[_ -]?)?token|secret|api[_ -]?key)\s*[:=]\s*[^\r\n]+|'
    r'\bbearer\s+[A-Za-z0-9._~+/-]{8,}|'
    r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}|'
    r'(?:\d[ -]?){13,19}',
    re.IGNORECASE,
)


def redact(value):
    return SENSITIVE.sub('[đã ẩn]', str(value or ''))[:1200]


def normalize_email(value):
    email = str(value or '').strip().lower()
    if len(email) > 254 or not re.fullmatch(r'[\w.!#$%&\'\*+/=?^_`{|}~-]+@[\w-]+(?:\.[\w-]+)+', email):
        raise WorkflowError('Địa chỉ email không hợp lệ.')
    return email


def safe_text(value, limit=1000):
    result = str(value or '').strip()
    if len(result) > limit:
        raise WorkflowError(f'Nội dung tối đa {limit} ký tự.')
    if SENSITIVE.search(result):
        raise WorkflowError('Hãy bỏ thông tin xác thực hoặc số thẻ. Dùng mã tham chiếu đã che.')
    return result


def required_evidence(value):
    result = safe_text(value)
    if not result:
        raise WorkflowError('Cần bằng chứng hoặc mã tham chiếu đã che.')
    return result
