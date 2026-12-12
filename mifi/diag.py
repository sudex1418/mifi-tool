"""Self-checks, and the only place that repairs a half-finished operation."""
from __future__ import annotations

import re

from . import ussd
from .adb import Adb
from .config import Config
from .errors import MifiError
from .webapi import WebApi

EXPECTED_CMDS = {
    # Only the commands this tool depends on. The dashboard sends a few more
    # (login, changepass, setwifiok...) through hooks that never appear as a
    # literal `cmdid:"..."` in the bundle, so they are not checkable here.
    "getoverview", "getnetworkmode", "setnetworkmode",
    "getwifiinfo", "setwifiinfo",
    "getapninfo", "getproduceinfo", "getsysinfo",
}


def _fetch_cmdids(cfg: Config) -> set[str] | None:
    """Read the command list out of the JS bundle the daemon serves."""
    import requests

    base = "http://%s:%d" % (cfg.host, cfg.local_port)
    try:
        index = requests.get(base + "/", timeout=5).text
        match = re.search(r"/static/js/(app\.[a-f0-9]+\.js)", index)
        if not match:
            return None
        js = requests.get(base + "/static/js/" + match.group(1), timeout=15).text
    except Exception:
        return None
    found = set(re.findall(r'cmdid:"([a-z]+)"', js))
    return found or None


def doctor(cfg: Config, adb: Adb, api: WebApi, fix=False) -> list[dict]:
    checks: list[dict] = []

    def add(check: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": check, "ok": ok, "detail": detail})

    try:
        adb.ensure_device(wait_s=3.0)
        add("adb", True, "الجهاز متصل")
    except MifiError as exc:
        add("adb", False, str(exc))
        return checks

    try:
        adb.ensure_forward()
        add("forward", True, "tcp:%d → tcp:%d"
            % (cfg.local_port, cfg.remote_port))
    except MifiError as exc:
        add("forward", False, str(exc))

    try:
        api.call("getoverview")
        add("api", True, "خادم الويب يستجيب")
    except MifiError as exc:
        add("api", False, "%s — جرّب إعادة تشغيل الجهاز" % exc)

    try:
        adb.shell(
            "content query --uri content://sms --projection _id", timeout=30.0
        )
        add("sms_read", True, "قراءة SMS تعمل")
    except MifiError as exc:
        add("sms_read", False,
            "تعذّرت قراءة SMS (%s) — يلزم مساعد موقّع بمفتاح النظام" % exc)

    found = _fetch_cmdids(cfg)
    if found is None:
        add("cmdids", False, "تعذّر جلب حزمة الواجهة من الخادم")
    else:
        missing = sorted(EXPECTED_CMDS - found)
        add("cmdids", not missing,
            ("ناقص: " + ", ".join(missing)) if missing else
            "كل الأوامر المتوقعة موجودة")

    pending = ussd._read_pending()
    if pending:
        if fix:
            try:
                ussd.restore_pending(adb, api)
                add("pending_restore", True,
                    "أُعيد netmode إلى %s" % pending.get("original_netmode"))
            except MifiError as exc:
                add("pending_restore", False, str(exc))
        else:
            add("pending_restore", False,
                "تغيير شبكة معلّق (netmode=%s) — شغّل doctor --fix"
                % pending.get("original_netmode"))
    else:
        add("pending_restore", True, "لا يوجد شيء معلّق")

    if fix == "reboot":
        adb.reboot()
        add("reboot", True, "أُرسل أمر إعادة التشغيل")

    return checks
