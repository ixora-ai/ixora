# Deploying iXora

This guide covers deploying iXora on different platforms using the `ixora.sh` management script.

## Prerequisites

- A container runtime (Docker or Podman)
- A compose provider (`docker compose`, `docker-compose`, or `podman-compose`)
- Network access to pull images from `ghcr.io/ibmi-agi`
- An IBM i system with Db2 for i accessible over the network

## Quick Start

```bash
# Download and run the installer
curl -fsSL https://raw.githubusercontent.com/ibmi-agi/ixora-cli/main/install.sh | sh

# First-time setup (interactive)
ixora install

# Manage
ixora start | stop | restart | status | logs | upgrade | config
```

---

## Platform-Specific Setup

### IBM Power (ppc64le) — Fedora / RHEL

IBM Power systems running Fedora or RHEL typically ship with **Podman** and no Docker packages available. Podman works as a drop-in replacement but needs a compose provider installed separately.

#### 1. Install Podman (if not already present)

```bash
sudo dnf install podman
```

#### 2. Install docker-compose standalone binary

Podman's `podman compose` subcommand delegates to an external compose provider. The recommended provider is the standalone `docker-compose` v2 binary, which gives full Compose spec compatibility (including healthcheck-based dependency ordering).

> **Note:** `podman-compose` (the Python reimplementation) has compatibility gaps with
> `depends_on: condition: service_healthy` — use the official `docker-compose` binary instead.

```bash
# Download the ppc64le binary
sudo curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-ppc64le \
  -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose

# Verify
docker-compose version
podman compose version
```

#### 3. Enable the Podman socket

The rootless Podman API socket is not started by default. The `docker-compose` provider needs it to pull images and manage containers:

```bash
systemctl --user enable --now podman.socket

# Verify the socket exists
ls /run/user/$(id -u)/podman/podman.sock
```

> **If you see** `dial unix /run/user/1000/podman/podman.sock: connect: no such file or directory`,
> run the command above to start the socket.

> **Database image:** On ppc64le, iXora automatically uses a custom-built PostgreSQL + pgvector
> image (`ghcr.io/ibmi-agi/ixora-db`) since the default `agnohq/pgvector` image doesn't support
> this architecture. No manual configuration needed.

#### 4. Install and start iXora

```bash
ixora install
```

---

### macOS (Apple Silicon / Intel)

#### 1. Install Docker Desktop

Download from [docker.com/products/docker-desktop](https://www.docker.com/products/docker-desktop/) or install via Homebrew:

```bash
brew install --cask docker
```

Launch Docker Desktop and wait for it to be ready.

#### 2. Install and start iXora

```bash
ixora install
```

---

### Windows

#### Option A: Docker Desktop (recommended)

1. Install [Docker Desktop for Windows](https://www.docker.com/products/docker-desktop/)
2. Enable WSL 2 backend during setup
3. Open a terminal (PowerShell or WSL) and run:

```bash
ixora install
```

#### Option B: WSL 2 + Podman

1. Install WSL 2 with a Linux distribution (e.g., Ubuntu):

```powershell
wsl --install -d Ubuntu
```

2. Inside WSL, install Podman and docker-compose:

```bash
sudo apt update && sudo apt install podman

# Install docker-compose v2 standalone
ARCH=$(uname -m)  # x86_64 or aarch64
sudo curl -SL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${ARCH}" \
  -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose
```

3. Install and start iXora:

```bash
ixora install
```

---

## Linux (x86_64 / aarch64)

### Docker

```bash
# Install Docker Engine (Debian/Ubuntu)
curl -fsSL https://get.docker.com | sh

# Or via package manager (Fedora/RHEL)
sudo dnf install docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo systemctl enable --now docker
```

### Podman

```bash
# Install Podman
sudo dnf install podman        # Fedora/RHEL
sudo apt install podman         # Debian/Ubuntu

# Install docker-compose standalone
ARCH=$(uname -m)  # x86_64, aarch64, or ppc64le
sudo curl -SL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${ARCH}" \
  -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose
```

Then run `ixora install`.

---

## Troubleshooting

### "Neither 'docker compose' ... nor 'docker-compose' found"

Your system has a container runtime but no compose provider. Install `docker-compose`:

```bash
ARCH=$(uname -m)
sudo curl -SL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${ARCH}" \
  -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose
```

### Podman: "podman compose" fails with provider errors

`podman compose` is a thin wrapper that looks for `docker-compose` or `podman-compose` on your PATH. Install one of them (see above). You can verify which provider podman uses:

```bash
podman compose version
```

### Podman: "no such file or directory" for podman.sock

The rootless Podman API socket is not running. Enable and start it:

```bash
systemctl --user enable --now podman.socket
```

### GHCR: "unable to retrieve auth token: unauthorized"

The container images are hosted on GitHub Container Registry. If any image requires authentication, log in first:

```bash
# Using a GitHub Personal Access Token (PAT) with read:packages scope
echo "$GITHUB_TOKEN" | podman login ghcr.io -u USERNAME --password-stdin
```

Then retry `ixora start` or `ixora install`.

### ppc64le: "no image found in image index for architecture ppc64le"

The default database image (`agnohq/pgvector`) doesn't support ppc64le. The `ixora` script
detects this automatically and uses `ghcr.io/ibmi-agi/ixora-db` instead. If you see this error,
make sure you're using the latest version of the script:

```bash
ixora upgrade
```

To manually override the database image:

```bash
# In ~/.ixora/.env
IXORA_DB_IMAGE=ghcr.io/ibmi-agi/ixora-db:latest
```

### Services take a long time to start

If startup seems slow, check that your compose provider supports healthcheck-based dependencies. The `docker-compose` v2 standalone binary is recommended over `podman-compose` for this reason.
