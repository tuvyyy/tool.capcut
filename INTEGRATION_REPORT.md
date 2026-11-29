# AccRe V4 · Kiểm chứng tích hợp

## Onboarding và kiểm tra nền sau baseline 5c48087

Đã tái hiện riêng hai lỗi. Hồ sơ có phiên hợp lệ bị lớp SSR tạm thời chặn click avatar. Hồ sơ còn lại điều hướng từ trang riêng về trang công khai HTTP 200 và chưa được xác thực. Bộ đọc chọn avatar đã hydrate, giới hạn thời gian chờ xác thực, trả NEEDS_LOGIN cho redirect công khai và giữ UNKNOWN khi chỉ thiếu DOM mà chưa có bằng chứng đăng xuất.

AccRe có thao tác **Thiết lập phiên đăng nhập** trong chi tiết tài khoản. Chủ tài khoản đăng nhập vào hồ sơ riêng, provider tự đọc danh tính, chờ đóng context lưu phiên rồi xác minh lại bằng headless cùng executable và profile. Tác vụ nền thông thường không mở cửa sổ. Khóa profile vẫn áp dụng xuyên tiến trình.

Schema v11 thêm trạng thái phiên, browser đã dùng, thời điểm kiểm tra và giai đoạn/timing/nguyên nhân lỗi của task. Worker phát cập nhật theo từng hồ sơ. Quan sát đã kiểm chứng trước deadline được giữ khi cleanup kéo dài, nhưng lỗi đóng context và yêu cầu dừng vẫn không được coi là thành công. Kết quả cũ được bảo toàn với STALE khi lượt mới thất bại.

Nghiệm thu MainWindow → TaskManager → provider → SQLite → bảng bằng hai profile thật, hai worker, timeout đọc 25 giây và bản sao SQLite. Hồ sơ #1 SESSION_VALID, Free/PARTIAL, UID khớp liên kết, tự lưu và hiển thị sau 27,883 giây gồm 4,217 giây cleanup. Hồ sơ #2 NOT_AUTHENTICATED/NEEDS_LOGIN tại SESSION_CHECKED, tổng 27,040 giây gồm 18,859 giây cleanup. Cửa sổ thiết lập chưa ghi nhận đăng nhập thành công của chủ hồ sơ #2. Chưa có hai phiên Live hợp lệ độc lập để xác nhận kiểm tra nhiều tài khoản đã đăng nhập.

Người dùng đã gỡ Dừng khẩn cấp trước lượt này. Giá trị false được giữ nguyên, cùng khóa checkout RESTRICTED của hồ sơ #1. Không chạy checkout, mua gói, thanh toán hoặc hủy subscription. [Chi tiết kiểm chứng](docs/background-account-checker.md).

Sau phát hành, đã kích hoạt nút Bắt đầu bằng MainWindow từ source đã build trên SQLite chính. Hồ sơ #1 tự lưu Free/PARTIAL và cập nhật bảng trong 20.616 ms. Hồ sơ #2 kết thúc NEEDS_LOGIN tại SESSION_CHECKED trong 10.440 ms. Schema chính của Live/Simulation lên v11, mọi bản ghi cũ được đối chiếu giữ nguyên. JSON đã che tại `data/onboarding-production-result.json`. Smoke test và browser smoke của EXE chính thức đều PASS. Phiên Live thứ hai sau đăng nhập và giá tài khoản trong lượt cuối vẫn chưa được kiểm chứng.

## Ổn định tích hợp sau baseline 01f8cff

Đã lưu hạn chế checkout từ trace cũ cho hồ sơ có UID đã liên kết. Checkout của hồ sơ đó bị chặn trước khi tạo context, trong khi quyền đọc tài khoản được kiểm tra độc lập. Lượt checkout cũ có bằng chứng thông báo hạn chế của CapCut. HTTP 403/429, CAPTCHA/MFA và hết hạn phiên chưa được xác nhận trong trace đó.

Background Engine có khóa profile chung giữa các tiến trình, cleanup theo vòng đời context và lưu mã lỗi. Kết quả đọc hợp lệ trước đó được bảo toàn và đánh dấu STALE sau lỗi, kèm thời điểm và nguyên nhân. UI khẩn cấp có thao tác gỡ rõ ràng do người dùng thực hiện, tách lý do khóa với ngân sách.

Đã kiểm tra hai hồ sơ hiện có. Một hồ sơ Free có phiên hợp lệ, hồ sơ còn lại chưa xác nhận được phiên Pro và chuyển về trang công khai. Đọc dữ liệu thuê bao trả phí vẫn NOT_RUN. Luồng MainWindow qua worker đến SQLite và bảng đã được kiểm chứng với nguồn Live trên bản sao database, trả SUCCESS với dữ liệu một phần. Database chính giữ Dừng khẩn cấp.

[Phân loại bằng chứng, kiểm chứng vòng đời và kết quả Live](docs/background-account-checker.md)

## Subscription và checkout Live sau baseline f19f57e

Đã đọc Free Current plan và UID khớp liên kết bằng Edge headless trên một tài khoản thật. Subscription Inspector hiện phân biệt NONE_ACTIVE/PASS trong phạm vi CapCut Web với UNKNOWN/PARTIAL khi thiếu nguồn đọc. Ngày hiệu lực và gia hạn của gói trả phí chưa được thử do tài khoản đang Free.

