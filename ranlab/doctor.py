import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess


def doctor():
    checks = []

    def add(name, ok, detail, required=True):
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "required": required})

    add("architecture", platform.machine() == "x86_64", platform.machine())
    cpu = Path("/proc/cpuinfo").read_text()
    add("cpu_avx2", "avx2" in cpu, "OAI x86 images require AVX2; verify image-specific flags after pulling")
    add("tun", Path("/dev/net/tun").exists(), "/dev/net/tun must be exposed to the Docker daemon host")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_SCTP):
            pass
        add("sctp", True, "SCTP socket creation succeeded")
    except OSError as exc:
        add("sctp", False, str(exc))
    available = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1]) / 1024**2
    add("resources", available >= 8 and (os.cpu_count() or 0) >= 4,
        f"{os.cpu_count()} logical CPUs; {available:.1f} GiB available RAM", required=False)
    add("disk", shutil.disk_usage(Path.cwd()).free >= 20 * 1024**3, "At least 20 GiB free recommended", required=False)
    if not shutil.which("docker"):
        add("docker", False, "Missing Docker CLI; run scripts/setup-host.sh on WSL host")
    else:
        for name, args in (("docker", ["docker", "info", "--format", "{{json .ServerVersion}}"]),
                           ("compose", ["docker", "compose", "version", "--short"])):
            try:
                result = subprocess.run(args, capture_output=True, text=True, timeout=20)
                detail = (result.stdout + result.stderr).strip()
                ok = result.returncode == 0
                if name == "compose" and ok:
                    match = re.search(r"(\d+)\.(\d+)\.(\d+)", detail)
                    ok = bool(match and tuple(map(int, match.groups())) >= (2, 36, 0))
                    detail += " (requires >=2.36.0)"
                add(name, ok, detail)
            except (OSError, subprocess.TimeoutExpired) as exc:
                add(name, False, str(exc))
    return {"ok": all(c["ok"] for c in checks if c["required"]), "checks": checks,
            "note": "Docker network/capability checks occur at stack startup; WSL results are not hardware RF measurements."}
