# Changelog

Định dạng theo [Keep a Changelog](https://keepachangelog.com/vi/1.1.0/); phiên bản theo [Semantic Versioning](https://semver.org/lang/vi/).

## [Unreleased]

### Thêm
- Ghi chú và thẻ cho profile (tối đa 2000 ký tự ghi chú, tối đa 10 thẻ, mỗi thẻ 20 ký tự): hiện trên dòng profile, bấm thẻ để lọc, tìm kiếm khớp tên/ghi chú/thẻ; đặt được qua API và MCP (`create_profile`/`update_profile` có thêm tham số `notes`/`tags`).
- Kiểm tra rò rỉ: mở trang Pixelscan hoặc IPHey trong trình duyệt của profile đang chạy, hiển thị tín hiệu trang báo, nội dung trang và ảnh chụp màn hình; kết quả không đọc được ghi rõ "Không đọc được" thay vì đoán.
- Khởi động (warm-up) cho từng profile: ghé thăm một loạt trang với thời gian mỗi trang và theo liên kết tùy chọn, hiển thị trực tiếp trang hiện tại và số trang đã xong.
- Đồng bộ hoá: nhân bản thao tác từ profile nguồn sang các profile đích đang chạy; click và gõ trong màn hình xem từ xa của web panel được chuyển tiếp trực tiếp; dừng profile nguồn thì phiên dừng theo.
- Cloud Sync — Coming Soon: nút \"Cloud Sync\" kèm nhãn \"Sắp có\" ở thanh bên app desktop (ngay dưới Synchronizer) và web panel; bấm chỉ hiện thông báo \"Đồng bộ đám mây sắp ra mắt\", chưa có máy chủ, tài khoản hay đồng bộ nào — tính năng đồng bộ đám mây chưa được xây.
- Tự động hóa (RPA): mẫu các bước trên trang (mở trang, chờ, click, gõ, bấm phím, cuộn, chụp màn hình, chạy JavaScript), 4 mẫu có sẵn, tự tạo mẫu bằng trình dựng bước, xem nhật ký chạy.
- Tiện ích mở rộng theo profile: cài `.crx`/`.xpi`, bật/tắt/gỡ; cảnh báo trước khi tải lên rằng tiện ích có thể đọc mọi thứ profile làm; áp dụng ở lần khởi động tiếp theo.
- Giấy phép (Pro): gói miễn phí tối đa 5 profile; nhập mã giấy phép (chữ ký Ed25519 + kiểm tra máy chủ) để mở không giới hạn; không có tài khoản hay màn hình đăng nhập — mã chính là đăng nhập. Hiển thị trạng thái, ngày hết hạn, số profile đã dùng; ân hạn 7 ngày khi không kết nối được máy chủ; mã dùng trên máy khác sẽ khóa về gói miễn phí.
- Tự động cập nhật: kiểm tra ngầm khi mở app, thông báo "Có bản cập nhật" trên app desktop và web panel, nút Kiểm tra cập nhật thủ công kèm phiên bản hiện tại; chỉ cài bản đã ký (chữ ký Ed25519 + SHA-256, cặp khóa riêng tách khỏi giấy phép, manifest JSON ký trên version+sha256+url), tải ngầm rồi cài khi khởi động lại; ngoại tuyến im lặng, không hiện lỗi; ở chế độ dev bước cài là no-op rõ ràng; script `scripts/sign_update.py` (init/sign/verify) cho chủ sở hữu ký bản phát hành.
- Tiện ích cài sẵn: 25 tiện ích đã kiểm duyệt trong hộp thoại tiện ích (mỗi tiện ích có nút bật/tắt riêng, mặc định tắt); tiện ích đi kèm cài từ đĩa, tiện ích khác tải từ cửa hàng chính thức, một số chỉ có liên kết cửa hàng; hiện quyền, giấy phép, cảnh báo xung đột fingerprint.
- Vault (mật khẩu chính): đặt mật khẩu chính (tối thiểu 8 ký tự) từ nút Vault ở thanh bên để mã hoá mật khẩu proxy và các bí mật khác bằng AES-256-GCM với khóa suy ra bằng argon2id; tạo hoặc mở khoá vault sẽ chuyển mật khẩu proxy ra khỏi `profiles.json` (profile chỉ giữ `scheme://host:port`); sau khi khởi động lại app, vault bị khoá cho đến khi nhập mật khẩu chính, và API trả 423 cho các thao tác profile/bí mật khi đang khoá; cookie của trình duyệt vẫn nằm trong thư mục profile của trình duyệt, không lưu trong vault; quên mật khẩu chính thì không thể khôi phục — đặt lại yêu cầu mở khoá trước.
- An toàn khi proxy chết: proxy chết, hết thời gian chờ hoặc sai thông tin đăng nhập thì profile không được mở, kèm đúng lý do (API trả 502 với thông điệp lỗi).
- Mount đủ 6 router API mới (rpa, warmup, sync, extensions, licence, leaktest) vào app.

### Khác
- `python-multipart` được thêm vào `requirements.txt` (cần cho tải lên tiện ích mở rộng).

## [2.4.0] - 2026-10-30

### Thay đổi
- Engine Chrome không còn là thử nghiệm: bỏ nhãn "experimental"/"thử nghiệm" trong app, web panel, API và MCP. README có mục "Giới hạn đã biết" (font lấy từ máy, kích thước màn hình thật khi chạy có cửa sổ, không có Widevine, ghim bản 148, WebRTC khi có proxy).
- Locale tự động được chọn một lần cho mỗi quốc gia rồi giữ cố định theo profile (file `geo_locale.json` trong thư mục profile), trên cả Camoufox và Chrome. Trước đây locale bị chọn lại ngẫu nhiên ở mỗi lần mở, nên cùng một tài khoản có thể hôm nay là `en-US`, hôm sau là `es-US`. Locale này đi kèm khi xuất profile và bị xoá khi tạo fingerprint mới.
- Kiểm tra IP không còn cảnh báo "locale ngẫu nhiên"; khi kiểm tra theo profile (`/profiles/{name}/ip-check`, MCP `check_profile_ip`) kết quả hiện locale mà profile đang giữ.
- Ngôn ngữ giao diện mặc định của app desktop và web panel là English; đặt `MULTIFOX_LANG=vi` (hoặc bấm "Tiếng Việt" trong app) để dùng tiếng Việt.

### Sửa
- App desktop: nút "Launch" không còn bị gãy chữ thành hai dòng khi dùng giao diện English.
- Proxy dạng `host:port:user:pass` có `@` hoặc `:` trong mật khẩu không còn bị bỏ qua (trước đây profile mở mà không qua proxy). Chấp nhận proxy IPv6 dạng `[2001:db8::1]`; host proxy tối đa 253 ký tự.
- Tên profile không phân biệt hoa thường: "Demo" và "demo" không còn tạo được hai profile dùng chung một thư mục dữ liệu trên Windows/macOS. Đổi tên chỉ khác hoa thường vẫn giữ nguyên dữ liệu; tên chứa ký tự điều khiển bị từ chối.
- Đổi tên profile sang tên có thư mục dữ liệu sót lại trả về lỗi 409 thay vì làm hỏng danh sách profile. `profiles.json` được ghi nguyên tử, và các thao tác đồng thời (API, MCP, app) không còn ghi đè lẫn nhau, gây lỗi 500 hay xoá nhầm thư mục của profile vừa tạo lại.
- Proxy không vào được mạng báo lỗi dễ hiểu ("no internet connection through proxy host:port") thay vì chuỗi lỗi nội bộ; chi tiết vẫn có trong log.
- MCP `update_profile(proxy="")` xoá được proxy.
- Điều khiển trang từ chối cả scheme bị mã hoá phần trăm (`%66ile:`) và URL hỏng như `[::1`.
- Web panel: xác nhận "New fingerprint" không còn đóng luôn hộp thoại cookie; Esc đóng màn hình xem trực tiếp và đúng hộp thoại trên cùng; hiện lỗi kèm nút Thử lại khi không kết nối được server thay vì trang trắng; nút Lưu và các thao tác cookie bị khoá khi đang chạy; lỗi 422 hiển thị dễ đọc.
- App desktop: hỏi xác nhận trước khi tạo fingerprint mới; ô chọn ở tiêu đề bảng không còn bỏ chọn các profile ở trang khác; rail hiện số profile và số trình duyệt đang chạy; hộp thoại xoá nói rõ cookie và dữ liệu sẽ mất vĩnh viễn.

## [2.3.1] - 2026-10-09

### Sửa
- Web panel: bảng profile không còn tràn mất cột thao tác (Mở/Dừng) khi cửa sổ trình duyệt hẹp hơn khoảng 1460px; bảng giờ đổi bố cục theo bề rộng thực của chính nó.
- Profile không còn kẹt ở trạng thái "Đang mở" trên app desktop khi cùng lúc được mở qua API hoặc MCP; hai lệnh mở đồng thời cho cùng một profile không còn khởi chạy hai trình duyệt.

## [2.3.0] - 2026-10-09

### Thay đổi
- Thiết kế lại giao diện app desktop và web panel theo một hệ thống chung (xem `DESIGN.md`): nền giấy sáng, rail xanh, bảng profile thẳng cột với cột Thiết bị / Proxy / Timezone · Locale, và "dấu" trạng thái (đang chạy, đang mở, lỗi) phân biệt bằng cả hình dạng lẫn màu. Font Be Vietnam Pro và JetBrains Mono được đóng gói sẵn (OFL), chạy được không cần mạng.
- Thêm bộ lọc profile kèm số đếm (tất cả, đang chạy, có/không proxy, engine Chrome) trên cả hai giao diện; web panel có thêm thao tác hàng loạt và hộp thoại xác nhận riêng; app desktop đổi được Tiếng Việt / English ngay khi đang chạy.
- Thuật ngữ chuyên ngành giữ tiếng Anh trong giao diện tiếng Việt (fingerprint, engine, timezone, locale).

### Thêm
- Nhân **Chrome (thử nghiệm)** bên cạnh Camoufox, dựa trên fingerprint-chromium: chọn khi tạo profile trên app, web panel, REST API (`"engine": "chrome"`) và MCP (`create_profile(engine="chrome")`). Nhân cố định sau khi tạo. Cookie, fingerprint, điều khiển trang, mở lại tab và Kiểm tra IP dùng được như profile Camoufox. Bản trình duyệt được tự tải ở nền khi tạo profile Chrome đầu tiên, hoặc lúc mở profile nếu chưa có (cũng tải tay được bằng `python -m chrome_engine fetch`).
- Proxy dạng `host:port:user:pass` (định dạng thường gặp của nhà bán proxy) được chấp nhận ở mọi nơi nhập proxy, kể cả có tiền tố `socks5://`.
- Mở lại các tab đang mở khi profile được dừng (lưu vào `camoufox_data/<profile>/tabs.json` mỗi 2 giây khi tab thay đổi, chỉ `http`/`https`, tối đa 30 tab). Tắt bằng `MULTIFOX_RESTORE_TABS=false`.

### Sửa
- Rò rỉ DNS khi dùng proxy `socks5://`/`socks4://`: việc tra IP đi ra lúc mở profile và nút **Kiểm tra IP** từng phân giải tên miền bằng DNS của máy (lộ nhà mạng thật). Nay chuyển sang `socks5h://`/`socks4a://` để proxy phân giải. Bản thân trình duyệt không bị ảnh hưởng.
- Chế độ `HEADLESS=virtual` (server Linux) không còn bỏ sót tiến trình Xvfb khi profile mở lỗi (ví dụ proxy không vào được) hoặc khi runner bị kill cứng/crash. Runner tự quản lý màn hình ảo và ghi lại Xvfb nó đã bật (theo PID và thời điểm khởi động, trong thư mục tạm riêng của user) để launcher, hoặc lần mở sau, tắt đúng Xvfb đó.

## [2.2.0] - 2026-10-08

### Thêm
- Đặt cố định múi giờ (IANA) và ngôn ngữ (`vi-VN`) cho từng profile; để trống vẫn tự động theo IP.
- Nút **Kiểm tra IP**: đối chiếu IP đi ra với Cloudflare, ipinfo và ip-api, cảnh báo lệch quốc gia/múi giờ, IP datacenter, proxy dual-stack và ngôn ngữ ngẫu nhiên. Có trên app, web panel, REST API (`GET /profiles/{name}/ip-check`, `POST /proxy/geo-check`) và MCP (`check_profile_ip`).
- Hướng dẫn triển khai lên server Linux (`docs/DEPLOY.md`, `deploy/`) và các script e2e thủ công (`tests/e2e/`).

## [2.1.0] - 2026-10-08

### Thêm
- MCP server (27 tool) cho AI agent, qua stdio và qua HTTP tại `/mcp`.
- Web panel có token bảo vệ, xem và điều khiển màn hình trình duyệt từ xa.
- Server mode chạy ẩn trình duyệt (`python -m src.server`).
- Hộp thoại hướng dẫn kết nối MCP cho Claude Code, Cursor, VS Code và Claude Desktop.

### Sửa
- Server mode đọc đúng `MULTIFOX_HEADLESS` từ `.env`.

## [2.0.0] - 2026-10-08

Phát hành đầu tiên của MultiFox: vân tay cố định theo profile, proxy riêng, xuất/nhập cookie (JSON và Netscape), REST API, giao diện tiếng Việt/tiếng Anh.

[Unreleased]: https://github.com/Shakeelmaxud/multifox/compare/v2.4.0...HEAD
[2.4.0]: https://github.com/chienbm98/multifox/compare/v2.3.1...v2.4.0
[2.3.1]: https://github.com/chienbm98/multifox/compare/v2.3.0...v2.3.1
[2.3.0]: https://github.com/chienbm98/multifox/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/chienbm98/multifox/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/chienbm98/multifox/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/chienbm98/multifox/releases/tag/v2.0.0
