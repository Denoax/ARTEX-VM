# ARTEX Isolated VM

This opt-in setup runs two ARTEX dashboards. The host dashboard at `http://localhost:8787` controls power for one configured libvirt VM. The guest dashboard runs inside that VM and reaches the host browser through a loopback TCP/VSOCK relay, normally at `http://localhost:18787`. The model server uses host compute; the guest ARTEX process edits files and runs commands inside the VM. Use these steps in place of the standard Docker quick start when you want the VM boundary.

For a visual tour of the screens, trust boundaries, and implementation choices, see [How ARTEX Isolated VM works](vm-workspace-architecture.md).

```mermaid
flowchart LR
    Browser -->|8787, host login| Controller[Host ARTEX controller]
    Controller -->|private Unix socket| Power[Fixed VM power helper]
    Power -->|libvirt qemu:///session| VM[Virtual Machine Manager VM]
    Browser -->|18787, guest login| HostUI[Host UI relay]
    HostUI -->|VSOCK| GuestUI[Guest ARTEX]
    GuestUI -->|file and shell tools| GuestDisk[Guest disk and processes]
    GuestUI -->|local model HTTP| GuestModel[Guest model relay]
    GuestModel -->|VSOCK| HostModel[Host model relay]
    HostModel -->|authenticated loopback HTTP| Inference[Local model server on host]
```

The guest login uses the **same username and password as its Linux admin account** through the guest PAM helper. The host controller has its own ARTEX login. The two dashboards do not share a credential or session. The model profile's `openai` format means an OpenAI-compatible local HTTP API; this example does not require an OpenAI cloud key.

## What you need

- A Linux host with Virtual Machine Manager, libvirt `qemu:///session`, Python 3, `virsh`, Docker Compose, `xorriso`, and a local OpenAI-compatible model server. The VM must support virtio VSOCK.
- A Debian-family guest with Python 3, `sudo` (including `visudo`), PostgreSQL, `postgresql-common` (`pg_lsclusters`), and `qemu-guest-agent` installed before removing the guest network interface. Keep a terminal available in Virtual Machine Manager for password setup.
- A Linux ARTEX executable from the same checkout as this example. Build one with the repository's [single-binary instructions](../UPSTREAM_README.md#option-4-build-the-single-binary-from-source), or use a matching release binary.
- One VM controlled by the same unprivileged host user that runs Virtual Machine Manager. These examples use `qemu:///session`. Other libvirt URIs need equivalent access and must be configured consistently in the helper and relays.

## 1. Prepare the VM in Virtual Machine Manager

Install the guest OS and the packages above while package access is available. Enable its guest agent:

```sh
sudo systemctl enable --now qemu-guest-agent
```

For an unprivileged `qemu:///session` VM, check that the **host VM owner** can read and write `/dev/kvm` and `/dev/vhost-vsock` before enabling VSOCK:

```sh
for device in /dev/kvm /dev/vhost-vsock; do
  if [ ! -r "$device" ] || [ ! -w "$device" ]; then echo "Check VM owner access: $device"; fi
done
```

If either check fails, arrange access for that user through your distribution's KVM/VSOCK group, udev rule, or device ACL, then start the VM again. Group changes may require a new login session. Avoid making either device world-writable.

Shut down the VM. In Virtual Machine Manager, open its hardware details and add a **virtio VSOCK** device and a **QEMU guest agent channel** if they are absent. The corresponding libvirt XML inside `<devices>` is:

```xml
<vsock model='virtio'><cid auto='yes'/></vsock>
<channel type='unix'>
  <target type='virtio' name='org.qemu.guest_agent.0'/>
</channel>
```

Remove the VM's network interface and any shared folders/host directory mounts before using it as the workspace. Confirm this in the same `qemu:///session` connection:

```sh
VM_NAME='your-vm-name'
virsh -c qemu:///session domuuid "$VM_NAME"
virsh -c qemu:///session dumpxml "$VM_NAME" | grep -E '<(vsock|interface|filesystem|channel)'
```

The result should include VSOCK and the guest-agent channel, with no `<interface>` or `<filesystem>` device. The power helper uses the guest agent for graceful shutdown when available and falls back to ACPI. `force_off` is an explicit hard power cut.

## 2. Build secret-free guest media on the host

Copy [config.example.json](../examples/vm-workspace/guest/config.example.json) to a local JSON file and set the guest admin username, model alias, ports, and PostgreSQL cluster version as needed. `postgres_version: "auto"` requires exactly one matching cluster name, normally `main`. `model_base_url` must be the guest loopback relay URL with the same port as `guest_model_port`. `guest_url` is the address the **host browser** will use for the guest panel and should match `ARTEX_VM_GUEST_URL` in the host Compose overlay.

