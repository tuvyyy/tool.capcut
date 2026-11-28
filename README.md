# AccRe — CapCut Manager V4

AccRe là công cụ Windows cho tài khoản CapCut bạn sở hữu hoặc được phép quản lý. Mã nguồn hiện tại chuyển luồng kiểm tra Live sang hàng đợi cho toàn bộ tài khoản đang hoạt động. Tính năng đọc giá theo tài khoản CapCut còn cần nguồn tích hợp được phép.

## Mở và thử ứng dụng

- Chạy `start.bat` để thử mã nguồn hiện tại. Cần Python 3.12 hoặc `uv`. EXE chính thức tại `dist\AccRe-CapCut-Manager-V4.3.exe`.
- Chạy `build.bat` để kiểm thử và cập nhật EXE chính thức. Quy trình build bản ứng viên, đóng AccRe đúng đường dẫn, sao lưu EXE vào `data/release-backups`, thay bản chính thức rồi chạy hai smoke test. Khi smoke thất bại, quy trình khôi phục EXE đã sao lưu. Dữ liệu và phiên đăng nhập tiếp tục dùng thư mục hiện có.
- Khi dùng lần đầu, AccRe mở ở **Mô phỏng**. Dùng **Thử dữ liệu mô phỏng** ngay ở màn hình trống hoặc **Cài đặt → Nạp dữ liệu mẫu**. Một tài khoản mẫu đang chờ xác minh hủy để bạn thử cơ chế khóa giao dịch.
- Chọn **Tài khoản thật** để nhập danh sách Live. Hai chế độ có SQLite riêng. Đóng phiên AccRe đang mở trước khi chạy mã nguồn với cùng thư mục dữ liệu.

## Tài khoản và tác vụ

1. **Nhập danh sách** hỗ trợ TXT, CSV và XLSX. TXT dùng UTF-8, mỗi dòng một email. CSV nhận dấu phẩy, chấm phẩy hoặc tab. XLSX đọc sheet đang hoạt động. Trong cửa sổ xem trước, chọn cột **Email**, **Nhãn** và **Ghi chú** để kiểm tra dòng trùng và lỗi trước khi lưu dòng hợp lệ.
2. Dùng checkbox để chọn nhiều dòng, tìm theo email/nhãn/ghi chú và kết hợp bộ lọc trạng thái với bộ lọc gia hạn. Bấm tiêu đề để sắp xếp hoặc kéo mép cột để đổi độ rộng. **Cột** cho phép ẩn/hiện. Nhấp đúp hoặc bấm chuột phải để xem chi tiết. **Lưu trữ** giữ lịch sử và có thể khôi phục ở bộ lọc **Đã lưu trữ**.
3. Trong Live, **Kiểm tra hàng loạt** được chọn sẵn. **Bắt đầu** lấy toàn bộ tài khoản đang hoạt động, kể cả khi bảng có bộ lọc. Khi chưa có nguồn tích hợp, AccRe báo rõ điều kiện còn thiếu. **Kiểm tra dữ liệu** kiểm tra riêng dữ liệu SQLite. **Tạm dừng**, **Tiếp tục**, **Dừng** và **Khôi phục hàng** điều khiển tác vụ.
4. **Phiên Live** theo dõi cửa sổ trình duyệt cho các thao tác tài khoản và giao dịch cũ. **Thử kết nối** kiểm tra TLS trực tiếp đến CapCut. Kết quả kiểm tra hàng loạt được lưu riêng, có nguồn và thời điểm đọc.
5. Nhật ký dưới bảng hỗ trợ tìm kiếm, lọc mức độ, tự cuộn, sao chép và xuất. Kéo splitter để đổi chiều cao. **Xóa hiển thị** giữ lịch sử SQLite. **Xuất** trong bảng tài khoản hỗ trợ mục đã chọn, hoàn tất, có lỗi và đang hiển thị.

## Thanh toán và gia hạn

