import csv
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter

from app.core.quote import quote_amount
from app.core.state_machine import State, WorkflowError
from app.core.security import normalize_email, redact, safe_text


HEADERS = ('Email', 'Trạng thái tài khoản', 'Gói', 'Trạng thái ưu đãi', 'Giá ưu đãi',
           'Giá gia hạn', 'Ngày kích hoạt', 'Ngày hết hạn', 'Trạng thái quy trình',
           'Tắt gia hạn', 'Ghi chú', 'Nền tảng', 'Dữ liệu mẫu', 'Nhãn', 'Tiền tệ',
           'Giá gốc', 'Chu kỳ thanh toán', 'Điều kiện ưu đãi', 'Nguồn ưu đãi', 'Ngày xác minh ưu đãi',
           'Trạng thái phiên đọc', 'Free/Pro đọc được', 'Tên gói đọc được', 'Giá quan sát',
           'Giá gia hạn đọc được', 'Tiền tệ đọc được', 'Chu kỳ đọc được', 'Phạm vi giá',
           'Nguồn dữ liệu đọc', 'Xác minh danh tính', 'ID tài khoản CapCut',
           'Hết hạn đọc được', 'Thời điểm đọc', 'Trạng thái tác vụ', 'Mức đầy đủ', 'Bắt đầu đọc được',
           'Gia hạn tiếp theo đọc được', 'Tự gia hạn đọc được', 'Nền tảng mua đọc được',
           'Trạng thái hủy đọc được', 'Nguồn subscription', 'Subscription hiện tại',
           'Kết quả đọc subscription', 'Kết quả đọc checkout', 'Chi tiết đọc checkout',
           'Độ mới dữ liệu đọc', 'Lý do lần đọc gần nhất')


ALIASES = (
    {'email', 'e-mail', 'địa chỉ email', 'email address'},
    {'notes', 'note', 'ghi chú'},
    {'tags', 'tag', 'nhãn'},
)
PRIVATE_HEADERS = ('password', 'mật khẩu', 'otp', 'card', 'thẻ', 'cvv', 'cvc', 'cookie', 'token',
                   'authorization', 'secret', 'credential', 'api key')


@dataclass
class SourceFile:
    rows: list
    width: int
    errors: list

    @property
    def headers(self):
        return tuple(str(value or '').strip() for value in self.rows[0][1]) if self.rows else ()

    def mappings(self):
        headers = [value.casefold() for value in self.headers]
        known = any(header in aliases for header in headers for aliases in ALIASES)
        guess = [next((index for index, name in enumerate(headers) if name in aliases), None) for aliases in ALIASES]
        return known, (guess[0] if guess[0] is not None else 0, *guess[1:])


def load_source(path):
    path = Path(path)
    suffix = path.suffix.lower()
    rows, errors = [], []
    if suffix == '.txt':
        with path.open(encoding='utf-8-sig') as stream:
            rows = [(number, (line.strip(),)) for number, line in enumerate(stream, 1) if line.strip()]
    elif suffix == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as stream:
            sample = stream.read(4096)
            stream.seek(0)
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=',;\t').delimiter
            except csv.Error:
                delimiter = max((',', ';', '\t'), key=lambda symbol: sample.partition('\n')[0].count(symbol))
            reader = csv.reader(stream, delimiter=delimiter, strict=True)
            while True:
                number = reader.line_num + 1
                try:
                    values = next(reader)
                except StopIteration:
                    break
                except csv.Error:
                    errors.append((number, 'CSV sai dấu phân cách hoặc dấu nháy.'))
                    continue
                if values:
                    rows.append((number, values))
    elif suffix == '.xlsx':
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = [(number, values) for number, values in enumerate(workbook.active.values, 1) if any(v is not None for v in values)]
        finally:
            workbook.close()
    else:
        raise WorkflowError('Chọn tệp TXT, CSV hoặc XLSX.')
    return SourceFile(rows, max((len(values) for _, values in rows), default=1), errors)


