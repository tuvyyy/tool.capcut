# Kết quả kiểm thử AccRe

## Sửa onboarding và Background Checker sau baseline 5c48087

Ngày 29/11/2026, regression cuối qua build.bat chạy 99 ca trong 78,095 giây, 98 PASS và một skip Edge native theo cấu hình. Tám ca mới kiểm chứng migration v10, nhiều hồ sơ với trạng thái phiên khác nhau, timeout đúng phase, cleanup kéo dài, setup đóng trước khi reuse headless, xử lý lỗi lưu không để RUNNING cả SQLite và bộ đếm worker, redirect công khai và SSR overlay bằng trình duyệt thật trên fixture. Fixture không được tính là bằng chứng nhiều tài khoản CapCut Live.

Nguyên nhân thực tế đã tách riêng. Hồ sơ #1 có phiên hợp lệ nhưng SSR skeleton chặn click avatar. Hồ sơ #2 có profile và cookie nhưng redirect HTTP 200 về trang công khai, không có bằng chứng đăng nhập hợp lệ. Bộ đọc nay chọn avatar đã hydrate và trả NEEDS_LOGIN tại SESSION_CHECKED khi có redirect công khai. Lượt thử timeout 25 giây còn phát hiện dữ liệu hợp lệ bị loại vì đóng Edge chậm. Đã giữ quan sát validate đúng deadline trong lúc vẫn chờ context đóng thành công.

**Nghiệm thu cuối trên SQLite chính sau cập nhật EXE** dùng MainWindow từ đúng source đã build, kích hoạt tín hiệu click nút Bắt đầu và cấu hình sẵn có. Hồ sơ #1 SUCCESS/SESSION_VALID trong 20.616 ms, Free/PARTIAL, UID khớp, quan sát mới được lưu và bảng hiển thị Miễn phí. Hồ sơ #2 NEEDS_LOGIN/NOT_AUTHENTICATED trong 10.440 ms, bước lỗi SESSION_CHECKED, bảng Chưa xác minh. Worker kết thúc với SUCCESS=1, NEEDS_LOGIN=1. Không công nhận hai phiên đã đăng nhập. Giá ở lượt này UNKNOWN. JSON tại `data/onboarding-production-result.json`.

Trong lượt chính, #1 tải trang 969 ms, kiểm tra phiên 1.125 ms, danh tính 13.797 ms, gói 3.014 ms, đóng context 1.030 ms. #2 tải trang 1.000 ms, xác định chưa đăng nhập 6.359 ms và đóng context 2.421 ms. Cả hai dùng Edge, mỗi task chỉ một attempt. Đã đối chiếu mọi bản ghi có sẵn trong chín bảng của cả hai SQLite sau migration và chạy thật, không mất hoặc sửa giá trị cột cũ. Metadata phiên và các task/quan sát/log mới là dữ liệu bổ sung. Integrity/foreign keys đạt, emergency=false và khóa checkout giữ nguyên.

| Nghiệm thu hai profile thật qua MainWindow trên bản sao SQLite, hai worker, timeout đọc 25 giây | Hồ sơ #1 | Hồ sơ #2 |
|---|---|---|
| Phiên / task | SESSION_VALID / SUCCESS | NOT_AUTHENTICATED / NEEDS_LOGIN |
| Danh tính | MASKED_EMAIL, UID khớp đã liên kết | Không đọc được, không gắn UID |
| Gói / mức đầy đủ | Free / PARTIAL | Chưa xác minh |
| Giá trong lượt chốt | UNKNOWN | Không đọc |
| Bước lỗi | Không | SESSION_CHECKED |
| Tổng gồm cleanup | 27.883 ms | 27.040 ms |
| Cleanup context | 4.217 ms | 18.859 ms |
| Quan sát mới lưu SQLite / bảng | Có / Miễn phí | Không tạo kết quả giả / Chưa xác minh |

Hồ sơ #2 đã được mở riêng bằng luồng thiết lập Edge, nhưng chưa quan sát được chủ tài khoản đăng nhập thành công trong khoảng chờ. Chưa thể kiểm chứng reuse headless sau đăng nhập của hồ sơ này hoặc công nhận nhiều phiên Live hợp lệ. Người dùng thực hiện đăng nhập lần đầu qua **Chi tiết → Thiết lập phiên đăng nhập**, AccRe tự đọc và lưu. Không cần nhập gói/giá/kết quả.

Nguồn JSON đã bỏ email, UID và thông tin xác thực nằm ở `data/onboarding-ui-cleanup-fixed/result.json`. Có thể chạy lại bằng `tools/verify_background_onboarding.py` với thư mục kết quả mới. [Giai đoạn và thời gian từng hồ sơ](docs/background-account-checker.md).

Schema v11 thêm metadata phiên và task phase. Đã migrate bản sao Live và Simulation, đối chiếu mọi giá trị cột gốc của chín bảng, integrity/foreign keys đều đạt. Bản chính giữ cờ Dừng khẩn cấp false do người dùng đã gỡ trước đó và khóa checkout RESTRICTED của hồ sơ #1. Không thực hiện checkout, giao dịch tiền thật hoặc hủy gói.

| Source | Thay đổi nghiệp vụ |
|---|---|
| `read_capcut_account_ui` | Avatar ngoài SSR, deadline từng bước, phân biệt redirect đăng nhập với DOM không rõ, ưu tiên xác minh UID trước giá tùy chọn |
| `CapCutLiveProvider.setup_session` / `_inspect_locked` | Thiết lập chủ tài khoản, đóng lưu profile, reuse headless cùng browser, xác thực kết quả trước cleanup |
| `CancellationToken` / `TaskManager` | Stage/timing, NEEDS_LOGIN, giữ kết quả đã đọc đúng hạn, phát cập nhật từng hồ sơ |
| `TaskStore` / `Workspace` / schema | Lưu trạng thái phiên và failure_stage, giữ dữ liệu STALE, giải quyết RUNNING khi worker lỗi |
| `MainWindow` / chi tiết tài khoản / bảng | Nút thiết lập phiên, hiển thị trạng thái phiên và phase, tự nạp dữ liệu đã commit |
| `update_release.ps1` | Smoke cả bản ứng viên trước thay và bản chính thức sau thay |

EXE chính thức `dist/AccRe-CapCut-Manager-V4.3.exe` đã được cập nhật qua build.bat. Cả `--smoke-test` và `--browser-smoke` PASS trên bản ứng viên trước thay và trên đúng EXE đã thay. SHA-256 bản mới `4CB00C8CC86F0CE4E8E462890F7487435A970B52057AEFFDF6FBB6F25BAD06CC`. Rollback tại `data/release-backups/AccRe-CapCut-Manager-V4.3-20261129-130806-778bced8.exe`. Không đổi tên/version hoặc xóa EXE lịch sử. Manifest source ứng dụng giữ nguyên trong suốt lượt build cuối.

