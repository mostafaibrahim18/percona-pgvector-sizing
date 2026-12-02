#!/usr/bin/env bash
# Check that the tools and memory the lab needs are available.
source "$(dirname "$0")/lib.sh"

for cmd in docker kind kubectl python3; do
  command -v "$cmd" >/dev/null || die "$cmd not found in PATH"
  ok "$cmd found"
done

docker info >/dev/null 2>&1 || die "Docker is not reachable. Is Docker Desktop running? (WSL: is your user in the docker group?)"
ok "Docker is running"

mem_bytes="$(docker info --format '{{.MemTotal}}')"
mem_gb=$(( mem_bytes / 1024 / 1024 / 1024 ))
if (( mem_gb < 9 )); then
  warn "Docker sees ${mem_gb} GiB of memory. The lab expects ~10 GiB or more."
  warn "On Windows/WSL, raise it in %USERPROFILE%\\.wslconfig (see docs/windows-wsl2.md)."
else
  ok "Docker memory: ${mem_gb} GiB"
fi

cg="$(docker info --format '{{.CgroupVersion}}')"
[[ "$cg" == "2" ]] && ok "cgroup v2" || warn "cgroup v${cg}: the lab's memory readings assume cgroup v2"

ok "Prerequisites look good"
