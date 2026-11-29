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

## Kết quả tích hợp AccRe V4.3

Worktree `C:\toolcapcut-integration`, nhánh `codex/accre-integration`. Hai commit bàn giao là Authentication `b1dc2b4e4b8c35193386ea6705415443cf5f38d7` và Payment `857455f44fb9eea689c2c38c2781f7d08bd3d196`. Nhánh tích hợp cũng nhận commit Authentication mới hơn `9ea790d599bd883f1755766d0295f311f92bb4b1` với cấu hình xác thực khi thêm tài khoản, kiểm tra trạng thái Credential Vault và nhãn lỗi phiên.

`app/database/storage.py` là tệp có xung đột Git. Bản hợp nhất giữ migration `auth_method` và bảo vệ lịch sử billing. Các tệp sửa trùng được Git hợp nhất rồi kiểm tra theo từng chức năng gồm `app/models/__init__.py`, `app/services/workspace.py`, `app/ui/panels.py` và `tests/test_subscription_checkout.py`.

- **SQLite v12.** Mở bổ sung `billing_receipts` và `billing_subscription_observations` cho SQLite v11 và v12. Biên nhận mới ghi rõ `USER_SUPPLIED` hoặc `PROVIDER_VERIFIED`. Biên nhận đời cũ giữ nguyên dữ liệu và có nguồn `LEGACY_UNKNOWN`. Khôi phục kiểm tra lịch sử giao dịch, khoản giữ, bằng chứng gói, hạn chế checkout, trạng thái dừng khẩn cấp và lựa chọn xác thực của hồ sơ.
- **Xác thực và dữ liệu đọc.** CAPTCHA, MFA và OTP có lý do riêng. Luồng email kiểm tra nguồn trước khi điền và dùng chung thời hạn của lần đăng nhập. Lỗi đọc sau khi đã bắt đầu xác thực không tự gửi lại đăng nhập. Worker bị ngắt giữ lại bước đang làm và trạng thái chưa rõ. Giá thiếu phạm vi quan sát được để trống trên bảng và bản xuất. Dữ liệu lịch sử có nhãn cũ và dashboard chỉ đếm ưu đãi có giá từ lần đọc còn hiệu lực. `MASKED_EMAIL` và giá `MODAL_DISPLAY` giữ phạm vi đọc, còn giữ ngân sách dùng xác minh và phê duyệt riêng.
- **Migration và rollback.** Di trú hai bản sao SQLite lưu trữ v11 lên v12 và so sánh từng bản ghi cũ. Kiểm tra tương tự trên bản sao Live và Simulation đang ở v12. Mã đọc database trích từ chính EXE V4.3 cài đặt đã mở lại được hai bản sao sau tích hợp và giữ nguyên hai bảng billing cùng dữ liệu đã thêm. Bước rollback EXE dùng bản sao binary đã kiểm tra và giữ database hiện hành. Khôi phục backup SQLite qua luồng tích hợp có kiểm tra lịch sử mới.
- **Background Checker Live.** ID 1 `SUCCESS`, `FREE/PARTIAL`, `MASKED_EMAIL`, UID khớp, giá `MODAL_DISPLAY`, trạng thái bảng `Miễn phí`. Lần đọc của MainWindow hoàn tất trong khoảng 23,7 giây và lưu quan sát mới vào bản sao SQLite. Lượt kiểm tra dùng phiên sẵn có và khóa độc quyền hồ sơ trình duyệt. Checkout của ID 1 vẫn ở trạng thái `RESTRICTED`. Có thể chọn riêng hồ sơ bằng `tools/verify_background_onboarding.py --account-id 1 --result-root <thư-mục-mới>`.
- **Authentication Live.** ID 2 chờ chủ tài khoản thiết lập nguồn xác thực trực tiếp trong AccRe. Handoff sau đăng nhập, xử lý thiếu thông tin vault, OTP/CAPTCHA, timeout và khôi phục worker được kiểm tra bằng fixture. Lượt đọc phiên sẵn có của ID 1 được ghi nhận ở phần Background Checker.
- **Payment và Cancellation.** Đối soát Stripe và đọc lại trạng thái hủy được kiểm tra bằng fixture sandbox. Biên nhận bên ngoài và xác nhận trạng thái gói là thao tác do chủ tài khoản đối chiếu. Nghiệm thu chưa có giao dịch hoặc hủy gói thật.
- **Regression.** Suite mặc định có 119 bài đạt, 1 bài Windows tùy chọn bỏ qua. Bài Windows đạt khi chạy riêng với `ACCRE_INTERACTIVE_BROWSER_TEST=1`. Một lần bật tùy chọn đó trong toàn suite gặp lỗi heap Windows `0xC0000374`. `main.py --smoke-test` và `main.py --browser-smoke` đều đạt trên source tích hợp. EXE chính thức chờ nghiệm thu đăng nhập mới của ID 2.
- **EXE đang cài.** Trong lúc nghiệm thu có một lượt cập nhật EXE từ ngoài worktree tích hợp. EXE hiện hành chứa phần thiết lập Authentication mới và dùng schema v12. Module Payment Reconciliation nằm trên nhánh tích hợp. Hai smoke test của EXE đang cài đều đạt với SHA-256 `784587723A3EC10EF48860152E94FC5DD671844B3CB73785CFEBD3BF0D733D21`. Bản `data/release-backups/AccRe-CapCut-Manager-V4.3-20261129-151802-544ed710.exe` có SHA-256 trùng EXE trước đó. Hai EXE có cùng mã đọc và di trú SQLite.

