# Bàn giao Payment và Subscription · AccRe V4.3

Worktree `C:\toolcapcut-payment`, nhánh `codex/payment-subscription-engine`, baseline `42e54a0`.

## Sử dụng trong AccRe

- Mở **Chi tiết tài khoản → Nhập biên nhận JSON** để lưu giao dịch đã phát sinh từ CapCut Web/PC, App Store hoặc Google Play. AccRe hiển thị bản xem trước để chủ tài khoản kiểm tra nguồn, gói và email CapCut trước khi lưu. Biên nhận nhập tại đây đi vào lịch sử của tài khoản, kể cả khi giao dịch được thực hiện bên ngoài AccRe.
- Mở **Đối soát → Nhập biên nhận JSON** để liên kết với khoản đang giữ. Chỉ dùng biên nhận `PAID` để chốt thanh toán và phải khớp tài khoản, nền tảng, gói, VND, số tiền và thời điểm giữ ngân sách. Nếu bị trừ tiền với số tiền khác, giữ khoản chờ trong khi đối chiếu và sử dụng luồng đối soát thủ công hiện có khi đã có bằng chứng. Biên nhận `PENDING`, `UNKNOWN`, `FAILED` hoặc `REFUNDED` tự thân vẫn để khoản chờ nguyên trạng. Một lần thanh toán lỗi chưa đủ chứng minh toàn bộ quá trình checkout không phát sinh khoản thu.
- Mở **Chi tiết tài khoản → Ghi trạng thái gói** để chọn nền tảng mua và ghi những gì trang quản lý gói hiển thị. Có thể dùng ngay cho tài khoản đã có gói. Cột trạng thái gói, tự gia hạn, hủy và hoàn tiền được ghi độc lập. Bỏ trống ngày mà nguồn chưa hiển thị. Với lịch hủy cuối kỳ cần thấy gói còn hiệu lực, gia hạn đã tắt và ngày hết kỳ. Với hủy đã có hiệu lực cần thấy gói đã kết thúc và ngày hủy. Khi giao dịch đã gắn mã subscription, bằng chứng phải khớp mã này để cập nhật quy trình thanh toán của AccRe.
- Mở **Biên nhận** và **Bằng chứng trạng thái gói** trong chi tiết để xem lịch sử. `REFUNDED` ghi nhận hoàn toàn bộ theo hóa đơn gốc, giữ số tiền gốc và không khấu trừ khỏi tổng chi đã ghi. Trường hoàn tiền của gói lưu điều người dùng đã quan sát độc lập với quyền sử dụng gói.

### Biên nhận JSON

Chọn tệp UTF-8 tối đa 32 KiB. Định dạng nhận một biên nhận đã chuẩn hóa với tối thiểu một trong hai mã `transaction_id` hoặc `invoice_id`. `account_email` là email CapCut mà chủ tài khoản đã liên kết với giao dịch. `amount_minor` là số nguyên theo đơn vị tiền tệ nhỏ nhất, ví dụ 22.000 VND là `22000` và 4,99 USD là `499`. `transaction_at` có múi giờ và được lưu theo UTC. Dùng mã tham chiếu đã che ổn định nếu mã gốc có thể lẫn với số thẻ. Tệp được đọc cục bộ và AccRe chỉ lưu các trường đã kiểm tra.

```json
{
  "account_email": "billing@example.org",
  "platform": "Google Play",
  "provider": "Google Play",
  "plan": "CapCut Pro",
  "transaction_id": "GPA.1234-REDACTED-34567",
  "invoice_id": "INV-REDACTED-EXAMPLE",
  "subscription_id": "SUB-REDACTED-EXAMPLE",
  "amount_minor": 22000,
  "currency": "VND",
  "transaction_at": "2026-01-01T09:15:00+07:00",
  "status": "PAID",
  "evidence": "Đã đối chiếu biên nhận trong lịch sử mua Google Play."
}
```

