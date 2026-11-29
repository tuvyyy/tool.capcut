"""Two-way Google Sheets sync via owner's Google Apps Script Web App URL.

- Pulls new account emails (+ optional tags/notes) from Google Sheets into AccRe.
- Pushes fresh live inspection results (Free/Pro, prices, session status, UID,
  checked_at) back to Google Sheets matched by email.
- Never sends or imports plaintext passwords.
- Optional shared secret token is stored exclusively in Windows Credential Manager.
"""

from datetime import timezone
import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from app.core.security import normalize_email, safe_text
from app.core.state_machine import WorkflowError
from app.services.credential_vault import CredentialVault
from app.ui.common import cancellation_label, date_text, quote_money, status, task_status


ALLOWED_HOSTS = frozenset({'script.google.com', 'script.googleusercontent.com'})
TOKEN_VAULT_PREFIX = 'AccRe:GoogleSheet:'
TOKEN_VAULT_KEY = 'account-1'
TOKEN_VAULT_USER = 'google-sheets-apps-script'
LOCAL_TZ = ZoneInfo('Asia/Ho_Chi_Minh')


APPS_SCRIPT_TEMPLATE = r"""// Dán vào Google Sheet -> Tiện ích mở rộng -> Apps Script -> Triển khai (Ứng dụng web)
// Quyền truy cập: "Bất kỳ ai" (khuyến nghị đặt SHARED_TOKEN bên dưới và nhập giống nhau trong AccRe)
const SHARED_TOKEN = "";      // Tùy chọn: đặt chuỗi bí mật, ví dụ "my-secret-123"
const SHEET_NAME = "CAPCUT";  // Tên tab đồng bộ (để trống = tab đầu tiên)

const HEADERS = [
  "Email", "Phiên Live", "Gói", "Ưu đãi", "Giá mua", "Gia hạn",
  "Thanh toán", "Tự gia hạn", "Hết hạn", "CapCut UID",
  "Kiểm tra lúc", "Ghi chú tự động", "Nhãn", "Ghi chú"
];

function getSheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  return SHEET_NAME ? (ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME)) : ss.getSheets()[0];
}

function ensureHeaders_(sheet) {
  if (sheet.getLastRow() === 0) {
    sheet.getRange(1, 1, 1, HEADERS.length).setValues([HEADERS]);
    sheet.getRange(1, 1, 1, HEADERS.length).setFontWeight("bold");
  }
}

function jsonOut_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  try {
    const body = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    if (SHARED_TOKEN && String(body.token || "") !== SHARED_TOKEN) {
      return jsonOut_({ ok: false, error: "INVALID_TOKEN" });
    }
    const sheet = getSheet_();
    ensureHeaders_(sheet);
    const action = String(body.action || "pull").toLowerCase();

    if (action === "pull") {
      const lastRow = sheet.getLastRow();
      if (lastRow < 2) return jsonOut_({ ok: true, rows: [] });
      const data = sheet.getRange(1, 1, lastRow, Math.max(sheet.getLastColumn(), HEADERS.length)).getValues();
      const hdr = data[0].map(h => String(h || "").trim().toLowerCase());
      const emailIdx = hdr.findIndex(h => h === "email" || h.indexOf("mail") >= 0);
      const tagIdx = hdr.findIndex(h => h === "nhãn" || h === "tags" || h === "tag");
      const noteIdx = hdr.findIndex(h => h === "ghi chú" || h === "notes" || h === "note");
      const colEmail = emailIdx >= 0 ? emailIdx : 0;
      const rows = [];
      for (let i = 1; i < data.length; i++) {
        const email = String(data[i][colEmail] || "").trim();
        if (!email || email.indexOf("@") < 0) continue;
        rows.push({
          email: email,
          tags: tagIdx >= 0 ? String(data[i][tagIdx] || "").trim() : "",
          notes: noteIdx >= 0 ? String(data[i][noteIdx] || "").trim() : ""
        });
      }
      return jsonOut_({ ok: true, rows: rows });
    }

    if (action === "push") {
      const incoming = Array.isArray(body.rows) ? body.rows : [];
      const lastRow = sheet.getLastRow();
      const indexByEmail = {};
      if (lastRow >= 2) {
        const existing = sheet.getRange(2, 1, lastRow - 1, 1).getValues();
        for (let i = 0; i < existing.length; i++) {
          const key = String(existing[i][0] || "").trim().toLowerCase();
          if (key) indexByEmail[key] = i + 2;
        }
      }
      let updated = 0, created = 0;
      for (let i = 0; i < incoming.length; i++) {
        const r = incoming[i] || {};
        const key = String(r.email || "").trim().toLowerCase();
        if (!key) continue;
        // Chỉ ghi vào cột A..N, giữ nguyên mọi cột bổ sung của bạn ở bên phải (O, P...)
        const values = [[
          r.email || "", r.session_state || "", r.membership || "", r.promotion || "",
          r.purchase_price || "", r.renewal_price || "", r.payment_status || "",
          r.renewal_status || "", r.expires_on || "", r.capcut_uid || "",
          r.checked_at || "", r.auto_note || "", r.tags || "", r.notes || ""
        ]];
        if (indexByEmail[key]) {
          sheet.getRange(indexByEmail[key], 1, 1, HEADERS.length).setValues(values);
          updated++;
        } else {
          sheet.appendRow(values[0]);
          indexByEmail[key] = sheet.getLastRow();
          created++;
        }
      }
      return jsonOut_({ ok: true, updated: updated, created: created });
    }

    return jsonOut_({ ok: false, error: "UNKNOWN_ACTION" });
  } catch (err) {
    return jsonOut_({ ok: false, error: String(err) });
  }
}
"""


