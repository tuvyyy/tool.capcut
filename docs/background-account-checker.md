# Kiểm chứng Background Account Checker

## Sửa onboarding sau baseline 5c48087

Hai hồ sơ thật có Account ID và profile key khác nhau, lưu ở hai thư mục riêng. Cả hai có Local State và cookie CapCut, nhưng chỉ hồ sơ #1 có phiên được xác thực. Sự tồn tại của profile/cookie và HTTP 200 không chứng minh đã đăng nhập. Giá trị cookie, token và mật khẩu không được xuất vào log hoặc JSON.

Lỗi người dùng gặp ở hồ sơ #1 là SSR skeleton `#ssr-root[data-ssr-detached="1"]` chặn pointer events trên avatar. `read_capcut_account_ui` ưu tiên avatar ngoài SSR, chờ actionability bình thường. Không force click, gỡ DOM hoặc vượt kiểm soát truy cập. Hồ sơ #2 chuyển từ `/my-edit` về `/`, không có avatar. Bộ đọc cũ chờ đến timeout chung. Bộ đọc mới giới hạn bước xác thực, phân biệt NEEDS_LOGIN với lỗi selector/DOM không xác định.

`CapCutLiveProvider.setup_session` giữ ProfileLease xuyên cả thiết lập có cửa sổ và lượt xác minh headless sau khi đóng. Không sao chép cookie giữa tài khoản. `Browser` và provider dùng browser channel đã lưu cho tài khoản. Nút **Thiết lập phiên đăng nhập** cho phép chủ tài khoản thực hiện xác thực chính thức lần đầu. AccRe tự đọc, kiểm tra danh tính và lưu quan sát, không yêu cầu nhập Free/Pro hoặc giá.

Trạng thái phiên lưu riêng trên Account gồm PROFILE_NOT_CREATED, PROFILE_CREATED, NOT_AUTHENTICATED, SESSION_VALID, SESSION_EXPIRED, PROFILE_BUSY, IDENTITY_MISMATCH, VERIFICATION_REQUIRED, ACCESS_RESTRICTED và SESSION_UNKNOWN. SESSION_EXPIRED biểu thị phiên từng được ghi nhận hợp lệ nay yêu cầu đăng nhập, không suy đoán thời điểm cookie hết hạn. Quyền checkout tiếp tục lưu riêng. Không retry CAPTCHA/MFA, sai danh tính, profile đang dùng hoặc HTTP 403/429.

InspectionProgress → CancellationToken → TaskStore ghi PROFILE_RESOLVED, BROWSER_STARTED, PAGE_LOADED, SESSION_CHECKED, IDENTITY_CHECKED, MEMBERSHIP_READ, BROWSER_CLOSED và DATA_SAVED, cùng elapsed_ms. TaskRecord.failure_stage giữ bước đọc lỗi dù cleanup đã chuyển sang BROWSER_CLOSED. Lỗi worker/lưu dữ liệu chuyển các task RUNNING sang UNKNOWN để phục hồi. UI nhận thay đổi từng hồ sơ ngay trong đợt chạy.

Đã tìm thấy thêm lỗi khi nghiệm thu với cấu hình 25 giây. Quan sát hợp lệ hoàn tất đúng hạn nhưng `context.close()` kéo dài, làm checkpoint sau cleanup loại bỏ kết quả. Provider nay đánh dấu thời điểm hoàn tất đọc sau khi validate, giữ quan sát đó nếu đóng context thành công. Timeout đọc vẫn có hiệu lực và yêu cầu dừng vẫn được tôn trọng. Tổng vòng đời có thể dài hơn timeout đọc vì phải chờ cleanup thực tế.

