"""Install a fixed official Trivy release after verifying its published checksum."""

import argparse
import hashlib
import platform
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "logic/mujoco"
VERSION = "0.76.2"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", type=Path, default=ROOT / "var/tools/trivy")
    args = parser.parse_args()
    system = platform.system().lower()
    if platform.machine().lower() not in ("amd64", "x86_64") or system not in ("windows", "linux"):
        raise RuntimeError(
            "此安装入口支持 Windows / Linux x86-64；其他平台请安装官方 Trivy 并设置 ARENA_TRIVY"
        )
    suffix = "windows-64bit.zip" if system == "windows" else "Linux-64bit.tar.gz"
    name = f"trivy_{VERSION}_{suffix}"
    url = f"https://github.com/aquasecurity/trivy/releases/download/v{VERSION}/"
    checks = (
        urllib.request.urlopen(url + f"trivy_{VERSION}_checksums.txt", timeout=60).read().decode()
    )
    expected = next(line.split()[0] for line in checks.splitlines() if line.endswith(name))
    args.destination.mkdir(parents=True, exist_ok=True)
    archive = args.destination / name
    urllib.request.urlretrieve(url + name, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise RuntimeError("官方 Trivy 发行包校验失败，未安装")
    executable = args.destination / ("trivy.exe" if system == "windows" else "trivy")
    if system == "windows":
        with zipfile.ZipFile(archive) as source:
            content = source.read("trivy.exe")
    else:
        with tarfile.open(archive) as source:
            member = source.getmember("trivy")
            if not member.isfile():
                raise RuntimeError("发行包未包含普通可执行文件")
            content = source.extractfile(member).read()
    pending = executable.with_suffix(".pending")
    pending.write_bytes(content)
    pending.chmod(0o755)
    pending.replace(executable)
    print(f"Installed verified Trivy {VERSION}: {executable}")


if __name__ == "__main__":
    main()
