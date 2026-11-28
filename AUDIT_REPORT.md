# Audit AccRe

## Audit nâng cấp V3 ngày 28/11/2026

Đã kiểm tra mã V2, giữ các bài kiểm thử cũ và sao lưu mã nguồn cùng hai SQLite phạm vi trước khi chỉnh. Bản sao ở `%LOCALAPPDATA%\AccRe\CapCutManager\backups`. Các dòng V2 phía trên là kết quả lịch sử.

| Khu vực | Vấn đề ở V2 | Xử lý trong V3 | Kiểm chứng |
|---|---|---|---|
| Trải nghiệm | Font và nút nhỏ, bảng trống, cấu hình phiên ở trên cùng, thiếu hướng dẫn theo tài khoản | Single Workspace sáu vùng, Segoe UI 14 px, nút 34 px, dòng bảng 35 px, màn hình trống có hành động, cấu hình trong drawer | Thử giao diện Windows sáng/tối với dữ liệu trống và mô phỏng. Các ảnh và thông số ở báo cáo kiểm thử |
| Bắt đầu và thao tác sai | Mặc định Live, nút chạy có tác vụ mặc định, nút khóa ít giải thích | V3 bắt đầu ở Mô phỏng, yêu cầu chọn tác vụ, giải thích khóa. Thanh quy trình và nút chính đọc state machine | Kiểm thử lần đầu, lựa chọn trống, tác vụ đang chạy, đổi chế độ và bước xác minh hủy |
| Kiểm chứng CapCut | Bộ thử cục bộ bị hiểu là tích hợp Live; mở trang qua Playwright | Trang thật mở trong trình duyệt thường, DNS/TLS riêng, đối chiếu login và dữ liệu nghiệp vụ do người dùng ghi. Playwright giữ cho fixture | Mở cửa sổ tại trang giá chính thức và TLS thành công. Phạm vi kiểm chứng và kết quả chưa kiểm chứng ở [Ma trận chức năng](FUNCTION_MATRIX.md) |
| Phiên trình duyệt | Chưa có bảng đóng nhiều phiên, trạng thái mở cửa sổ và đăng nhập dễ lẫn | Bảng cửa sổ thuộc AccRe, mở lại hồ sơ, đóng phiên hoặc tất cả; ghi đăng xuất/nhầm tài khoản và kết thúc xác nhận khi cửa sổ đóng | Fixture Windows và Playwright kiểm tra lifecycle, timeout, renderer crash và hồ sơ độc lập |
| Ngân sách | Thiếu bảng tổng hợp, giới hạn 0 có thể nhận giá 0 nếu số lượt cho phép | Khóa ngân sách 0 tại backend và giao diện. Hiện tiền đã chi, đang giữ, số lượt chờ và rủi ro. Chốt giá và revision của ưu đãi khi xác nhận | Kiểm thử giá 0, quote đổi với cùng giá giới thiệu và dừng khẩn cấp khi checkout đang mở |
| Gia hạn | Trạng thái dựa chủ yếu vào bước hủy, thiếu ngày gia hạn riêng | Lưu trạng thái/nhật ký đối chiếu, ngày gia hạn và ngày hết hạn riêng, nhắc khi mở app. Quan sát gia hạn bật hoặc chưa rõ có thể khóa lại hàng đợi | Kiểm thử đổi ngày, lịch sử bằng chứng, thiếu bằng chứng và khóa mua sau khi gia hạn bật lại |
| Di trú | V2 chỉ phục hồi snapshot đúng phiên bản | Sao lưu rồi nâng schema 3. Khôi phục V2 từ bản tạm, giữ khóa chống lùi lịch sử thanh toán Live | Fixture V1/V2 xác nhận giữ dữ liệu, bằng chứng và bản snapshot gốc |

### Tệp nguồn V3

- Khởi động và bản Windows gồm `main.py`, `start.bat`, `build.bat` và `requirements.txt`.
- Schema và nghiệp vụ gồm `app/database/storage.py`, `app/models/__init__.py`, `app/core/budget_manager.py`, `app/services/workspace.py` và `app/services/demo.py`.
- Trình duyệt gồm `app/services/browser.py` và `app/services/native_browser.py`.
- Giao diện gồm `app/ui/window.py`, `workflow.py`, `theme.py`, `common.py`, `account_table.py`, `panels.py`, `payments.py`, `subscriptions.py` và `logs.py`.
- Kiểm thử V3 bổ sung trong `tests/test_workflow_v3.py`, `tests/test_browser.py`, `tests/test_ui.py` và `tests/qa_workspace.py`.

