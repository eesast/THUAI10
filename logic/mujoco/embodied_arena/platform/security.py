"""Trusted image scanning and bounded container-isolation probes."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime

from embodied_arena.config import ROOT


def analyze_scan(data, image_id, version, now=None):
    """Reject incomplete/stale scans before interpreting missing findings as zero."""
    if data.get("Metadata", {}).get("ImageID") != image_id:
        raise RuntimeError("扫描结果的镜像身份与固定摘要不一致")
    results = data.get("Results", [])
    if not isinstance(results, list) or not any(r.get("Class") == "os-pkgs" for r in results):
        raise RuntimeError("扫描报告缺少系统依赖检测，不能判定为零漏洞")
    if not any(r.get("Type") == "python-pkg" for r in results):
        raise RuntimeError("扫描报告缺少 Python 依赖检测，不能判定为零漏洞")
    database = version.get("VulnerabilityDB") or {}
    try:
        updated = datetime.fromisoformat(database["UpdatedAt"].replace("Z", "+00:00"))
        if updated.tzinfo is None:
            raise ValueError("Missing time zone")
        age = (time.time() if now is None else now) - updated.timestamp()
    except (AttributeError, KeyError, TypeError, ValueError):
        raise RuntimeError("无法确认漏洞库更新时间，请更新扫描器后重试") from None
    if age < -3600 or age > 72 * 3600:
        raise RuntimeError("漏洞库时间异常或超过 72 小时，请更新后重新扫描")
    counts = dict.fromkeys(("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"), 0)
    findings = []
    for result in results:
        for issue in result.get("Vulnerabilities") or []:
            severity = issue.get("Severity", "UNKNOWN")
            severity = severity if severity in counts else "UNKNOWN"
            counts[severity] += 1
            findings.append(
                {
                    **{
                        k: issue.get(k)
                        for k in (
                            "VulnerabilityID",
                            "PkgName",
                            "InstalledVersion",
                            "FixedVersion",
                            "PrimaryURL",
                        )
                    },
                    "Severity": severity,
                }
            )
    fixable = sum(bool(f["FixedVersion"]) for f in findings)
    verdict = (
        "action_required"
        if counts["CRITICAL"] or counts["HIGH"] or fixable
        else "monitor"
        if findings
        else "passed"
    )
    return {
        "vulnerabilities": counts,
        "findings": findings,
        "verdict": verdict,
        "fixable_records": fixable,
        "unfixed_records": len(findings) - fixable,
        "database_age_hours": round(max(0, age) / 3600, 2),
        "scanner_version": version.get("Version"),
        "database": database,
    }


def verify_provenance(environment, isolation):
    if environment != "arena-python-v2":
        return
    from .runtime_rootfs import SOURCES

    provenance = isolation.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("custom_libraries") != SOURCES:
        raise RuntimeError("v2 缺少或不匹配修复组件来源清单，禁止通过验收")


def write_report(path, report):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def runtime_flags(settings):
    return [
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--user",
        "65532:65532",
        "--pids-limit",
        str(settings.pids),
        "--cpus",
        str(settings.cpus),
        "--memory",
        f"{settings.memory_mb}m",
        "--memory-swap",
        f"{settings.memory_mb}m",
        "--ipc",
        "private",
        "--cgroupns",
        "private",
        "--shm-size",
        f"{settings.shm_mb}m",
        "--ulimit",
        "nofile=64:64",
        "--ulimit",
        "core=0:0",
        "--tmpfs",
        f"/tmp:rw,noexec,nosuid,nodev,size={settings.tmp_mb}m,mode=1777",
    ]


PROBE = r"""
import ctypes,errno,json,os,pathlib,socket
status=dict(line.split(':',1) for line in pathlib.Path('/proc/self/status').read_text().splitlines() if ':' in line)
assert os.getuid()==65532
assert int(status['CapEff'].strip(),16)==0
assert status['NoNewPrivs'].strip()=='1'
assert status['Seccomp'].strip()=='2'
assert not pathlib.Path('/var/run/docker.sock').exists()
try:
    pathlib.Path('/escape-write-probe').write_text('forbidden')