def preview_source(source, mapping, header, existing, demo):
    indexes = [index for index in mapping if index is not None]
    if mapping[0] is None or len(indexes) != len(set(indexes)):
        raise WorkflowError('Chọn một cột email và mỗi trường phải dùng một cột riêng.')
    raw_headers = source.headers
    header_like = header or source.mappings()[0] or any(name.casefold() in PRIVATE_HEADERS for name in raw_headers)
    if any(any(fragment in raw_headers[index].casefold() for fragment in PRIVATE_HEADERS)
           for index in indexes if index < len(raw_headers) and header_like):
        raise WorkflowError('Cột chứa thông tin xác thực không được dùng để nhập.')
    found = dict(existing)
    records, preview = [], [(number, '—', 'Lỗi', error) for number, error in source.errors]
    for number, values in source.rows[int(header):]:
        email = '—'
        try:
            raw = [values[index] if index is not None and index < len(values) else None for index in mapping]
            if not str(raw[0] or '').strip():
                raise WorkflowError('Thiếu email.')
            email = normalize_email(raw[0])
            if demo != email.endswith('@demo.example'):
                raise WorkflowError('Simulation dùng miền demo.example. Live dùng email tài khoản thật.')
            notes, tags = safe_text(raw[1]), safe_text(raw[2], 160)
            if email in found:
                preview.append((number, email, 'Trùng', 'Đã lưu trữ. Có thể khôi phục trong bảng.' if found[email]
                                else 'Email đã có hoặc xuất hiện trước đó trong tệp.'))
                continue
            records.append((email, notes, tags))
            found[email] = False
            preview.append((number, email, 'Hợp lệ', ''))
        except WorkflowError as error:
            preview.append((number, email, 'Lỗi', str(error)))
    return records, sorted(preview, key=lambda line: line[0])


def _parse(rows):
    first = next(rows, None)
    if not first:
        return
    headers = [str(value or '').strip().lower() for value in first]
    email_index = next((index for index, name in enumerate(headers) if name in {'email', 'e-mail'}), None)
    if email_index is None:
        yield first[0], ''
        for row in rows:
            if row and row[0]:
                yield row[0], ''
        return
    note_index = next((index for index, name in enumerate(headers) if name in {'notes', 'note', 'ghi chú'}), None)
    for row in rows:
        if row and any(value is not None and value != '' for value in row):
            yield (row[email_index] if email_index < len(row) else '',
                   row[note_index] if note_index is not None and note_index < len(row) else '')


def read_accounts(path):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == '.txt':
        with path.open(encoding='utf-8-sig') as stream:
            return [(line.strip(), '') for line in stream if line.strip()]
    if suffix == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as stream:
            sample = stream.read(4096)
            stream.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=',;\t')
            except csv.Error:
                dialect = 'excel'
            return list(_parse(iter(csv.reader(stream, dialect))))
    if suffix == '.xlsx':
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            return list(_parse(workbook.active.values))
        finally:
            workbook.close()
    raise WorkflowError('Chọn tệp TXT, CSV hoặc XLSX.')


