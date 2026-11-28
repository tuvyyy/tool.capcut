# Kiểm chứng Background Account Checker

## Kết quả đã chạy trên Windows

Playwright Python 1.65.2 đã chạy Chromium 159.0.8154.6 và Microsoft Edge 158.0.4370.45 ở chế độ headless. Cả hai đọc được DOM trong lượt kiểm tra khởi động.

Lệnh dưới đây chạy PoC với một tài khoản giả lập trên máy cục bộ. Edge nhận cookie phiên, đóng trình duyệt rồi mở lại cùng hồ sơ tạm. Trang cục bộ chỉ hiển thị danh tính và thông tin gói khi nhận lại cookie.

```powershell
& .\.venv\Scripts\python.exe .\tools\background_account_checker.py self-test
```

Kết quả `PASS`, mã thoát `0`, 10/10 ca đạt.

| Ca | Quan sát |
|---|---|
| Đọc Pro sau khi mở lại phiên | `OK`, đọc email, gói Pro xuất hiện sau khi trang tải và giá gia hạn đang hiển thị |
| Free, không thấy giá | `PARTIAL`, giữ `FREE` và để trống giá |
| Một giá hiển thị, một giá ẩn | `PARTIAL`, chỉ trả giá hiển thị |
| Gói Standard hoặc thiếu tên gói | `PARTIAL`, `tier` là `null` ở cả hai ca |
| Đăng xuất | `NEEDS_LOGIN` |
| Sai danh tính | `IDENTITY_MISMATCH`, bỏ danh tính và giá khỏi kết quả |
| Màn hình yêu cầu xác thực | `VERIFICATION_REQUIRED` |
| HTTP 403 | `ACCESS_DENIED` |
| HTTP 503 | `NAVIGATION_FAILED` |

Đây là bản ghi `checks.recovered_pro` từ lượt đọc giá cục bộ.

```json
{
  "status": "OK",
  "authenticated": true,
  "identity": "checker@example.test",
  "tier": "PRO",
  "plan_label": "CapCut Pro",
  "prices": {
    "renewal": "$19.99 / month"
  },
  "price_status": "READ",
  "checked_at": "2026-11-28T16:27:57+00:00",
  "price_source": "account_ui",
  "http_status": 200
}
```

`py_compile` thành công. Chế độ `live` trả JSON `INVALID_INPUT` và mã `1` khi kiểm tra đầu vào bằng URL ngoài phạm vi cấu hình, trước khi mở trình duyệt.

## Lượt CapCut thật

**Chưa chạy bước mở hồ sơ đã đăng nhập và điều hướng tới trang tài khoản CapCut.** Báo cáo tích hợp ghi nhận mục 6.i hạn chế thu thập thông tin tự động. Đợt này chưa có xác nhận CapCut cho phép đọc giao diện tài khoản bằng Playwright headless. Đây là giới hạn về phạm vi sử dụng. Kiểm thử cục bộ chưa đo được hành vi của CapCut với trình duyệt headless. [Báo cáo tích hợp, mục giới hạn quyền và kỹ thuật](../INTEGRATION_REPORT.md#giới-hạn-quyền-và-trở-ngại-kỹ-thuật)

Môi trường có một thư mục hồ sơ AccRe chứa tệp `Local State`. Chỉ kiểm tra sự hiện diện của tệp. Các bước mở hồ sơ đó, kiểm tra phiên còn hiệu lực, đối chiếu email hoặc ID, xác minh Free/Pro và đọc giá cá nhân đều chưa chạy. URL tài khoản và bộ chọn DOM thật chưa được xác minh.

## Chạy PoC trong phạm vi được CapCut cho phép

Dùng hồ sơ Edge riêng đã có phiên hợp lệ và đã đóng các cửa sổ dùng hồ sơ đó. Chế độ `live` mở trực tiếp một trang đọc tài khoản và trả một đối tượng JSON trên stdout. Cấu hình JSON nhận bốn bộ chọn CSS `identity`, `plan`, `login` và `verification`. `identity` cần trỏ tới email hoặc ID đầy đủ và `plan` cần trỏ tới gói **đang dùng**. Giá là tùy chọn thông qua `prices` với các khóa `original`, `offer`, `purchase`, `renewal`, `currency` và `billing_cycle`. Chỉ cấu hình các vai trò có nhãn rõ ràng trên cùng trang. PoC giữ nguyên phần giá hiển thị và đối chiếu danh tính trước khi xuất dữ liệu.

```powershell
& .\.venv\Scripts\python.exe .\tools\background_account_checker.py live `
  --url $capcutAccountUrl --profile $capcutEdgeProfile `
  --selectors $capcutSelectorsPath --expected-identity $capcutIdentity
```

Mã thoát `0` tương ứng `OK`, `2` tương ứng `PARTIAL`, `1` tương ứng các trường hợp còn lại. `PARTIAL` vẫn giữ các trường đã xác minh. Trường `tier` chỉ nhận Free/Pro từ nhãn hiển thị khớp chính xác với danh sách tiếng Anh và tiếng Việt trong script.