except OSError: pass
else: raise AssertionError('Root filesystem is writable')
pathlib.Path('/tmp/private-probe').write_text('ok')
libc=ctypes.CDLL(None,use_errno=True)
assert libc.mount(b'none',b'/tmp',b'tmpfs',0,None)==-1
assert ctypes.get_errno() in (errno.EPERM,errno.EACCES)
assert libc.unshare(0x10000000)==-1
assert ctypes.get_errno() in (errno.EPERM,errno.EACCES)
sock=socket.socket();sock.settimeout(.2)
try: sock.connect(('1.1.1.1',443))
except OSError: pass
else: raise AssertionError('External network is accessible')
finally: sock.close()
manifest=pathlib.Path('/usr/share/neon/source-manifest.json')
provenance=json.loads(manifest.read_text()) if manifest.exists() else None
if provenance:
    import sqlite3,zlib,importlib.util
    assert sqlite3.sqlite_version=='3.54.1'
    assert zlib.ZLIB_RUNTIME_VERSION=='1.4'
    library=ctypes.CDLL('/usr/local/lib/libzstd.so.1')
    assert library.ZSTD_versionNumber()==10600
    bundled=list(pathlib.Path('/usr/local/lib/python3.13/site-packages/pillow.libs').glob('libzstd-*.so.*'))
    assert bundled, 'Missing Pillow Zstandard dependency'
    for library_path in bundled:
        assert ctypes.CDLL(str(library_path)).ZSTD_versionNumber()==10600
    assert importlib.util.find_spec('pip') is None
    assert not pathlib.Path('/bin/sh').exists()