def validate_apps_script_url(url):
    text = str(url or '').strip()
    if not text:
        raise WorkflowError('Nhập URL Google Apps Script Web App trước khi đồng bộ.')
    parsed = urlsplit(text)
    if (parsed.scheme != 'https' or parsed.hostname not in ALLOWED_HOSTS
            or parsed.username is not None or parsed.password is not None
            or not parsed.path.startswith('/macros/s/')):
        raise WorkflowError('URL phải là địa chỉ HTTPS chính thức của Google Apps Script (https://script.google.com/macros/s/.../exec).')
    return text


def token_vault():
    return CredentialVault(prefix=TOKEN_VAULT_PREFIX)


def load_sheet_token(vault=None):
    store = vault or token_vault()
    return store.load_password(TOKEN_VAULT_KEY, expected_email=None) or ''


def save_sheet_token(secret, vault=None):
    store = vault or token_vault()
    if not secret:
        store.delete_credential(TOKEN_VAULT_KEY)
        return
    if not store.available():
        raise WorkflowError('Windows Credential Manager không khả dụng để lưu mã bảo mật.')
    # Bypass email validation by using a valid synthetic identifier inside the isolated token prefix
    store.store_password(TOKEN_VAULT_KEY, 'sheets-token@local.invalid', str(secret))


def has_sheet_token(vault=None):
    store = vault or token_vault()
    return store.has_credential(TOKEN_VAULT_KEY, expected_email=None)


def _format_ts(value):
    if not value:
        return ''
    return value.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).strftime('%d/%m/%Y %H:%M:%S')


def _auto_note(account, ins, fresh, payment, buy_text, checked):
    notes = []
    if payment is not None and payment.status == 'PAID':
        paid_money = quote_money(payment.amount, getattr(payment, 'currency', 'VND') or 'VND')
        notes.append(f'Đã thanh toán {paid_money}')
        if account.cancel_verified_at and account.renewal_status == 'OFF':
            notes.append('Đã tắt gia hạn')
    elif payment is not None and payment.status in {'PROCESSING', 'UNKNOWN'}:
        notes.append(f'Thanh toán: {status(payment.status)}')
    if fresh:
        if ins.membership in {'PRO', 'ULTRA', 'TEAMS'}:
            notes.append(f'Đang có {ins.plan or ins.membership}')
        elif ins.promotion == 'FOUND':
            notes.append(f'Có ưu đãi {buy_text}')
        elif buy_text != '—':
            notes.append(f'Giá chuẩn {buy_text}')
        if checked:
            notes.append(f'Kiểm tra {checked}')
    elif not notes:
        notes.append(status(account.session_state))
    return ' · '.join(notes)


def build_sheet_rows(workspace):
    """Build strictly fresh, non-secret live account rows for Google Sheets export."""
    accounts = [a for a in workspace.accounts(False) if not a.archived]
    inspections = workspace.latest_inspections()
    payments = workspace.latest_payments(False)
    tasks = workspace.latest_tasks()
    rows = []
    for account in accounts:
        ins = inspections.get(account.id)
        fresh = ins is not None and not getattr(ins, 'is_stale', False)
        payment = payments.get(account.id)
        task = tasks.get(account.id)
        task_label = task_status(*task[:2]) if task else '—'
        pay_label = status(payment.status) if payment is not None else '—'
        renewal_label = cancellation_label(account)
        expires = account.expires_on
        if fresh:
            membership = {'FREE': 'Miễn phí', 'PRO': 'Pro', 'STANDARD': 'Standard',
                          'TEAMS': 'Teams', 'ULTRA': 'Ultra'}.get(ins.membership, 'Chưa rõ')
            promo = ('Có ưu đãi' if ins.promotion == 'FOUND' else
                     'Không có ưu đãi' if ins.promotion == 'ABSENT' else
                     'Đã có Pro' if ins.membership in {'PRO', 'ULTRA', 'TEAMS'} else 'Chưa thấy ưu đãi')
            buy = ins.purchase_price if ins.purchase_price is not None else ins.offer_price
            buy_text = quote_money(buy, ins.currency) if buy is not None else '—'
            ren_text = quote_money(ins.renewal_price, ins.currency) if ins.renewal_price is not None else '—'
            currency = ins.currency or ''
            scope = status(ins.price_scope) if ins.price_scope and ins.price_scope != 'UNKNOWN' else ''
            identity = ins.identity_level or ''
            checked = _format_ts(ins.checked_at)
            uid = account.capcut_uid or ins.account_uid or ''
            if ins.renewal_status in {'ON', 'OFF'}:
                renewal_label = status(ins.renewal_status)
            if ins.expires_on:
                expires = ins.expires_on
        else:
            membership = 'Chưa xác minh'
            promo = 'Chưa đọc tự động'
            buy_text = '—'
            ren_text = '—'
            currency = ''
            scope = ''
            identity = ''
            checked = ''
            uid = account.capcut_uid or ''
        rows.append({
            'email': account.email,
            'session_state': status(account.session_state),
            'membership': membership,
            'promotion': promo,
            'purchase_price': buy_text,
            'renewal_price': ren_text,
            'payment_status': pay_label,
            'renewal_status': renewal_label,
            'expires_on': date_text(expires) if expires else '—',
            'currency': currency,
            'price_scope': scope,
            'identity_level': identity,
            'capcut_uid': uid,
            'checked_at': checked,
            'task_status': task_label,
            'auto_note': _auto_note(account, ins, fresh, payment, buy_text, checked),
            'tags': account.tags or '',
            'notes': account.notes or '',
        })
    return rows