Đã thử mở checkout bằng Upgrade của card Pro. CapCut trả thông báo hạn chế do hoạt động bất thường trên tài khoản, nên chưa đọc được báo giá cuối. Nguồn giá hiện tại là MODAL_DISPLAY. Guard kiểm soát truy cập và tác vụ CHECK_CHECKOUT một tài khoản đã được bổ sung, cùng việc lưu trạng thái riêng vào schema v9.

Nguồn CapCut thật đã chạy qua worker và tự lưu kết quả trong bản sao SQLite. Database chính đang bật Dừng khẩn cấp nên worker chính chưa chạy. Cờ bảo vệ được giữ nguyên. Migration được kiểm tra trên bản sao Live và Simulation, bảo toàn cột gốc. Cancellation và Payment Live chưa có lượt chạy do thiếu subscription trả phí, hành động hủy được phê duyệt và giao dịch/nguồn biên nhận phù hợp.

[Kết quả từng bước, source đã tham khảo và phạm vi kiểm chứng](docs/background-account-checker.md)

## Triển khai tiếp ngày 29/11/2026

Baseline `4b35cec` đã có Background Account Checker, CapCutLiveProvider, worker, schema v7 và export do Antigravity tích hợp. Theo bàn giao, Antigravity đã chạy Live end-to-end một tài khoản, 69 ca kiểm thử với một ca skip và hai smoke test EXE.

Đợt này đã chạy lại provider headless trên một hồ sơ CapCut thật. Đọc được Free, email bị che, UID khớp liên kết sẵn có và giá Upgrade Modal. Kết quả `PARTIAL`, phạm vi `MODAL_DISPLAY`. Ngày bắt đầu, hết hạn, gia hạn tiếp theo, nền tảng mua, trạng thái hủy và tự gia hạn đều chưa đọc được từ trang này. Lượt đọc kỹ thuật đã thực hiện thành công. Giới hạn điều khoản cần được đối chiếu riêng với phạm vi sử dụng thực tế.

Đã sửa suy diễn giá gia hạn và ưu đãi, giữ riêng Standard/Pro/Ultra/Teams, chặn sai hoặc thiếu UID khi hồ sơ đã liên kết. MASKED_EMAIL giữ mức quan sát. UID mới chỉ được liên kết từ email đầy đủ khớp chính xác. Lượt đọc thất bại ẩn quan sát cũ khỏi kết quả hiện tại và giữ lịch sử trong SQLite.

Schema v8 bổ sung thông tin subscription, giá mua, mức đầy đủ và các liên kết checkout/biên nhận. Inspector chỉ đọc cặp nhãn/giá trị hiển thị trong vùng chi tiết subscription hiện tại. Bộ chọn `.subscriptionModal-wrapper .subscription-details` chưa được xác nhận có mặt trong trang Live đã thử. Các trường này mới được kiểm chứng bằng DOM fixture và giữ UNKNOWN khi thiếu nguồn. Luồng đọc hiện tại tự lưu các quan sát hợp lệ và hiển thị trong chi tiết, export.

CheckoutEngine và SubscriptionEngine tái sử dụng ngân sách, trạng thái và giao dịch SQLite. StripeTestProvider đọc Checkout Session và hóa đơn qua Stripe API, dùng tham chiếu ổn định khi yêu cầu tắt gia hạn rồi yêu cầu bước đọc xác minh riêng. UI mô phỏng có thao tác đọc checkout Stripe test trong chi tiết giao dịch chờ. Đối soát và xác minh gói gọi provider khi giao dịch đã gắn với Stripe test.

Chưa có khóa merchant test, Checkout Session hoặc subscription Stripe sandbox được cấp cho đợt này. Các ca thanh toán và hủy mới chạy với fixture theo hợp đồng Stripe, chưa chạy trên máy chủ Stripe sandbox. Thanh toán hoặc hủy subscription CapCut thật vẫn cần nguồn tích hợp tương ứng với nền tảng mua và phê duyệt hành động của chủ tài khoản.

[Hướng dẫn, nguồn tham khảo và giới hạn kiểm chứng](docs/background-account-checker.md) · [Kiểm thử](TEST_REPORT.md)

## Tính khả thi của CapCut Live · 28/11/2026

Đánh giá lịch sử trước tích hợp Antigravity. Ở thời điểm đánh giá này mới đọc trang giá công khai và tài liệu chính thức. Kết quả triển khai mới được ghi ở mục ngày 29/11/2026 phía trên. Các giới hạn kỹ thuật và điều kiện PoC bên dưới thuộc lần đánh giá cũ.

### Các kênh tích hợp đã đối chiếu