tmp_bytes=os.statvfs('/tmp').f_blocks*os.statvfs('/tmp').f_frsize
shm_bytes=os.statvfs('/dev/shm').f_blocks*os.statvfs('/dev/shm').f_frsize
print(json.dumps({'provenance':provenance,'tmp_limit_bytes':tmp_bytes,'shm_limit_bytes':shm_bytes,'uid':os.getuid(),'seccomp':2,'no_new_privileges':True,'capabilities':0,'root_readonly':True,'network_blocked':True,'mount_blocked':True,'user_namespace_blocked':True}))
"""


class SecurityAudit:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        self.lock = threading.Lock()
        self.thread = None
        self.controller = None
        self.process = None
        self.cancelled = threading.Event()
        self.container_name = None
        self.state = {"state": "idle", "message": "尚未执行镜像扫描与隔离检查"}
        self.folder = settings.data / "security"
        self.folder.mkdir(exist_ok=True)
        self.summaries = self.folder / "summaries"
        self.summaries.mkdir(exist_ok=True)
        self.reports = {}
        for path in self.summaries.glob("*.json"):
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(report, dict) or not isinstance(report.get("environment"), str):
                    continue
                self.reports[report["environment"]] = report
            except (OSError, ValueError, KeyError, TypeError):
                continue
        if (self.folder / "latest.json").exists():
            try:
                report = json.loads((self.folder / "latest.json").read_text(encoding="utf-8"))
                if not isinstance(report, dict) or "state" not in report:
                    raise ValueError("Invalid report")
                self.state = report
                if self.state["state"] == "running":
                    self.state.update(state="interrupted", message="上次扫描被中断，请重新运行")
                if self.state.get("environment"):
                    self.reports.setdefault(self.state["environment"], dict(self.state))
            except (OSError, ValueError, TypeError):
                self.state = {"state": "failed", "message": "安全报告损坏，请重新执行检查"}

    def snapshot(self, environment=None):
        report = dict(self.reports.get(environment, {}) if environment else self.state)
        if environment and self.state.get("environment") == environment:
            report = dict(self.state)
        if not report:
            report = {"state": "idle", "environment": environment, "message": "该环境尚未扫描"}
        report["environments"] = [
            {
                k: r.get(k)
                for k in (
                    "environment",
                    "image_id",
                    "state",
                    "verdict",
                    "finished",
                    "vulnerabilities",
                )
            }
            for r in sorted(self.reports.values(), key=lambda r: r.get("environment", ""))
        ]
        if report.get("state") == "completed":
            database = report.get("database") or {}
            try:
                updated = datetime.fromisoformat(database["UpdatedAt"].replace("Z", "+00:00"))
                age = time.time() - updated.timestamp() if updated.tzinfo else float("inf")
                report["stale"] = age < -3600 or age > 72 * 3600
            except (AttributeError, KeyError, ValueError, TypeError):
                report["stale"] = True
        return report

    def start(self, environment):
        from .lifecycle import ModeConflict, require_daily

        with self.store.connect() as db:
            require_daily(db)
        row = self.store.one("SELECT * FROM environments WHERE id=?", (environment,))
        if not row or not re.fullmatch(r"sha256:[0-9a-f]{64}", row["image_id"] or ""):
            raise ModeConflict("请先部署并固定该环境镜像")
        if not self.lock.acquire(blocking=False):
            raise ModeConflict("已有安全检查正在运行")
        self.state = {
            "state": "running",
            "environment": environment,
            "image_id": row["image_id"],
            "started": time.time(),
            "message": "正在验证容器约束并扫描固定镜像",
        }
        self.cancelled.clear()
        try:
            write_report(self.folder / "latest.json", self.state)
            self.thread = threading.Thread(target=self.run, args=(row,), daemon=True)
            self.thread.start()
        except BaseException:
            self.state.update(state="failed", message="安全检查未能启动，请检查报告目录")
            self.lock.release()
            raise
        return self.state

    def run(self, row):
        from .environments import runtime_settings
        from .isolation import docker

        report = dict(self.state)
        name = "arena-audit-" + uuid.uuid4().hex
        self.container_name = name
        try:
            settings = runtime_settings(self.store, self.settings, row["id"])
            result = docker(
                [
                    "run",
                    "--rm",
                    "--name",
                    name,
                    *runtime_flags(settings),
                    "--entrypoint",
                    "python",
                    row["image_id"],
                    "-I",
                    "-B",
                    "-c",
                    PROBE,
                ],
                timeout=45,
            )
            if result.returncode:
                raise RuntimeError("隔离自检失败: " + result.stderr[-1500:])
            report["isolation"] = json.loads(result.stdout)
            verify_provenance(row["id"], report["isolation"])
            if (
                report["isolation"]["tmp_limit_bytes"] != settings.tmp_mb * 1024**2
                or report["isolation"]["shm_limit_bytes"] != settings.shm_mb * 1024**2
            ):
                raise RuntimeError("临时目录或共享内存大小限制与配置不一致")
            if self.cancelled.is_set():
                raise RuntimeError("服务停止，安全检查已中断")
            local_scanner = ROOT / "var/tools/trivy" / ("trivy.exe" if os.name == "nt" else "trivy")
            scanner = (
                os.environ.get("ARENA_TRIVY")
                or shutil.which("trivy")
                or (str(local_scanner) if local_scanner.is_file() else None)
            )
            if not scanner:
                raise RuntimeError(
                    "未找到 Trivy；隔离检查通过，但漏洞扫描尚未完成。安装 Trivy 或设置 ARENA_TRIVY 后重试"
                )
            output = self.folder / (
                row["image_id"].split(":")[1] + "-" + uuid.uuid4().hex + ".json"
            )
            self.process = subprocess.Popen(
                [
                    scanner,
                    "image",
                    "--db-repository",
                    os.environ.get("ARENA_TRIVY_DB", "ghcr.io/aquasecurity/trivy-db:2"),
                    "--scanners",
                    "vuln",
                    "--format",
                    "json",
                    "--output",
                    str(output),
                    row["image_id"],
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                _, errors = self.process.communicate(timeout=600)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.communicate(timeout=5)
                raise RuntimeError("镜像扫描超过时间上限") from None
            if self.process.returncode or not output.exists():
                raise RuntimeError("漏洞扫描失败: " + errors[-1500:])
            data = json.loads(output.read_text(encoding="utf-8"))
            version = subprocess.run(
                [scanner, "version", "--format", "json"],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            version_data = json.loads(version.stdout) if version.returncode == 0 else {}
            analysis = analyze_scan(data, row["image_id"], version_data)
            if self.cancelled.is_set():
                raise RuntimeError("服务停止，安全检查已中断")
            report.update(
                state="completed",
                message=(
                    "扫描完成，存在需修复漏洞"
                    if analysis["verdict"] == "action_required"
                    else "扫描完成，暂无修复包的记录仍需跟踪"
                    if analysis["verdict"] == "monitor"
                    else "扫描完成，未发现已知漏洞"
                ),
                **analysis,
                report_file=output.name,
            )
        except Exception as error:
            report.update(state="failed", message=str(error)[-2000:])
        finally:
            try:
                docker(["rm", "-f", name], timeout=8)
            except Exception:
                pass
            report["finished"] = time.time()
            self.state = report
            self.reports[row["id"]] = report
            try:
                key = hashlib.sha256(row["id"].encode()).hexdigest()
                write_report(self.folder / "latest.json", report)
                write_report(self.summaries / (key + ".json"), report)
                write_report(self.folder / ("audit-" + uuid.uuid4().hex + ".json"), report)
                from .operations import Operations

                if report["state"] != "completed" or report.get("verdict") == "action_required":
                    Operations(self.store, self.settings).alert(
                        "security", "环境安全检查需要处理：" + row["id"] + "；" + report["message"]
                    )
            finally:
                self.process = None
                self.container_name = None
                if self.controller:
                    self.controller.deploying.clear()
                    self.controller.wake.set()
                self.lock.release()

    def close(self):
        self.cancelled.set()
        if self.container_name:
            from .isolation import docker

            try:
                docker(["rm", "-f", self.container_name], timeout=8)
            except Exception:
                pass
        if self.process and self.process.poll() is None:
            self.process.kill()
        if self.thread:
            self.thread.join(timeout=2)
