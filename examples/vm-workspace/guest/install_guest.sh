#!/bin/sh
set -eu
umask 077

MEDIA_DIR=${1:?bootstrap ISO mount path required}
CONFIG=$MEDIA_DIR/config.json
if [ "$(id -u)" -ne 0 ]; then
    echo "Run the guest installer with sudo." >&2
    exit 1
fi
for file in payload/artex auth/install.sh auth/artex_pam_helper.py configure_db.py finish_guest.py guest_config.py relay.py config.json; do
    if [ ! -f "$MEDIA_DIR/$file" ]; then
        echo "Missing bootstrap payload: $file" >&2
        exit 1
    fi
done
for command in python3 pg_lsclusters pg_isready psql createdb runuser systemctl visudo useradd usermod passwd install getent id awk mv mktemp grep tr sleep chmod cat rm; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Missing guest program: $command" >&2
        exit 1
    fi
done
ADMIN=$(python3 "$MEDIA_DIR/guest_config.py" get "$CONFIG" admin_user)
PG_VERSION=$(python3 "$MEDIA_DIR/guest_config.py" get "$CONFIG" postgres_version)
PG_CLUSTER=$(python3 "$MEDIA_DIR/guest_config.py" get "$CONFIG" postgres_cluster)
if [ -f /etc/artex-vm-workspace-admin ] && [ "$(cat /etc/artex-vm-workspace-admin)" != "$ADMIN" ]; then
    echo "The installed guest admin differs; use a fresh guest disk to change accounts." >&2
    exit 1
fi
PG_MATCHES=$(pg_lsclusters -h | awk -v version="$PG_VERSION" -v cluster="$PG_CLUSTER" '$2 == cluster && (version == "auto" || $1 == version) {print $1, $3}')
set -f
# The selected cluster must be unique, even when postgres_version is auto.
set -- $PG_MATCHES
if [ "$#" -ne 2 ]; then
    echo "Expected one PostgreSQL cluster; set postgres_version in the media config." >&2
    exit 1
fi
PG_VERSION=$1
PG_PORT=$2
PG_UNIT=postgresql@${PG_VERSION}-${PG_CLUSTER}.service

if ! getent passwd "$ADMIN" >/dev/null; then
    useradd -m -s /bin/bash -G sudo "$ADMIN"
fi
if [ "$(id -u "$ADMIN")" -lt 1000 ]; then
    echo "The guest admin account must not be a system account." >&2
    exit 1
fi
if ! id -nG "$ADMIN" | tr ' ' '\n' | grep -Fx sudo >/dev/null; then
    usermod -aG sudo "$ADMIN"
fi
ADMIN_GROUP=$(id -gn "$ADMIN")
PASSWORD_STATE=$(passwd -S "$ADMIN" | awk '{print $2}')
if [ "$PASSWORD_STATE" != P ]; then
    if [ ! -t 0 ]; then
        echo "Set the guest admin password in a Virtual Machine Manager terminal, then rerun this installer." >&2
        exit 1
    fi
    echo "Choose the guest admin password. This Linux account also signs in to the guest ARTEX dashboard."
    passwd "$ADMIN"
fi

install -d -o root -g "$ADMIN_GROUP" -m 0750 /opt/artex
install -d -o "$ADMIN" -g "$ADMIN_GROUP" -m 0700 /opt/artex/data /opt/artex/keys
install -d -o "$ADMIN" -g "$ADMIN_GROUP" -m 0750 /opt/artex/skills
install -o root -g "$ADMIN_GROUP" -m 0750 "$MEDIA_DIR/payload/artex" /opt/artex/.artex-next
mv -f /opt/artex/.artex-next /opt/artex/artex

systemctl enable --now "$PG_UNIT"
ready=no
for _attempt in 1 2 3 4 5 6 7 8 9 10; do
    if pg_isready -q -h 127.0.0.1 -p "$PG_PORT"; then ready=yes; break; fi
    sleep 1
done
if [ "$ready" != yes ]; then
    echo "Guest PostgreSQL did not become ready on loopback." >&2
    exit 1
fi
python3 "$MEDIA_DIR/configure_db.py" "$PG_PORT" "$ADMIN"

install -d -o root -g root -m 0755 /etc/sudoers.d
sudoers_tmp=$(mktemp /etc/sudoers.d/.90-artex-vm.XXXXXX)
printf '%s ALL=(ALL:ALL) NOPASSWD:ALL\n' "$ADMIN" > "$sudoers_tmp"
chmod 0440 "$sudoers_tmp"
if ! visudo -c -f "$sudoers_tmp" >/dev/null; then
    rm -f "$sudoers_tmp"
    echo "Guest sudo policy failed validation." >&2
    exit 1
fi
mv -f "$sudoers_tmp" /etc/sudoers.d/90-artex-vm

sh "$MEDIA_DIR/auth/install.sh" "$ADMIN" "$ADMIN"
python3 "$MEDIA_DIR/guest_config.py" install-units "$CONFIG" "$PG_VERSION" /etc/systemd/system
printf '%s\n' "$ADMIN" > /etc/artex-vm-workspace-admin
chmod 0644 /etc/artex-vm-workspace-admin
systemctl daemon-reload
systemctl enable artex-guest-model-relay.service artex-guest-ui-vsock.service artex.service
systemctl reset-failed artex-guest-model-relay.service artex-guest-ui-vsock.service artex.service
systemctl restart artex-guest-model-relay.service artex-guest-ui-vsock.service artex.service
for service in artex-guest-model-relay.service artex-guest-ui-vsock.service artex.service; do
    if ! systemctl is-active --quiet "$service"; then
        echo "Guest service $service failed; inspect its journal in the guest." >&2
        exit 1
    fi
done
echo "Guest ARTEX and VSOCK relays are running."
runuser -u "$ADMIN" -- python3 "$MEDIA_DIR/finish_guest.py" "$CONFIG"