| Kênh | Phạm vi xác minh được |
|---|---|
| Trang giá công khai | Đọc được tên gói, mức giá niêm yết, tiền tệ và chu kỳ. Bản trang công khai trả về lúc kiểm tra hiển thị Pro 149,99 PLN/tháng. Trang này chưa cung cấp bằng chứng về giá hoặc quyền hưởng ưu đãi của một tài khoản cụ thể. [CapCut Pricing](https://www.capcut.com/pricing) |
| CapCut Web sau đăng nhập | CapCut hướng dẫn dùng **Upgrade** để xem các lựa chọn gói và trang đặt hàng để xem giá cuối. Ưu đãi và giá có thể khác theo tài khoản, khu vực và nền tảng. Mục đăng ký hoặc thanh toán trên Web/PC được mô tả là nơi xem gói hiện tại, ngày gia hạn và lịch sử thanh toán. Đây là phạm vi giao diện dành cho chủ tài khoản. Tài liệu đã đối chiếu chưa mô tả quyền hay giao diện lập trình cho AccRe đọc các trường đó. [Xem giá gói Pro](https://www.capcut.com/help/how-much-does-capcut-pro-cost) · [Giá theo tài khoản](https://www.capcut.com/help/price-differente) · [Thông tin thuê bao](https://www.capcut.com/help/capcut-already-subscribed-message) |
| Tích hợp CapCut chính thức trong ChatGPT và TikTok Login Kit | CapCut công bố các thao tác sáng tạo như chỉnh sửa video, tạo phụ đề và tìm mẫu. TikTok công bố quyền đọc dữ liệu hồ sơ TikTok. Tài liệu của hai kênh chưa công bố quyền đọc báo giá hoặc thuê bao CapCut theo tài khoản. [CapCut trong ChatGPT](https://www.capcut.com/mcp/chatgpt) · [Phạm vi quyền TikTok](https://developers.tiktok.com/docs/en/scopes-overview) |
| Chương trình đối tác CapCut | Affiliate trả hoa hồng giới thiệu thuê bao đủ điều kiện và theo dõi chuyển đổi qua Impact. Creative Partner tập trung vào sáng tạo nội dung. Phạm vi công khai của các chương trình đã đối chiếu chưa mô tả quyền truy cập giá hoặc thuê bao của từng tài khoản. [Trang đối tác](https://www.capcut.com/partners) · [Affiliate](https://www.capcut.com/partners/affiliate-program) · [Creative Partner](https://www.capcut.com/newsroom/capcut-creative-partner-program) |
| Apple App Store và Google Play | API thuê bao phục vụ nhà phát hành có quyền với ứng dụng và giao dịch tương ứng. Apple yêu cầu khóa API của App Store Connect. Google yêu cầu quyền Play Console và dùng tên gói cùng token của lượt mua để tra cứu thuê bao. Chưa xác minh AccRe có quyền với ứng dụng CapCut hoặc quyền đọc ưu đãi dành cho người dùng trước khi mua. [Apple App Store Server API](https://developer.apple.com/documentation/appstoreserverapi) · [Cấp khóa API của Apple](https://developer.apple.com/documentation/appstoreserverapi/creating-api-keys-to-authorize-api-requests) · [Quyền Google Play Developer API](https://developers.google.com/android-publisher/getting_started) · [Tra cứu thuê bao Google Play](https://developers.google.com/android-publisher/api-ref/rest/v3/purchases.subscriptionsv2/get) |

### Các trường dữ liệu theo tài khoản

| Trường | Tài liệu nhà cung cấp và kết quả kiểm tra |
|---|---|
| Danh tính, Free/Pro và tên gói đang dùng | CapCut mô tả nơi xem gói hiện tại trong tài khoản đã đăng nhập. Chưa đọc được danh tính hay trạng thái gói của tài khoản thử. [Thông tin thuê bao](https://www.capcut.com/help/capcut-already-subscribed-message) |
| Có ưu đãi, giá ưu đãi và giá mua | CapCut mô tả ưu đãi theo tài khoản và xác định giá cuối ở trang đặt hàng. Chưa đọc được mức giá hoặc xác nhận một tài khoản có hay không có ưu đãi. Một màn hình thiếu ưu đãi chưa đủ chứng cứ để ghi `ABSENT`. [Giá theo tài khoản](https://www.capcut.com/help/price-differente) |
| Giá gốc, giá gia hạn, chu kỳ và tiền tệ | Đã thấy chu kỳ và tiền tệ của giá niêm yết công khai. CapCut mô tả chu kỳ tháng/năm và khả năng giá gia hạn đổi sau kỳ khuyến mãi. Chưa xác minh giá gốc, số tiền gia hạn, chu kỳ hay tiền tệ của báo giá cá nhân. Chỉ điền giá gốc hoặc giá gia hạn khi nguồn xác nhận rõ vai trò của mức giá đó. [Chu kỳ gói Pro](https://www.capcut.com/help/how-much-does-capcut-pro-cost) · [Giá khi gia hạn](https://www.capcut.com/help/resubscribe-price) |
| Trạng thái và ngày gia hạn | CapCut mô tả ngày gia hạn tại mục thanh toán và việc quản lý gia hạn theo nơi mua. Chưa xác minh trạng thái bật/tắt hoặc ngày gia hạn của tài khoản thử. Gói Pro có thể tiếp tục hoạt động đến hết kỳ sau khi đã hủy gia hạn. [Thông tin thuê bao](https://www.capcut.com/help/capcut-already-subscribed-message) · [Điều khoản dịch vụ CapCut, mục 7](https://www.capcut.com/clause/terms-of-service?lang=vi-vn) |
| Thời điểm kiểm tra | AccRe có thể gắn thời điểm hệ thống nhận được kết quả Live hợp lệ. Chưa có thời điểm nào cho lượt đọc tài khoản CapCut thật. Thời hạn hiệu lực của báo giá cần bằng chứng từ nhà cung cấp. |

### Giới hạn quyền và trở ngại kỹ thuật

- **Điều khoản dịch vụ.** Mục 6.i của Điều khoản CapCut bản tiếng Việt cấm dùng tập lệnh tự động hoặc công nghệ khác để thu thập thông tin từ dịch vụ hoặc tương tác với dịch vụ. Điều khoản bản tiếng Anh có quy định tương ứng. Sự đồng ý của chủ tài khoản cho phép dùng tài khoản thử trong phạm vi họ được cấp. Quyền tự động hóa luồng Upgrade hoặc Billing cần được CapCut cấp riêng cho phương thức, khu vực và mục đích thử nghiệm. [Điều khoản bản tiếng Việt](https://www.capcut.com/clause/terms-of-service?lang=vi-vn) · [Điều khoản bản tiếng Anh](https://www.capcut.com/clause/terms-of-service)
- **Kỹ thuật.** Chưa có tài liệu hoặc quyền thử xác định cơ chế xác thực dành cho ứng dụng, nguồn trả dữ liệu theo tài khoản và trường nhận dạng để đối chiếu. Phiên hợp lệ phục vụ thao tác thông thường của chủ tài khoản. AccRe chỉ có thể tái sử dụng phiên tự động khi CapCut cho phép cơ chế đó và nguồn được cấp quyền xác nhận đang trả dữ liệu của đúng tài khoản thử. Mã nguồn hiện khởi tạo `TaskManager` thiếu adapter Live nên tác vụ trả `PROVIDER_UNAVAILABLE`. Playwright trong kiểm thử chạy trên localhost. [Khởi tạo tác vụ](app/ui/window.py) · [Xử lý tác vụ](app/core/task_manager.py) · [Kiểm thử hàng đợi](tests/test_inspection_batch.py)
- **Hợp đồng dữ liệu.** `InspectionProvider` hiện yêu cầu Free/Pro và kết luận ưu đãi tường minh. Với `FOUND`, nó còn yêu cầu đủ giá gốc, giá ưu đãi, giá gia hạn, tiền tệ và chu kỳ. Nếu một nguồn được cấp quyền chỉ trả một phần, lần đọc đó chưa đáp ứng hợp đồng hiện tại. PoC cần ghi rõ trường nào nguồn hỗ trợ và trường nào còn thiếu trước khi quyết định tích hợp hàng đợi. [Hợp đồng đọc tài khoản](app/providers/inspection_provider.py)

### Đường chạy hiện tại và khả năng cắm provider

| Điểm kiểm tra | Hành vi xác nhận từ mã nguồn |
|---|---|
| **Bắt đầu** | `MainWindow.start_tasks` gom tài khoản Live đang hoạt động. `MainWindow` tạo `TaskManager()` với `inspector=None`. `TaskManager.start` chặn `CHECK_OFFER` Live mới trước khi tạo hàng đợi. Tác vụ Live cũ đi qua nhánh khôi phục hoặc gọi trực tiếp vẫn gặp chặn trong `perform`. Đây là nguyên nhân chính xác của `PROVIDER_UNAVAILABLE`. [Cửa sổ ứng dụng](app/ui/window.py) · [Task Manager](app/core/task_manager.py) |
| Phiên và nguồn đọc | Địa chỉ CapCut được chuyển tới trình duyệt Windows theo hồ sơ riêng. Đường Playwright hiện dùng địa chỉ cục bộ hoặc `data:`. `Workspace.audit_account` kiểm tra dữ liệu cục bộ. Provider duy nhất đang được truyền vào Task Manager nằm trong bài kiểm thử localhost. [Browser Manager](app/services/browser.py) · [Trình duyệt Windows](app/services/native_browser.py) · [Workspace](app/services/workspace.py) · [Kiểm thử hàng đợi](tests/test_inspection_batch.py) |
| Điểm cắm và lưu | Worker có thể nhận provider ở hàm khởi tạo, gọi `inspect(account, token)`, kiểm tra email và hợp đồng dữ liệu. `TaskStore.finished` đối chiếu lại tài khoản, rồi lưu quan sát và trạng thái tác vụ trong cùng giao dịch SQLite. Worker có thể ghi `VERIFICATION_REQUIRED` khi provider báo cần xác thực. Thiếu dữ liệu và lỗi kết nối hiện có thể cùng được ghi `FAILED` với chi tiết khác nhau. [Hợp đồng provider](app/providers/inspection_provider.py) · [Task Manager](app/core/task_manager.py) · [Lưu kết quả](app/services/tasks.py) |
| Bảng và xuất kết quả | Bảng có thể hiển thị một số trường từ bản ghi kiểm tra mới nhất. Hợp đồng và bản ghi kiểm tra chưa có trường trạng thái đăng nhập hoặc ngày hết hạn đọc từ nguồn. Ngày hết hạn trên bảng lấy từ hồ sơ tài khoản. Nút Xuất hiện chỉ truyền các bản ghi `Account` cho bộ xuất, nên chưa xuất các quan sát `InspectionRecord`. Đây là các điểm cần đối chiếu với dữ liệu thực sau PoC, trước khi nghiệm thu toàn bộ luồng hàng loạt. [Bản ghi kiểm tra](app/models/__init__.py) · [Bảng kết quả](app/ui/account_table.py) · [Xuất dữ liệu](app/ui/accounts.py) |

### Điều kiện để chạy PoC một tài khoản

1. Có tài liệu API với quyền đọc giá theo tài khoản hoặc xác nhận của CapCut cho phép phương thức tự động hóa cụ thể. Phạm vi cần bao gồm tài khoản thử, khu vực, nền tảng mua, nguồn dữ liệu được phép đọc và hạn mức. Nếu phương thức dùng phiên trình duyệt, quyền cần bao gồm cách tái sử dụng phiên và việc chạy headless nếu áp dụng.
2. Dùng một tài khoản được phép thử và cơ chế xác thực do nhà cung cấp hỗ trợ. Đối chiếu danh tính từ nguồn được cấp quyền. Nếu xuất hiện CAPTCHA, MFA hoặc phiên hết hạn thì kết thúc lượt thử và ghi cần xác minh.
3. Thực hiện một lượt đọc và đối chiếu báo giá với bằng chứng chính thức của cùng tài khoản, gói, khu vực, nền tảng và thời điểm. Ghi riêng ưu đãi được xác nhận, không có ưu đãi được xác nhận, thiếu dữ liệu và lỗi đọc. PoC chỉ đọc và chỉ chuyển sang hàng đợi sau khi chứng minh được giá thực theo tài khoản.

Đợt đánh giá này chỉ cập nhật báo cáo. Chưa đạt tiêu chí tích hợp CapCut Live.

## Audit trước khi chuyển sang kiểm tra hàng loạt

| Thành phần | Hành vi trước thay đổi |
|---|---|
| `Browser.navigate`, `BrowserProcess` | Headless Playwright dùng địa chỉ cục bộ hoặc `data:`. Địa chỉ CapCut dùng cửa sổ trình duyệt theo hồ sơ. Mở cửa sổ không đọc gói, phiên hoặc giá |
| `Workspace.audit_account`, nhập tài khoản | Xử lý dữ liệu SQLite và đánh dấu thời gian kiểm tra cục bộ. Không gọi CapCut |
| `TaskManager`, `TaskStore` | Hàng đợi, phân luồng, điều khiển, timeout hợp tác, retry SQLite và phục hồi đã có. `CHECK_OFFER` Live trước đây chỉ trả hướng dẫn thao tác. `MockOfferProvider` chỉ cấp giá cho Mô phỏng |
| `PricePanel`, `offer_recognition`, `price_parser` | OCR Windows và phân tích ảnh có hoạt động. Nguồn ảnh và xác nhận đều đến từ người dùng. Không đọc trực tiếp phiên CapCut |
| SQLite và bảng chính | Các cột ưu đãi trước đây phản ánh báo giá nhập, mô phỏng hoặc dữ liệu cũ. Không có kết quả đọc tự động từ một phiên CapCut đã xác thực |
| Tài liệu tích hợp công khai | CapCut mô tả giá theo tài khoản trong Upgrade. Tích hợp công khai tìm được dành cho tạo hoặc chỉnh sửa nội dung. Điều khoản dịch vụ giới hạn việc dùng script để thu thập hoặc tương tác |

[Giá theo tài khoản](https://www.capcut.com/help/price-differente) · [CapCut trong ChatGPT](https://www.capcut.com/mcp/chatgpt) · [Điều khoản CapCut](https://www.capcut.com/clause/terms-of-service)

## Phạm vi mã nguồn sau thay đổi

- Live lấy toàn bộ tài khoản đang hoạt động khi bấm **Bắt đầu**. Đường chọn ảnh, OCR, nhập giá và chuyển từng tài khoản sang cửa sổ trình duyệt đã được lấy khỏi luồng kiểm tra.
- `TaskManager` gọi hợp đồng `InspectionProvider` theo từng tài khoản. Một kết quả hợp lệ được lưu cùng trạng thái tác vụ trong một giao dịch SQLite. Schema 6 bổ sung `account_inspections`. Bảng giao diện dùng kết quả này cho Free/Pro, giá, ưu đãi và thời điểm đọc. Báo giá và trạng thái giao dịch cũ vẫn được giữ riêng.
- Kết quả xác nhận không có ưu đãi, lỗi đọc, cần xác minh phiên và thiếu tích hợp có trạng thái riêng. Khi nguồn yêu cầu xác minh, worker chuyển sang tài khoản tiếp theo. Lỗi tạm thời được thử lại tối đa một lần trong cùng thời hạn. Deadline và dừng được provider kiểm tra qua cancellation token.
- Chỉ adapter kiểm thử có hiện thực Playwright cho trang localhost. Adapter đó chứng minh tái sử dụng hồ sơ tạm và đọc dữ liệu theo hợp đồng của fixture. Luồng Live chưa có bộ điều hướng, selector, endpoint hoặc chứng cứ nhận dạng hợp lệ do CapCut cấp cho tác vụ này. Không có lần đọc nào dùng tài khoản CapCut thật, vì chưa có nguồn tích hợp được phép và tài khoản thử cho nguồn đó.

## Lịch sử V4.3 · Đọc bảng giá trên màn hình chính

Nút **Đọc bảng giá** mở panel tại chỗ. Bộ đọc dùng Windows OCR rồi phân tích tên gói, chu kỳ, tiền tệ và vai trò của từng giá. Panel nhận tệp, ảnh từ clipboard hoặc vùng màn hình do người dùng kéo chọn. Kết quả xem trước ở trong bộ nhớ và không cập nhật hồ sơ. Với **Chọn vùng**, chỉ phần đã chọn đi vào OCR.

Panel giữ riêng bước **Gắn vào tài khoản**. AccRe yêu cầu chọn đúng tài khoản Live, xác minh email trong phiên CapCut của tài khoản đó và xác nhận đã xem kết quả tại Upgrade trước khi lưu ưu đãi riêng. Thanh toán và kiểm soát gia hạn tiếp tục dùng các điều kiện hiện có. Nút xem trước hoạt động ngay cả khi ngân sách bằng 0.

Trong bảng và nhật ký, tác vụ kiểm tra dữ liệu hiển thị **Đã kiểm tra SQLite**. Các trạng thái ưu đãi kèm hướng dẫn đối chiếu email hoặc gắn kết quả bằng tiếng Việt. Mã kỹ thuật được giữ trong dữ liệu nội bộ để dùng trong kiểm tra điều kiện.

## Kiểm tra phiên đang chạy và luồng đọc ảnh V4.2

Đầu phiên kiểm tra ngày 28/11/2026, cửa sổ AccRe chạy từ `C:\toolcapcut\dist\AccRe-CapCut-Manager-V4.1.exe`, PID 16404, mở lúc 18:11:05 giờ Việt Nam. Thời điểm ghi EXE và tệp kết quả build PyInstaller là 16:53:31. Các tệp nguồn ứng dụng sửa gần nhất trước đợt này là `app/ui/offers.py`, `app/ui/workflow.py` và `app/ui/account_table.py`, lúc 16:50:30. SHA-256 của V4.1 trùng bản bàn giao `052C88AFACE1BCC833B759DBCC4DC4F28D87F9B3A49484D9BAEA9EB9E4D2260F`.

SQLite Live được đọc ở chế độ chỉ đọc. Tài khoản có dòng `IDENTITY_UNVERIFIED` trong nhật ký cũng có dòng kiểm tra cục bộ và dòng mở cửa sổ. Tại thời điểm kiểm tra, trạng thái mới nhất của lượt đó là `NEEDS_MANUAL_REVIEW` và chưa có `offer_checked_at`. V4.1 có hàm chuẩn hóa giá người dùng gõ, cùng provider lưu quan sát thủ công. Mã nguồn V4.1 chưa có OCR, bộ phân tích giá từ ảnh hay nút **Đọc bảng giá**.

### Đường gọi Tiếp tục xử lý

| Bước | Đường gọi | Kết quả xác nhận |
|---|---|---|
| Chọn bước | `WorkflowPanel → MainWindow.continue_work`, dùng `next_step` từ dòng đang chọn, trạng thái cửa sổ, điều kiện ưu đãi và hàng đợi | Chọn hành động kế tiếp. Từng nhánh còn kiểm tra nút có đang bật |
| Kiểm tra dữ liệu | Nút **Kiểm tra dữ liệu → TaskManager.perform(CHECK_ACCOUNT) → Workspace.audit_account** | Kiểm tra email, ngày và dữ liệu SQLite, rồi cập nhật `checked_at`. Nhật ký ghi “Đã kiểm tra dữ liệu cục bộ.” |
| Mở hồ sơ | **Kiểm tra giá → start_offer_check → open_offer_browser → Browser.navigate** hoặc `Browser.focus` nếu cửa sổ đã mở | Ghi `IDENTITY_UNVERIFIED` khi chưa có đối chiếu. Browser báo có cửa sổ hoạt động. `offer_checked_at` giữ nguyên |
| Đối chiếu danh tính | `continue_work → confirm_identity → Browser.attest_identity` | Người dùng đọc email đầy đủ trên CapCut. AccRe so khớp email với hồ sơ đang mở và hướng dẫn sửa khi sai, bị che hoặc đã đăng xuất |
| Xem Upgrade | `continue_work → open_offer_upgrade` | Đưa hồ sơ lên trước. Người dùng bấm Upgrade và chọn gói trong CapCut |
| Đọc ảnh | `continue_work → edit_account_offer → Đọc bảng giá → recognize_prices → Windows OCR → parse_prices` | Đọc ảnh do người dùng chọn, gợi ý giá theo nhãn rõ và cho chọn từ các số đã trích. Áp dụng vào bản nháp biểu mẫu |
| Lưu ưu đãi | `edit_account_offer → AssistedOfferProvider → Workspace.refresh_offer` | Người dùng xác nhận quan sát Upgrade. AccRe kiểm tra lại phiên và mới ghi trạng thái, giá và thời điểm kiểm tra vào SQLite |
| Các nhánh nghiệp vụ khác | `continue_work` chuyển tới nhập tài khoản, sửa, chi tiết, thanh toán, đối soát hoặc xác minh gói theo `next_step` | Thanh toán tiếp tục chịu điều kiện phiên, báo giá, ngân sách và kiểm tra hàng đợi hiện có |

OCR V4.2 chạy cục bộ qua ngôn ngữ nhận dạng đã cài trong Windows. AccRe chỉ đọc ảnh người dùng chọn. Ảnh và văn bản OCR thô không được lưu vào SQLite. Khi ảnh chỉ có hai mức thuộc các gói khác nhau hoặc thiếu nhãn gia hạn, ô tương ứng giữ trống cho tới khi người dùng chọn hoặc có ảnh rõ hơn. Khi ảnh có đủ nhãn, giá ưu đãi và giá gia hạn được điền từ kết quả chọn, không cần gõ số lại. [Windows OCR](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine?view=winrt-19041)

## Phạm vi nhà cung cấp đã đối chiếu

- CapCut hướng dẫn đăng nhập CapCut Online, bấm Upgrade trong giao diện và chọn gói để xem giá theo tài khoản. Giá cuối và ưu đãi phụ thuộc tài khoản, vùng và nền tảng. Tài liệu ghi nhận trang đặt hàng là nơi xem mức giá thực tế. `/pricing` được xử lý là bảng giá công khai trong AccRe. [Hướng dẫn Upgrade](https://www.capcut.com/help/how-much-does-capcut-pro-cost) · [Trang giá CapCut](https://www.capcut.com/pricing) · [Giá khác nhau giữa các tài khoản](https://www.capcut.com/help/price-differente)
- CapCut Web/PC hướng dẫn đăng nhập rồi vào mục đăng ký hoặc thanh toán để xem gói và lịch sử. Apple có đường dẫn vào phần Đăng ký của Tài khoản Apple. Google Play có trang Gói thuê bao. CapCut hướng dẫn liên hệ hỗ trợ nếu không thể tắt tự gia hạn theo quy trình thông thường. [CapCut Web/PC](https://www.capcut.com/help/capcut-already-subscribed-message) · [Đăng ký của Apple](https://apps.apple.com/account/subscriptions) · [Google Play Help](https://support.google.com/googleplay/answer/7018481) · [Hỗ trợ hủy CapCut](https://www.capcut.com/help/cancel-auto-renewal)
- Chưa tìm thấy tài liệu API công khai được CapCut cấp phép cho bên thứ ba kiểm tra đăng nhập, lấy báo giá cá nhân, thu tiền hoặc hủy thuê bao tiêu dùng. Tích hợp CapCut công khai trong ChatGPT được mô tả cho công việc sáng tạo. Phiên bản Điều khoản công khai đã xem có giới hạn đối với script tự động tương tác với dịch vụ. [CapCut trong ChatGPT](https://www.capcut.com/mcp/chatgpt) · [Điều khoản CapCut](https://www.capcut.com/clause/terms-of-service?lang=en)

## Nút bấm và hành vi trong bản V4.3

| Điều khiển | Luồng xử lý | Loại |
|---|---|---|
| Nhập, thêm, sửa, lưu trữ, lọc, xuất | Tệp và SQLite theo chế độ. Lọc và sắp xếp danh sách đã tải | Cục bộ |
| **Kiểm tra** và worker **Kiểm tra dữ liệu** | `TaskManager.perform → Workspace.audit_account` kiểm tra email, ngày lưu và hạn ưu đãi | Cục bộ |
| Worker **Kiểm tra ưu đãi** trong Live | Ghi trạng thái tác vụ cần kiểm tra thủ công | Cục bộ |
| **Mở CapCut** / **Về CapCut** | Mở điểm vào CapCut với hồ sơ riêng hoặc đưa cửa sổ đang mở lên trước. Người dùng chọn Upgrade trên CapCut | Điều hướng chính thức |
| **Chỉ thấy giá công khai** | Lựa chọn trong panel ghi `PUBLIC_PRICE_ONLY`. Trạng thái này không xác nhận báo giá của tài khoản | Quan sát thủ công |
| **Thử kết nối** | `Browser.probe` mở TLS tới `www.capcut.com:443` rồi đóng kết nối. Có thể khác đường mạng hoặc proxy của trình duyệt | Kết nối công khai |
| **Đối chiếu email**, **Phiên Live** | Đọc email đầy đủ trên CapCut rồi nhập để so khớp. Kết quả gắn với hồ sơ và phiên đang mở. Email đã che giữ `UNCHECKED` | Đối chiếu thủ công |
| **Gắn vào tài khoản** Live | Kiểm tra lại phiên đã khớp email và xác nhận quan sát Upgrade. `AssistedOfferProvider → Workspace.refresh_offer` lưu báo giá hoặc kết quả quan sát | Đối chiếu thủ công, lưu SQLite |
| **Đọc bảng giá** | Mở panel, tự chạy OCR và bộ phân tích giá sau khi người dùng chọn nguồn. Kết quả xem trước xuất hiện tại chỗ, trước bước xác minh hoặc lưu | OCR cục bộ |
| **Kiểm tra giá**, **Ghi ưu đãi**, **Thanh toán** trong Mô phỏng | Worker dùng `MockOfferProvider`. Ghi ưu đãi lưu giá nhập tay trong Simulation. Thanh toán dùng `MockPaymentProvider` | Mô phỏng |
| **Thanh toán** Live | `Workspace.begin_assisted_payment` kiểm tra bằng chứng phiên, ưu đãi còn hạn, giá mua, giá gia hạn, revision, nơi quản lý gia hạn, ngân sách và hàng đợi. Web tiếp tục trong cửa sổ đang mở. Người dùng tự xác nhận trên nền tảng | Cục bộ và thao tác người dùng |
| **Đối soát** Live | Ghi quan sát từ biên nhận hoặc trạng thái nền tảng. Kiểm tra email khi chốt kết quả. UNKNOWN giữ ngân sách. Lịch sử V4 lưu các lần thay đổi | Đối chiếu thủ công, lưu SQLite |
| **Quản lý gói** và **Mở trang quản lý gói** | Mở CapCut, mục Đăng ký của Apple hoặc Gói thuê bao Google Play. Hành vi này chỉ điều hướng | Điều hướng chính thức |
| **Xác minh gói**, **Ghi tình trạng / ngày gia hạn** | Lưu Pro, ngày hết hạn, yêu cầu hủy, xác nhận tắt kèm bằng chứng và ngày gia hạn nếu còn bật. Tầng thanh toán đọc các trạng thái này khi xét khóa | Đối chiếu thủ công, lưu SQLite |
| **Đóng phiên**, **Đóng tất cả của AccRe**, **Dừng khẩn cấp** | Đóng trình duyệt theo hồ sơ hoặc cây tiến trình thuộc AccRe. Dừng khẩn cấp khóa lượt mua mới và chuyển checkout đang theo dõi sang chờ đối soát khi cần | Cục bộ |

Đường gọi và điều kiện được rà soát trong [browser.py](app/services/browser.py), [native_browser.py](app/services/native_browser.py), [workspace.py](app/services/workspace.py), [tasks.py](app/services/tasks.py), [task_manager.py](app/core/task_manager.py), [workflow.py](app/ui/workflow.py), [offers.py](app/ui/offers.py), [payments.py](app/ui/payments.py) và [subscriptions.py](app/ui/subscriptions.py).

## Trạng thái kiểm tra Live

| Trạng thái | Khi ghi nhận |
|---|---|
| `NOT_CHECKED` | Chưa có lần kiểm tra qua luồng Upgrade mới. Giá và lịch sử từ V4.0 vẫn được giữ |
| `PUBLIC_PRICE_ONLY` | Mở theo nhánh giá công khai hoặc người dùng xác nhận chỉ thấy giá công khai |
| `IDENTITY_UNVERIFIED` | Bắt đầu lần kiểm tra, chưa có email đầy đủ khớp, đã đăng xuất hoặc phiên hết hiệu lực |
| `IDENTITY_MISMATCH` | Email đầy đủ được nhập khác email đã lưu |
| `NEEDS_MANUAL_REVIEW` | Đang chờ bằng chứng từ Upgrade, thiếu giá gia hạn hoặc phiên đóng trước lúc ghi kết quả |
| `OFFER_FOUND` | Người dùng xác nhận đã thấy ưu đãi của gói đã chọn và ghi cả giá ưu đãi lẫn giá gia hạn |
| `NO_OFFER_FOUND` | Người dùng xác nhận chỉ thấy giá thường hoặc đã có Pro đối với gói đang kiểm tra |
| `OFFER_EXPIRED` | Ngày hết hạn đã qua hoặc người dùng thấy thông báo hết hạn trên nền tảng |

AccRe xử lý cửa sổ và đối chiếu thông tin nhập. Việc nhận biết ưu đãi, giá cá nhân, email đang hiển thị và thao tác bên trong Upgrade dựa vào quan sát của người dùng. Lỗi mất cửa sổ giữa lần kiểm tra có thể khôi phục bằng cách mở lại đúng hồ sơ và đối chiếu lại email.

## Mức sẵn sàng theo nghiệp vụ

| Nghiệp vụ | Triển khai | Kiểm thử fixture | Kết nối thật | Xác minh nghiệp vụ thật | Giới hạn và điều kiện để tích hợp |
|---|---|---|---|---|---|
| Hồ sơ trình duyệt, mở lại, phát hiện đóng và đóng tất cả | Cửa sổ riêng, Job Object, khôi phục dữ liệu trình duyệt theo hồ sơ | Headless và Edge native cục bộ | Đã mở Edge tới địa chỉ trang giá công khai với hồ sơ tạm | Phiên CapCut đã xác thực chưa được thử | CapCut quyết định tuổi thọ phiên. Kiểm chứng nghiệp vụ cần tài khoản thử được phép |
| Danh tính, chưa đăng nhập, hết phiên | Người dùng đối chiếu email đầy đủ. Kết quả chỉ dùng trong phiên và hồ sơ hiện tại | Đúng/sai email, email che, kiểm tra lại sau khi mở cửa sổ | TLS và trạng thái cửa sổ chỉ xác nhận kết nối hoặc việc mở cửa sổ | Chưa | Xác minh tự động cần phương thức chứng minh danh tính hoặc phiên được CapCut cấp phép |
| Báo giá, điều kiện và tiền tệ | Tách nhánh công khai và kết quả tài khoản qua Upgrade. Báo giá ngoại tệ lưu theo số gốc | Giá công khai, đã khớp danh tính chưa có offer, ghi có/không thấy offer, hết hạn và thiếu giá gia hạn | Nguồn công khai xác nhận hướng dẫn Upgrade | Chưa | Đồng bộ cần API được phép trả giá mua, giá gia hạn, vùng, tiền tệ và điều kiện cho đúng tài khoản |
| Giữ ngân sách, chống trùng và đối soát | Xử lý nguyên tử, lịch sử V4, giữ khoản chưa rõ. Giới hạn ngân sách hiện dùng VND | Thiếu điều kiện checkout, thay giá/điều khoản, khóa ngân sách, trùng, đóng cửa sổ, khôi phục, chứng cứ | Web dùng lại cửa sổ CapCut của tài khoản đã đối chiếu | Chưa đưa giao dịch thật vào kiểm thử | Xác minh tự động cần quyền trên API thanh toán/biên nhận chính thức, checkout do người dùng duyệt, sandbox và trạng thái giao dịch có thể đối chiếu |
| Xác nhận Pro, hủy và gia hạn | Lưu nền tảng mua, ngày hết hạn và ngày gia hạn riêng, lưu yêu cầu hủy và xác minh tắt | Quản lý trạng thái ON/OFF/UNKNOWN, bằng chứng, mở trang và kiểm soát lượt mua tiếp theo | Đối chiếu tài liệu và đường dẫn công khai. Apple/Google chưa thử đăng nhập trong ứng dụng | Chưa | Tự động hóa cần nhà cung cấp cho phép đọc và hủy subscription, cùng tài khoản hoặc sandbox phù hợp từng nơi mua |
| TLS CapCut | Kiểm tra DNS và chứng chỉ TLS công khai | Kiểm thử kết nối được chạy riêng | TLS trực tiếp tới `www.capcut.com:443` thành công | Chỉ áp dụng cho kết nối | Xác minh tài khoản cần quan sát ở phiên đã đăng nhập |
| API người tiêu dùng CapCut cho AccRe | Chưa hỗ trợ | Chưa có adapter API | Chưa | Chưa | Cần tài liệu hoặc quyền chính thức, phạm vi cấp quyền, hạn mức và môi trường thử của nhà cung cấp |

[Ma trận chức năng](FUNCTION_MATRIX.md) · [Kết quả kiểm thử](TEST_REPORT.md)
