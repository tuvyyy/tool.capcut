# Build và cập nhật AccRe

- EXE chính thức duy nhất là `C:\toolcapcut\dist\AccRe-CapCut-Manager-V4.3.exe`.
- Mọi thay đổi cập nhật ứng dụng hiện tại. Giữ tên ứng dụng và version V4.3.
- Dùng `build.bat` để chạy regression, build bản ứng viên, đóng đúng tiến trình AccRe trong `dist`, sao lưu và thay EXE chính thức.
- Chạy smoke test trên chính EXE đã thay thế. Bản sao rollback nằm trong `data/release-backups`.
- Giữ SQLite, browser profiles, cookie phiên, cấu hình và dữ liệu người dùng. Tài khoản đã có được tiếp tục sử dụng sau cập nhật.
- Kiểm tra bản cũ có đang sử dụng trước khi quyết định xóa. Các EXE lịch sử cần được xử lý theo chỉ dẫn của người dùng.
