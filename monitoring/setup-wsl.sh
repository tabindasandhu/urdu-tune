#!/usr/bin/env bash
# One-time setup inside WSL Ubuntu: kind, kubectl, Helm 3, Python venv support.
# Docker itself comes from Docker Desktop on Windows (with WSL integration turned on).
set -euo pipefail

KIND_VERSION=v0.33.0
HELM_VERSION=v3.22.1

echo "== Checking Docker (from Docker Desktop) =="
if ! docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
  echo "Docker is not reachable from WSL."
  echo "Open Docker Desktop -> Settings -> Resources -> WSL integration -> turn on Ubuntu, then rerun."
  exit 1
fi
docker version --format 'Docker {{.Server.Version}}'

echo "== Python venv (asks for your Ubuntu password) =="
sudo apt-get update -qq
sudo apt-get install -y -qq python3-venv python3-pip curl ca-certificates git >/dev/null

mkdir -p "$HOME/.local/bin"
export PATH="$HOME/.local/bin:$PATH"
grep -q 'HOME/.local/bin' "$HOME/.bashrc" || echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.bashrc"

echo "== kind $KIND_VERSION =="
curl -fsSLo "$HOME/.local/bin/kind" "https://kind.sigs.k8s.io/dl/$KIND_VERSION/kind-linux-amd64"
chmod +x "$HOME/.local/bin/kind"

echo "== kubectl (latest stable) =="
K=$(curl -fsSL https://dl.k8s.io/release/stable.txt)
curl -fsSLo "$HOME/.local/bin/kubectl" "https://dl.k8s.io/release/$K/bin/linux/amd64/kubectl"
chmod +x "$HOME/.local/bin/kubectl"

echo "== Helm $HELM_VERSION =="
curl -fsSL "https://get.helm.sh/helm-$HELM_VERSION-linux-amd64.tar.gz" | tar -xz -C /tmp linux-amd64/helm
mv /tmp/linux-amd64/helm "$HOME/.local/bin/helm"

echo
echo "== Versions (screenshot this for the Prerequisites section) =="
docker version --format 'Docker {{.Server.Version}}'
kind version
kubectl version --client
helm version --short
python3 --version
echo
echo "Memory available to Docker:"
docker info --format '{{.NCPU}} CPUs, {{.MemTotal}} bytes' | awk '{printf "%s %s %.1f GB\n",$1,$2,$3/1024/1024/1024}'
echo "The lab needs 4 CPUs and 8 GB. If lower, raise it in %UserProfile%\\.wslconfig (see README)."
