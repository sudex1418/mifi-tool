"""Thin, typed wrapper around the adb binary."""
from __future__ import annotations

import subprocess
import time

from .config import Config
from .errors import AdbDown, MifiError


def discover(timeout: float = 10.0) -> str:
    """Return the serial of the single connected device.

    The tool is universal for this model, not bound to one unit, so the
    serial is discovered instead of being baked into the code.
    """
    try:
        proc = subprocess.run(
            ["adb", "devices"], capture_output=True, text=True, timeout=timeout
        )
    except FileNotFoundError as exc:
        raise AdbDown("adb غير مثبّت أو غير موجود في PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise AdbDown("انتهت مهلة adb devices") from exc
    if proc.returncode != 0:
        raise AdbDown((proc.stderr or "").strip() or "فشل adb devices")
    devices = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    if not devices:
        raise AdbDown("لا يوجد جهاز متصل عبر ADB — وصّل الكابل أو شغّل adb")
    if len(devices) > 1:
        raise MifiError(
            "عدة أجهزة متصلة (%s) — حدّد الوحدة بـ: "
            "mifi config set --serial <serial>" % ", ".join(devices)
        )
    return devices[0]


class Adb:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def _base(self) -> list[str]:
        base = ["adb"]
        if self.cfg.serial:
            base += ["-s", self.cfg.serial]
        return base

    def run(self, *args: str, timeout: float = 20.0) -> str:
        cmd = self._base() + list(args)
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout
            )
        except FileNotFoundError as exc:
            raise AdbDown("adb غير مثبّت أو غير موجود في PATH") from exc
        except subprocess.TimeoutExpired as exc:
            raise AdbDown("انتهت مهلة أمر adb: %s" % " ".join(args)) from exc
        if proc.returncode != 0:
            message = (proc.stderr or proc.stdout or "").strip()
            raise AdbDown(message or "فشل أمر adb (رمز %d)" % proc.returncode)
        return proc.stdout

    def shell(self, command: str, timeout: float = 20.0) -> str:
        return self.run("shell", command, timeout=timeout)

    def ensure_device(self, wait_s: float = 90.0) -> None:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                state = self.run("get-state", timeout=5.0).strip()
                if state == "device":
                    return
            except AdbDown:
                pass
            if time.monotonic() >= deadline:
                raise AdbDown(
                    "الجهاز غير متصل عبر ADB بعد %.0f ثانية (منفصل أو يعيد التشغيل)"
                    % wait_s
                )
            time.sleep(0.5)

    def ensure_forward(self) -> None:
        local = "tcp:%d" % self.cfg.local_port
        remote = "tcp:%d" % self.cfg.remote_port
        try:
            self.run("forward", local, remote, timeout=10.0)
        except AdbDown:
            try:
                self.run("forward", "--remove", local, timeout=10.0)
            except AdbDown:
                pass
            self.run("forward", local, remote, timeout=10.0)

    def uptime(self) -> float:
        return float(self.shell("cat /proc/uptime", timeout=10.0).split()[0])

    def prop(self, name: str) -> str:
        return self.shell("getprop %s" % name, timeout=10.0).strip()

    def reboot(self) -> None:
        self.run("reboot", timeout=10.0)