The default VSOCK ports are model `18084` and guest UI `18787`. If you change them, set `ARTEX_MODEL_VSOCK_PORT` and `ARTEX_UI_VSOCK_PORT` in the host relay environment to match. If you change the guest browser port in `guest_url`, also set `ARTEX_UI_TCP_PORT` to that port and `ARTEX_VM_GUEST_URL` to the same URL in the host Compose overlay. `model_name` must match the alias accepted by your local model server. The name in `model_profile_name` is only a dashboard label.

```sh
cd /path/to/ARTEX
mkdir -p "$HOME/.config/artex-vm" "$HOME/.cache/artex-vm"
cp examples/vm-workspace/guest/config.example.json "$HOME/.config/artex-vm/guest.json"
${EDITOR:-vi} "$HOME/.config/artex-vm/guest.json"
python3 examples/vm-workspace/guest/guest_config.py check "$HOME/.config/artex-vm/guest.json"
python3 examples/vm-workspace/guest/build_media.py \
  --config "$HOME/.config/artex-vm/guest.json" \
  --artex-binary /absolute/path/to/artex-linux-binary \
  --output "$HOME/.cache/artex-vm/artex-bootstrap.iso"
```

The builder rejects unknown JSON fields, including password and API-key fields. Its ISO contains only the executable, scripts, and nonsecret settings; it never reads the Linux password or the host model key. `MANIFEST.json` detects accidental payload corruption. It is a checksum inside the ISO, not a signature or independent proof of source authenticity. Review the binary and scripts before installing them into a trusted VM.

With the VM shut off, attach the ISO as a **read-only CD-ROM** in Virtual Machine Manager. Keep the ISO on a host path that the `qemu:///session` process can read. Verify that the CD-ROM has `<readonly/>` in `virsh -c qemu:///session dumpxml "$VM_NAME"`.

## 3. Install inside the guest

Start the VM in Virtual Machine Manager and use its guest terminal. A CD-ROM is typically `/dev/sr0`; check `lsblk` and adjust if yours differs.

```sh
sudo mkdir -p /mnt/artex-bootstrap
sudo mount -o ro /dev/sr0 /mnt/artex-bootstrap
sudo sh /mnt/artex-bootstrap/restore.sh check
sudo sh /mnt/artex-bootstrap/restore.sh full
```

The installer creates the configured Linux admin user if needed, prompts locally for its password, configures guest-local PostgreSQL, installs the ARTEX and PAM services, and starts the two guest VSOCK relays. It prompts for the **same guest password** once more to sign in and create the local-model profile and coding agent. The database password is generated inside the VM and stored at `/opt/artex/config.json` with owner-only permissions. Neither password is put on the ISO.

The default coding agent is `vm_coder`, and new guest chats select it automatically. Its shell and file tools run in the guest process. File tools work in the conversation workspace; Bash can use explicit guest paths and guest-only sudo for root changes. Rerunning `restore.sh full` updates the executable and services while preserving existing guest data and an edited coding-agent prompt. It refreshes the named model profile from the ISO config. Changing the admin username on an already installed disk is refused; use a fresh guest disk for that change.

Useful guest checks:

```sh
systemctl status artex.service artex-pam.service artex-guest-model-relay.service artex-guest-ui-vsock.service
curl -fsS http://127.0.0.1:8787/api/health
```

The second command assumes the default `guest_ui_port`. If profile setup fails after the services start, fix the reported service and rerun `sudo sh /mnt/artex-bootstrap/restore.sh full` from the guest terminal.

## 4. Connect the host relays and power controller

The host model server must listen on host loopback and implement the OpenAI-compatible endpoints used by ARTEX. Set its model alias to the configured `model_name`. The host model relay always requires a key file stored **only on the host**, owned by the host user, regular, and mode `0600`. If your local server checks bearer tokens, put its token in that file. If it ignores authentication, use a locally generated random token. The guest receives a fixed placeholder; the host relay replaces that authorization header before forwarding an allowed model request.

Create the host key file before starting the relay. For a local server that ignores authorization, a random relay value is sufficient. For a server that checks authorization, edit the file to contain that server's actual key.

```sh
install -d -m 0700 "$HOME/.config/artex-vm"
umask 077
python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$HOME/.config/artex-vm/model.key"
chmod 0600 "$HOME/.config/artex-vm/model.key"
```

Install the included [host service templates](../examples/vm-workspace/host/systemd/) for the same user that owns the `qemu:///session` VM:

```sh
cd /path/to/ARTEX
install -d -m 0700 "$HOME/.config/artex-vm" "$HOME/.local/state/artex-vm-control"
install -d -m 0755 "$HOME/.local/libexec/artex-vm" "$HOME/.config/systemd/user"
install -m 0755 examples/vm-workspace/relay.py "$HOME/.local/libexec/artex-vm/relay.py"
install -m 0755 examples/vm-workspace/host/vm_control.py "$HOME/.local/libexec/artex-vm/vm_control.py"
install -m 0644 examples/vm-workspace/host/systemd/*.service "$HOME/.config/systemd/user/"
install -m 0600 examples/vm-workspace/host/host.env.example "$HOME/.config/artex-vm/host.env"
${EDITOR:-vi} "$HOME/.config/artex-vm/host.env"
systemctl --user daemon-reload
systemctl --user enable --now artex-vm-control.service artex-vm-model-relay.service artex-vm-ui-relay.service
```