## Ổn định tích hợp Live sau baseline 01f8cff

Regression qua build.bat chạy 91 ca trong 59,976 giây, 90 PASS và một skip Edge native theo cấu hình. Kiểm thử bổ sung xác nhận khóa profile giữa hai handle và hai tiến trình Windows, giải phóng khóa sau khi tiến trình kết thúc, cleanup khi khởi động/đọc lỗi, chặn hồ sơ có hạn chế checkout trước khi tạo browser, giữ kết quả cũ với nhãn STALE, phân biệt HTTP 403/429 với thông báo hạn chế và thao tác gỡ khẩn cấp qua nút UI.

EXE chính thức tại dist/AccRe-CapCut-Manager-V4.3.exe đã cập nhật qua build.bat. Cả smoke-test và browser-smoke trên chính EXE đã thay thế trả mã 0. Bản trước nằm tại data/release-backups/AccRe-CapCut-Manager-V4.3-20261129-121421-fdeca954.exe. SHA-256 bản mới là 497503471BA589203A0BDE0A148072BC48A66520C123997309F8C32E425BE86A.

| Kiểm chứng | Kết quả |
|---|---|
| Nguyên nhân checkout cũ | CONFIRMED hạn chế tài khoản qua thông báo CapCut sau Upgrade. Phiên/UID đã đọc được. HTTP 403/429, CAPTCHA/MFA và hết hạn phiên ở lượt đó chưa được xác nhận |
| Checkout mới trên hồ sơ bị hạn chế | NOT_RUN. Đã lưu RESTRICTED từ trace cũ với UID liên kết và audit nguồn lịch sử |
| Hồ sơ Pro hiện có | Chưa tìm được phiên Pro hợp lệ. Có hai hồ sơ Live. Hồ sơ thứ nhất đã quan sát Free, hồ sơ thứ hai timeout ở lượt provider, sau đó trả HTTP 200 và chuyển về trang công khai khi kiểm tra điều hướng |
| MainWindow → TaskManager → CapCutLiveProvider → TaskStore → SQLite → Account Table | PASS với nguồn CapCut thật và bản sao SQLite. Một tác vụ SUCCESS, hiển thị Miễn phí, có dữ liệu tự lưu, không stale, kết quả một phần với subscription_state UNKNOWN |
| Khẩn cấp trong database chính | Vẫn bật. Chỉ bản sao kiểm chứng tắt emergency và giới hạn hồ sơ có phiên hợp lệ |
| Migration v9 → v10 | PASS trên bản sao Live và Simulation. Toàn bộ giá trị cột gốc giữ nguyên, integrity/foreign keys đạt |
| Subscription trả phí, Payment và Cancellation Live | NOT_RUN. Thiếu phiên Pro hợp lệ và nguồn/giao dịch/hành động được phép để kiểm chứng |

Các thay đổi source chính gồm app/services/profile_lease.py và phần tích hợp vào Browser, BrowserProcess, CapCutLiveProvider. TaskStore, Workspace, Account Table, chi tiết và export giữ dữ liệu đọc cũ cùng nguyên nhân thất bại. Account/schema v10 thêm khóa checkout. MainWindow có nút khẩn cấp đổi chức năng theo trạng thái. Các phép đọc không ghi giá hoặc kết quả bằng tay.

Đã đối chiếu lại source browserContext.ts của Playwright về close promise và trạng thái closing/closed. Tham khảo này được dùng để giữ khóa đến khi context đóng thực tế. Phần khóa Windows và kiểm soát nghiệp vụ được viết trong AccRe bằng thư viện hiện có.

[Phân loại bằng chứng và các giới hạn Live](docs/background-account-checker.md)

## Subscription và checkout Live sau baseline f19f57e

Build qua build.bat chạy 86 ca trong 80,611 giây, 85 PASS và một skip Edge native theo cấu hình. Bộ kiểm thử nghiệp vụ subscription/checkout có 17 ca và chạy lại đạt sau chỉnh hợp đồng dữ liệu. Các ca mới kiểm tra Free Current plan, Pro còn thiếu thông tin, card nâng cấp, thông báo hạn chế trước/sau Upgrade và ánh xạ kết quả một phần.

| Kiểm chứng | Kết quả |
|---|---|
| CapCut Live, một phiên chính chủ | PASS cho Free Current plan, NONE_ACTIVE trong phạm vi Web. Email MASKED_EMAIL và UID khớp liên kết trước |
| Worker + tự lưu SQLite với nguồn CapCut thật | PASS trên bản sao SQLite tách biệt, một tác vụ SUCCESS, dữ liệu NONE_ACTIVE/PASS được lưu tự động |
| Worker trên database chính | NOT_RUN do Dừng khẩn cấp đang bật. Cờ này giữ nguyên |
| Checkout Live | FAILED khi mở Upgrade của Pro. CapCut hiển thị hạn chế hoạt động bất thường trên tài khoản. Chưa vào được nguồn checkout cuối |
| Guard checkout đã tích hợp | PASS trên DOM fixture theo thông báo thực tế. Chưa chạy lại Live sau khi nguồn chặn lần thử ban đầu |
| Báo giá CHECKOUT_FINAL, tổng tiền cuối, thuế/phụ phí và phương thức thanh toán | NOT_RUN. Giá đã đọc tiếp tục mang phạm vi MODAL_DISPLAY |
| Ngày hiệu lực, ngày gia hạn, tự gia hạn, nền tảng mua của gói trả phí | NOT_RUN vì tài khoản thử đang Free. Trường chưa có nguồn giữ UNKNOWN |
| Cancellation và Payment Live | NOT_RUN vì chưa có subscription trả phí, hành động hủy được phê duyệt, giao dịch hoặc nguồn biên nhận CapCut để đối soát |
| Migration v8 → v9 | PASS trên bản sao cả Live và Simulation. Toàn bộ giá trị các cột gốc được giữ nguyên |
| EXE chính thức | PASS cả smoke-test và browser-smoke trên chính dist/AccRe-CapCut-Manager-V4.3.exe đã thay thế |

EXE cũ được sao lưu tại data/release-backups/AccRe-CapCut-Manager-V4.3-20261129-011839-59cd8f23.exe. SHA-256 bản mới là 8604474C660577F0BCAC66DC38613B966234B5D793ECB5F2E7808E188506585D. Quy trình giữ thư mục dữ liệu, hồ sơ trình duyệt, cookie phiên và cấu hình hiện có. Sau thử nghiệm còn 0 Edge headless của hồ sơ AccRe.

Các tệp thay đổi gồm các nhóm dưới đây.