1. Chọn **Ngân sách** để xem giới hạn ngày/phiên, tổng đã chi, khoản đang giữ, phần còn lại, giá tối đa, số giao dịch đang chờ và rủi ro gia hạn. Đặt và lưu cấu hình. Ngân sách bằng 0 khóa mua. Giới hạn số giao dịch tối đa/ngày nằm trong **Cài đặt**. Ngày tính theo giờ Việt Nam. Ngân sách phiên bắt đầu lại khi mở ứng dụng.
2. Hàng đợi kiểm tra chỉ đọc dữ liệu. Báo giá, giao dịch và lịch sử gia hạn đã lưu vẫn dùng cho các quy trình tương ứng.
3. **Thanh toán** cần phiên đã đối chiếu, ưu đãi còn hiệu lực, cả hai mức giá, nơi quản lý gia hạn và ngân sách hợp lệ. Nhập lại email và hai mức giá đang thấy. Nếu còn mục chờ theo giá cũ, dùng **Bỏ mục checkout đang chờ**. Với Web, AccRe đưa cửa sổ CapCut đang dùng lên trước. Với App Store hoặc Google Play, tự thao tác trên thiết bị mua. Nếu giá cuối thay đổi sau khi giữ ngân sách, dừng trước khi bấm mua và ghi kết quả đối soát. Báo giá có thể dùng ngoại tệ. Giữ ngân sách áp dụng cho VND.
4. **Đối soát** ghi nhận thành công, xác nhận không phát sinh giao dịch hoặc giữ trạng thái chưa xác định. Nhập bằng chứng đã che và email CapCut đã đối chiếu khi chốt kết quả. Khoản chưa rõ tiếp tục giữ ngân sách. Lỗi mở hoặc đóng Web checkout và việc khởi động lại giữa giao dịch đưa khoản đang xử lý về đối soát. **Chi tiết** lưu lịch sử giữ ngân sách, gián đoạn và các lần đối soát V4.
5. Xác minh Pro và ngày hết hạn, dùng **Quản lý gói** để tới nền tảng đã ghi nhận, sau đó lưu yêu cầu hủy và bằng chứng tắt gia hạn qua các bước riêng. Với CapCut Web/PC, vào mục gói hoặc thanh toán sau khi đăng nhập. App Store và Google Play có đường dẫn quản lý đăng ký riêng. **Ghi tình trạng / ngày gia hạn** lưu ngày nền tảng hiển thị nếu đang bật. Giao dịch đã thanh toán trong AccRe vẫn khóa lượt mới cho đến khi tắt gia hạn được ghi nhận bằng bằng chứng. [Hướng dẫn CapCut](https://www.capcut.com/help/renewal-notice) · [App Store](https://apps.apple.com/account/subscriptions) · [Google Play](https://support.google.com/googleplay/answer/7018481)
6. **Dừng khẩn cấp** khóa mua mới, dừng phân công tác vụ và yêu cầu đóng cửa sổ thanh toán do AccRe đang theo dõi. Giao dịch đã giữ tiền vẫn cần đối soát. Người dùng kiểm soát giao dịch trên nền tảng mua, kể cả cửa sổ hoặc điện thoại bên ngoài AccRe.

## Dữ liệu và giới hạn tích hợp

Dữ liệu chạy nằm trong `%LOCALAPPDATA%\AccRe\CapCutManager`. Live dùng `accre.sqlite3`, Mô phỏng dùng `simulation.sqlite3`. Schema 6 bổ sung bảng kết quả đọc tự động và sao lưu trước khi nâng cấp. **Cài đặt** có sao lưu, kiểm tra SQLite và khôi phục bản cùng nguồn, cùng chế độ. Bản Live làm lùi lịch sử thanh toán hoặc đối soát bị từ chối.

Tài liệu công khai đã kiểm tra chưa có nguồn được cấp phép đọc giá theo tài khoản. Adapter Playwright trong bộ test dùng hồ sơ tạm và trang localhost. Mã Live chưa đăng ký adapter CapCut. [Báo cáo tích hợp](INTEGRATION_REPORT.md) · [Ma trận chức năng](FUNCTION_MATRIX.md)

## Kiểm thử

```powershell
.\start.bat --smoke-test
.\start.bat --browser-smoke
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tests\qa_workspace.py --benchmark 10000
```

Bộ unittest thông thường dùng Qt và các trình duyệt headless với fixture cục bộ. Để chạy ca riêng mở Edge/Chrome native bằng hai hồ sơ tạm, dùng PowerShell sau.

```powershell
$env:ACCRE_INTERACTIVE_BROWSER_TEST = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_browser.py -k native_windows -v
Remove-Item Env:ACCRE_INTERACTIVE_BROWSER_TEST
```

[Kết quả kiểm thử và lịch sử các bản](TEST_REPORT.md)
