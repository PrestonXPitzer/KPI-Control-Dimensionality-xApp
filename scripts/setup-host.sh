#!/usr/bin/env bash
# Run on the Docker-capable Ubuntu/Debian host, as a non-root user with sudo.
set -euo pipefail
if [[ $(id -u) -eq 0 ]]; then
  echo 'Run as your normal user; this script calls sudo for host setup.' >&2
  exit 1
fi
sudo -v
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 python3-venv python3-yaml
sudo systemctl enable --now docker
sudo modprobe tun
sudo modprobe sctp
test -c /dev/net/tun
sudo usermod -aG docker "$USER"
echo 'Docker installed. Start a new login session for docker group membership.'
echo 'Then run: docker info && python3 -m ranlab doctor'
echo 'Compose >= 2.36.0 is required by the pinned OAI deployment.'
