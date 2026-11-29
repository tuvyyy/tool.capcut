"""Two-way Google Sheets sync via owner's Google Apps Script Web App URL.

- Migrates legacy Google Sheets headers non-destructively (column-name mapped,
  appending only missing columns to the right so existing columns/data never shift).
- Enforces mandatory SHARED_TOKEN authentication on every sync call.
- Preserves user-edited Tags (Nhãn) and Notes (Ghi chú) on Sheets and surfaces
  explicit conflict records during two-way sync.
- Preserves price source (Nguồn giá), identity level (Danh tính), verification
  timestamp (Kiểm tra lúc), and stale status (Trạng thái dữ liệu).
- Never sends or imports plaintext passwords.
"""

from datetime import timezone
import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from app.core.quote import inspection_amounts
from app.core.security import normalize_email, safe_text
from app.core.state_machine import WorkflowError
from app.services.credential_vault import CredentialVault
from app.ui.common import cancellation_label, date_text, quote_money, status, task_status


ALLOWED_HOSTS = frozenset({'script.google.com', 'script.googleusercontent.com'})
TOKEN_VAULT_PREFIX = 'AccRe:GoogleSheet:'
TOKEN_VAULT_KEY = 'account-1'
TOKEN_PLACEHOLDER = 'CHANGE_ME_STRONG_TOKEN'
MIN_TOKEN_LEN = 8
LOCAL_TZ = ZoneInfo('Asia/Ho_Chi_Minh')


# Canonical 19-column schema preserving all v1 audit fields + v2 operational fields
SHEET_COLUMNS = (
    ('email', 'Email'),
    ('session_state', 'Phiên Live'),
    ('membership', 'Gói'),
    ('promotion', 'Ưu đãi'),
    ('purchase_price', 'Giá mua'),
    ('renewal_price', 'Gia hạn'),
    ('currency', 'Tiền tệ'),
    ('price_scope', 'Nguồn giá'),
    ('identity_level', 'Danh tính'),
    ('data_state', 'Trạng thái dữ liệu'),
    ('payment_status', 'Thanh toán'),
    ('renewal_status', 'Tự gia hạn'),
    ('expires_on', 'Hết hạn'),
    ('capcut_uid', 'CapCut UID'),
    ('checked_at', 'Kiểm tra lúc'),
    ('task_status', 'Tác vụ'),
    ('auto_note', 'Ghi chú tự động'),
    ('tags', 'Nhãn'),
    ('notes', 'Ghi chú'),
)
SHEET_HEADERS = [label for _, label in SHEET_COLUMNS]
HEADER_ALIASES = {
    'email': ('email',),
    'session_state': ('phiên live', 'session_state', 'trạng thái phiên'),
    'membership': ('gói', 'membership', 'free/pro'),
    'promotion': ('ưu đãi', 'promotion'),
    'purchase_price': ('giá mua', 'purchase_price', 'giá quan sát'),
    'renewal_price': ('gia hạn', 'giá gia hạn', 'renewal_price'),
    'currency': ('tiền tệ', 'currency'),
    'price_scope': ('nguồn giá', 'price_scope', 'phạm vi giá'),
    'identity_level': ('danh tính', 'xác minh danh tính', 'identity_level'),
    'data_state': ('trạng thái dữ liệu', 'data_state', 'dữ liệu cũ'),
    'payment_status': ('thanh toán', 'payment_status'),
    'renewal_status': ('tự gia hạn', 'renewal_status'),
    'expires_on': ('hết hạn', 'ngày hết hạn', 'expires_on'),
    'capcut_uid': ('capcut uid', 'uid', 'capcut_uid'),
    'checked_at': ('kiểm tra lúc', 'thời điểm kiểm tra', 'checked_at'),
    'task_status': ('tác vụ', 'task_status'),
    'auto_note': ('ghi chú tự động', 'auto_note'),
    'tags': ('nhãn', 'tags', 'tag'),
    'notes': ('ghi chú', 'notes', 'note'),
}
USER_OWNED_FIELDS = frozenset({'tags', 'notes'})