def _report_row(account, inspection=None, task=None):
    stale = bool(inspection and (getattr(inspection, 'is_stale', False) or
                 (task and task[1] in {'CHECK_OFFER', 'CHECK_CHECKOUT', 'SETUP_SESSION'} and task[0] != 'SUCCESS')))
    cancelled = bool(account.cancel_verified_at and account.state in {State.CANCEL_VERIFIED, State.COMPLETED})
    currency = account.offer_currency
    if inspection is not None:
        insp_currency = inspection.currency
        observed_price = inspection.purchase_price if inspection.purchase_price is not None else inspection.offer_price
        insp_fields = (
            inspection.session_status or 'UNKNOWN',
            inspection.membership or 'UNKNOWN',
            inspection.plan or 'UNKNOWN',
            quote_amount(observed_price, insp_currency) if insp_currency else None,
            quote_amount(inspection.renewal_price, insp_currency) if insp_currency else None,
            insp_currency or 'UNKNOWN',
            inspection.period or 'UNKNOWN',
            inspection.price_scope or 'UNKNOWN',
            redact(inspection.source or 'UNKNOWN'),
            inspection.identity_level or 'UNKNOWN',
            inspection.account_uid or getattr(account, 'capcut_uid', '') or 'UNKNOWN',
            inspection.expires_on,
            inspection.checked_at,
        )
    else:
        insp_fields = (
            'UNKNOWN', 'UNKNOWN', 'UNKNOWN', None, None, 'UNKNOWN', 'UNKNOWN', 'UNKNOWN',
            'UNKNOWN', 'UNKNOWN', getattr(account, 'capcut_uid', '') or 'UNKNOWN', None, None,
        )
    task_label = task[0] if task else 'UNKNOWN'
    return (account.email, account.status, account.plan, account.offer_state, quote_amount(account.offer_price, currency),
            quote_amount(account.renewal_price, currency), account.activated_on, account.expires_on, account.state,
            'Đã xác minh' if cancelled else 'Chưa xác minh', redact(account.notes), account.platform,
            'Có' if account.demo else 'Không', redact(account.tags), currency, quote_amount(account.original_price, currency),
            account.offer_billing_period, redact(account.offer_terms), account.offer_origin, account.offer_checked_at,
            *insp_fields, task_label,
            *((inspection.completeness, inspection.started_on, inspection.renewal_on, inspection.renewal_status,
               inspection.purchase_platform, inspection.cancellation_status, redact(inspection.subscription_source))
              if inspection else ('UNKNOWN', None, None, 'UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN')),
            *((inspection.subscription_state, inspection.subscription_read_status,
               inspection.checkout_read_status, inspection.checkout_reason)
              if inspection else ('UNKNOWN', 'NOT_RUN', 'NOT_RUN', '')),
            'STALE' if stale else 'CURRENT' if inspection else 'NOT_READ',
            redact(getattr(inspection, 'latest_attempt_detail', '')) if inspection else '')


def safe_csv(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def write_accounts(path, accounts, inspections=None, tasks=None):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in {'.txt', '.csv', '.xlsx'}:
        raise WorkflowError('Tên tệp phải kết thúc bằng .txt, .csv hoặc .xlsx.')
    inspections = inspections or {}
    tasks = tasks or {}
    with NamedTemporaryFile(dir=path.parent, prefix='.accre-', suffix=suffix, delete=False) as temp:
        temporary = Path(temp.name)
    try:
        if suffix == '.txt':
            temporary.write_text(''.join(f'{account.email}\n' for account in accounts), encoding='utf-8')
        elif suffix == '.csv':
            with temporary.open('w', newline='', encoding='utf-8-sig') as stream:
                writer = csv.writer(stream)
                writer.writerow(HEADERS)
                for account in accounts:
                    row = _report_row(account, inspections.get(account.id), tasks.get(account.id))
                    writer.writerow([safe_csv(value) for value in row])
        else:
            workbook = Workbook(write_only=True)
            sheet = workbook.create_sheet('AccRe')
            sheet.freeze_panes = 'B2'
            last_col = get_column_letter(len(HEADERS))
            sheet.auto_filter.ref = f'A1:{last_col}{len(accounts) + 1}'
            sheet.column_dimensions['A'].width = 36
            for col_idx in range(2, len(HEADERS) + 1):
                sheet.column_dimensions[get_column_letter(col_idx)].width = 23
            sheet.append(HEADERS)
            for account in accounts:
                cells = []
                for value in _report_row(account, inspections.get(account.id), tasks.get(account.id)):
                    cell = WriteOnlyCell(sheet, value)
                    if isinstance(value, str):
                        cell.data_type = 's'
                    cells.append(cell)
                sheet.append(cells)
            workbook.save(temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