Giá trị `platform` được hỗ trợ gồm `CapCut Web / PC`, `App Store` và `Google Play`. Với App Store và Google Play, dùng chính tên đó cho `provider`. Với Web/PC, ghi tên đơn vị thực sự phát hành biên nhận. Định dạng này dành cho dữ liệu có cấu trúc. PDF, email thô, ảnh chụp và payload gốc của merchant cần bước chuyển đổi dữ liệu riêng. Bằng chứng Live trong giao diện mang nguồn người dùng đối chiếu. Trường hợp chưa dùng được JSON vẫn có biểu mẫu đối soát thủ công.

## Thay đổi source

| File | Thay đổi |
| --- | --- |
| `app/providers/billing_receipt.py` (mới) | Hợp đồng `PaymentReceipt`, kiểm tra dữ liệu JSON, mã tham chiếu, tiền tệ, múi giờ và bằng chứng. |
| `app/services/payment_reconciliation.py` (mới) | Lưu lịch sử theo mã giao dịch hoặc hóa đơn trong phạm vi provider. Liên kết khoản giữ và cập nhật thanh toán trong cùng transaction SQLite. |
| `app/core/quote.py`, `app/core/budget_manager.py`, `app/core/state_machine.py` | Tách `CheckoutQuote`, dùng chung ngày nghiệp vụ, cho phép xác minh hủy từ bằng chứng đọc lại và mở lại việc kiểm tra khi gia hạn bật trở lại. |
| `app/providers/base_provider.py`, `app/services/checkout_engine.py` | Tách hợp đồng đọc checkout khỏi provider mô phỏng. Giữ phê duyệt, kiểm tra giá và giữ ngân sách hiện có. Đối soát lặp trả lại kết quả đã lưu và giữ khoản chờ khi thiếu biên nhận. |
| `app/providers/subscription_provider.py`, `app/providers/stripe_test_provider.py` | Chuẩn hóa dữ liệu subscription, chuyển response Stripe test thành biên nhận và trạng thái đọc. Giữ kiểm tra `livemode`, định danh, giá, hóa đơn và liên kết subscription. |
| `app/services/subscription_engine.py`, `app/services/workspace.py` | Ghi nhận bằng chứng từ từng nguồn. Tách yêu cầu hủy Stripe test khỏi lần đọc xác minh. Khôi phục checkout hoặc hủy dở dang mà không gửi lại yêu cầu. |
| `app/models/__init__.py`, `app/database/storage.py` | Hai bảng bổ sung cho lịch sử biên nhận và quan sát subscription. Tạo bảng khi mở DB v11, giữ khóa ngoại và bảo vệ lịch sử Live khi khôi phục backup. |
| `app/ui/payments.py`, `app/ui/subscriptions.py`, `app/ui/panels.py` | Thêm biểu mẫu, xác nhận và hiển thị các bản ghi trong luồng hiện tại. |
| `tests/test_billing_evidence.py` (mới), `tests/test_subscription_checkout.py`, `tests/test_ui.py` | Kiểm tra đối soát, bảo toàn khoản giữ, phục hồi, SQLite v11 và thao tác UI. |

## Đối chiếu mã nguồn upstream

AccRe đã có giữ ngân sách, snapshot báo giá và nhật ký trạng thái. Phần bổ sung trao đổi bằng chứng qua kiểu dữ liệu chung và tiếp tục dùng các transaction cùng State Machine hiện có. Các repository dưới đây được đọc tại phần triển khai liên quan. Phần triển khai được viết trong AccRe bằng các thư viện hiện có.

