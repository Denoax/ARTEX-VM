#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ] || [ "$#" -ne 2 ]; then
    echo "usage: sudo install.sh <guest-admin-user> <artex-service-user>" >&2
    exit 2
fi

admin_user=$1
client_user=$2
for account in "$admin_user" "$client_user"; do
    case "$account" in
        ''|*[!a-zA-Z0-9_-]*) echo "invalid account name" >&2; exit 2 ;;
    esac
done
if [ "$admin_user" = ARTEX ]; then
    echo "guest admin must not use the ARTEX break-glass name" >&2
    exit 2
fi
getent passwd "$admin_user" >/dev/null
getent passwd "$client_user" >/dev/null
getent group sudo >/dev/null
if ! id -nG "$admin_user" | tr ' ' '\n' | grep -Fx sudo >/dev/null; then
    echo "guest admin must belong to the sudo group" >&2
    exit 2
fi

if ! getent group artex-pam >/dev/null; then
    groupadd --system artex-pam
fi
usermod -aG artex-pam "$client_user"

install -D -o root -g root -m 0755 "$(dirname "$0")/artex_pam_helper.py" /usr/local/libexec/artex-pam-helper
install -d -o root -g root -m 0755 /etc/pam.d
cat > /etc/pam.d/artex <<'EOF'
@include common-auth
@include common-account
EOF
chmod 0644 /etc/pam.d/artex

cat > /etc/artex-pam.env <<EOF
ARTEX_PAM_ADMIN_USER=$admin_user
ARTEX_PAM_ADMIN_GROUP=sudo
ARTEX_PAM_CLIENT_UID=$(id -u "$client_user")
ARTEX_PAM_SOCKET=/run/artex-pam/auth.sock
EOF
chown root:root /etc/artex-pam.env
chmod 0600 /etc/artex-pam.env

cat > /etc/systemd/system/artex-pam.service <<'EOF'
[Unit]
Description=ARTEX guest-local PAM verifier
After=systemd-user-sessions.service

[Service]
Type=simple
User=root
Group=root
EnvironmentFile=/etc/artex-pam.env
ExecStart=/usr/bin/python3 /usr/local/libexec/artex-pam-helper
RuntimeDirectory=artex-pam
RuntimeDirectoryMode=0710
Restart=on-failure
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
RestrictAddressFamilies=AF_UNIX

[Install]
WantedBy=multi-user.target
EOF
chmod 0644 /etc/systemd/system/artex-pam.service
systemctl daemon-reload
systemctl enable --now artex-pam.service
echo "ARTEX PAM bridge installed at /run/artex-pam/auth.sock for $admin_user (client: $client_user)"
