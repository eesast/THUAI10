"""Build-time only: assemble an auditable minimal Python runtime filesystem."""

import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import urllib.request
from pathlib import Path

SOURCES = [
    {
        "name": "zstd",
        "version": "1.6.0",
        "url": "https://github.com/meta/zstd/releases/download/v1.6.0/zstd-1.6.0.tar.gz",
        "sha256": "2ba599ae2a257976278e7e71e998433a387bfd18aa7b78678229fd5d84f5e9b8",
    },
    {
        "name": "sqlite",
        "version": "3.54.1",
        "url": "https://www.sqlite.org/2026/sqlite-autoconf-3540100.tar.gz",
        "sha256": "926ef8d3eab93fbf6e06011901273eec076b25594a4e1cdadd50c987f4f6d64e",
    },
    {
        "name": "zlib",
        "version": "1.4",
        "url": "https://zlib.net/zlib-1.4.tar.gz",
        "sha256": "02dd159783677a749c04adbdd02b55b8a2bcc7e054f51b76b549199a916ad584",
    },
]


def compile_libraries():
    folder = Path("/build/sources")
    folder.mkdir(parents=True)
    for source in SOURCES:
        archive = folder / source["url"].rsplit("/", 1)[1]
        urllib.request.urlretrieve(source["url"], archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != source["sha256"]:
            raise RuntimeError("Upstream source checksum mismatch")
        with tarfile.open(archive) as packed:
            packed.extractall(folder, filter="data")
        if source["name"] == "sqlite":
            subprocess.run(
                [
                    "gcc",
                    "-O2",
                    "-fPIC",
                    "-shared",
                    "-DSQLITE_ENABLE_FTS5",
                    "-DSQLITE_ENABLE_RTREE",
                    "-DSQLITE_ENABLE_COLUMN_METADATA",
                    "-DSQLITE_THREADSAFE=1",
                    "-Wl,-soname,libsqlite3.so.0",
                    str(folder / "sqlite-autoconf-3540100/sqlite3.c"),
                    "-o",
                    "/usr/local/lib/libsqlite3.so.0",
                    "-lm",
                    "-ldl",
                    "-lpthread",
                ],
                check=True,
            )
        elif source["name"] == "zstd":
            work = folder / "zstd-1.6.0/lib"
            subprocess.run(["make", "-j2", "libzstd"], cwd=work, check=True)
            shutil.copy2(work / "libzstd.so.1.6.0", "/usr/local/lib/libzstd.so.1")
            # Wheel dependency names are hashed. Replace the actual binary,
            # retaining the ABI path required by libtiff and image codecs.
            for library in Path("/usr/local/lib/python3.13/site-packages/pillow.libs").glob(
                "libzstd-*.so.*"
            ):
                shutil.copy2(work / "libzstd.so.1.6.0", library)
        else:
            work = folder / "zlib-1.4"
            subprocess.run(["./configure", "--prefix=/usr/local"], cwd=work, check=True)
            subprocess.run(["make", "-j2"], cwd=work, check=True)
            subprocess.run(["make", "check"], cwd=work, check=True)
            subprocess.run(["make", "install"], cwd=work, check=True)
    subprocess.run(["ldconfig"], check=True)


def assemble():
    root = Path("/runtime-root")
    root.mkdir()
    # The runtime exposes no shell, package manager or interactive terminal
    # modules. uuid keeps its supported pure-Python fallback.
    shutil.copytree(
        "/usr/local/lib",
        root / "usr/local/lib",
        symlinks=False,
        ignore=shutil.ignore_patterns("__pycache__", "*.a", "pkgconfig"),
    )
    extensions = root / "usr/local/lib/python3.13/lib-dynload"
    for pattern in ("_curses*.so", "readline*.so", "_uuid*.so", "_tkinter*.so"):
        for path in extensions.glob(pattern):
            path.unlink()
    binaries = root / "usr/local/bin"
    binaries.mkdir(parents=True)
    shutil.copy2("/usr/local/bin/python3.13", binaries / "python3.13")
    (binaries / "python3").symlink_to("python3.13")
    (binaries / "python").symlink_to("python3.13")
    libraries = set()
    for file in list((root / "usr/local/lib").rglob("*")) + [binaries / "python3.13"]:
        if not file.is_file():
            continue
        with file.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                continue
        # Inspect the copied object; custom libraries are resolved from the
        # upgraded /usr/local/lib, not the old distribution library.
        output = subprocess.run(["ldd", str(file)], capture_output=True, text=True, check=False)
        if "not found" in output.stdout:
            raise RuntimeError("Unresolved runtime dependency: " + output.stdout)
        libraries.update(re.findall(r"(/[^\s()]+)", output.stdout))
    included = set()
    for source in sorted(libraries):
        path = Path(source)
        if source.startswith("/usr/local/") or path.is_relative_to(root):
            continue
        destination = root / path.relative_to("/")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination, follow_symlinks=True)
        included.add(path)
    # Keep accurate Debian package metadata only for distribution libraries
    # actually copied. Custom SQLite/zlib have separate source provenance.
    packages = set()
    for path in included:
        result = subprocess.run(["dpkg-query", "-S", str(path)], capture_output=True, text=True)
        if result.returncode:
            result = subprocess.run(
                ["dpkg-query", "-S", str(path.resolve())], capture_output=True, text=True
            )
        if result.returncode:
            raise RuntimeError("Missing distribution provenance: " + str(path))
        packages.update(
            line.split(": ", 1)[0] for line in result.stdout.splitlines() if ": " in line
        )
    metadata = root / "var/lib/dpkg"
    metadata.mkdir(parents=True)
    records = []
    for package in sorted(packages):
        records.append(subprocess.check_output(["dpkg-query", "-s", package], text=True).strip())
        license_file = Path("/usr/share/doc") / package.split(":")[0] / "copyright"
        if license_file.exists():
            destination = root / license_file.relative_to("/")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(license_file, destination)
    (metadata / "status").write_text("\n\n".join(records) + "\n")
    for name in (
        "/etc/os-release",
        "/etc/debian_version",
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/ld.so.cache",
    ):
        target = root / name.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(name, target, follow_symlinks=True)
    for name in ("tmp", "submission", "runtime", "usr/share/neon"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "tmp").chmod(0o1777)
    (root / "etc/passwd").write_text("arena:x:65532:65532:arena:/tmp:/usr/local/bin/python\n")
    (root / "etc/group").write_text("arena:x:65532:\n")
    (root / "etc/nsswitch.conf").write_text("passwd: files\ngroup: files\nhosts: files dns\n")
    for source_name, license_name in (("zstd-1.6.0", "LICENSE"), ("zlib-1.4", "LICENSE")):
        license_path = Path("/build/sources") / source_name / license_name
        if license_path.exists():
            shutil.copy2(license_path, root / "usr/share/neon" / (source_name + "-LICENSE"))
    (root / "usr/share/neon/source-manifest.json").write_text(
        json.dumps(
            {
                "custom_libraries": SOURCES,
                "distribution_packages": sorted(packages),
                "omitted_modules": ["curses", "readline", "_uuid", "tkinter"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    compile_libraries()
    assemble()