- Đọc DOM và provider gồm tools/background_account_checker.py, app/providers/capcut_live_provider.py, app/providers/inspection_provider.py, app/providers/subscription_provider.py.
- Worker, schema và lưu trữ gồm app/core/task_manager.py, app/models/__init__.py, app/database/storage.py, app/services/tasks.py, app/services/workspace.py, app/services/account_files.py.
- UI hiện có gồm app/ui/window.py, app/ui/panels.py, app/ui/subscriptions.py, app/ui/common.py, app/ui/account_table.py.
- Regression gồm tests/test_capcut_live_provider.py và tests/test_subscription_checkout.py.
- Tài liệu gồm INTEGRATION_REPORT.md, TEST_REPORT.md và docs/background-account-checker.md.

[Các bước Live, source bên ngoài đã đọc và giới hạn áp dụng](docs/background-account-checker.md)

## Cập nhật bản chính thức V4.3 ngày 29/11/2026

Đã chuẩn hóa `build.bat` để cập nhật duy nhất `dist/AccRe-CapCut-Manager-V4.3.exe`. Quy trình trong `tools/update_release.ps1` chạy regression, build ứng viên cùng tên trong thư mục build, đóng đúng AccRe theo executable path trong dist, sao lưu bản cũ và thay EXE chính thức. Bố cục và cấu hình trong workspace.ini được bảo toàn qua thao tác đóng ứng dụng. Smoke thất bại sẽ khôi phục EXE đã sao lưu.

Lượt regression có 83 ca trong 49,037 giây, 82 đạt và một skip. Đã đóng hai PID 9896 và 10872 của bản AccRe đang chạy trong dist. Sao lưu bản V4.3 trước cập nhật tại `data/release-backups/AccRe-CapCut-Manager-V4.3-20261129-004830-4abbe917.exe`, SHA-256 `13BFF89913A2410DB40A139C6DCE8566BA14F953A12CBEFEB47755E7BA3F2746`.

EXE chính thức mới có SHA-256 `E2411F74BD27B63E4847649BE0A81E745C9834013E94E567B02241E96AF77AE3`. Cả `--smoke-test` và `--browser-smoke` chạy trên chính EXE đã thay thế và trả mã 0. Đối chiếu mọi giá trị trong hai database và kho Cookies xác nhận giữ nguyên. workspace.ini sau cập nhật khớp bản trước cập nhật. Các EXE lịch sử vẫn nằm tại vị trí cũ để tránh ảnh hưởng cách sử dụng hiện có.

## Subscription và checkout ngày 29/11/2026

Baseline `4b35cec` chứa phần Antigravity đã bàn giao. Theo bàn giao, Live end-to-end một tài khoản, 69 test gồm một skip và smoke EXE đã thành công. Đợt này giữ phần tích hợp đó và phát triển trên nhánh `codex/subscription-payment-hardening`.

Regression cuối chạy **83 ca trong 49,390 giây**, **82 đạt và một skip**. Ca skip là kiểm thử Edge native tùy chọn. Bộ mới có 14 ca cho DOM subscription, gói Ultra hiện tại, giá gia hạn bị thiếu, dữ liệu một phần, UID, kết quả cũ, checkout, phê duyệt, coupon, sản phẩm, ngân sách, receipt dùng một lần, lỗi mạng, khôi phục, yêu cầu hủy và xác minh riêng. PoC `self-test` headless vẫn PASS.

Bản thử nghiệm trước khi chuẩn hóa đường dẫn là `dist/AccRe-CapCut-Manager-Subscription.exe`, build bằng PyInstaller 6.22.3. Hai smoke trả mã 0, SHA-256 `28C9A3E75682D46EBAFE5A576E81E51FE3552CA0DA289417F0D3755E8340C17A`. Bản chính thức hiện tại dùng đường dẫn V4.3 ở mục phía trên. Phần kiểm tra đóng gói xác nhận cả StripeTestProvider, Subscription Inspector và hai engine có trong dependency graph.

| Phạm vi | Kết quả thực sự đã chạy |
|---|---|
| CapCut Live, một tài khoản | Provider headless đọc Free, email bị che, UID khớp liên kết trước, ưu đãi và giá mua/gia hạn từ Upgrade Modal. Kết quả PARTIAL và MODAL_DISPLAY. Context đã đóng, kiểm tra còn 0 headless browser của hồ sơ AccRe |
| Subscription Live | Chưa đọc được ngày bắt đầu/hết hạn/gia hạn tiếp theo, nền tảng mua, trạng thái hủy và tự gia hạn. Các trường giữ UNKNOWN |
| DOM fixture | Đọc ngày hết hạn ISO và trạng thái OFF, bỏ ngày bị ẩn, giữ riêng Ultra từ Current plan, để trống giá gia hạn khi helper thiếu thông tin |
| Checkout và cancellation fixture | Chuẩn hóa báo giá cuối và tổng gia hạn, kiểm tra product/period/coupon, giữ ngân sách, đối soát receipt, phục hồi UNKNOWN, phê duyệt tắt gia hạn và đọc lại để xác minh |
| Stripe sandbox thật | Chưa chạy vì chưa có khóa merchant test, Checkout Session và subscription sandbox được cung cấp |
| Tài chính hoặc hủy CapCut thật | Chưa có adapter được kiểm chứng cho nguồn quản lý tương ứng |
| Migration v7 → v8 | Chạy trên bản sao Live và Simulation. Mọi giá trị của mọi cột gốc trong mọi bảng đều giữ nguyên. Integrity và foreign keys đạt. Database đang dùng vẫn v7 trong đợt thử này |

Lượt đọc Live gọi provider trực tiếp để kiểm chứng và xuất tóm tắt đã che trong thư mục dữ liệu bị Git bỏ qua. Lượt đó chưa lưu quan sát mới vào database Live đang mở. Luồng worker tự lưu được kiểm chứng bằng fixture. Các tác vụ tài chính thử nghiệm sử dụng tài khoản mô phỏng và nguồn Stripe test có khóa riêng, chạy qua BackgroundCall trên UI hiện có.

Các tệp thay đổi trong đợt này gồm các nhóm dưới đây.

- Provider và mô hình gồm `app/providers/base_provider.py`, `app/providers/inspection_provider.py`, `app/providers/capcut_live_provider.py`, `app/providers/subscription_provider.py`, `app/providers/stripe_test_provider.py`, `app/models/__init__.py`.
- Worker, lưu trữ và engine gồm `app/core/task_manager.py`, `app/database/storage.py`, `app/services/tasks.py`, `app/services/workspace.py`, `app/services/checkout_engine.py`, `app/services/subscription_engine.py`, `app/services/account_files.py`.
- UI hiện có gồm `app/ui/account_table.py`, `app/ui/panels.py`, `app/ui/payments.py`, `app/ui/subscriptions.py`.
- PoC và kiểm thử gồm `tools/background_account_checker.py`, `tests/test_capcut_live_provider.py`, `tests/test_inspection_batch.py`, `tests/test_subscription_checkout.py`.
- Tài liệu gồm `INTEGRATION_REPORT.md`, `TEST_REPORT.md`, `docs/background-account-checker.md`.