| Repository và giấy phép | Phần đã đọc và cách áp dụng |
| --- | --- |
| Stripe `checkout-single-subscription` · MIT | Dùng mẫu đối chiếu một Checkout Session với dữ liệu thanh toán từ phía nhà cung cấp. AccRe yêu cầu hóa đơn `paid` khớp session, khách hàng, gói, giá và tiền tệ. [Python server](https://github.com/stripe-samples/checkout-single-subscription/blob/main/server/python/server.py) |
| Stripe `subscription-use-cases` · MIT | Phân biệt subscription và hóa đơn trong quy trình kích hoạt. AccRe giữ `PAID` và `PRO_VERIFIED` là hai bước. [Fixed-price server](https://github.com/stripe-samples/subscription-use-cases/blob/main/fixed-price-subscriptions/server/python/server.py) |
| `stripe-python` · MIT | Giữ khóa idempotency cố định cho một yêu cầu tắt gia hạn Stripe test, đối soát dở dang bằng lệnh đọc. [Request headers](https://github.com/stripe/stripe-python/blob/master/stripe/_api_requestor.py) |
| `killbill/killbill` · Apache-2.0 | Đọc cơ chế cập nhật giao dịch chưa hoàn tất dựa trên kết quả từ plugin thanh toán. Áp dụng hồi phục qua biên nhận và giữ nguyên khoản chờ trong AccRe. [PaymentRefresher](https://github.com/killbill/killbill/blob/master/payment/src/main/java/org/killbill/billing/payment/core/PaymentRefresher.java) |
| `getlago/lago` và `getlago/lago-api` · AGPL-3.0 | Đọc phần tra cứu bằng mã giao dịch của provider và cập nhật riêng trạng thái hóa đơn. AccRe tách mã giao dịch, mã hóa đơn và trạng thái subscription. [Stripe invoice service](https://github.com/getlago/lago-api/blob/main/app/services/invoices/payments/stripe_service.rb) |
| `ellite/Wallos` · GPL-3.0 | Đối chiếu cách công cụ lập lịch tự tiến ngày thanh toán. AccRe giữ ngày và gia hạn ở trạng thái chưa xác minh khi nguồn thiếu giá trị. [Payment schedule](https://github.com/ellite/Wallos/blob/main/includes/payment_schedule.php) |
| `naman03malhotra/amazon-unsubscribe` · chưa thấy giấy phép | Đọc luồng dò phần tử và tự nhấn hủy trên Amazon. AccRe chỉ mở trang quản lý chính thức và lưu bằng chứng người dùng đã đối chiếu. [Content script](https://github.com/naman03malhotra/amazon-unsubscribe/blob/main/js/content.js) |
| `Prajwalvv/Cancel-Ready` · chưa thấy giấy phép | Đọc bảng theo dõi hủy. AccRe thêm lịch sử bằng chứng cạnh giao dịch trong chi tiết tài khoản. [Cancellation table](https://github.com/Prajwalvv/Cancel-Ready/blob/main/dashboard/src/components/CancellationTable.jsx) |
| `PaddleHQ/paddle-python-sdk` · Apache-2.0 | Dùng sự phân biệt thời điểm có hiệu lực để mô hình hóa lịch hủy cuối kỳ và hủy đã có hiệu lực. [Cancel operation](https://github.com/PaddleHQ/paddle-python-sdk/blob/main/paddle_billing/Resources/Subscriptions/Operations/CancelSubscription.py) |
| `mith268/capcut-store` · chưa thấy giấy phép | Đối chiếu xử lý trả kết quả đã ghi khi xác minh lại một đơn hàng đã thanh toán. AccRe dùng cùng nguyên tắc với checkout và biên nhận lặp. [Checkout verification](https://github.com/mith268/capcut-store/blob/main/src/app/api/checkout/verify/route.ts) |
| `medusajs/medusa` · MIT | Đọc cách dùng mã payment session để định danh tác vụ provider và phân biệt pending authorization. AccRe dùng khóa tham chiếu và transaction SQLite hiện có cho giữ ngân sách. [Payment module](https://github.com/medusajs/medusa/blob/develop/packages/modules/payment/src/services/payment-module.ts) |
| `apple/app-store-server-library-python` · MIT | Kiểm tra yêu cầu chữ ký JWS, app và môi trường để nhận dữ liệu App Store đáng tin cậy từ API merchant. Flow Live hiện tại ghi quan sát từ trang quản lý của người dùng. [SignedDataVerifier](https://github.com/apple/app-store-server-library-python/blob/main/appstoreserverlibrary/signed_data_verifier.py) |
| `microsoft/playwright` · Apache-2.0 | Đọc cách dùng context riêng và HTML cục bộ trong kiểm thử. Regression AccRe dùng profile và SQLite tạm cùng fixture checkout. [Browser context tests](https://github.com/microsoft/playwright/blob/main/tests/library/browsercontext-basic.spec.ts) |

Nguồn hợp lệ là hóa đơn hoặc lịch sử mua mà chủ tài khoản có quyền xem, và trang quản lý của nền tảng đã thu tiền. Apple và Google phân biệt thời hạn sử dụng, tắt gia hạn và hiệu lực hủy. Các API merchant yêu cầu quyền của ứng dụng hoặc nhà phát hành. [CapCut Terms](https://www.capcut.com/clause/terms-of-service?lang=en) · [Apple App Store Server API](https://developer.apple.com/documentation/appstoreserverapi) · [Google Play subscription lifecycle](https://developer.android.com/google/play/billing/lifecycle/subscriptions)

## Tích hợp với nhánh Authentication

- Giữ cổng xác minh phiên trong `Workspace.begin_assisted_payment` qua callback `verify_identity`. Sau merge kiểm tra lại đường gọi từ `app/ui/payments.py` vì luồng xác thực có thể đổi token, hồ sơ hoặc thời điểm xác minh. Hai workspace cùng chỉnh `app/services/workspace.py` và phần chi tiết tài khoản trong `app/ui/panels.py`. Giữ cả phần thiết lập phiên và các nút biên nhận, trạng thái gói.
- Worktree Authentication đang sửa di trú lên SQLite v12 và thêm trường tài khoản trong `app/database/storage.py` và `app/models/__init__.py`. Khi tích hợp, giữ cột xác thực mới và phần tạo hai bảng billing. Soát lại assertion schema trong `tests/test_subscription_checkout.py`, tệp cả hai workspace đều sửa. Nhánh payment giữ `user_version=11` để bản cũ mở được DB khi chạy riêng. Nếu bản tích hợp dùng v12, quy trình rollback cần xử lý tương thích DB trước khi dùng EXE v11. Các bước sao lưu và khôi phục phải giữ cả hai bảng billing.
- Giữ nguyên đầu vào `parse_subscription_fields` của Background Checker. Các kết quả từ checker vẫn đi theo luồng inspection hiện có. Chỉ dùng dữ liệu có danh tính, nguồn và gói đã đối chiếu khi về sau nối kết quả đọc tự động vào lịch sử xác minh hủy.
- Kiểm tra merge nếu nhánh Authentication chỉnh `Workspace.recover`, `app/core/state_machine.py` hoặc cách hiển thị lỗi phiên trong UI. Giữ bước kiểm tra kết quả thanh toán và hủy độc lập với đăng nhập thành công.

Regression trong worktree có 106 bài đạt và 1 bài bỏ qua theo mặc định. Bài bỏ qua yêu cầu `ACCRE_INTERACTIVE_BROWSER_TEST=1` và mở cửa sổ trình duyệt Windows. `main.py --smoke-test` và `main.py --browser-smoke` đều đạt với dữ liệu tạm. Source baseline `42e54a0` đã mở lại DB v11 thử nghiệm và giữ nguyên biên nhận mới. Các fixture xác minh cơ chế đối soát và kiểm chứng trạng thái. Luồng Stripe đã chạy với response mô phỏng. Payment Live và Cancellation Live vẫn cần kiểm chứng với biên nhận và subscription trả phí thực tế. Bàn giao source cho review và tích hợp trước bước `build.bat` cập nhật EXE chính thức ở `C:\toolcapcut\dist\AccRe-CapCut-Manager-V4.3.exe`.
