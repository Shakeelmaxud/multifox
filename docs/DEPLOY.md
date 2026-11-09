# Triển khai MultiFox lên VPS (Ubuntu 24.04)

Chạy MultiFox ở chế độ server (API, web panel, MCP) phía sau nginx có HTTPS, dưới một user hệ thống riêng. Cổng 8000 chỉ nghe trên `127.0.0.1`; mọi truy cập từ ngoài đi qua nginx và cần API token.

## 1. Gói hệ thống và user riêng

```bash
apt-get update
apt-get install -y git python3-venv xvfb libgtk-3-0t64 libx11-xcb1 libasound2t64 \
  libdbus-glib-1-2 certbot python3-certbot-nginx
useradd --system --create-home --home-dir /opt/multifox --shell /usr/sbin/nologin multifox
```

Ubuntu 22.04: dùng `libgtk-3-0` và `libasound2` (không có hậu tố `t64`).

## 2. Code, thư viện, trình duyệt

```bash
runuser -u multifox -- bash -c '
cd /opt/multifox
git clone https://github.com/Shakeelmaxud/multifox.git app
cd app
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m camoufox fetch
'
```

## 3. Cấu hình

```bash
TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
cat > /opt/multifox/app/.env <<EOF
MULTIFOX_API_TOKEN=$TOKEN
MULTIFOX_HEADLESS=virtual
MULTIFOX_API_HOST=127.0.0.1
MULTIFOX_API_PORT=8000
EOF
chown multifox:multifox /opt/multifox/app/.env && chmod 600 /opt/multifox/app/.env
chmod 750 /opt/multifox
echo "Token: $TOKEN"   # lưu vào trình quản lý mật khẩu
```

## 4. Service

```bash
cp deploy/multifox.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now multifox
curl -s http://127.0.0.1:8000/api/v1/info    # "headless":"virtual", "auth_required":true
```

## 5. nginx + HTTPS

Xem [deploy/nginx-multifox.conf](../deploy/nginx-multifox.conf). Nếu máy đã có nginx phục vụ site khác, chỉ thêm file site mới, chạy `nginx -t` trước khi reload, và không bật firewall khi chưa kiểm tra các dịch vụ đang chạy.

Kiểm tra:

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://<domain>/                  # 200
curl -s -o /dev/null -w "%{http_code}\n" https://<domain>/api/v1/profiles   # 401
curl -s -m 5 http://<ip>:8000/ || echo "8000 đóng với Internet (đúng)"
```

## Cập nhật

```bash
runuser -u multifox -- git -C /opt/multifox/app pull
systemctl restart multifox
```

Chạy `git` bằng root trên thư mục của user `multifox` sẽ bị từ chối ("dubious ownership"), nên luôn dùng `runuser`.

## Lưu ý về IP của VPS

IP của VPS thuộc dải datacenter. Cloudflare và nhiều trang khác nhận ra điều này, nên dù vân tay sạch và múi giờ khớp IP, Turnstile thường vẫn hiện checkbox thay vì tự qua. Profile chạy trên VPS nên dùng proxy residential hoặc 4G; nút **Kiểm tra IP** trong hộp thoại profile sẽ cảnh báo khi IP bị gắn nhãn datacenter/hosting.