Bản phát hành V3 có tên `dist/AccRe-CapCut-Manager-V3.exe`. Mở V3 để làm việc tiếp với cơ sở dữ liệu đã nâng schema 3.

## Lịch sử V1 và V2

Bản sao mã nguồn và SQLite được tạo ngày 28/11/2026 trong thư mục `%LOCALAPPDATA%\AccRe\CapCutManager\backups`. SQLite sao lưu qua Backup API và trả về `ok` khi kiểm tra tính toàn vẹn. Audit đọc mã ứng dụng, schema, dependency, chế độ đóng gói và các bài kiểm thử V1 trước khi sửa.

| Module | Chức năng | Trạng thái thực tế ở V1 | Vấn đề phát hiện | Mức độ | Phương án xử lý | Kết quả kiểm thử sau khi sửa |
|---|---|---|---|---|---|---|
| Điều hướng và bảng | Thao tác theo tài khoản | Tám trang gọi backend. Các nút hiển thị có handler trong code | Luồng đòi đổi trang. Các trang xây lại mọi ô bằng QTableWidget. Trạng thái lựa chọn chủ yếu được kiểm tra sau khi bấm | Cao | Workspace duy nhất, model/view, drawer và điều kiện bật nút | QTest chạy chọn dòng, menu chuột phải, drawer, xuất và lưu cấu hình cột. |
| Cài đặt | Nhập giới hạn số và chủ đề | Backend lưu đúng số | Tái hiện ở 1366 × 768 trong cả hai theme. SpinBox ngoài rộng 834 px, QLineEdit bên trong rộng 1 px với chuỗi số cần 80 px. Không có QDoubleSpinBox trong các trường này | Cao | QSpinBox Qt với style nền ổn định, kích thước đo theo font, kiểm tra DPI và màu | Qua matrix 2 độ phân giải × 3 mức DPI × 2 kiểu cửa sổ × 2 theme. Phần nhập rộng hơn chữ ít nhất 20 px logic. |
| Tài khoản | Nhập, xuất và cập nhật | TXT, CSV, XLSX thực sự đọc/ghi. V1 bỏ qua các cột thông tin đăng nhập | Thiếu preview, ánh xạ, lỗi từng dòng, tag, lưu trữ hàng loạt, xuất thất bại. XLSX có thể dùng nhiều bộ nhớ | Cao | Preview nền, commit kiểm tra lại trùng, lưu trữ có khả năng khôi phục, model/view | Đạt kiểm thử định dạng, ánh xạ, dòng lỗi, trùng, bulk edit, lưu trữ và khôi phục. |
| Ưu đãi | Đọc giá theo tài khoản | Mock chạy cho Simulation. Live mở trang giá, ghi kết quả bằng tay | Mở trang chưa xác minh giá hoặc tài khoản. Giá thay đổi đã bị chặn ở backend nhưng hướng xử lý nằm ở trang khác | Trung bình | Ghi nhận thủ công từ drawer, kiểm tra revision khi xác nhận giao dịch | Kiểm thử gọi trang chính thức bằng fixture route và chặn checkout khi giá đổi. Giá Live xác minh thủ công. |
| Trình duyệt | Hồ sơ và quản lý vòng đời | V1 khởi chạy Edge/Chrome với thư mục riêng | Popen không theo dõi context; không có timeout, đóng phiên hay xác nhận crash | Cao | Dùng context Playwright và event vòng đời, quản lý từ một runtime nền | Playwright cục bộ qua kiểm tra cô lập hồ sơ, đóng, hết thời gian, crash và dọn tiến trình. |
| Task engine | Worker, tín hiệu và phục hồi | Worker nền và pause điều phối được việc chưa chạy; lệnh dừng giữ công việc đang thực hiện | Trạng thái nằm trong RAM, thiếu token, timeout, retry hữu hạn, ID bền vững. Phát tín hiệu dày khiến view dựng lại bảng | Cao | Lịch sử SQLite, cancellation token, checkpoint, gom cập nhật Qt, phục hồi có chủ đích | Đạt Pause/Resume, một hoặc nhiều worker, Stop, timeout, retry đọc, recovery và đóng ứng dụng khi chạy. |
| Thanh toán | Giữ tiền, đối soát, chặn trùng | BEGIN IMMEDIATE và chỉ mục giao dịch hiện hành đã bảo vệ giữ ngân sách | Thất bại khi mở browser có thể bị ghi FAILED dù outcome chưa có chứng cứ. Checkout phải quay lại trang khác | Cao | Giữ reservation sau sự cố chưa rõ, đưa về đối soát và hiển thị lịch sử tại drawer | Đạt kiểm thử ngân sách, giao dịch trùng, cạnh tranh đối soát, timeout giữ tiền và crash giữa bước. |
| Gói Pro | Hoàn tất và rủi ro | Xác minh thủ công có lưu bằng chứng hủy, ngày hết hạn và thời gian | Nhánh ALREADY_PRO có thể COMPLETED khi chưa có giao dịch đã xác minh. Phần tổng hợp chỉ dựa vào trạng thái cho một số điều kiện | Cao | Bắt buộc biên nhận đã đối soát và tất cả điều kiện hoàn tất, giữ theo dõi cho gói cũ | Đạt kiểm thử khóa hàng khi chưa xác minh hủy, ngày hết hạn bắt buộc và điều kiện biên nhận đã đối soát. |
| Lưu trữ | Scope và di trú | Một SQLite có cờ demo, cài đặt và activity dùng chung | V1 chưa version hóa schema. Nhật ký Live có thể hiển thị dữ liệu mẫu. Thiếu backup, restore, kiểm tra integrity | Cao | Di trú có bản sao, hai file SQLite hoạt động, lưu lịch sử V1 trong bản sao và kiểm tra khôi phục | Fixture V1 giữ ID, ghi chú, giá và hàng đợi. Khôi phục cùng phạm vi hoạt động và bản Live làm lùi lịch sử bị từ chối. |
| Bảo mật | Thông tin tài khoản và log | V1 có lọc vài mẫu thẻ/OTP và ẩn SQLAlchemy parameters; profile có phiên do browser quản lý | Nội dung tự do và traceback có thể chứa token hoặc cookie. Chưa có account ID/worker ID trong log | Cao | Mở rộng lọc và redaction, ghi ID có cấu trúc, giữ xác thực trong trình duyệt | Kiểm thử dữ liệu xác thực bị chặn ở import, log có che token, ghi các ID có cấu trúc. |
| Đóng gói | Khởi chạy và dependency | EXE V1 có icon và chạy độc lập bằng SQLite | Fluent Widgets kéo WebEngine/PDF trong khi app không nhúng trình duyệt; PyInstaller gom tài nguyên bổ sung | Trung bình | Dùng Qt Widgets, dependency Essentials, đóng gói Playwright driver và dùng Edge/Chrome có sẵn | EXE khởi động và chạy Playwright fixture từ thư mục làm việc tạm, mã thoát 0. |

