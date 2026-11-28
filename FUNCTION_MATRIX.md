# Ma trận chức năng AccRe V4

| Chức năng | Loại tích hợp | Phạm vi đã triển khai |
|---|---|---|
| Nhập, xem trước, chọn cột, chỉnh sửa, lưu trữ, lọc, xuất TXT/CSV/XLSX | Cục bộ | Dữ liệu SQLite tách Live và Mô phỏng. CSV/XLSX có metadata báo giá V4 |
| Kiểm tra và phục hồi tác vụ | Cục bộ | Tách kiểm tra SQLite khỏi hàng đợi đọc CapCut. Hàng đợi hỗ trợ worker đồng thời, timeout, retry có giới hạn, tạm dừng, tiếp tục và dừng |
| Hồ sơ, mở lại, phát hiện đóng, đóng một hoặc tất cả | Điều hướng chính thức | Edge/Chrome native dùng hồ sơ riêng cho thao tác tài khoản và giao dịch cũ. Hàng đợi Live hiện không gọi trình duyệt |
| Thử kết nối CapCut | Kết nối công khai | TLS tới `www.capcut.com:443`. Kết quả nằm riêng với trạng thái đăng nhập |
| Đọc tự động gói và giá | Đã thử end-to-end trên localhost | Worker Playwright headless dùng lại hồ sơ fixture, đọc giá có cấu trúc, lưu SQLite và phân biệt kết quả xác nhận không có ưu đãi, lỗi đọc và việc cần xác minh phiên |
| Kiểm tra hàng loạt CapCut Live | Thiếu nguồn tích hợp | **Bắt đầu** chọn toàn bộ tài khoản Live đang hoạt động. Nếu chưa có adapter được phép, báo thiếu nguồn. Chỉ kết quả đọc hợp lệ mới hiện trong cột Free/Pro, giá và thời điểm kiểm tra |
| Chọn ảnh và nhập giá Live | Đã bỏ khỏi luồng kiểm tra | Tiện ích OCR chỉ dùng riêng để chẩn đoán. Báo giá và lịch sử cũ vẫn được giữ |
| Dữ liệu mẫu và kiểm tra ưu đãi mô phỏng | Mô phỏng | Provider mô phỏng bị giới hạn theo phạm vi SQLite |
| Giữ ngân sách, kiểm tra báo giá và chống trùng | Cục bộ | Cần danh tính đã đối chiếu, `OFFER_FOUND` còn hiệu lực, hai mức giá, nơi quản lý gia hạn, ngân sách và hàng đợi đủ điều kiện. Giới hạn xử lý tiền áp dụng cho VND |
| Thực hiện thanh toán Live | Thao tác người dùng | Web đưa cửa sổ CapCut đang dùng lên trước. App Store và Google Play dùng thiết bị mua. Người dùng quyết định tại màn hình xác nhận cuối |
| Đối soát và phục hồi khoản chưa rõ | Đối chiếu thủ công, lưu cục bộ | Ghi bằng chứng đã che và thực trả. Khoản chưa rõ giữ ngân sách, khóa lượt mới và lưu lịch sử V4 |
| Quản lý Pro và gia hạn | Điều hướng chính thức, đối chiếu thủ công | Mở đúng nơi mua, ghi yêu cầu hủy và xác minh tắt qua các bước riêng. Theo dõi ngày hết hạn, ngày gia hạn và nguy cơ bị trừ |
| API tài khoản, giá cá nhân, thanh toán, tự hủy | Chưa hỗ trợ | Chưa tìm thấy phương thức API công khai đủ phạm vi và được nhà cung cấp cho phép |
| Đăng nhập tài khoản CapCut thật, mua, hủy hoặc đọc giá cá nhân với nhà cung cấp | Chưa xác minh nghiệp vụ thật | Bộ thử nghiệp vụ dùng dữ liệu fixture. Kết nối công khai được ghi riêng trong báo cáo kiểm thử |

[Đối chiếu từng nút bấm và tài liệu nhà cung cấp](INTEGRATION_REPORT.md) · [Kết quả kiểm thử](TEST_REPORT.md)
