# How ARTEX Isolated VM works

ARTEX Isolated VM runs a small controller on the host and the coding agent inside one Virtual Machine Manager guest. The host controller can start or stop that VM. The guest ARTEX process writes files and runs commands on the guest disk. A local model server uses host compute, with model requests carried over a restricted VSOCK relay.

The [installation guide](vm-workspace.md) has the commands. This page explains the boundaries, the screens, and why the setup uses them.

## Visual tour

![Controller dashboard with the VM shut off](assets/vm-workspace/controller-stopped.png)

With the VM shut off, the host dashboard offers a **Start VM** control. Task and file tools are unavailable on this host dashboard.

![Controller dashboard with the VM running](assets/vm-workspace/controller-banner.png)

When the VM is running, **Open guest ARTEX** leads to the separate guest dashboard. The three sections below the VM status describe the power controller, guest tools, and host model relay.

![Sample empty guest ARTEX dashboard](assets/vm-workspace/guest-dashboard.png)

The guest dashboard has the normal ARTEX chat, task, and workspace navigation. This capture shows a sample empty state; it is not a capture of the operator's guest data.

![Illustrated transition from a stopped VM to the guest workspace](assets/vm-workspace/power-to-workspace.gif)

The images use sample VM state and contain no local credentials or machine identifiers. The animation demonstrates the interface; it does not stand in for a live VM power test.

## Live proof: the Life Tree file

The captures below come from a real guest ARTEX task. The prompt asked the agent to write a story about a tree of life in a file named `the life tree` on the VM desktop. Its first result used a different filename; a follow-up in the same guest conversation corrected the name and verified the file.

![Selected frames from the real guest ARTEX Life Tree conversation](assets/vm-workspace/life-tree-demo.gif)

The GIF contains two selected frames from the existing guest chat transcript: the prompt and first result, then the correction and verification. It is not a continuous screen recording. Local account names and paths were replaced with generic text for the capture.

![Guest ARTEX chat after the Life Tree file was verified](assets/vm-workspace/guest-workspace-live.png)

The guest ARTEX screenshot shows the actual task conversation after verification.

![Kali guest desktop with the Life Tree story file](assets/vm-workspace/vm-desktop-live.png)

The Kali desktop image was captured during an earlier unlocked session. A later independent QEMU guest-agent check confirmed that `the life tree` still existed on the guest desktop: 1,463 bytes and 247 words. There was no matching file on the host desktop. The original prompt requested 250–350 words, so this run demonstrates guest file creation and execution but missed that length target by three words.

## Where each part runs

```mermaid
flowchart LR
    Browser[Browser]

    subgraph Host[Host computer]
        Controller[ARTEX controller-only dashboard]
        Helper[Fixed-VM power helper]
        Libvirt[libvirt and Virtual Machine Manager]
        HostUI[Loopback UI relay]
        HostModel[Model relay with host-held token]
        Model[Local model server on host compute]
    end

    subgraph Guest[Virtual machine]
        GuestUI[Guest ARTEX dashboard and agent]
        PAM[Guest PAM verifier]
        DB[Guest PostgreSQL]
        GuestModel[Guest loopback model relay]
        Files[Guest files and processes]
    end

    Browser -->|host login on loopback| Controller
    Controller -->|private Unix socket| Helper
    Helper -->|fixed name and UUID| Libvirt
    Browser -->|guest login on loopback| HostUI
    HostUI -->|VSOCK| GuestUI
    GuestUI -->|guest account check| PAM
    GuestUI --> DB
    GuestUI -->|file and shell tools| Files
    GuestUI -->|local model HTTP| GuestModel
    GuestModel -->|VSOCK| HostModel
    HostModel -->|allowed paths and injected token| Model
```

| Component | Responsibility | Boundary |
| --- | --- | --- |
| Host ARTEX controller | Authenticates its own dashboard user and shows VM power/status. | Controller mode registers no task, chat, workspace-write, or LLM routes and does not start agent workers. |
| Power helper | Starts, gracefully shuts down, or force-stops one VM. | It accepts only those actions over a private Unix socket and rechecks the VM name and UUID. |
| Guest ARTEX | Runs the coding agent, file tools, and shell commands. | Its processes run in the guest OS. The admin account may administer the entire guest. |
| Guest PAM verifier | Uses the guest Linux admin password for guest web sign-in. | It accepts requests from the guest ARTEX service user through a private socket. A password change invalidates existing sessions. |
| UI relay | Makes the guest dashboard available on host loopback. | It forwards the guest dashboard and its APIs over VSOCK. Guest authentication still protects those APIs; the relay has no file or command handler of its own. |
| Model relay | Sends guest model requests to the host model server. | It checks the live VM identity and CID, allows specific model HTTP paths, and adds the host-held token. |
| Local model server | Performs inference using host compute. | It sees the prompts and responses sent for inference. It is not a guest file tool. |