| Hồ sơ thật, lượt hai worker qua MainWindow trên bản sao SQLite | #1 | #2 |
|---|---|---|
| Browser setup/headless | Edge cùng profile riêng | Edge cùng profile riêng |
| Phiên | SESSION_VALID | NOT_AUTHENTICATED |
| Kết quả task | SUCCESS, DATA_SAVED | NEEDS_LOGIN, lỗi tại SESSION_CHECKED |
| Danh tính | MASKED_EMAIL và UID khớp liên kết trước | Không đọc được, không gắn UID |
| Gói | Free, PARTIAL | Chưa xác minh |
| PAGE_LOADED | 905 ms | 641 ms |
| SESSION_CHECKED | 1.217 ms | 6.655 ms |
| IDENTITY_CHECKED | 18.421 ms | Không chạy |
| MEMBERSHIP_READ | 2.359 ms | Không chạy |
| BROWSER_CLOSED | 4.217 ms | 18.859 ms |
| Tổng từ hàng đợi tới ghi task | 27.883 ms | 27.040 ms |
| Lưu quan sát mới / cập nhật bảng | Có / Miễn phí | Không tạo quan sát giả / Chưa xác minh |
| Checkout | Khóa RESTRICTED được giữ, không thử | Không thử |

Cửa sổ thiết lập riêng của #2 đã mở đúng profile nhưng hết khoảng chờ chủ tài khoản mà chưa quan sát được đăng nhập hợp lệ. Không xác nhận cookie reuse headless của #2 trong điều kiện đã đăng nhập và không công nhận nhiều phiên Live hợp lệ. Bằng chứng này không phải lỗi Playwright hoặc bằng chứng CapCut hạn chế tài khoản #2. Không có bằng chứng CAPTCHA/MFA, HTTP 403/429 hoặc sai danh tính cho hồ sơ đó trong lượt đọc này.

Lệnh nghiệm thu có thể chạy lại, giữ dữ liệu tài khoản trong thư mục bị Git bỏ qua.

```powershell
.venv\Scripts\python.exe tools/verify_background_onboarding.py --result-root data/onboarding-new-run --timeout 25
```

Script sao lưu SQLite sang thư mục kết quả mới, sử dụng profile thật bằng khóa chung, chạy đúng MainWindow và worker rồi xuất JSON đã bỏ email/UID/cookie/token. Tôn trọng cờ Dừng khẩn cấp của bản sao. JSON phân biệt kết quả cũ STALE, quan sát mới được lưu và gói đang hiển thị trên bảng. Kết quả chốt tại `data/onboarding-ui-cleanup-fixed/result.json`. Migration v10 → v11 đã đối chiếu toàn bộ cột gốc trong chín bảng của cả Live và Simulation, đạt integrity và foreign keys.

Sau cập nhật EXE còn nghiệm thu nút Bắt đầu với SQLite chính bằng MainWindow từ đúng source đã build. Kết quả riêng tại `data/onboarding-production-result.json`, #1 SUCCESS/Free/PARTIAL trong 20.616 ms và #2 NEEDS_LOGIN tại SESSION_CHECKED trong 10.440 ms. Bảng tự cập nhật tương ứng Miễn phí và Chưa xác minh. Cả hai chỉ một attempt. Bản ghi cũ trong mọi bảng được đối chiếu giữ nguyên, thêm metadata phiên và lịch sử đọc mới. Emergency=false và checkout RESTRICTED được giữ. Giá lượt cuối UNKNOWN, chưa có bằng chứng hai phiên Live hợp lệ. Smoke test trên EXE chính thức là lượt kiểm tra riêng và cả hai chế độ đều PASS.

## Ổn định tích hợp Live sau baseline 01f8cff

Lượt checkout cũ được phân loại là hạn chế truy cập của tài khoản theo thông báo hoạt động bất thường từ CapCut. Phiên, email bị che và UID đã đọc được trong lượt đó. Upgrade của Pro đã được tìm thấy và bấm. Thông báo hạn chế xuất hiện tại cùng trang quản lý gói.

