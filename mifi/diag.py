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

_STRINGS = {
    "ar": {
        "adb_ok": "الجهاز متصل",
        "forward": "tcp:{local} → tcp:{remote}",
        "api_ok": "خادم الويب يستجيب",
        "api_fail": "{err} — جرّب إعادة تشغيل الجهاز",
        "sms_ok": "تعمل",
        "sms_fail": "تعذّرت قراءة SMS ({err}) — يلزم مساعد موقّع بمفتاح النظام",
        "cmdids_fetch": "تعذّر جلب حزمة الواجهة من الخادم",
        "cmdids_missing": "ناقص: {missing}",
        "cmdids_ok": "كل الأوامر المتوقعة موجودة",
        "pending_restored": "أُعيد netmode إلى {mode}",
        "pending_fix": "تغيير شبكة معلّق (netmode={mode}) — شغّل doctor --fix",
        "pending_none": "لا يوجد شيء معلّق",
        "reboot": "أُرسل أمر إعادة التشغيل",
    },
    "en": {
        "adb_ok": "device connected",
        "forward": "tcp:{local} → tcp:{remote}",
        "api_ok": "web server responds",
        "api_fail": "{err} — try rebooting the device",
        "sms_ok": "works",
        "sms_fail": "SMS read failed ({err}) — a helper signed with the "
                    "platform key is required",
        "cmdids_fetch": "could not fetch the UI bundle from the server",
        "cmdids_missing": "missing: {missing}",
        "cmdids_ok": "all expected commands present",
        "pending_restored": "restored netmode to {mode}",
        "pending_fix": "pending network change (netmode={mode}) — "
                       "run doctor --fix",
        "pending_none": "nothing pending",
        "reboot": "reboot command sent",
    },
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


def doctor(cfg: Config, adb: Adb, api: WebApi, fix=False,
           lang: str = "ar") -> list[dict]:
    checks: list[dict] = []
    L = _STRINGS["en" if str(lang).lower().startswith("en") else "ar"]

    def add(check: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": check, "ok": ok, "detail": detail})

    try:
        adb.ensure_device(wait_s=3.0)
        add("adb", True, L["adb_ok"])
    except MifiError as exc:
        add("adb", False, str(exc))
        return checks

    try:
        adb.ensure_forward()
        add("forward", True,
            L["forward"].format(local=cfg.local_port, remote=cfg.remote_port))
    except MifiError as exc:
        add("forward", False, str(exc))

    try:
        api.call("getoverview")
        add("api", True, L["api_ok"])
    except MifiError as exc:
        add("api", False, L["api_fail"].format(err=exc))

    try:
        adb.shell(
            "content query --uri content://sms --projection _id", timeout=30.0
        )
        add("sms_read", True, L["sms_ok"])
    except MifiError as exc:
        add("sms_read", False, L["sms_fail"].format(err=exc))

    found = _fetch_cmdids(cfg)
    if found is None:
        add("cmdids", False, L["cmdids_fetch"])
    else:
        missing = sorted(EXPECTED_CMDS - found)
        add("cmdids", not missing,
            L["cmdids_missing"].format(missing=", ".join(missing))
            if missing else L["cmdids_ok"])

    pending = ussd._read_pending()
    if pending:
        if fix:
            try:
                ussd.restore_pending(adb, api)
                add("pending_restore", True, L["pending_restored"].format(
                    mode=pending.get("original_netmode")))
            except MifiError as exc:
                add("pending_restore", False, str(exc))
        else:
            add("pending_restore", False, L["pending_fix"].format(
                mode=pending.get("original_netmode")))
    else:
        add("pending_restore", True, L["pending_none"])

    if fix == "reboot":
        adb.reboot()
        add("reboot", True, L["reboot"])

    return checks