Nguồn kỹ thuật cho các thay đổi trình duyệt và model/view. [Playwright BrowserType](https://playwright.dev/python/docs/api/class-browsertype) · [Playwright đóng gói](https://playwright.dev/python/docs/library#pyinstaller) · [Qt Model/View](https://doc.qt.io/qt-6/qabstracttablemodel.html)

## Tệp thay đổi và module nâng cấp

| Khu vực | Tệp |
|---|---|
| Khởi động và đóng gói | `main.py`, `start.bat`, `build.bat`, `requirements.txt` |
| Schema và lưu trữ | `app/models/__init__.py`, `app/database/__init__.py`, `app/database/storage.py` |
| Nghiệp vụ, bảo mật và worker | `app/services/workspace.py`, `app/services/tasks.py`, `app/core/security.py`, `app/core/task_manager.py` |
| Import, export và phiên trình duyệt | `app/services/account_files.py`, `app/services/browser.py` |
| Single Workspace, bảng, layout và theme | `app/ui/window.py`, `app/ui/common.py`, `app/ui/account_table.py`, `app/ui/panels.py`, `app/ui/theme.py` |
| Thao tác và biểu mẫu | `app/ui/accounts.py`, `app/ui/logs.py`, `app/ui/offers.py`, `app/ui/payments.py`, `app/ui/subscriptions.py` |
| Trang V1 thay bằng các phần của Workspace | `app/ui/dashboard.py`, `app/ui/settings.py`, `app/ui/tasks.py` |
| Kiểm thử và đo | `tests/test_browser.py`, `tests/test_engine_v2.py`, `tests/test_files.py`, `tests/test_storage_v2.py`, `tests/test_ui.py`, `tests/test_workflow.py`, `tests/qa_workspace.py` |
| Tài liệu và ảnh chụp | `README.md`, `AUDIT_REPORT.md`, `TEST_REPORT.md`, `docs/AccRe-V2-Light.png`, `docs/AccRe-V2-Dark.png` |

Tệp phát hành là `dist/AccRe-CapCut-Manager-V2.exe`. Bản EXE V1 và các snapshot V1 vẫn có trong thư mục tương ứng. Cấu hình PyInstaller V2 được tạo từ `build.bat`.