| Trường hợp | Mức bằng chứng |
|---|---|
| Tài khoản bị hạn chế checkout | Đã quan sát trực tiếp ở lượt cũ. Đã ghi khóa RESTRICTED cho đúng hồ sơ có UID liên kết, với audit nêu rõ nguồn là trace cũ |
| Phiên hết hạn của hồ sơ bị hạn chế | Chưa có bằng chứng. Lượt cũ đọc được phiên và UID |
| HTTP 403/429 tại checkout cũ | Chưa được ghi nhận trong trace đó. Code mới phân loại riêng HTTP tài liệu chính, kiểm chứng bằng fixture |
| CAPTCHA/MFA tại checkout cũ | Chưa quan sát thấy. Guard mới nhận diện CAPTCHA và nội dung MFA tường minh |
| Lỗi selector | Có một lượt thăm dò modal bị timeout trước đó. Lượt nhận thông báo hạn chế đã tìm thấy và bấm đúng Upgrade |
| Lỗi điều hướng/timeout tại checkout cũ | Chưa có bằng chứng cho hai nguyên nhân này ở bước nhận thông báo. Checkout cuối vẫn chưa được đọc |
| Checkout chưa khả dụng | Giữ PARTIAL/UNKNOWN khi thiếu nguồn cuối. Các trường tổng tiền, thuế/phí và phương thức thanh toán chưa được xác minh |

Đợt ổn định này không chạy checkout trên hồ sơ bị hạn chế. Provider chặn checkout trước khi tạo browser context nếu khóa RESTRICTED đã được lưu. Hạn chế này cũng chặn bước giữ ngân sách Live. Tác vụ đọc tài khoản thông thường vẫn dùng phiên hiện có và được kiểm tra quyền riêng.

Đã kiểm tra hai tài khoản Live hiện có. Hồ sơ thứ nhất đã quan sát là Free. Hồ sơ thứ hai có thư mục browser nhưng chưa xác minh phiên Pro. Lượt provider đầu gặp TimeoutError, chưa xác định được bước cụ thể từ kết quả đó. Lượt kiểm tra điều hướng giới hạn sau đó trả HTTP 200 và chuyển về trang công khai, không tìm thấy avatar tài khoản. Tên Pro lưu trong hồ sơ chưa đủ để xác nhận thuê bao. Vì vậy dữ liệu thuê bao trả phí vẫn NOT_RUN.

Khóa profile mới dùng byte lock của Windows, chung cho provider headless, Browser async và BrowserProcess native. Khóa tồn tại suốt vòng đời context/process và được giải phóng khi đóng hoặc khi tiến trình sở hữu kết thúc. Các tiến trình AccRe đồng thời không thể dùng cùng profile. Khi context async đóng lỗi, khóa được giữ đến sự kiện đóng thực tế hoặc khi runtime kết thúc. Chrome/Edge vẫn quản lý khóa nội bộ của browser đối với tiến trình mở ngoài AccRe.

Kết quả hợp lệ gần nhất tiếp tục được trả về sau khi lần đọc mới thất bại, kèm nhãn STALE, thời điểm gốc và nguyên nhân lần thử mới. Bảng, chi tiết và export thể hiện dữ liệu cũ. Thống kê hiện tại loại quan sát stale. Lỗi timeout, profile bận, HTTP, yêu cầu xác thực và lỗi đóng context có mã nguyên nhân trong TaskRecord.

Nút Dừng khẩn cấp đổi thành Gỡ dừng khẩn cấp khi cờ bật. Tooltip Bắt đầu và cảnh báo chính nêu đúng khóa khẩn cấp. Người dùng chủ động bấm để gỡ. Ngân sách được kiểm tra riêng cho thanh toán. Database chính tiếp tục giữ Dừng khẩn cấp trong toàn bộ kiểm chứng.

Đã chạy MainWindow.start_tasks → TaskManager → CapCutLiveProvider → TaskStore → SQLite → Account Table với nguồn CapCut thật trên bản sao database. Một tác vụ SUCCESS, bảng hiển thị Miễn phí, kết quả tự lưu và không stale. Kết quả lần này là một phần, subscription_state UNKNOWN. Hồ sơ vẫn mang khóa checkout RESTRICTED. Bản sao riêng tắt emergency và chỉ chọn hồ sơ có phiên hợp lệ, database chính giữ nguyên cờ bảo vệ.