[Hướng dẫn và source tham khảo](docs/background-account-checker.md)

## Kiểm thử backend hàng loạt

**62 ca đạt**, một ca Edge native bỏ qua mặc định, tổng 63 ca trong 43,815 giây. Smoke test chạy mã nguồn bằng cơ sở dữ liệu tạm, trả mã 0.

- Một hồ sơ Playwright headless dùng lại phiên đã lưu ở trang localhost và đọc được gói Pro, giá ưu đãi, giá gốc, giá gia hạn và trạng thái tự gia hạn theo dữ liệu fixture.
- Lô bốn hồ sơ với hai worker có hai kết quả lưu được, một kết quả cần xác minh MFA và một lỗi đọc do trường giá gia hạn thiếu. Nguồn trả HTTP 503 được thử lại một lần. Lượt yêu cầu MFA chỉ thử một lần. Kết quả Free không có ưu đãi giữ trường giá ưu đãi trống.
- Ca Qt bấm **Bắt đầu** với bộ lọc đang bật và chưa chọn tài khoản, xử lý toàn bộ tài khoản Live đang hoạt động khi gắn provider fixture. Khi thiếu provider, thao tác báo lý do và không tạo tác vụ. Không có cửa sổ trình duyệt được mở từ nút này.
- Thử nâng schema 5 lên 6 trên bản sao của cả hai SQLite đang dùng. Cả tám bảng gốc của mỗi tệp được đối chiếu và giữ nguyên. Bảng kết quả mới ban đầu rỗng. Các kiểm tra thanh toán và gia hạn cũ tiếp tục đạt.
- Chưa chạy trên tài khoản CapCut thật. Adapter Playwright dùng hợp đồng fixture cục bộ, chưa có nguồn đọc được CapCut cấp phép. Không thực hiện thanh toán hay thay đổi đăng ký.

## Kiểm thử luồng Đọc bảng giá V4.3

Chạy trên Windows với OCR `en-US` và một màn hình vật lý. Cả ba nguồn đọc ảnh hoạt động khi chưa chọn tài khoản, chưa có phiên CapCut và ngân sách bằng 0. **Chọn vùng** được thử bằng thao tác kéo trên màn hình thật khi đang hiển thị ảnh Web `Join Pro` của CapCut.

| Luồng | Số thao tác để xem kết quả | Kết quả |
|---|---:|---|
| Tệp ảnh | 3 | Mở panel, bấm Chọn ảnh, chọn tệp. Đọc được CapCut Pro, `$19.99` và `$179.99` |
| Ảnh có sẵn trong clipboard | 2 | Mở panel, bấm Dán ảnh. Đọc cùng hai mức giá |
| Vùng màn hình | 3 | Mở panel, bấm Chọn vùng, kéo vùng. Đọc đủ hai mức giá trực tiếp từ ảnh màn hình |
| Gắn sau khi đã chọn tài khoản và đối chiếu email | 4 | Chọn nền tảng, xác nhận quan sát Upgrade, xác nhận nơi quản lý gia hạn và bấm Gắn vào tài khoản |

Mỗi nút, lượt chọn hoặc lượt kéo được tính là một thao tác. Tính một lượt chọn tệp bằng nhấp đúp. Số đo không bao gồm đăng nhập CapCut hay chuẩn bị ảnh. V4.2 cần thêm bước áp dụng giá sau khi đọc tệp và chỉ cho xem kết quả sau khi mở biểu mẫu của tài khoản đã xác minh. V4.3 hiển thị bản nháp trong panel ngay khi đọc xong.

Trong lần đo cuối, kết quả xuất hiện sau khoảng **0,66 giây từ lúc chọn tệp**, **0,74 giây từ lúc dán**, và **0,57 giây từ lúc thả chuột sau khi chọn vùng**. Nhấn Esc hoặc đóng cửa sổ chọn vùng đều quay về panel và giữ kết quả đang xem. Bộ hồi quy chạy 64 ca trong 43,819 giây, có **63 đạt**, một ca Edge native chạy riêng theo tùy chọn. Kiểm thử browser mặc định dùng fixture cục bộ ở chế độ headless.

