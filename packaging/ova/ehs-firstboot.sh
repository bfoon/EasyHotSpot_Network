#!/bin/sh
# First boot of an imported OVA: fresh keys, fresh secrets, forced admin password change hint.
set -e
[ -f /etc/easyhotspot/.firstboot ] || exit 0
dpkg-reconfigure -f noninteractive openssh-server || ssh-keygen -A
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=easyhotspot" \
  -keyout /etc/easyhotspot/tls/key.pem -out /etc/easyhotspot/tls/cert.pem 2>/dev/null
chmod 0600 /etc/easyhotspot/tls/key.pem
NEW=$(openssl rand -hex 32)
sed -i "s/^EHS_SECRET_KEY=.*/EHS_SECRET_KEY=$NEW/" /etc/easyhotspot/ehs.env
rm -f /etc/easyhotspot/.firstboot
systemctl restart ehs-web ehs-worker ehs-worker-fast ehs-beat nginx
# every copy of this image gets a key of its own for the setup gate
ehs gate close >/dev/null 2>&1 || true
ehs gate open >/dev/null 2>&1 || true
KEY="$(ehs gate 2>/dev/null | grep -oE '[A-Z0-9]{3}-[A-Z0-9]{3}' | head -1)"
cat > /etc/issue <<ISSUE
EasyHotSpot appliance — web UI on this box's IP. Its first page asks for this key: ${KEY:-run  sudo ehs gate}
ISSUE