Schema v10 thêm checkout_access_status và checkout_access_reason. Migration v9 → v10 đã chạy trên bản sao Live và Simulation, so sánh toàn bộ giá trị các cột gốc và kiểm tra integrity/foreign keys. Đã đối chiếu lại [browserContext.ts của Playwright](https://github.com/microsoft/playwright/blob/a804c193562095b0da20e5d4679fa87e4c8e5563/packages/playwright-core/src/server/browserContext.ts) về trạng thái closing/closed và close promise, áp dụng nguyên tắc chờ đóng thực tế trước khi giải phóng ownership. Khóa Windows dùng thư viện chuẩn, không thêm dependency.

## Subscription và checkout Live trên baseline f19f57e

Đợt này đã chạy lại trên đúng một tài khoản chính chủ với hồ sơ Edge headless hiện có. Nguồn quan sát là /my-edit, modal quản lý gói và trang Settings của tài khoản.

| Nghiệp vụ | Kết quả |
|---|---|
| Subscription Free | PASS trong phạm vi CapCut Web. Card Free có nhãn Current plan, trạng thái NONE_ACTIVE. Email bị che và UID khớp liên kết trước |
| Ngày bắt đầu, hết hạn, ngày gia hạn, tự gia hạn và nền tảng mua của gói trả phí | NOT_RUN vì tài khoản thử đang Free. Các trường dữ liệu giữ UNKNOWN |
| Worker và SQLite | PASS với nguồn CapCut thật và bản sao SQLite tách biệt. Worker tự đọc và ghi NONE_ACTIVE/PASS |
| Worker trên database chính | NOT_RUN. Dừng khẩn cấp đang bật nên TaskManager từ chối chạy. Cờ này được giữ nguyên. Bản sao dùng riêng cho kiểm chứng có cờ tắt |
| Mở checkout | FAILED tại bước bấm Upgrade của card Pro. CapCut hiển thị hạn chế do hoạt động bất thường trên tài khoản |
| Tổng tiền cuối, thuế/phụ phí, phương thức thanh toán và điều khoản cuối tại checkout | NOT_RUN vì bước vào checkout bị chặn. Giá đọc được trước đó tiếp tục mang phạm vi MODAL_DISPLAY |
| Cancellation Live | NOT_RUN. Tài khoản thử chưa có gói trả phí đang hoạt động hoặc hành động hủy được phê duyệt |
| Payment và đối soát Live | NOT_RUN. Database Live chưa có giao dịch để đối soát và chưa có nguồn biên nhận CapCut được kiểm chứng |

Playwright đã điều khiển DOM, chọn Upgrade và đọc được thông báo hạn chế từ CapCut. Trở ngại quan sát tại bước này thuộc kiểm soát truy cập của tài khoản. Đánh giá điều khoản dịch vụ nằm trong báo cáo tích hợp riêng.

Inspector chỉ kết luận NONE_ACTIVE khi có đúng một card Current plan và card đó là Free. Badge Free riêng lẻ hoặc thiếu card hiện tại trả UNKNOWN/PARTIAL. Với card Pro/Standard/Ultra/Teams đang dùng, Inspector giữ ACTIVE/PARTIAL khi ngày hiệu lực và gia hạn còn thiếu. Trạng thái subscription được lưu riêng với mức đầy đủ của toàn bộ lần đọc.

Tác vụ CHECK_CHECKOUT đọc một tài khoản đã chọn, xác minh UID trước khi chọn đúng Upgrade của Pro. Inspector dừng khi thấy thông báo hạn chế, CAPTCHA hoặc yêu cầu đăng nhập và lưu mã nguyên nhân. Tác vụ này không tự retry. Sau khi CapCut chặn lượt mở checkout ban đầu, các lần đọc tiếp theo chỉ đọc subscription và UID. Tác vụ checkout mới tích hợp chưa được chạy lại trên Live. Guard được kiểm tra bằng DOM fixture tái hiện đúng thông báo đã quan sát.

UI hiện có thêm thao tác Đọc subscription ở chi tiết tài khoản và tác vụ Đọc checkout Live trong danh sách tác vụ. Worker tự lưu các quan sát hợp lệ vào schema v9, chi tiết và CSV/XLSX hiển thị trạng thái đọc subscription, checkout và nguyên nhân. Bản ghi cũ nhận UNKNOWN/NOT_RUN khi migrate. Migration v8 → v9 đã được kiểm tra trên bản sao Live và Simulation, giữ toàn bộ giá trị cột gốc.

Source bổ sung được đọc tại [amazon-unsubscribe/background.js](https://github.com/naman03malhotra/amazon-unsubscribe/blob/cf0328f005f18214131a2337eb65ac560f4c9bd9/js/background.js) và content.js. Cơ chế lưu phase và abort có giá trị tham khảo, trong khi việc coi redirect hoặc form submitted là hoàn thành chưa đủ cho AccRe xác minh hủy. Repository không có dependency runtime và chưa xác minh được LICENSE riêng, dù README ghi MIT. Mã được đọc để so sánh kiến trúc.

Đã đối chiếu thêm [Paddle SubscriptionScheduledChange](https://github.com/PaddleHQ/paddle-python-sdk/blob/2bf3d87f4b1fb80900f3a9b53bb3c0e2dd5ab430/paddle_billing/Entities/Subscriptions/SubscriptionScheduledChange.py), Apache-2.0, về action và effective_at tách biệt. Cancel-Ready, Stripe subscription-use-cases và Wallos tiếp tục cung cấp tham khảo về yêu cầu hủy, trạng thái invoice và auto_renew theo source đã ghi bên dưới. AccRe tái sử dụng các engine hiện có, giữ bước yêu cầu và xác minh riêng. Không thêm dependency hoặc chép selector, endpoint của các nền tảng đó.

## Triển khai tiếp ngày 29/11/2026

Baseline `4b35cec` chứa tích hợp Antigravity. Theo bàn giao, Live một tài khoản và smoke EXE đã thành công, 68 ca đạt và một ca skip. Đợt tiếp tục đã đọc lại một tài khoản thật bằng Edge headless qua CapCutLiveProvider. Kết quả đã bỏ email, tên và UID.

```json
{
  "source": "CapCut Live",
  "status": "READ",
  "membership": "FREE",
  "identity_level": "MASKED_EMAIL",
  "uid_observed": true,
  "uid_previously_bound": true,
  "promotion": "FOUND",
  "price_scope": "MODAL_DISPLAY",
  "completeness": "PARTIAL",
  "renewal_price_available": true,
  "purchase_price_available": true,
  "renewal_status": "UNKNOWN",
  "purchase_platform": "UNKNOWN",
  "cancellation_status": "UNKNOWN"
}
```

Ngày bắt đầu, hết hạn và gia hạn tiếp theo đều chưa được nguồn này cung cấp. Provider được gọi trực tiếp rồi đóng context, chưa ghi quan sát mới vào database Live đang mở. Inspector bổ sung đọc các cặp nhãn/giá trị hiện rõ trong `.subscriptionModal-wrapper .subscription-details`, chỉ nhận ngày ISO và bỏ nhãn trùng hoặc dữ liệu ẩn. Bộ chọn vùng này chưa khớp phần chi tiết subscription trong lượt Live đã thử. DOM fixture đọc được ngày hết hạn và tự gia hạn OFF. Dữ liệu đọc được lưu cùng InspectionRecord và được hiển thị trong chi tiết, export. Các bước PRO_VERIFIED và CANCEL_VERIFIED vẫn cần xác minh riêng.

## Checkout và hủy trong môi trường thử nghiệm

`CheckoutEngine.prepare` đối chiếu báo giá cuối với email, gói, tham chiếu, tiền tệ, tổng tiền, giá gia hạn và hạn hiệu lực trước khi giữ ngân sách. Session được gắn duy nhất vào giao dịch. Đối soát đọc lại session và hóa đơn cùng customer, subscription, tiền tệ và số tiền. Biên nhận dùng một lần. Kết quả chưa rõ giữ UNKNOWN và khóa ngân sách. Khôi phục ứng dụng giữ liên kết session để đối soát.

`SubscriptionEngine.verify_active` đối chiếu subscription với biên nhận, metadata tài khoản và kỳ hiệu lực từ nguồn. Yêu cầu tắt gia hạn cần phê duyệt email cụ thể. POST có idempotency key ổn định và gửi một lần. Phản hồi yêu cầu giữ CANCEL_PENDING. Bước xác minh riêng yêu cầu `cancel_at_period_end=true`, subscription còn active và ngày hết hạn rõ ràng. Lỗi kết nối chuyển CANCEL_UNKNOWN để đọc đối soát.

StripeTestProvider chỉ nhận tài khoản mô phỏng và khóa `sk_test_` hoặc `rk_test_`. API version cố định ở `2024-06-20`. Phạm vi hỗ trợ một recurring line item, số lượng một, thuế gồm trong giá. Ngân sách hiện có áp dụng VND. Chưa có khóa merchant hoặc đối tượng Stripe sandbox được cung cấp. Đợt này kiểm chứng bằng fixture, chưa chạy yêu cầu tới Stripe sandbox thật. Thanh toán và hủy CapCut Live, App Store và Google Play chưa có adapter được kiểm chứng.

Trong UI mô phỏng, thêm tài khoản có ưu đãi vào hàng đợi. Chi tiết giao dịch chờ có nút **Đọc checkout Stripe test**. Thiết lập `ACCRE_STRIPE_TEST_KEY` bằng khóa test của merchant sở hữu sandbox trước khi mở ứng dụng. Checkout Session cần `customer_email` khớp email mô phỏng, metadata `accre_reference` bằng tham chiếu giao dịch hiển thị và `accre_plan` bằng tên gói. Subscription tương ứng cần metadata trên cùng `accre_email`. Sau khi duyệt giữ ngân sách và hoàn thành checkout thử nghiệm trên Stripe, **Đối soát** tự đọc biên nhận. **Xác minh gói** lần lượt đọc gói, yêu cầu tắt gia hạn có phê duyệt và xác minh kết quả. Các yêu cầu mạng chạy qua BackgroundCall.

Migration v7 lên v8 đã chạy trên bản sao cả Live và Simulation. So sánh mọi cột gốc trong mọi bảng xác nhận bảo toàn dữ liệu, SQLite integrity và foreign keys đều đạt. Database đang dùng vẫn ở schema v7 trong lượt kiểm chứng này. EXE mới tự sao lưu và nâng schema khi mở thư mục đó.

## Source đã tham khảo

Source được tải vào thư mục dữ liệu cục bộ bị Git bỏ qua và chỉ đọc mã. Phần bổ sung trong AccRe được viết riêng. Các thành phần chưa rõ giấy phép, GPL hoặc AGPL chỉ dùng để so sánh kiến trúc.

| Repository và source đã đọc | Quan sát |
|---|---|
| [playwright-python, browser.py và browser_type.py](https://github.com/microsoft/playwright-python/tree/d0d2bce89c2ac5d4578b4de6631f0e3707b3e866/playwright/_impl) | Quản lý context và vòng đời browser, Apache-2.0 |
| [playwright, browserContext.ts](https://github.com/microsoft/playwright/blob/a804c193562095b0da20e5d4679fa87e4c8e5563/packages/playwright-core/src/server/browserContext.ts) | Đóng context và storage state, Apache-2.0 |
| [Capcut-Account-Creator, main.py](https://github.com/baaaaan1/Capcut-Account-Creator/blob/93c09774b836f9271b234f5e00b0063a95e79818/main.py) | finally đóng context, giấy phép chưa rõ |
| [DreaminaCapcutAccount, main.py](https://github.com/pitter2416/DreaminaCapcutAccount/blob/c2bb75f7b1ad7c6c03d23d66c8b73c83931fa5e5/main.py) | Throttle lỗi và kết quả worker, chưa thấy giấy phép |
| [cc-Auto-reg, main.py](https://github.com/thucvu97/cc-Auto-reg/blob/3f232ba1ecd4b5d5cf518ab9032c5621b839b975/main.py) | Dọn browser trong finally, chưa thấy giấy phép |
| [checkout-single-subscription, server.py](https://github.com/stripe-samples/checkout-single-subscription/blob/19f81b6717c152cfa30911d16604fc7e6edfeefe/server/python/server.py) | Retrieve Checkout Session, MIT |
| [subscription-use-cases, server.py](https://github.com/stripe-samples/subscription-use-cases/blob/fb6e9d4a01bcbaea17eb3ad686e0e97e79f1def2/fixed-price-subscriptions/server/python/server.py) | Invoice và vòng đời subscription, MIT |
| [stripe-python, requestor và webhook](https://github.com/stripe/stripe-python/tree/130f4259c5e1f5d5faf9cf17df3de72b140c6a69/stripe) | Idempotency và chữ ký webhook, MIT. AccRe dùng polling API xác thực |
| [killbill, PaymentProcessor.java](https://github.com/killbill/killbill/blob/5c549cbfbb0a961cca8c63b2a6c35fcc974cb2e9/payment/src/main/java/org/killbill/billing/payment/core/PaymentProcessor.java) | Tách thao tác, khóa tài khoản và external key, Apache-2.0 |
| [medusa-playwright-payment-testing](https://github.com/Git-Raini/medusa-playwright-payment-testing/tree/58100127dd89f61ee84fb779c8d18dab2ff07d82) | PaymentPage.ts và CheckoutPage.ts rỗng, paymentData.ts có fixture thẻ |
| [capcut-store, verify/route.ts](https://github.com/mith268/capcut-store/blob/2ac34b40a5482bc2789eb64dbe9f826de92d2475/src/app/api/checkout/verify/route.ts) | HMAC Razorpay và đơn đã PAID. Checkout merchant riêng, chưa thấy giấy phép |
| [Wallos, subscriptions.php và scripts/subscriptions.js](https://github.com/ellite/Wallos/blob/6e43a0d819973f82d55b20e48367fe7605737651/subscriptions.php) | Tách next_payment, inactive và auto_renew, GPL-3.0 |
| [Cancel-Ready, cancelkit.js](https://github.com/Prajwalvv/Cancel-Ready/blob/ca6ccb3713cff5b1345e9f6115bb9e5a2bae1c06/cancelkit.js) | Xác nhận yêu cầu hủy, chưa thấy giấy phép |
| [lago, docker-compose.yml](https://github.com/getlago/lago/blob/3808673868b715e6ce2d07885feb75bb0d9bb028/docker-compose.yml), [lago-api, subscription.rb](https://github.com/getlago/lago-api/blob/main/app/models/subscription.rb) | Đã đọc thêm backend tách canceled/terminated và thời điểm hiệu lực, AGPL-3.0 |

Đối chiếu thêm tài liệu Stripe về [Checkout Session](https://docs.stripe.com/api/checkout/sessions/object), [subscription update](https://docs.stripe.com/api/subscriptions/update) và [testing](https://docs.stripe.com/testing).

## Ghi chép PoC trước tích hợp

Các mục còn lại bên dưới là kết quả lịch sử của PoC cục bộ trước khi Antigravity tích hợp Live. Phần mô tả lượt CapCut chưa chạy thuộc thời điểm đó.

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