Ảnh chính thức chỉ hiển thị hai chu kỳ, nên ô giá ưu đãi và gia hạn giữ trống. Ảnh fixture tiếng Việt có nhãn rõ cho kết quả `69.000 VND` ưu đãi, `199.000 VND` giá gốc và `199.000 VND` gia hạn. Ca thử gắn cả ba giá và tên gói vào tài khoản fixture đã đối chiếu mà không nhập lại. SQLite giữ trạng thái ưu đãi chưa xác minh trước khi bấm **Gắn vào tài khoản**. Sau khi gắn, lượt thanh toán vẫn bị khóa vì ngân sách bằng 0. Kiểm thử không thực hiện giao dịch thật. [Ảnh Web do CapCut công bố](https://www.capcut.com/help/how-much-does-capcut-pro-cost)

EXE `dist\AccRe-CapCut-Manager-V4.3.exe` được ghi lúc 19:24:35 ngày 28/11/2026 theo giờ Việt Nam. Cả `--smoke-test`, `--browser-smoke` và hai lượt `--ocr-smoke` trên ảnh CapCut và fixture đều trả mã 0. SHA-256 là `8BDAE5A99AFC1AE262376023B84DBFE797222369A4549A16541A2C24F8AEE3BF`.

[1. Mở panel](docs/AccRe-V4.3-01-Read-Price.png) · [2. Kéo vùng](docs/AccRe-V4.3-02-Select-Region.png) · [3. Xem kết quả từ ảnh CapCut](docs/AccRe-V4.3-03-Preview.png) · [4. Xác nhận giá fixture](docs/AccRe-V4.3-04-Attach.png) · [5. Gắn vào tài khoản fixture](docs/AccRe-V4.3-05-Attached.png)

## Kiểm thử OCR và workflow V4.2 ngày 28/11/2026

Bộ hồi quy chạy **62 ca trong 45,907 giây**, có **61 đạt** và **1 ca Edge native bỏ qua theo mặc định**. Kiểm thử Qt mới chạy qua **Tiếp tục xử lý**, **Đối chiếu email**, **Upgrade** và **Đọc bảng giá**. Windows OCR đọc ảnh từ tệp. Ca thử trực tiếp chọn giá đã nhận diện, kiểm tra trạng thái vẫn là `NEEDS_MANUAL_REVIEW`, rồi xác nhận quan sát và lưu. SQLite ghi `OFFER_FOUND` với giá ưu đãi `69000 VND` và giá gia hạn `199000 VND` mà ca thử không gõ hai số đó vào biểu mẫu.

| Ảnh đầu vào | Kết quả thực tế |
|---|---|
| Ảnh Web `Join Pro` từ tài liệu CapCut | Windows OCR `en-US` đọc `$19.99` và `$179.99`. Ảnh gắn hai số với Monthly và Yearly. Bộ phân tích để trống vai trò ưu đãi/gia hạn và mã tiền tệ vì ảnh chỉ hiển thị dấu `$` |
| Ảnh desktop từ cùng tài liệu | Đọc `$19.99` và `$179.99`. Hai vai trò vẫn để trống |
| Ảnh mobile từ cùng tài liệu | Ảnh thể hiện lối vào gói Pro, không có số tiền hiển thị. Kết quả danh sách giá rỗng |
| Ảnh fixture tiếng Việt, chạy Windows OCR `en-US` | Giá gốc `199.000 VND`, ưu đãi `69.000 VND`, gia hạn `199.000 VND`. Windows đọc ký hiệu đồng thành `d`. Bộ phân tích chuẩn hóa đúng và chọn đủ ba vai trò |

Ảnh Web kiểm thử có SHA-256 `5119EAAB7A1134174825C9F9800367AF3D5AFC095EC8BB5434A906FDDD80D1F0`. Đây là ảnh minh họa của nhà cung cấp. Kiểm thử chưa sử dụng ảnh ưu đãi trong phiên CapCut của người dùng và không thực hiện giao dịch thật. [Tài liệu CapCut và các ảnh gốc](https://www.capcut.com/help/how-much-does-capcut-pro-cost) · [Ảnh kết quả OCR từ fixture tiếng Việt](docs/AccRe-V4.2-OCR-Review.png)

Bản `dist\AccRe-CapCut-Manager-V4.2.exe` được ghi lúc **18:58:30** giờ Việt Nam. Tệp nguồn ứng dụng sửa cuối trước khi build là `app/core/price_parser.py` lúc **18:54:34**. EXE trả mã `0` khi chạy `--smoke-test`, `--browser-smoke` và `--ocr-smoke` trên cả ảnh Web chính thức lẫn ảnh fixture tiếng Việt. SHA-256 EXE là `7AC4518DDC1956300FF552AC6DFB9298C1C0818AFB0C0E14B4C324BF0664B8B0`.

Lệnh kiểm tra OCR trên EXE tạo JSON chỉ gồm số tiền, tiền tệ và vai trò nhận diện từ ảnh đã chọn.

```powershell
.\dist\AccRe-CapCut-Manager-V4.2.exe --ocr-smoke "C:\duong-dan\anh.png" "C:\duong-dan\ket-qua.json"
```

## Kiểm thử bản sửa luồng ưu đãi V4.1

Bộ hồi quy mặc định chạy 56 ca. Có **55 ca đạt** và **1 ca Edge native dành cho chạy riêng**. Ca native chạy riêng thành công với hai hồ sơ loopback, kiểm tra đưa cửa sổ có sẵn lên trước, mở lại đúng hồ sơ và tách cookie.

| Tình huống | Kết quả fixture |
|---|---|
| Mở nhánh bảng giá công khai | Lưu `PUBLIC_PRICE_ONLY`, ngày xác minh và số tiền riêng vẫn trống |
| Hồ sơ đã mở, email đúng/sai hoặc đã che | Đúng email chỉ xác minh danh tính. Email sai chặn ghi offer. Email đã che giữ `UNCHECKED` |
| Ghi kết quả từ Upgrade | Form Live mở với giá trống. Fixture kiểm tra ghi ưu đãi, không có ưu đãi, hết hạn và thiếu giá gia hạn |
| Đóng và mở lại khi đang kiểm tra | Chuyển `NEEDS_MANUAL_REVIEW`, hồ sơ mở lại yêu cầu đối chiếu, cửa sổ đang mở được dùng lại |
| Thanh toán | Khóa khi thiếu danh tính, giá gia hạn, báo giá còn hiệu lực, nơi quản lý gia hạn, ngân sách hoặc khi hàng đợi bị chặn. Checkout Web dùng lại cửa sổ đã mở |
| Di trú schema 4 → 5 | Hai bản sao SQLite vượt kiểm tra toàn vẹn và khóa ngoại. Các giá trị gốc trong sáu bảng được đối chiếu và giữ nguyên |
| Bản EXE V4.1 | `--smoke-test` và `--browser-smoke` chạy từ thư mục tạm, đều trả mã thoát 0 |

Ảnh chụp dùng hai tài khoản fixture và biểu mẫu mở với giá trống. Đợt sửa này kiểm thử workflow bằng fixture, chưa dùng tài khoản CapCut thật để đọc báo giá hoặc thanh toán. [Ảnh luồng kiểm tra](docs/AccRe-V4-Offer-Workflow.png) · [Ảnh biểu mẫu Upgrade](docs/AccRe-V4-Offer-Record.png)

## Kiểm thử V4 ngày 28/11/2026

Lệnh `python -m unittest discover -s tests -v` chạy **52 ca trong 36,547 giây**, với **51 đạt** và **1 ca Edge native bỏ qua theo mặc định**. Ca native được bật và chạy riêng. Các ca kiểm thử nghiệp vụ dùng SQLite và hồ sơ tạm.

| Hạng mục | Kết quả |
|---|---|
| Hồ sơ và phiên | Playwright headless kiểm tra vùng lưu trữ riêng, đóng, timeout và crash. Qt kiểm tra trạng thái trên bảng. Fixture V4 kiểm tra hết hiệu lực và từ chối kết quả từ phiên cũ |
| Edge native, chạy riêng | Hai hồ sơ tạm dùng HTTP loopback. Cookie fixture tồn tại khi mở lại đúng hồ sơ và không xuất hiện ở hồ sơ kia. Đóng cửa sổ được phát hiện. Đóng tất cả dọn phiên do AccRe mở. Các lần chạy lại cuối đạt. Một số lần trước đó gặp lỗi mở lại hồ sơ native, nên độ ổn định còn phụ thuộc khởi chạy Edge trên Windows |
| Kết nối công khai | TLS tới `www.capcut.com:443` thành công. Edge mở cửa sổ tại địa chỉ trang giá với hồ sơ tạm. Đối chiếu tài khoản giữ trạng thái `UNCHECKED`. Lần chạy cuối đã đóng trình duyệt, dừng luồng quản lý và dọn hồ sơ tạm |
| Báo giá | Tách nguồn Assisted và Simulation, từ chối email sai, lưu đủ điều kiện và chu kỳ, kiểm tra giá USD có phần thập phân và giới hạn thanh toán VND. Ca Qt trên biểu mẫu Live cũng ghi và đọc lại báo giá USD thành công |
| Thanh toán | Giá ưu đãi, giá gia hạn, revision, email và hạn mức được kiểm tra trước khi giữ tiền. Lỗi từ xác nhận giá hoặc ngân sách không tạo mục chờ mới. Kiểm tra đồng thời, chống trùng, lỗi điều hướng, dừng khẩn cấp, biên nhận và lịch sử sau phục hồi |
| Gói và gia hạn | Kiểm tra lộ trình Web/App Store/Google Play giữ nguyên trạng thái khi chỉ mở trang. Ghi riêng yêu cầu hủy, xác minh tắt và ngày hết hạn. Khoản đã thanh toán chờ tắt gia hạn khóa lượt mới |
| Di trú từ V3 | Chạy trên bản sao của cả Live và Simulation. Schema 3 lên 4, so từng giá trị cột cũ trong sáu bảng và kiểm tra toàn vẹn, khóa ngoại. Snapshot cũ giữ schema 3. Test khôi phục kiểm tra từ chối làm mất lịch sử đối soát V4 |
| Bố cục V3 có cột Phiên Live | Smoke Qt ở 1366 × 768, DPI 100%, Light và Dark. Chiều cao viewport bảng 195 px và dư ít nhất 125 px ở ô số |
| Bản phát hành Windows | `dist\AccRe-CapCut-Manager-V4.exe` chạy `--smoke-test` và `--browser-smoke` từ thư mục tạm. Cả hai trả mã thoát 0 |
| Nghiệp vụ với tài khoản CapCut thật | Chưa xác minh đăng nhập, giá cá nhân, biên nhận thật, hủy thật hoặc kết quả gia hạn. Kiểm thử không phát sinh giao dịch tiền thật |

Sao lưu trước thay đổi được kiểm tra toàn vẹn tại `%LOCALAPPDATA%\AccRe\CapCutManager\backups`. Bộ sao lưu gồm `source-v3-before-v4-20261128-160013.zip`, `accre-v3-before-v4-20261128-160013.sqlite3` và `simulation-v3-before-v4-20261128-160013.sqlite3`. V3 đang chạy khi kiểm thử, nên hai tệp SQLite đang dùng vẫn ở schema 3. V4 tự sao lưu và nâng schema khi mở bằng thư mục dữ liệu đó.

## Kiểm thử V3 ngày 28/11/2026

Giữ bộ thử V2 và bổ sung các tình huống riêng của V3. Cơ sở dữ liệu kiểm thử và hồ sơ trình duyệt dùng thư mục tạm. Không phát sinh giao dịch thật.

Bộ unittest cuối chạy **46/46 đạt** trong **44,152 giây**. Các dòng NOT TESTED hoặc NOT VERIFIED bên dưới nằm ngoài kết luận đạt này.

| Tình huống | Kỳ vọng | Phạm vi kiểm tra V3 |
|---|---|---|
| Mở lần đầu và bảng trống | Mặc định Mô phỏng. Có bốn thao tác để bắt đầu | Qt trên Windows, trạng thái rỗng và bốn nút hiển thị |
| Bắt đầu thiếu tác vụ hoặc tài khoản | Nút khóa và giải thích lý do tương ứng | Thay lựa chọn tác vụ khi bảng trống. Kiểm tra nút và tooltip |
| Đổi chế độ khi đang chạy | Giữ chế độ hiện tại và dữ liệu riêng | Giữ worker đang chạy, thử chuyển từ Mô phỏng sang Tài khoản thật |
| Gói Pro cũ thiếu biên nhận | Không thể hiện thanh toán đã hoàn thành trong thanh quy trình | Fixture ALREADY_PRO giữ bước thanh toán chưa đối soát |
| Đăng xuất và chọn sai tài khoản | Dừng chỉ dẫn thanh toán, hướng về bước đăng nhập. Không ghi email tài khoản sai vào log | Biểu mẫu đối chiếu với phiên fixture, kiểm tra dữ liệu log và nút khóa |
| Mở, đóng, mở lại và đóng tất cả | Theo dõi đúng hồ sơ và trả trạng thái khi phiên kết thúc | Hai cửa sổ Edge thường với trang HTTP cục bộ. Playwright riêng cho timeout, mất/đóng cửa sổ và renderer crash cục bộ |
| Kết nối CapCut công khai | Có kết quả TLS riêng và mở cửa sổ tới trang giá | Kết nối TLS tới `www.capcut.com:443` thành công. Cửa sổ Edge thường theo đường dẫn trang giá được mở với hồ sơ tạm trên Windows |
| Live chưa cấu hình ngân sách | Khóa trước khi giữ tiền, kể cả giá mua 0 | Giới hạn ngày/phiên/giá tối đa bằng 0. Giao dịch chờ giữ nguyên |
| Giá hoặc điều khoản ưu đãi thay đổi | Báo giá đã xác nhận cũ bị từ chối trước khi giữ tiền | Thay giá gia hạn và giữ nguyên giá giới thiệu. Revision bắt được chênh lệch |
| Dừng khẩn cấp khi cửa sổ thanh toán đã mở | Khóa lượt mới, đóng phiên thuộc AccRe, giữ khoản chưa rõ để đối soát | Fixture checkout giữ 20 VND. Kiểm tra lệnh đóng cùng trạng thái UNKNOWN |
| Hai phiên app cùng thư mục | Phiên thứ hai bị khóa | Tiến trình thứ hai gọi đường khởi động thật với một khóa đã được giữ |
| Gián đoạn đột ngột giữa giao dịch | Khởi động lại giữ khoản, chuyển sang cần đối soát | Kiểm thử hồi quy dùng tiến trình con thoát bằng `os._exit`. NOT TESTED với reboot vật lý toàn máy |
| Bằng chứng hủy và lần gia hạn tiếp theo | Từ chối chứng cứ thiếu/nhạy cảm. Ngày gia hạn và hết hạn độc lập. Gia hạn bật lại khóa mua | Thử mã OTP, ghi bằng chứng hợp lệ, quan sát ON/UNKNOWN, đổi ngày và kiểm tra nhật ký |
| Khôi phục snapshot V2 | Nâng bản tạm, giữ bản gốc và khóa chống lùi lịch sử | Fixture snapshot schema 2 còn nguyên sau khôi phục. Bộ hồi quy kiểm tra Live làm lùi thanh toán |
| Giá cá nhân, tài khoản đã xác thực, giao dịch và hủy gói CapCut thật | Xác minh với tài khoản và nhà cung cấp được phép khi có môi trường thử | NOT VERIFIED. Public TLS và mở cửa sổ xác minh phần kết nối công khai. Cách kiểm chứng theo [Ma trận chức năng](FUNCTION_MATRIX.md) |

### Bố cục và hiệu năng V3

Chạy Qt trên Windows 11, màn hình vật lý 1920 × 1080 ở DPI 100%. Kiểm thử cửa sổ 1366 × 768 và tối đa hóa tại 1920 × 1080, mỗi cấu hình chạy cả Light và Dark. Bảng có viewport lần lượt 209 và 395 px logic. Ô số không bị cắt và còn ít nhất 125 px logic sau khi trừ độ rộng chuỗi đo được. Ảnh 1440 × 900 được chụp riêng cho bảng trống và bảng mô phỏng.

Benchmark chạy bằng event loop Qt với dữ liệu CSV cục bộ. Đo phần nhập gồm đọc, xem trước và commit. Tải bảng gồm dựng model và cập nhật view. Khoảng ngắt timer là phép đo khả năng phản hồi trong lần chạy này.

| Số dòng | Nhập và commit | Tải bảng | Lọc và cập nhật | Dòng khớp | Khoảng ngắt timer tối đa | Working set / tăng so với bảng rỗng |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 8 ms | 23 ms | 6,11 ms | 1 | 21,33 ms | 193,78 / 1,49 MiB |
| 1.000 | 33 ms | 43 ms | 8,42 ms | 10 | 18,11 ms | 196,86 / 3,93 MiB |
| 10.000 | 296 ms | 267 ms | 20,97 ms | 100 | 87,69 ms | 221,24 / 26,88 MiB |

Kiểm thử ban đầu phát hiện Edge có thể giữ tiến trình con sau khi cửa sổ biến mất. V3 gắn các tiến trình được tạo cho từng hồ sơ vào Windows Job Object. Luồng đóng ưu tiên gửi yêu cầu đóng cửa sổ và dọn cây tiến trình do AccRe sở hữu khi cần. Bộ thử cuối đóng và mở lại hai hồ sơ native, đồng thời kiểm tra timeout và crash bằng fixture Playwright. [Microsoft Learn về Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

### Bản đóng gói V3

Bản `AccRe-CapCut-Manager-V3.exe` cuối chạy `--smoke-test` và `--browser-smoke` từ một thư mục tạm. Cả hai trả mã thoát 0. Cửa sổ phát hành đã mở trên Windows. Cơ sở dữ liệu Live và Simulation đều ở schema 3, trả về `ok` khi kiểm tra SQLite và có bản snapshot riêng trước di trú.

### Ảnh chụp V3

[Bảng trống sáng](docs/AccRe-V3-Empty-Light.png) · [Bảng trống tối](docs/AccRe-V3-Empty-Dark.png) · [Dữ liệu mô phỏng sáng](docs/AccRe-V3-Simulation-Light.png) · [Dữ liệu mô phỏng tối](docs/AccRe-V3-Simulation-Dark.png)

## Lịch sử V2

Kiểm thử ngày 28/11/2026 trên Windows 11 với Python 3.12.16, Qt/PySide6 6.12.0, SQLite cục bộ và Microsoft Edge. Tài khoản và khoản thu trong bộ kiểm thử là dữ liệu giả lập. Các bài kiểm thử Playwright dùng trang HTTP loopback hoặc trang HTML cục bộ của fixture.

Bộ unittest cuối chạy **35/35 đạt** trong 40,225 giây. Ma trận layout, benchmark và smoke EXE chạy riêng.

| Test case | Expected result | Actual result | Kết quả | Nguyên nhân lỗi ban đầu | Cách khắc phục |
|---|---|---|---|---|---|
| Ô số V1, giao diện sáng và tối | Hiển thị đầy đủ giá trị lớn | Ở V1, editor bên trong chỉ rộng 1 px trong khi chuỗi cần 80 px | FAIL ở V1 | Vùng nội dung của Fluent SpinBox co lại trong style V1 | Thay bằng Qt QSpinBox. Kiểm tra lại vùng nhập và kích thước chữ bên dưới |
| DPI, ô số, resize và cửa sổ V2 | 100%, 125%, 150%; 1366 × 768 và 1920 × 1080; đọc đủ giá, bảng và log truy cập được | 24 cấu hình Qt nếu tính cả hai theme. Phần nhập rộng hơn chữ ít nhất 20 px logic. Viewport bảng thấp nhất 97 px logic ở 1366 × 768/150% tối đa hóa. Windowed và Maximized cũng chạy trên màn hình Windows gốc ở 100% | PASS | QSpinBox suy giảm chiều rộng trong V1 | Dùng Fusion, đặt kích thước tối thiểu theo font và giữ cuộn ngang/dọc |
| Checkbox, chọn tất cả, tìm, lọc, sắp xếp, resize/ẩn cột | Thao tác trên dòng theo bộ lọc và giữ cấu hình | Kiểm thử Qt thao tác theo bảng, tag, nút chọn hết, lọc, thứ tự và khôi phục cột | PASS | V1 xây bảng theo từng ô | Model/view, checkbox trong model, lưu QSettings |
| Drawer, menu chuột phải, thao tác hàng và biểu mẫu | Dùng lựa chọn, mở chi tiết tại cửa sổ chính, nhận lỗi có nghĩa | QTest mở menu thật và drawer, thêm/sửa/lưu trữ/khôi phục, chọn mức ngân sách và đối soát qua các dialog | PASS | V1 chia thao tác trên tám trang | Toolbar theo trạng thái và drawer dùng chung |
| Preview TXT/CSV/XLSX, trùng, thiếu dữ liệu, email sai và CSV lỗi | Nhận đúng dòng và lý do, chỉ nhập dòng hợp lệ | TXT/CSV/XLSX đọc và xuất thực; thử preview tùy chỉnh cột, dòng 2 hợp lệ, dòng 3 và 6 trùng, dòng 4 thiếu, dòng 5 email sai. CSV nháy sai bị nhận đúng dòng 3 | PASS | V1 chỉ báo số lượng; thử nghiệm đầu cho thấy Sniffer có thể thay đổi cách xử lý dấu nháy | Phân tách nhận diện delimiter, phân tích strict, xác minh lại lúc commit |
| Xuất dữ liệu và log | Tệp tạo được, nhãn/ghi chú còn đủ, dữ liệu nhạy cảm bị bỏ/che | Tạo TXT, CSV, XLSX và CSV log; thử export lựa chọn, sao chép log, kiểm tra preview bỏ cột mật khẩu và log che token. Xóa hiển thị giữ dữ liệu SQLite | PASS | Nguồn V1 ít metadata và chỉ lọc một số mẫu | Metadata ID và redaction ở điểm ghi/hiển thị/xuất |
| Một worker, nhiều worker, Pause/Resume, Stop và khẩn cấp | Worker hoạt động theo số lượng, hủy đúng mục chờ, khóa giao dịch mới | Một worker tạm dừng và tiếp tục; hai worker chạy đồng thời; Stop và đóng cửa sổ kết thúc đợt trong fixture. Dừng khẩn cấp lưu ở cả hai phạm vi | PASS | V1 chỉ giữ trạng thái worker trong RAM | Hàng đợi bền vững, trạng thái và cancellation token |
| Timeout, lỗi kiểm tra, retry và phục hồi worker | Hết thời gian có lý do, đọc thử lại hữu hạn, tác vụ đã chạy bị gián đoạn cần rà soát | Fixture timeout/cooperative checkpoint trả FAILED; lỗi SQLite tạm thời thành công lần hai; phục hồi đánh dấu RUNNING thành UNKNOWN và tiếp tục các mục chờ theo lệnh người dùng | PASS | V1 thiếu timeout, retry và lịch sử task | Worker kiểm tra deadline và TaskStore lưu transition |
| Browser cá nhân, timeout, đóng cửa sổ, crash và dọn runtime | Giữ trạng thái giữa các lần mở, các hồ sơ tách biệt và kết thúc được | Edge cục bộ giữ localStorage theo hồ sơ; trình duyệt đóng qua callback, timeout trang chậm, crash renderer tại fixture, khởi chạy lại thành công và dọn thread khi thoát | PASS | V1 chỉ khởi chạy Popen | Playwright persistent context và vòng đời do app theo dõi |
| Giá đổi, quá hạn hoặc vượt giới hạn | Chặn trước checkout | Revision và số tiền chốt có kiểm tra. Daily/session/mức giá/tổng lượt đạt các phép thử giới hạn đúng ngưỡng | PASS | V1 kiểm tra revision nhưng người dùng cần đổi trang xử lý | Giữ transaction, hiện thao tác bỏ mục chờ trong chi tiết |
| Thanh toán thành công, thất bại, trùng và hai worker ghi biên nhận | Giao dịch hợp lệ được ghi một lần, không chi lại nếu trùng | Mock PAID/FAILED và lỗi kết nối đã chạy. Hai luồng giữ tiền hoặc cùng đối soát chỉ một lần thành công. Trường hợp xác nhận thất bại yêu cầu thao tác mới | PASS | Race tiềm ẩn giữa UI, thanh toán và kết quả không chắc chắn | BEGIN IMMEDIATE, chỉ mục trạng thái hiện hành và xác nhận tách riêng |
| Browser checkout timeout hoặc app thoát giữa giao dịch | Giữ khoản dự kiến, khóa mua tiếp, phục hồi sang đối soát | Route checkout Live kiểm thử bằng fixture. Timeout giữ 20.000 VND trong ngân sách 30.000 VND và đánh dấu UNKNOWN. Tiến trình test thoát bằng os._exit, khởi động lại vẫn giữ reservation | PASS | V1 có đường báo FAILED khi chưa có chứng cứ giao dịch | Chuyển về UNKNOWN và chờ người dùng đối soát |
| Pro chưa kích hoạt, thiếu ngày hết hạn, hủy lỗi/chưa rõ và hoàn tất | Hàng mua giữ khóa cho đến khi hủy có chứng cứ. Hoàn tất cần giao dịch PAID, Pro, ngày và chứng cứ | Chạy các nhánh thiếu ngày, chưa xác minh Pro, hủy thất bại và chưa rõ. Cập nhật chứng cứ giải khóa; hoàn tất thiếu biên nhận bị từ chối | PASS | Nhánh ALREADY_PRO của V1 cho phép hoàn tất khi chưa có thanh toán | Kiểm tra trước transition và duy trì theo dõi riêng cho gói cũ |
| Di trú V1, chế độ độc lập, sao lưu, kiểm tra và khôi phục | Giữ ID/giao dịch/hồ sơ, đặt giới hạn riêng, khôi phục an toàn | Fixture schema V1 giữ ID, ghi chú và giao dịch chờ. Trigger chặn dữ liệu sai mode. Simulation restore được, Live từ chối bản sai mode hoặc làm lùi hồ sơ tài chính. Ứng dụng V2 mở hai DB thật với schema 2 | PASS | V1 lưu chung dữ liệu và không có schema version | Sao lưu SQLite trước di trú, đặt marker và tách tệp |
| Windows source và EXE | Workspace khởi động; driver mở fixture ở ngoài thư mục dự án | Source chạy với `--smoke-test` và `--browser-smoke`. EXE chạy hai lệnh từ thư mục tạm, mã thoát 0. Cửa sổ V2 đã được mở trên Windows | PASS | V1 chưa đóng gói Playwright runtime | PyInstaller gom Playwright driver và dùng Edge/Chrome cài sẵn |
| Tài khoản CapCut có xác thực, thu tiền và tắt gia hạn trên nền tảng | Kiểm chứng thực tế nếu có quyền và giao dịch được cho phép | Kiểm thử xác nhận hành vi nội bộ, route và dữ liệu giả lập. Chạy Live thực cần người dùng đăng nhập, kiểm tra giá và thực hiện trên nền tảng | NOT TESTED | Phạm vi kiểm thử dùng môi trường cục bộ | Thử nghiệm có phê duyệt hoặc sandbox chính thức trong giai đoạn tích hợp |
| Windows DPI hệ thống 125% / 150% trên từng màn hình vật lý | Kiểm chứng ở cấu hình DPI của Windows | Ma trận DPI dùng `QT_SCALE_FACTOR` và màn hình ảo Qt. Màn hình gốc chạy Windows 1920 × 1080 ở 100% | NOT TESTED trên màn hình vật lý | Môi trường kiểm thử có một màn hình vật lý | Xác nhận DPI per-monitor trong vòng thử nghiệm trên máy người dùng |

## Hiệu năng

Đo bằng `tests/qa_workspace.py` trong tiến trình Windows riêng cho từng bộ dữ liệu local. Thời gian nhập tính từ đọc CSV qua preview đến commit. Thời gian dựng bảng gồm tải dữ liệu nền, tạo model và cập nhật view. Lọc gồm nhập chuỗi tag và cập nhật view. Khoảng ngắt tối đa dùng timer Qt trong quá trình đo. Working set là bộ nhớ vật lý của tiến trình, kèm mức tăng so với bảng rỗng.

| Tài khoản | Nhập và commit | Tải và dựng bảng | Lọc | Kết quả lọc | Khoảng ngắt UI tối đa | Working set / mức tăng | Kết quả |
|---:|---:|---:|---:|---:|---:|---:|---|
| 100 | 9 ms | 45 ms | 6,37 ms | 1 | 21,47 ms | 189,27 / 0,91 MiB | PASS |
| 1.000 | 41 ms | 49 ms | 13,95 ms | 10 | 21,59 ms | 191,97 / 3,08 MiB | PASS |
| 10.000 | 218 ms | 260 ms | 31,67 ms | 100 | 49,97 ms | 214,28 / 24,45 MiB | PASS |

Trước tối ưu, sắp xếp mặc định làm độ trễ timer đạt 481,55 ms khi dựng bảng 10.000 dòng. V2 hiện nạp đúng thứ tự SQLite và chỉ kích hoạt sắp xếp khi người dùng chọn cột. Các số ở bảng là một lượt đo sau sửa trên máy hiện tại.

## Tài liệu liên quan

[Audit](AUDIT_REPORT.md) · [Hướng dẫn](README.md) · [Workspace sáng](docs/AccRe-V2-Light.png) · [Workspace tối và drawer](docs/AccRe-V2-Dark.png)