The guest Linux account and guest web login use the same username and password, with separate OS and browser sessions. The **host controller has a separate login** because it is a different ARTEX installation with a different job and database.

## A request from power-on to a written file

```mermaid
sequenceDiagram
    actor Operator
    participant Host as Host controller
    participant Helper as VM power helper
    participant Hypervisor as libvirt
    participant Guest as Guest ARTEX
    participant PAM as Guest PAM
    participant GuestRelay as Guest model relay
    participant Relay as Host model relay
    participant Model as Local model

    Operator->>Host: Start configured VM
    Host->>Helper: start over private socket
    Helper->>Hypervisor: verify identity, then start
    Hypervisor-->>Host: VM running
    Operator->>Guest: Open guest dashboard and sign in
    Guest->>PAM: verify guest Linux credential
    PAM-->>Guest: account fingerprint
    Operator->>Guest: Ask agent to create a file
    Guest->>GuestRelay: local model HTTP request
    GuestRelay->>Relay: forward over VSOCK
    Relay->>Model: forward with host-held token
    Model-->>Guest: response through both relays
    Guest->>Guest: write and verify file on guest disk
    Guest-->>Operator: report result
```

The host dashboard cannot execute the last file-write step: its controller route table has no agent or workspace API. In the guest, file tools stay within the conversation workspace. When an operator requests an absolute path elsewhere in the **guest**, the agent can use its shell tool.

## How the implementation was put together

1. **Split the dashboard roles.** `ARTEX_VM_CONTROLLER_ONLY=1` selects a small host route table before model, tools, task restoration, and scheduling start. The [Compose overlay](../docker-compose.vm.yml) enables this mode and profiles the runner off. The normal Compose file retains its runner.
2. **Bound power control to one VM.** The [host helper](../examples/vm-workspace/host/vm_control.py) reads its VM name and UUID from operator configuration. Browser requests carry only `start`, `shutdown`, or `force_off`; they cannot choose a domain or command.
3. **Keep execution in the guest.** The [guest bootstrap](../examples/vm-workspace/guest/) installs ARTEX, PostgreSQL, an admin Linux account, and a PAM bridge. The guest coding agent runs shell and file tools against the guest disk. This intentionally gives the agent guest-wide privileges.
4. **Use host compute through narrow relays.** The [VSOCK relay](../examples/vm-workspace/relay.py) carries guest UI and local model traffic. The guest profile uses an OpenAI-compatible HTTP format; no OpenAI cloud API key is needed. The host model key remains in an owner-only host file.
5. **Package a repeatable setup.** The bootstrap ISO contains a matching ARTEX executable, scripts, a validated credential-free config, and a manifest. The public [setup guide](vm-workspace.md) documents build, install, reset, and update steps without copying local passwords, VM IDs, disks, or model files.

The local proof followed that same order: restrict the host API, bind guest web sign-in to its Linux admin account, connect the guest to host inference, then ask the guest agent to write and verify a sample file. Only after those checks did we extract generic scripts and UI for the reusable example. The public source and visuals use sample data; the VM disk, private desktop capture, and credentials are not part of it.

## What the boundary does and does not cover

The documented VM has no guest network interface or shared host folder. VSOCK and the QEMU guest-agent channel are intentional host/guest links. The host still handles model inference, can see prompt content sent to its model server, and controls VM power. The guest admin account has passwordless sudo so the agent can use the full VM as a toolbox. Use a disposable VM for work you can restore.

The local validation covered the host's restricted API, guest dashboard reachability, and an agent-created sample text file on the guest desktop with no corresponding host desktop file. Go, web, Python, ISO, and service-unit checks also passed. The public kit **has not been installed end to end on a fresh machine**, and live power transitions were not part of that validation. See the [installation guide](vm-workspace.md#reset-update-and-limits) for operating and recovery notes.