## Nghiệm thu cuối từ `7ee2850`

- **Windows.** Event Viewer ghi nhận `python.exe`, `ntdll.dll`, `0xC0000374` ở lượt chạy trước. Trace tạo và hủy cửa sổ trong khi callback nền đang trả kết quả đã xác định lỗi vòng đời Qt. Baseline hủy 23 trong 24 đối tượng nhận tín hiệu trên thread khác thread tạo chúng. Bản sửa hủy đủ 24 đối tượng trên thread chính. Fixture dùng một `QApplication` có trước các `QObject`. Cửa sổ giữ quyền sở hữu đối tượng nhận tín hiệu và chờ worker, browser loop và thread pool kết thúc trước khi hủy. Lượt chạy lại baseline bằng ProcDump tái hiện lỗi mở lại Edge và chưa tạo dump cho lỗi heap cũ. [Vòng đời QObject trong Qt](https://doc.qt.io/qt-6/threads-qobject.html)
- **Edge.** Trace ghi nhận lần mở lại trả mã 21 ngay sau khi job cũ kết thúc. AccRe thử mở lại có giới hạn khi job trống và vẫn giữ khóa hồ sơ. Các lượt kiểm tra dùng hồ sơ tạm. [Mã thoát Chromium](https://chromium.googlesource.com/chromium/src/%2B/HEAD/tools/metrics/histograms/enums.xml)
- **Auto Login ID 2.** Nguồn Windows Credential Manager được xác nhận bằng metadata. Lượt cold start bấm **Bắt đầu** một lần, xác thực bằng nguồn đã lưu, xác nhận phiên ở trang tài khoản, lưu và mở lại hồ sơ thử nghiệm đúng khóa. Background Checker tự tiếp tục và lưu quan sát vào bản sao SQLite. Bảng hiển thị **Miễn phí**. Ứng dụng mở lại ở tiến trình mới và tái sử dụng phiên, cùng một lần đọc `SUCCESS` và không gọi trình gửi thông tin xác thực. Mức danh tính là `MASKED_EMAIL`, giá mua có phạm vi `MODAL_DISPLAY`, giá gia hạn chưa đọc được và checkout `NOT_RUN`. Nghiệm thu dùng hồ sơ thử nghiệm và bản sao SQLite.
- **Sửa luồng đăng nhập.** Biểu mẫu chỉ gửi khi xác nhận được điều khiển hiện và nút phù hợp. Khi form biến mất, trình kiểm tra đọc trang tài khoản chính thức một lần để xác nhận phiên. Bộ lọc che phần nhạy cảm của tên hiển thị để quan sát hợp lệ được lưu. Trạng thái CAPTCHA, OTP, MFA, thông tin xác thực sai và hạn chế truy cập vẫn chặn bước xác thực tiếp theo.
- **Regression.** Source sau khi hợp nhất Authentication `28ab24f` ở commit `3528c4a` đạt 123 bài trong cùng tiến trình với `ACCRE_INTERACTIVE_BROWSER_TEST=1`, gồm bài Windows đóng và mở lại hồ sơ. Kiểm tra sau suite xác nhận không còn tiến trình Edge của hồ sơ thử nghiệm.
- **Phát hành V4.3.** `build.bat -InstallRoot C:/toolcapcut` đã cập nhật `C:\toolcapcut\dist\AccRe-CapCut-Manager-V4.3.exe`. Bản ứng viên và EXE tại đường dẫn chính thức đều đạt `--smoke-test` và `--browser-smoke`. SHA-256 bản phát hành là `1F3DA2F18493F16C14D0D355C36FB2E90CA901D178CF3C276756905BE57D85EC`.
- **Rollback và dữ liệu.** `data/release-backups/AccRe-CapCut-Manager-V4.3-20261129-162650-9f222edd.exe` khớp SHA-256 của EXE trước khi cập nhật. Mã đọc SQLite từ EXE rollback mở được các bản sao Live và Simulation sau tích hợp và giữ nguyên hash của hai bản sao. SQLite chính vẫn dùng v12. Hai bảng billing được tạo sau khi kiểm tra trên bản sao và sao lưu database. So sánh trực tiếp xác nhận toàn bộ bản ghi đã có và cấu hình được giữ nguyên. Hai bản sao lưu SQLite nằm trong thư mục dữ liệu của ứng dụng, dưới `backups/before-final-v43-billing-20261129-162718-*.sqlite3`.

## Payment và Subscription Live V4.3

| Nghiệp vụ | Nghiệm thu Live | Kết quả |
| --- | --- | --- |
| Subscription Inspector | **PARTIAL** | ID 2 dùng phiên đã lưu, đọc UID, gói Free và giá hiển thị trong modal. Mức danh tính là `MASKED_EMAIL`. AccRe lưu kết quả vào bản sao SQLite. Việc đọc ngày, gia hạn, nền tảng mua, trạng thái hủy và hoàn tiền của gói trả phí cần dữ liệu hiển thị từ nguồn chính chủ. |
| Checkout | **NOT_RUN** | ID 2 dừng trước khi mở checkout với `IDENTITY_NOT_VERIFIED_FOR_CHECKOUT`. Tài khoản đang bị CapCut hạn chế được loại khỏi lượt thử. Fixture kiểm chứng chỉ lưu `CHECKOUT_FINAL` từ vùng tóm tắt vừa mở, có tổng phải trả và gói, chu kỳ, tiền tệ rõ ràng. |
| Payment | **NOT_RUN** | Báo giá checkout có thể đi vào luồng duyệt và giữ ngân sách hiện có. Chủ tài khoản thao tác trả tiền trên nền tảng mua. |
| Payment Reconciliation | **NOT_RUN** | Khi Background Checker đọc được biên nhận VND từ lịch sử CapCut Web, đối soát chỉ tự chốt nếu nguồn, danh tính, tham chiếu checkout, gói, giá, tiền tệ và thời điểm đều khớp. Các trường hợp sai số tiền hoặc trùng tham chiếu giữ nguyên khoản chờ trong fixture. Biên nhận do người dùng nhập có nguồn riêng. |
| Cancellation | **NOT_RUN** | Chủ tài khoản quản lý gia hạn trên nền tảng mua thông qua luồng hỗ trợ hiện có. |
| Cancellation Verification | **NOT_RUN** | Gói mua bên ngoài AccRe có lịch sử quan sát riêng. Fixture kiểm tra cập nhật trạng thái khi dữ liệu đọc xác nhận gia hạn đã tắt và ngày hủy khớp kỳ hiệu lực. Thiếu ngày hoặc thiếu thông tin gia hạn được giữ ở mức quan sát chưa đủ. |

Trong **Chi tiết tài khoản**, xem phạm vi giá và chi tiết `CHECKOUT_FINAL` nếu CapCut hiển thị đầy đủ phần tóm tắt. Dùng **Đọc lại gói từ CapCut** hoặc **Đọc lại biên nhận CapCut** để chạy lượt đọc cho đúng tài khoản sau khi đóng cửa sổ quản lý gói hoặc thanh toán. Lượt đọc dùng khóa hồ sơ hiện có và ghi kết quả vào bảng kiểm tra, lịch sử gói và lịch sử biên nhận. Lượt nghiệm thu này không phát sinh thanh toán, hủy gói hoặc thay đổi gia hạn.

### Mã nguồn tham khảo

Các ví dụ Stripe, Kill Bill, Lago, Wallos và Paddle ở bảng trên cung cấp cách tách báo giá, kết quả thanh toán, kỳ hiệu lực và yêu cầu hủy. AccRe dùng mã giao dịch và mã hóa đơn để phát hiện trùng, giữ khoản ngân sách chờ khi tham chiếu mâu thuẫn, và xác minh gia hạn bằng lần đọc độc lập. Dữ liệu CapCut Web được đọc bằng Playwright đã có trong dự án. [Playwright Locator](https://github.com/microsoft/playwright-python/blob/main/playwright/_impl/_locator.py) · [Apache-2.0](https://github.com/microsoft/playwright-python/blob/main/LICENSE)

- `mith268/capcut-store` cho thấy bước kiểm tra mã đơn hàng và bằng chứng trước khi cập nhật trạng thái. Đây là checkout Razorpay dành cho merchant của dự án đó, dùng Next.js và Prisma. Tra cứu lần này chưa thấy giấy phép sử dụng mã. [`verify/route.ts`](https://github.com/mith268/capcut-store/blob/main/src/app/api/checkout/verify/route.ts) · [Dependencies](https://github.com/mith268/capcut-store/blob/main/package.json)
- `naman03malhotra/amazon-unsubscribe` và `Prajwalvv/Cancel-Ready` bổ sung ví dụ tách giao diện thao tác và lịch sử kết quả. Tra cứu lần này chưa thấy giấy phép sử dụng mã của hai dự án. [Content script](https://github.com/naman03malhotra/amazon-unsubscribe/blob/main/js/content.js) · [CancellationTable](https://github.com/Prajwalvv/Cancel-Ready/blob/main/dashboard/src/components/CancellationTable.jsx)
- `medusajs/medusa` phân biệt đối tượng payment với lần capture và dùng khóa chống lặp cho capture. AccRe giữ một khoản chờ trên mỗi tham chiếu checkout. [Payment module](https://github.com/medusajs/medusa/blob/develop/packages/modules/payment/src/services/payment-module.ts) · [MIT](https://github.com/medusajs/medusa/blob/develop/LICENSE)
- `woocommerce/woocommerce` giữ trạng thái đơn và `payment_result` là các trường độc lập. AccRe giữ riêng báo giá, biên nhận và tình trạng gói. [CheckoutSchema](https://github.com/woocommerce/woocommerce/blob/trunk/plugins/woocommerce/src/StoreApi/Schemas/V1/CheckoutSchema.php) · [GPL-2.0-or-later](https://github.com/woocommerce/woocommerce/blob/trunk/plugins/woocommerce/composer.json)

Các nguồn được dùng để đối chiếu thiết kế. Bản tích hợp dùng engine và dependencies sẵn có của AccRe. Nguồn hướng dẫn CapCut cho biết cách kiểm tra lịch sử thanh toán theo nền tảng mua. [CapCut Payment & Billing](https://www.capcut.com/help/payment-billing) · [CapCut subscription billing](https://www.capcut.com/help/capcut-already-subscribed-message)

### Xác minh bản phát hành ngày 29/11/2026

- Source phát hành `bee43ab` tích hợp từ `a5e0094` và giữ các cập nhật V4.3 đã cài từ `731d89d`. Kết quả regression **126/126 PASS** với `ACCRE_INTERACTIVE_BROWSER_TEST=1`. Kiểm tra sau build và smoke ghi nhận 0 tiến trình Edge còn sót của hồ sơ thử nghiệm.
- `build.bat -InstallRoot C:/toolcapcut` chạy `--smoke-test` và `--browser-smoke` thành công trên bản ứng viên và trên `C:\toolcapcut\dist\AccRe-CapCut-Manager-V4.3.exe`. SHA-256 bản cài là `A06C0AA43CAE5823EC0A9FF7204BE931F5C55B4B42223184300A8CFF6E3B8464`.
- Bản rollback là `data/release-backups/AccRe-CapCut-Manager-V4.3-20261129-195658-3f33ee56.exe`. SHA-256 `8D4FD31DA86B154F7B876232B4CE79C52668A9C715E6A2E9DA6ACCAF9D9E2CBC` khớp bản cài trước. Mã SQLite từ EXE rollback đọc được bản sao Live và Simulation đã cập nhật mà không thay đổi hash.
- Cả hai database giữ schema v12, hai bảng billing và toàn bộ bản ghi đã có. Migration chỉ thêm `account_inspections.checkout_details`. Sau khi kiểm tra trên bản sao, AccRe sao lưu từng database trước khi cập nhật dữ liệu chính. So sánh sau migration xác nhận dữ liệu cũ và `workspace.ini` được giữ nguyên. Các bản sao lưu nằm dưới thư mục dữ liệu ứng dụng tại `backups/before-live-checkout-columns-20261129-195725-58c96e4c.sqlite3` và `backups/before-live-checkout-columns-20261129-195725-b79a2e4a.sqlite3`.

## Bằng chứng danh tính từ CapCut

| Dữ liệu | Điều kiện sử dụng |
| --- | --- |
| Phiên trình duyệt hợp lệ | Cho phép kiểm tra giao diện tài khoản. Email từ cấu hình đăng nhập và Credential Vault là đầu vào của xác thực. |
| `MASKED_EMAIL` | Email hiển thị tương thích với tài khoản cấu hình. Giữ mức chỉ đọc, kể cả khi thấy UID hoặc UID đã liên kết khớp. |
| `EXACT` | AccRe đã đọc email đầy đủ khớp cấu hình từ menu tài khoản hoặc từ trường có nhãn hiển thị trong CapCut Web Settings. Giá trị email cấu hình không được điền thay trường quan sát bị thiếu. |
| UID đã liên kết | Khi đọc được `EXACT` và UID trong cùng phiên, AccRe có thể lưu UID vào hồ sơ chưa liên kết. UID khác với hồ sơ đã liên kết sẽ dừng bước kiểm tra. |
| Quyền giao dịch | Bước đọc checkout còn cần UID hiện hành. Bước giữ ngân sách vẫn kiểm tra UID đã liên kết, báo giá mới, phê duyệt của chủ tài khoản và các điều kiện giao dịch hiện có. |

Khi có `IDENTITY_NOT_VERIFIED_FOR_CHECKOUT`, **Chi tiết tài khoản** giải thích cổng xác minh của AccRe và cho mở **Cài đặt tài khoản CapCut** bằng hồ sơ riêng của tài khoản. CapCut hướng dẫn xem phương thức đăng nhập trong **Settings** trên Web hoặc **Manage Account** trên Mobile. Nếu Web chỉ hiện email che, chủ tài khoản có thể dùng ứng dụng CapCut để kiểm tra email gắn với tài khoản. Kiểm tra trên thiết bị của chủ tài khoản không tự nâng kết quả Web lên `EXACT`. [Phương thức đăng nhập](https://www.capcut.com/help/login-method-and-password) · [UID và DID](https://www.capcut.com/help/uid-and-did-in-capcut)

CapCut cũng cung cấp công cụ tải dữ liệu cá nhân. Tài liệu chưa cam kết nội dung xuất có đủ email đầy đủ và UID để xác minh phiên Web hiện hành. [CapCut Trust Center](https://www.capcut.com/trust/privacy)

### Nghiệm thu trên phiên đã lưu

- ID 2. Settings trả HTTP 200, hiển thị UID và chưa thấy email đầy đủ. Background Checker lưu kết quả `MASKED_EMAIL`, `FREE` và `MODAL_DISPLAY` vào bản sao SQLite. Checkout dừng ở cổng danh tính nội bộ trước khi mở trang. Trạng thái truy cập checkout của tài khoản vẫn là `UNKNOWN`.
- ID 4. Settings trả HTTP 200 và hiển thị UID. Background Checker đọc nhãn Pro và lưu `SubscriptionObservation` từ CapCut Web vào bản sao SQLite. Ngày hết hạn, ngày gia hạn, nền tảng mua, trạng thái tự gia hạn và hủy chưa có bằng chứng từ bề mặt đã đọc. Các trường này giữ trạng thái chưa xác định.
- Chưa kiểm chứng Live biên nhận hoặc hủy từ nguồn mua trong các phiên trên. Nguồn mua cần đọc đúng mục Subscription hoặc Billing trên Web/PC, Apple Subscriptions hoặc Google Play theo nền tảng thực tế. [Hướng dẫn kiểm tra subscription theo nền tảng](https://www.capcut.com/help/capcut-already-subscribed-message)

### Phát hành bản xác minh danh tính

- Bản V4.3 được build từ `83ed8ce`, gồm thay đổi danh tính `0c44875` và các cập nhật đã cài từ `2b61942`. Regression **129/129 PASS** với `ACCRE_INTERACTIVE_BROWSER_TEST=1`. Bài mở lại hồ sơ Windows chờ Edge gửi lại cookie fixture trước khi đóng. Sau build và smoke, không thấy tiến trình Edge của hồ sơ thử nghiệm còn chạy.
- `--smoke-test` và `--browser-smoke` đạt trên bản ứng viên và EXE chính thức. SHA-256 bản cài là `C531D2E4F99CC92CB86378997DC1A40F6FB1A1EDE8A7E90079EBC122027EB364`.
- Bản rollback `data/release-backups/AccRe-CapCut-Manager-V4.3-20261129-205308-24be84ae.exe` có SHA-256 `866F5FB96577570EEFA7573773D91A213E2F012E8D543878768092204FD5E966`, khớp EXE trước khi thay. Bản cũ đọc được các bản sao database v12.
- Cả Live và Simulation giữ schema v12, hai bảng billing và toàn bộ bản ghi hiện có. AccRe lưu bố cục cửa sổ khi đóng phiên trước. Đối chiếu sau lần thay EXE thành công xác nhận `workspace.ini` khớp bản đã lưu khi đóng.
