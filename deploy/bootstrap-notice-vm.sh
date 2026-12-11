#!/usr/bin/env bash
set -euo pipefail

# Use the Docker APT repository for Ubuntu when a fresh VM has no Docker/Compose.
if ! command -v docker >/dev/null || ! sudo -n docker compose version >/dev/null 2>&1; then
    . /etc/os-release
    if [[ "$ID" != ubuntu || "${UBUNTU_CODENAME:-$VERSION_CODENAME}" != noble ]]; then
        echo "This bootstrap expects Ubuntu 24.04." >&2
        exit 1
    fi
    sudo -n apt-get update -o Acquire::Retries=2
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y ca-certificates curl openssl
    sudo -n install -m 0755 -d /etc/apt/keyrings
    sudo -n curl --fail --silent --show-error --location --retry 2 --max-time 45 \
        https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    sudo -n chmod a+r /etc/apt/keyrings/docker.asc
    sudo -n tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
    sudo -n apt-get update -o Acquire::Retries=2
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y \
        docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

sudo -n systemctl enable --now docker
sudo -n docker version --format 'Docker Engine {{.Server.Version}}'
sudo -n docker compose version