APPS_SCRIPT_TEMPLATE = r"""// Dán vào Google Sheet -> Tiện ích mở rộng -> Apps Script -> Triển khai (Ứng dụng web)
// BẮT BUỘC đổi SHARED_TOKEN thành chuỗi bí mật >= 8 ký tự và nhập giống nhau trong AccRe.
const SHARED_TOKEN = "CHANGE_ME_STRONG_TOKEN";
const SHEET_NAME = "CAPCUT";  // Tên tab đồng bộ (để trống = tab đầu tiên)

const SCHEMA = [
  { key: "email", label: "Email", aliases: ["email"] },
  { key: "session_state", label: "Phiên Live", aliases: ["phiên live", "session_state", "trạng thái phiên"] },
  { key: "membership", label: "Gói", aliases: ["gói", "membership", "free/pro"] },
  { key: "promotion", label: "Ưu đãi", aliases: ["ưu đãi", "promotion"] },
  { key: "purchase_price", label: "Giá mua", aliases: ["giá mua", "purchase_price", "giá quan sát"] },
  { key: "renewal_price", label: "Gia hạn", aliases: ["gia hạn", "giá gia hạn", "renewal_price"] },
  { key: "currency", label: "Tiền tệ", aliases: ["tiền tệ", "currency"] },
  { key: "price_scope", label: "Nguồn giá", aliases: ["nguồn giá", "price_scope", "phạm vi giá"] },
  { key: "identity_level", label: "Danh tính", aliases: ["danh tính", "xác minh danh tính", "identity_level"] },
  { key: "data_state", label: "Trạng thái dữ liệu", aliases: ["trạng thái dữ liệu", "data_state", "dữ liệu cũ"] },
  { key: "payment_status", label: "Thanh toán", aliases: ["thanh toán", "payment_status"] },
  { key: "renewal_status", label: "Tự gia hạn", aliases: ["tự gia hạn", "renewal_status"] },
  { key: "expires_on", label: "Hết hạn", aliases: ["hết hạn", "ngày hết hạn", "expires_on"] },
  { key: "capcut_uid", label: "CapCut UID", aliases: ["capcut uid", "uid", "capcut_uid"] },
  { key: "checked_at", label: "Kiểm tra lúc", aliases: ["kiểm tra lúc", "thời điểm kiểm tra", "checked_at"] },
  { key: "task_status", label: "Tác vụ", aliases: ["tác vụ", "task_status"] },
  { key: "auto_note", label: "Ghi chú tự động", aliases: ["ghi chú tự động", "auto_note"] },
  { key: "tags", label: "Nhãn", aliases: ["nhãn", "tags", "tag"] },
  { key: "notes", label: "Ghi chú", aliases: ["ghi chú", "notes", "note"] }
];

function getSheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  return SHEET_NAME ? (ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME)) : ss.getSheets()[0];
}

// Migration an toàn: giữ nguyên vị trí các cột cũ + cột tự thêm của người dùng,
// chỉ nối thêm các cột mới còn thiếu vào bên phải, tuyệt đối không làm lệch dữ liệu.
function migrateAndMapHeaders_(sheet) {
  if (sheet.getLastRow() === 0) {
    const labels = SCHEMA.map(c => c.label);
    sheet.getRange(1, 1, 1, labels.length).setValues([labels]);
    sheet.getRange(1, 1, 1, labels.length).setFontWeight("bold");
  }
  const lastCol = Math.max(sheet.getLastColumn(), 1);
  const row1 = sheet.getRange(1, 1, 1, lastCol).getValues()[0].map(v => String(v || "").trim());
  const lower = row1.map(v => v.toLowerCase());
  const colMap = {};
  const missing = [];

  for (let i = 0; i < SCHEMA.length; i++) {
    const spec = SCHEMA[i];
    let found = -1;
    for (let c = 0; c < lower.length; c++) {
      if (spec.aliases.indexOf(lower[c]) >= 0) {
        found = c + 1;
        break;
      }
    }
    if (found > 0) {
      colMap[spec.key] = found;
    } else {
      missing.push(spec);
    }
  }

  let nextCol = row1.length;
  while (nextCol > 0 && !row1[nextCol - 1]) nextCol--;
  if (missing.length > 0) {
    const startCol = nextCol + 1;
    const addLabels = missing.map(spec => spec.label);
    sheet.getRange(1, startCol, 1, addLabels.length).setValues([addLabels]);
    sheet.getRange(1, startCol, 1, addLabels.length).setFontWeight("bold");
    for (let i = 0; i < missing.length; i++) {
      colMap[missing[i].key] = startCol + i;
    }
  }
  return {
    colMap: colMap,
    totalCols: Math.max(sheet.getLastColumn(), nextCol + missing.length),
    migratedColumns: missing.map(spec => spec.label)
  };
}

function jsonOut_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  try {
    const body = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    if (!SHARED_TOKEN || SHARED_TOKEN === "CHANGE_ME_STRONG_TOKEN" || SHARED_TOKEN.length < 8) {
      return jsonOut_({ ok: false, error: "TOKEN_NOT_CONFIGURED" });
    }
    if (String(body.token || "") !== SHARED_TOKEN) {
      return jsonOut_({ ok: false, error: "INVALID_TOKEN" });
    }

    const sheet = getSheet_();
    const meta = migrateAndMapHeaders_(sheet);
    const colMap = meta.colMap;
    const emailCol = colMap.email || 1;
    const action = String(body.action || "pull").toLowerCase();

    if (action === "pull") {
      const lastRow = sheet.getLastRow();
      if (lastRow < 2) return jsonOut_({ ok: true, rows: [], migrated_columns: meta.migratedColumns });
      const data = sheet.getRange(2, 1, lastRow - 1, meta.totalCols).getValues();
      const rows = [];
      for (let i = 0; i < data.length; i++) {
        const email = String(data[i][emailCol - 1] || "").trim();
        if (!email || email.indexOf("@") < 0) continue;
        rows.push({
          email: email,
          tags: colMap.tags ? String(data[i][colMap.tags - 1] || "").trim() : "",
          notes: colMap.notes ? String(data[i][colMap.notes - 1] || "").trim() : "",
          checked_at: colMap.checked_at ? String(data[i][colMap.checked_at - 1] || "").trim() : ""
        });
      }
      return jsonOut_({ ok: true, rows: rows, migrated_columns: meta.migratedColumns });
    }

    if (action === "push") {
      const incoming = Array.isArray(body.rows) ? body.rows : [];
      const preserveUser = body.preserve_user_fields !== false;
      const lastRow = sheet.getLastRow();
      const indexByEmail = {};
      const existingData = lastRow >= 2 ? sheet.getRange(2, 1, lastRow - 1, meta.totalCols).getValues() : [];
      for (let i = 0; i < existingData.length; i++) {
        const key = String(existingData[i][emailCol - 1] || "").trim().toLowerCase();
        if (key) indexByEmail[key] = i;
      }

      let updated = 0, created = 0;
      const conflicts = [];
      for (let i = 0; i < incoming.length; i++) {
        const r = incoming[i] || {};
        const key = String(r.email || "").trim().toLowerCase();
        if (!key) continue;

        if (indexByEmail[key] !== undefined) {
          const idx = indexByEmail[key];
          const rowNum = idx + 2;
          const current = existingData[idx].slice();
          while (current.length < meta.totalCols) current.push("");
          for (let s = 0; s < SCHEMA.length; s++) {
            const field = SCHEMA[s].key;
            const colIdx = colMap[field];
            if (!colIdx) continue;
            const incomingVal = String(r[field] !== undefined && r[field] !== null ? r[field] : "");
            const existingVal = String(current[colIdx - 1] || "").trim();
            if (preserveUser && (field === "tags" || field === "notes")) {
              if (existingVal && existingVal !== incomingVal.trim()) {
                conflicts.push({
                  email: r.email,
                  field: field,
                  sheet_value: existingVal,
                  incoming_value: incomingVal.trim(),
                  resolution: "KEPT_SHEET"
                });
                continue;
              }
              if (!existingVal && incomingVal.trim()) {
                current[colIdx - 1] = incomingVal;
              }
              continue;
            }
            current[colIdx - 1] = incomingVal;
          }
          sheet.getRange(rowNum, 1, 1, current.length).setValues([current]);
          existingData[idx] = current;
          updated++;
        } else {
          const freshRow = new Array(meta.totalCols).fill("");
          for (let s = 0; s < SCHEMA.length; s++) {
            const field = SCHEMA[s].key;
            const colIdx = colMap[field];
            if (!colIdx) continue;
            freshRow[colIdx - 1] = String(r[field] !== undefined && r[field] !== null ? r[field] : "");
          }
          sheet.appendRow(freshRow);
          existingData.push(freshRow);
          indexByEmail[key] = existingData.length - 1;
          created++;
        }
      }
      return jsonOut_({
        ok: true,
        updated: updated,
        created: created,
        conflicts: conflicts,
        migrated_columns: meta.migratedColumns
      });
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


def validate_sheet_token(token):
    secret = str(token or '').strip()
    if len(secret) < MIN_TOKEN_LEN or secret == TOKEN_PLACEHOLDER:
        raise WorkflowError(f'Bắt buộc nhập Mã bảo mật (SHARED_TOKEN, tối thiểu {MIN_TOKEN_LEN} ký tự) trước khi đồng bộ Google Sheet.')
    return secret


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
    clean = validate_sheet_token(secret)
    if not store.available():
        raise WorkflowError('Windows Credential Manager không khả dụng để lưu mã bảo mật.')
    store.store_password(TOKEN_VAULT_KEY, 'sheets-token@local.invalid', clean)


def has_sheet_token(vault=None):
    store = vault or token_vault()
    return store.has_credential(TOKEN_VAULT_KEY, expected_email=None)


def migrate_sheet_headers(existing_headers):
    """Non-destructively map existing Google Sheet headers and append only missing schema columns.

    Returns (updated_headers, col_map_0based, added_labels). Existing column indices
    and any extra user columns (e.g. Khách, SĐT) are strictly preserved in place.
    """
    headers = [str(h or '').strip() for h in (existing_headers or [])]
    while headers and not headers[-1]:
        headers.pop()
    if not headers:
        headers = list(SHEET_HEADERS)
        col_map = {key: idx for idx, (key, _) in enumerate(SHEET_COLUMNS)}
        return headers, col_map, list(SHEET_HEADERS)

    lower = [h.casefold() for h in headers]
    col_map = {}
    added = []
    for key, label in SHEET_COLUMNS:
        aliases = HEADER_ALIASES[key]
        found = next((idx for idx, name in enumerate(lower) if name in aliases), None)
        if found is not None:
            col_map[key] = found
        else:
            col_map[key] = len(headers)
            headers.append(label)
            lower.append(label.casefold())
            added.append(label)
    return headers, col_map, added


def apply_sheet_push_matrix(existing_headers, existing_rows, incoming_rows, *, preserve_user_fields=True):
    """Reference implementation of the Apps Script push/migration/conflict algorithm.

    Used both for exact behavioral verification in tests and direct API sync workflows.
    """
    headers, col_map, migrated = migrate_sheet_headers(existing_headers)
    width = len(headers)
    rows = []
    for row in existing_rows:
        padded = [str(c) if c is not None else '' for c in row]
        if len(padded) < width:
            padded.extend([''] * (width - len(padded)))
        rows.append(padded)

    email_col = col_map['email']
    index_by_email = {}
    for idx, row in enumerate(rows):
        key = row[email_col].strip().casefold()
        if key:
            index_by_email[key] = idx

    updated = 0
    created = 0
    conflicts = []
    for item in incoming_rows:
        email = str(item.get('email') or '').strip()
        key = email.casefold()
        if not key:
            continue
        if key in index_by_email:
            row = rows[index_by_email[key]]
            for field, _ in SHEET_COLUMNS:
                col_idx = col_map[field]
                incoming_val = str(item.get(field) if item.get(field) is not None else '')
                existing_val = row[col_idx].strip()
                if preserve_user_fields and field in USER_OWNED_FIELDS:
                    if existing_val and existing_val != incoming_val.strip():
                        conflicts.append({
                            'email': email,
                            'field': field,
                            'sheet_value': existing_val,
                            'incoming_value': incoming_val.strip(),
                            'resolution': 'KEPT_SHEET',
                        })
                        continue
                    if not existing_val and incoming_val.strip():
                        row[col_idx] = incoming_val
                    continue
                row[col_idx] = incoming_val
            updated += 1
        else:
            fresh_row = [''] * width
            for field, _ in SHEET_COLUMNS:
                fresh_row[col_map[field]] = str(item.get(field) if item.get(field) is not None else '')
            rows.append(fresh_row)
            index_by_email[key] = len(rows) - 1
            created += 1

    return {
        'headers': headers,
        'rows': rows,
        'updated': updated,
        'created': created,
        'conflicts': conflicts,
        'migrated_columns': migrated,
    }


def _format_ts(value):
    if not value:
        return ''
    return value.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).strftime('%d/%m/%Y %H:%M:%S')


def _identity_summary(ins, stale=False):
    level = getattr(ins, 'identity_level', '') or 'UNKNOWN'
    observed = getattr(ins, 'observed_identity', '') or ''
    base = f'{level} ({observed})' if observed and level != 'EXACT' else level
    return f'Cũ · {base}' if stale else base


def _price_source_summary(ins, stale=False):
    scope = getattr(ins, 'price_scope', '') or 'UNKNOWN'
    if scope != 'UNKNOWN':
        base = status(scope)
    elif getattr(ins, 'source', ''):
        base = ins.source
    else:
        base = 'Chưa có nguồn giá'
    return f'Cũ · {base}' if stale else base


def _auto_note(account, ins, stale, payment, buy_text, checked):
    notes = []
    if payment is not None and payment.status == 'PAID':
        paid_money = quote_money(payment.amount, getattr(payment, 'currency', 'VND') or 'VND')
        notes.append(f'Đã thanh toán {paid_money}')
        if account.cancel_verified_at and account.renewal_status == 'OFF':
            notes.append('Đã tắt gia hạn')
    elif payment is not None and payment.status in {'PROCESSING', 'UNKNOWN'}:
        notes.append(f'Thanh toán: {status(payment.status)}')
    if ins is not None and not stale:
        if ins.membership in {'PRO', 'ULTRA', 'TEAMS'}:
            notes.append(f'Đang có {ins.plan or ins.membership}')
        elif ins.promotion == 'FOUND':
            notes.append(f'Có ưu đãi {buy_text}')
        elif buy_text != '—':
            notes.append(f'Giá chuẩn {buy_text}')
        if checked:
            notes.append(f'Kiểm tra {checked}')
    elif ins is not None and stale:
        detail = getattr(ins, 'latest_attempt_detail', '') or status(account.session_state)
        notes.append(f'Dữ liệu cũ (lượt mới lỗi: {detail})')
        if checked:
            notes.append(f'Xác minh trước: {checked}')
    elif not notes:
        notes.append(status(account.session_state))
    return ' · '.join(notes)


def build_sheet_rows(workspace):
    """Build non-secret live account rows preserving price source, identity, checked_at, and stale state."""
    accounts = [a for a in workspace.accounts(False) if not a.archived]
    inspections = workspace.latest_inspections()
    payments = workspace.latest_payments(False)
    tasks = workspace.latest_tasks()
    rows = []
    for account in accounts:
        ins = inspections.get(account.id)
        stale = bool(ins is not None and getattr(ins, 'is_stale', False))
        payment = payments.get(account.id)
        task = tasks.get(account.id)
        task_label = task_status(*task[:2]) if task else '—'
        pay_label = status(payment.status) if payment is not None else '—'
        renewal_label = cancellation_label(account)
        expires = account.expires_on
        if ins is not None and not stale:
            membership = {'FREE': 'Miễn phí', 'PRO': 'Pro', 'STANDARD': 'Standard',
                          'TEAMS': 'Teams', 'ULTRA': 'Ultra'}.get(ins.membership, 'Chưa rõ')
            promo = ('Có ưu đãi' if ins.promotion == 'FOUND' else
                     'Không có ưu đãi' if ins.promotion == 'ABSENT' else
                     'Đã có Pro' if ins.membership in {'PRO', 'ULTRA', 'TEAMS'} else 'Chưa thấy ưu đãi')
            _, buy, renewal = inspection_amounts(ins)
            buy_text = quote_money(buy, ins.currency) if buy is not None else '—'
            ren_text = quote_money(renewal, ins.currency) if renewal is not None else '—'
            currency = ins.currency or ''
            scope = _price_source_summary(ins, stale=False)
            identity = _identity_summary(ins, stale=False)
            data_state = 'Mới nhất (một phần)' if getattr(ins, 'completeness', '') == 'PARTIAL' else 'Mới nhất'
            checked = _format_ts(ins.checked_at)
            uid = account.capcut_uid or ins.account_uid or ''
            if ins.renewal_status in {'ON', 'OFF'}:
                renewal_label = status(ins.renewal_status)
            if ins.expires_on:
                expires = ins.expires_on
        elif ins is not None and stale:
            # Preserve audit metadata (source, identity, verification timestamp, stale marker)
            # while never presenting stale prices as current verified amounts.
            membership = 'Chưa xác minh'
            promo = 'Chưa đọc tự động'
            buy_text = '—'
            ren_text = '—'
            currency = ins.currency or ''
            scope = _price_source_summary(ins, stale=True)
            identity = _identity_summary(ins, stale=True)
            data_state = 'Dữ liệu cũ'
            checked = _format_ts(ins.checked_at)
            uid = account.capcut_uid or ins.account_uid or ''
        else:
            membership = 'Chưa xác minh'
            promo = 'Chưa đọc tự động'
            buy_text = '—'
            ren_text = '—'
            currency = ''
            scope = 'Chưa đọc'
            identity = 'UNKNOWN'
            data_state = 'Chưa đọc'
            checked = ''
            uid = account.capcut_uid or ''
        rows.append({
            'email': account.email,
            'session_state': status(account.session_state),
            'membership': membership,
            'promotion': promo,
            'purchase_price': buy_text,
            'renewal_price': ren_text,
            'currency': currency,
            'price_scope': scope,
            'identity_level': identity,
            'data_state': data_state,
            'payment_status': pay_label,
            'renewal_status': renewal_label,
            'expires_on': date_text(expires) if expires else '—',
            'capcut_uid': uid,
            'checked_at': checked,
            'task_status': task_label,
            'auto_note': _auto_note(account, ins, stale, payment, buy_text, checked),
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
        if err == 'TOKEN_NOT_CONFIGURED':
            raise WorkflowError('Google Apps Script chưa đặt SHARED_TOKEN (>= 8 ký tự). Hãy cập nhật SHARED_TOKEN và triển khai lại Web App.')
        if err == 'INVALID_TOKEN':
            raise WorkflowError('Mã bảo mật (SHARED_TOKEN) không khớp với Google Apps Script.')
        raise WorkflowError(f'Google Sheet báo lỗi: {err}')
    return parsed


def pull_from_sheet(url, workspace, token='', *, timeout=25):
    clean_url = validate_apps_script_url(url)
    clean_token = validate_sheet_token(token)
    response = _post_json(clean_url, {'action': 'pull', 'token': clean_token}, timeout=timeout)
    remote_rows = response.get('rows') or []
    existing_by_email = {a.email: a for a in workspace.accounts(False, include_archived=True)}
    to_add = []
    invalid = 0
    updated_metadata = 0
    conflicts = []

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
            remote_notes = safe_text(item.get('notes', ''))
            remote_tags = safe_text(item.get('tags', ''), 160)
        except WorkflowError:
            invalid += 1
            continue

        existing = existing_by_email.get(email)
        if existing is not None:
            # Preserve user edits made directly on Sheets; detect & record conflicts if local also has different text
            new_notes = None
            new_tags = None
            local_notes = (existing.notes or '').strip()
            local_tags = (existing.tags or '').strip()
            if remote_notes and remote_notes != local_notes:
                if local_notes:
                    conflicts.append({
                        'email': email, 'field': 'notes',
                        'local': local_notes, 'remote': remote_notes, 'resolution': 'KEPT_SHEET',
                    })
                new_notes = remote_notes
            if remote_tags and remote_tags != local_tags:
                if local_tags:
                    conflicts.append({
                        'email': email, 'field': 'tags',
                        'local': local_tags, 'remote': remote_tags, 'resolution': 'KEPT_SHEET',
                    })
                new_tags = remote_tags
            if new_notes is not None or new_tags is not None:
                workspace.update_accounts([existing.id], notes=new_notes, tags=new_tags)
                updated_metadata += 1
            continue

        # Never import passwords from Google Sheets; default to AUTO so owner sets auth safely
        to_add.append((email, remote_notes, remote_tags, 'AUTO'))

    added, duplicates, add_invalid = workspace.add_accounts(to_add, demo=False) if to_add else (0, 0, 0)
    if conflicts:
        workspace.event(
            'Google Sheet',
            f'Phát hiện {len(conflicts)} xung đột Nhãn/Ghi chú khi kéo từ Sheet — đã ưu tiên giữ bản chỉnh sửa trên Sheet.',
            'WARNING',
        )
    workspace.event(
        'Google Sheet',
        f'Kéo từ Google Sheet: thêm {added} · cập nhật Nhãn/Ghi chú {updated_metadata} · '
        f'xung đột {len(conflicts)} · bỏ qua {invalid + add_invalid}.',
    )
    return {
        'total_remote': len(remote_rows),
        'added': added,
        'duplicates': duplicates + (len(remote_rows) - len(to_add) - invalid),
        'updated_metadata': updated_metadata,
        'conflicts': conflicts,
        'invalid': invalid + add_invalid,
        'migrated_columns': list(response.get('migrated_columns') or []),
    }


def push_to_sheet(url, workspace, token='', *, timeout=25, preserve_user_fields=True):
    clean_url = validate_apps_script_url(url)
    clean_token = validate_sheet_token(token)
    rows = build_sheet_rows(workspace)
    response = _post_json(
        clean_url,
        {
            'action': 'push',
            'token': clean_token,
            'preserve_user_fields': bool(preserve_user_fields),
            'rows': rows,
        },
        timeout=timeout,
    )
    updated = int(response.get('updated') or 0)
    created = int(response.get('created') or 0)
    conflicts = list(response.get('conflicts') or [])
    migrated = list(response.get('migrated_columns') or [])
    if conflicts:
        workspace.event(
            'Google Sheet',
            f'Giữ nguyên {len(conflicts)} ô Nhãn/Ghi chú do người dùng vừa sửa trên Google Sheet (không ghi đè).',
            'WARNING',
        )
    workspace.event(
        'Google Sheet',
        f'Đẩy lên Google Sheet: {len(rows)} tài khoản (cập nhật {updated} · thêm mới {created} · giữ nguyên {len(conflicts)} xung đột).',
    )
    return {
        'pushed': len(rows),
        'updated': updated,
        'created': created,
        'conflicts': conflicts,
        'migrated_columns': migrated,
    }


def sync_with_sheet(url, workspace, token='', *, timeout=25):
    pulled = pull_from_sheet(url, workspace, token=token, timeout=timeout)
    pushed = push_to_sheet(url, workspace, token=token, timeout=timeout, preserve_user_fields=True)
    return {
        'pulled': pulled,
        'pushed': pushed,
        'conflicts': [*pulled['conflicts'], *pushed['conflicts']],
        'migrated_columns': list(dict.fromkeys([*pulled['migrated_columns'], *pushed['migrated_columns']])),
    }
