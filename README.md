<div align="center">

<picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/banner/artex-kali-vm-still.webp"><img src="docs/assets/banner/artex-kali-vm.webp" alt="ARTEX — Kali VM" width="100%"></picture>

# ARTEX Isolated VM

**A Virtual Machine Manager workflow for ARTEX, built by [Denoax](https://github.com/Denoax).**

Run the model on the host. Keep ARTEX's file edits and command execution inside a VM.

[See it in action](#see-it-in-action) · [How it works](#how-it-works) · [Set it up](#set-it-up) · [Original ARTEX](#original-artex)

</div>

## Why I made this

I wanted ARTEX to work like a coding agent with a whole virtual machine as its toolbox, while my local model continued using the host computer's compute. I also wanted the host dashboard to control the VM without giving that host installation the same file and shell tools as the guest.

This fork makes those roles explicit. The host ARTEX dashboard powers one configured libvirt VM. The ARTEX installation inside that VM handles the agent's tasks, files, and processes. A restricted VSOCK relay carries model requests to a local server on the host. The guest web login uses the guest Linux admin account, while the host controller has its own login.

## See it in action

These captures show the guest VM and the Life Tree task from my local setup. Names and private details are omitted from the public media.

| Guest VM desktop | Guest ARTEX workspace |
| :--- | :--- |
| ![Earlier capture of the guest VM desktop with the Life Tree file](docs/assets/vm-workspace/vm-desktop-live.png) | ![ARTEX workspace in the guest VM during the Life Tree task](docs/assets/vm-workspace/guest-workspace-live.png) |

The desktop image is an earlier genuine capture; the Life Tree file was independently verified on the guest again after it was taken. The sequence below uses selected genuine transcript frames. It shows the initial response, my correction, and the agent's follow-up. It is **not** a continuous screen recording.

![Selected real frames of the Life Tree prompt and guest ARTEX follow-up](docs/assets/vm-workspace/life-tree-demo.gif)

The file currently measures **1,463 bytes and 247 words**. It demonstrates writing and revising a file inside the VM, but it falls short of the prompt's 250–350-word target.

For the host side, this sanitized **sample-state** capture shows the power controls without exposing my VM name or account:

![Host ARTEX controller showing a sample running VM](docs/assets/vm-workspace/controller-banner.png)

The [visual walkthrough](docs/vm-workspace-architecture.md) also shows the stopped state and explains which machine handles each step.

## How it works

| Where | What runs there |
| --- | --- |
| **Host** | A controller-only ARTEX dashboard, a helper bound to one VM, the local model server, and the VSOCK relays. |
| **Guest VM** | ARTEX's coding agent, its database, the Linux admin account, and the files and processes the agent creates. |
| **Browser** | Separate host and guest dashboards on local loopback addresses. |

The host dashboard can start or stop its configured VM. It does not expose ARTEX task, chat, or workspace-write APIs. The guest dashboard is where I give the agent a task. Its file and shell tools run inside the VM; model inference happens on the host.

As a local proof, I asked the guest agent to create a story file named **the life tree** on the guest desktop. The file was verified inside the VM, with no matching file on the host desktop. The [architecture walkthrough](docs/vm-workspace-architecture.md) describes that validation and the trust boundaries in detail.

## Set it up

Start with the [ARTEX Isolated VM setup guide](docs/vm-workspace.md). It covers the Virtual Machine Manager guest, a secret-free bootstrap ISO, the host power helper, model and UI relays, and the controller-only Compose overlay. The [architecture walkthrough](docs/vm-workspace-architecture.md) explains the flow before you install it.

This is an opt-in example for a Linux host and one disposable VM. The public template has been checked with unit, build, and local integration tests, but it has not yet been installed end to end on a fresh host and guest. The guide lists the device, permission, and recovery steps that may differ on another machine.

The VM should have no network interface or shared host folder for the documented boundary. Model prompts still reach the host model server, and the host still controls VM power. The guest admin account can administer the whole guest, so use a VM you can restore.

## Original ARTEX

This is my VM-focused fork of [BaaRai/ARTEX](https://github.com/BaaRai/ARTEX), the community continuation of ARTEX originally by [Autumn-27](https://github.com/Autumn-27). The original project's README is preserved in [UPSTREAM_README.md](UPSTREAM_README.md), including its full feature list, standard installation methods, operations, and security guidance. The standard [installation guide](INSTALL.md) also remains available.

The ARTEX code and this fork are distributed under [AGPL-3.0](LICENSE). ARTEX is an offensive-security tool; use it only on systems you own or are authorized to test. See the [upstream license and disclaimer](UPSTREAM_README.md#license-and-disclaimer) and [security policy](SECURITY.md).
