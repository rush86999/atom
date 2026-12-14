# Firecracker Host Setup — Mini-App MicroVM Runtime

Production mini apps execute in Firecracker microVMs. Docker builds the
root filesystem images on the host. The operator provisions those images
before the production API can run the app.

> **Developing on a MacBook?** Firecracker requires Linux KVM and cannot run
> on macOS. For local development there is an explicitly opt-in, DEV-ONLY
> `ATOM_MINIAAP_RUNTIME=docker-dev` mode (same guest agent + protocol in a
> Docker container; refused in production) — see
> [MINIAPP_LOCAL_DEV.md](./MINIAPP_LOCAL_DEV.md). Production still requires
> the microVM host provisioned below.

## Verified host and restart

A disposable Ubuntu 24.04 x86-64 runner with KVM booted two Firecracker
v1.18.0 guests using Atom's base image and a pinned Firecracker quickstart
kernel. Both guests returned their expected state, with distinct VM IDs.
[Hosted guest smoke](https://github.com/rush86999/atom/actions/runs/47974831043).

A follow-up test created, published, and installed a mini app through Atom's
API. One guest persisted its counter. A fresh API process read that value, and
a fresh guest advanced it. The test verified the two process IDs and two VM
IDs. [Hosted API restart test](https://github.com/rush86999/atom/actions/runs/47979116372).

The December 13 diagnostic ran from source commit `5dde720a` with a
branch-only workflow and test. Two guests returned distinct VM IDs. A
generated inventory controller retained its records across a fresh API
process and continued in a fresh guest.
[Generated inventory restart test](https://github.com/rush86999/atom/actions/runs/49173941814).

This verifies the tested x86-64 KVM configuration and API restart path. ARM64,
the browser journey, and production load and recovery remain separate checks.

## 1. Host requirements

- **Linux** with hardware virtualization. The account running Atom needs read and write access to `/dev/kvm`.
- The **firecracker** binary on `PATH` (download from the [Firecracker
  releases](https://github.com/firecracker-microvm/firecracker/releases)).
- A **`vmlinux`** kernel image (download a generic x86_64/arm64 kernel).
- A base **ext4 rootfs template** (built with `--base` below).
- **e2fsprogs** (`mkfs.ext4` and `e2fsck`) and **Docker** for rootfs construction.

## 2. Environment

| Var | Meaning | Default |
|---|---|---|
| `FIRECRACKER_KERNEL_IMAGE` | path to `vmlinux` | (none — required) |
| `FIRECRACKER_ROOTFS_TEMPLATE` | base ext4 rootfs (no-deps apps) | `./data/firecracker/miniapp-base.ext4` |
| `MINIAPP_ROOTFS_DIR` | per-app rootfs images | `./data/mini_app_rootfs/` |
| `ATOM_MINIAAP_RUNTIME` | must be `firecracker` | `firecracker` |
| `ATOM_MINIAAP_GUEST_PORT` | guest vsock port | `5050` |
| `ATOM_SANDBOX_VM_MEM_MB` | VM memory (MiB) | `256` |
| `ATOM_SANDBOX_VM_VCPUS` | VM vCPUs | `1` |
| `ATOM_SANDBOX_VM_BOOT_TIMEOUT_SECONDS` | boot timeout | `5` |

## 3. Build the base template (once)

Run the shell commands in this guide from the repository's `backend/` directory.

```bash
scripts/build_miniapp_rootfs.sh --base
# → data/firecracker/miniapp-base.ext4 (Python 3.11 + vsock guest agent)
```

Rebuild images produced by earlier builders before using this runner. The builder validates the replacement image before publishing it and preserves an existing image if the build fails.

## 4. Build a per-app rootfs (after authoring an app with dependencies)

```bash
scripts/build_miniapp_rootfs.sh <app_id>
# → data/mini_app_rootfs/miniapp-<app_id>.ext4
```

`publish` fails closed unless this rootfs exists. A dependency change clears
`runtime_image`, forcing a rebuild before the next publish.

## 5. How a run works

1. The runner writes a Firecracker `config.json`:
   - `boot-source`: `kernel_image_path` + `boot_args`
     `console=ttyS0 reboot=k panic=1 pci=off init=/opt/atom-guest/agent.py miniapp_port=5050`.
   - `drives`: the app rootfs, `is_root_device=true`, `is_read_only=true`.
   - `vsock`: `{guest_cid: 3, uds_path: <run_dir>/vsock.sock}`.
2. Before starting Firecracker, the runner listens on
   `<run_dir>/vsock.sock_<guest_port>` for the [guest-initiated connection](https://github.com/firecracker-microvm/firecracker/blob/main/docs/vsock.md#guest-initiated-connections).
3. The kernel starts the image's executable wrapper, which loads the guest
   agent with the image's absolute Python path. The agent connects to host CID 2
   and receives one JSON execution request. The same connection carries any
   integration callbacks and the final result, including the structured state
   envelope when the logic returns state.
4. Atom applies authorized state and storage updates on the host. The runner
   stops the VM and removes its temporary sockets after the run.

## 6. Security hardening

- **Read-only rootfs** — the guest cannot mutate its own filesystem.
- **No network** — no tap devices; egress is not configured for mini apps.
- **No host mounts** — all storage is host-mediated via `MiniAppStorage`.
- **Seccomp** — Firecracker applies default-deny seccomp filters.
- **Non-root user** — the guest agent runs as `app`, not root.

## 7. Real-boot smoke procedure (Linux/KVM host)

```bash
# 1. Build the base template
scripts/build_miniapp_rootfs.sh --base

# 2. Scaffold + author an app (declares e.g. pandas) via POST /api/mini-apps/scaffold

# 3. Build the per-app rootfs for the app that declares dependencies
scripts/build_miniapp_rootfs.sh <app_id>

# 4. Dev-run (dry) — scans dependencies, checks the rootfs, and runs
#    guest logic without persisting guest state or proposed operations
POST /api/mini-apps/{id}/dev-run

# 5. Publish → Install → open canvas_id in the viewer
POST /api/mini-apps/{id}/publish
POST /api/mini-apps/{id}/install   # returns canvas_id

# 6. Upload an asset, run logic; state persists with version increments;
#    the UI updates via the WS canvas:update broadcast; a VM boots per run.
```

## 8. CI

All Firecracker execution is mocked in CI (subprocess + vsock/UDS + fs) — no
real VM/KVM is needed for `pytest tests/test_mini_apps.py
tests/test_mini_app_runtime.py`.

### Controller errors during Canvas authoring

Rebuild the base root filesystem and any prebuilt app images to pick up the
guest's typed controller error reports. Existing images still run. When an
older image reports an untyped failure, automatic authoring repair skips that
failure. With an updated image, a recognized controller error can trigger one
repair against the original saved acceptance cases.