def _post_json(url, payload, timeout=25):
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = Request(url, data=data, method='POST', headers={
        'Content-Type': 'application/json; charset=utf-8',
        'Accept': 'application/json',
        'User-Agent': 'AccRe-CapCut-Manager/4.3',
    })
    context = ssl.create_default_context()
    try:
        with urlopen(req, timeout=timeout, context=context) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
    except HTTPError as error:
        raise WorkflowError(f'Google Sheet trả lỗi HTTP {error.code}. Kiểm tra lại quyền triển khai Apps Script.') from error
    except URLError as error:
        raise WorkflowError(f'Không kết nối được Google Sheet ({error.reason}).') from error
    except TimeoutError as error:
        raise WorkflowError('Hết thời gian kết nối Google Sheet.') from error
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as error:
        raise WorkflowError('Phản hồi từ Google Apps Script không phải JSON hợp lệ. Kiểm tra lại URL /exec và quyền "Bất kỳ ai".') from error
    if not isinstance(parsed, dict) or not parsed.get('ok'):
        err = parsed.get('error') if isinstance(parsed, dict) else 'UNKNOWN'
        if err == 'INVALID_TOKEN':
            raise WorkflowError('Mã bảo mật (Token) không khớp với SHARED_TOKEN trong Google Apps Script.')
        raise WorkflowError(f'Google Sheet báo lỗi: {err}')
    return parsed


def pull_from_sheet(url, workspace, token='', *, timeout=25):
    clean_url = validate_apps_script_url(url)
    response = _post_json(clean_url, {'action': 'pull', 'token': str(token or '')}, timeout=timeout)
    remote_rows = response.get('rows') or []
    to_add = []
    invalid = 0
    for item in remote_rows:
        if not isinstance(item, dict):
            invalid += 1
            continue
        raw_email = item.get('email', '')
        try:
            email = normalize_email(raw_email)
            if email.endswith('@demo.example'):
                invalid += 1
                continue
            notes = safe_text(item.get('notes', ''))
            tags = safe_text(item.get('tags', ''), 160)
        except WorkflowError:
            invalid += 1
            continue
        # Never import passwords from Google Sheets; default to AUTO so owner sets auth safely
        to_add.append((email, notes, tags, 'AUTO'))
    added, duplicates, add_invalid = workspace.add_accounts(to_add, demo=False) if to_add else (0, 0, 0)
    workspace.event('Google Sheet', f'Kéo từ Google Sheet: thêm {added} · trùng {duplicates} · bỏ qua {invalid + add_invalid}.')
    return {
        'total_remote': len(remote_rows),
        'added': added,
        'duplicates': duplicates,
        'invalid': invalid + add_invalid,
    }


def push_to_sheet(url, workspace, token='', *, timeout=25):
    clean_url = validate_apps_script_url(url)
    rows = build_sheet_rows(workspace)
    response = _post_json(clean_url, {'action': 'push', 'token': str(token or ''), 'rows': rows}, timeout=timeout)
    updated = int(response.get('updated') or 0)
    created = int(response.get('created') or 0)
    workspace.event('Google Sheet', f'Đẩy lên Google Sheet: {len(rows)} tài khoản (cập nhật {updated} · thêm mới {created}).')
    return {'pushed': len(rows), 'updated': updated, 'created': created}


def sync_with_sheet(url, workspace, token='', *, timeout=25):
    pulled = pull_from_sheet(url, workspace, token=token, timeout=timeout)
    pushed = push_to_sheet(url, workspace, token=token, timeout=timeout)
    return {'pulled': pulled, 'pushed': pushed}
