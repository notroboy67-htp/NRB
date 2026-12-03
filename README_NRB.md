# NRB Proot

NRB Proot is the PRoot-based edition of the NRB web hosting panel. It reuses the existing panel UI, account system, admin pages, database and templates from NRB-main, and the PRoot root-filesystem deployment approach from the supplied NRB Discord bot project.

## Runtime

- Local PRoot runtime only; no Docker, LXC/LXD, or KVM.
- Supported root filesystems: Ubuntu 22.04, Ubuntu 24.04, Debian 12, Debian 13.
- Python 3.11.4+ on an Ubuntu/Debian Linux host.
- Root filesystem data is stored in `vps_data/`; downloads in `downloads/`.

## Install and run

```bash
chmod +x install.sh start.sh nrb-tool.sh
./install.sh
./start.sh
```

## Important PRoot limitations

PRoot is not a virtual machine or a security boundary. Every VPS process runs under the host user's permissions and shares the host kernel, process table and network namespace. RAM/CPU/disk selections are recorded as requested resource metadata and are **not hard limits**. Guests do not receive private IP addresses. Per-VPS SSH daemons and Tailscale daemons are disabled because they would share host ports/networking. Do not expose this as public multi-tenant hosting for untrusted users; use only for trusted testing until proper isolation and quotas are implemented.

Remote nodes are not supported by this build; use a local node. Existing panel features that assume isolated networking, private IPs, or hard resource quotas may be unavailable or display placeholders.

## Data and secrets

Back up `nrb.db`, `vps_data/`, and `backups/` before upgrades. Never publish `.env`, credentials, API keys, user databases, or downloaded root filesystems.