In `host.env`, replace every placeholder. Use `virsh -c qemu:///session domuuid "$VM_NAME"` to get the UUID and put that **specific VM's** name and UUID in `ARTEX_VM_NAME` and `ARTEX_VM_UUID`. Set `ARTEX_VM_HELPER_SOCKET` to an absolute path inside the private control directory, such as `$HOME/.local/state/artex-vm-control/control.sock` after expanding `$HOME` to its real path. `ARTEX_MODEL_HOST` and `ARTEX_MODEL_PORT` point to the **host** model server. `ARTEX_MODEL_KEY_FILE` points to the owner-owned `0600` key file. Set the relay port variables to match the guest config. The key itself must not go in `host.env`, a shell command line, the ISO, or the repository. Verify with:

```sh
systemctl --user status artex-vm-control.service artex-vm-model-relay.service artex-vm-ui-relay.service
ls -l "$HOME/.local/state/artex-vm-control/control.sock"
curl -fsS http://127.0.0.1:18787/api/health
```

The fixed VM name and UUID are checked by the power helper on every request. Host relays also verify the live VM identity and VSOCK CID. The controller API can request `start`, graceful `shutdown`, or explicit `force_off`; it cannot choose another VM or issue guest file or shell commands.

## 5. Start the host controller dashboard

The opt-in [docker-compose.vm.yml](../docker-compose.vm.yml) overlay enables controller-only mode. Point the read-only socket bind at the directory containing `control.sock`, and use the same guest browser URL as the config file:

```sh
cd /path/to/ARTEX
test -f .env || cp .env.example .env
${EDITOR:-vi} .env
export ARTEX_VM_CONTROL_HOST_DIR="$HOME/.local/state/artex-vm-control"
export ARTEX_VM_GUEST_URL=http://localhost:18787
docker compose -f docker-compose.yml -f docker-compose.vm.yml config >/dev/null
docker compose -f docker-compose.yml -f docker-compose.vm.yml up -d
```

Set unique `POSTGRES_PASSWORD` and `ARTEX_RUNNER_TOKEN` values in `.env` before these commands. Base Compose requires both during configuration, even though the VM overlay keeps the runner service off.

Open `http://localhost:8787` for the host controller. Its power controls operate on the configured VM only. Open `http://localhost:18787` for the guest dashboard once the VM is running. Sign in there using the guest Linux admin username and password. Controller-only mode prevents new host ARTEX tasks from invoking the host runner; it does not erase or migrate any older host ARTEX data.

On a new host installation, open `http://localhost:8787/setup` in a browser and enter the one-time token shown by `docker compose -f docker-compose.yml -f docker-compose.vm.yml logs artex | grep 'Setup token'`. Set a separate host dashboard password there. `/setup` is a browser path, not a shell command.

## Reset, update, and limits

- **Reset a disposable guest:** shut it down, restore its base disk or recreate it in Virtual Machine Manager, keep the read-only bootstrap ISO attached, and run `restore.sh full` in its terminal. The guest-local database, files, agent edits, and guest password are lost with the old disk.
- **Update ARTEX:** build a new executable and ISO. Shut down the VM, replace the CD-ROM ISO in Virtual Machine Manager, start it, and rerun `restore.sh full`. Preserve the old ISO until the update has been checked. The installer reuses the existing guest database secret on the same disk.
- **Guest privilege:** `ARTEX_SANDBOX=off`, `ARTEX_ALLOW_UNISOLATED=1`, and `NOPASSWD:ALL` deliberately let guest ARTEX commands administer the **whole guest**. Treat its tasks, prompts, and code as privileged within that VM. The VM boundary and absence of NIC/shared folders are the containment layer. This setup is unsuitable for a VM that holds data you cannot afford to lose.
- **Host trust:** inference and prompt processing occur on the host GPU/model server, so prompt content crosses VSOCK to the host and may enter host model logs or caches. The host also runs the power helper and browser relay. The guest ARTEX file and shell tools remain inside the VM; this is not a guarantee against hypervisor/device vulnerabilities or a malicious host owner. VSOCK and the QEMU guest-agent channel are intentional host/guest communication paths, even with the NIC removed.
- **Network changes:** adding a guest NIC, host shared folder, or broad relay changes the isolation properties. The example relays bind browser/model TCP to host or guest loopback; the model relay accepts a narrow set of HTTP paths. Keep the controller and guest panels on loopback unless you add an access policy suited to your environment.

The scripts and relays have syntax and unit checks. The public template has **not** been exercised end to end on a fresh host and VM; package versions, libvirt permissions, and guest device names may require local adjustments.
