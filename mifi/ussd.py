"""USSD engine: temporarily switch to 3G, send the code, read the dialog.

LTE on this device has no CS domain (no IMS/VoLTE on Android 4.4), so every
code fails instantly with UNSOL_ON_USSD 2. USSD only works on 3G/2G. Any
temporary network change is journaled in pending.json so a crash, a killed
process, or a device reboot can be repaired later by `doctor --fix`.
"""
from __future__ import annotations

import html
import json
import os
import re
import time
from dataclasses import dataclass

from .adb import Adb
from .config import CACHE_DIR, Config
from .errors import AdbDown, MifiError, UssdError
from .webapi import WebApi

PENDING_PATH = CACHE_DIR / "pending.json"

CS_TYPES = {"UMTS", "HSPA", "HSPAP", "HSDPA", "EDGE", "GPRS"}


@dataclass
class UssdResult:
    ok: bool
    text: str
    interactive: bool
    mode: int | None
    raw: str


# --- journal -------------------------------------------------------------
def _write_pending(data: dict) -> None:
    PENDING_PATH.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(PENDING_PATH.parent, 0o700)
    tmp = PENDING_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, PENDING_PATH)


def _read_pending() -> dict | None:
    try:
        return json.loads(PENDING_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _clear_pending() -> None:
    try:
        PENDING_PATH.unlink()
    except OSError:
        pass


# --- parsing -------------------------------------------------------------
_LABELS = {"ok", "send", "cancel", "dismiss", "ussd", "إرسال", "إلغاء", "موافق"}
_CODE_RE = re.compile(r"^[*#+0-9]+$")
_UNSAFE_REPLY = set("'\"`$;&|<>\\()\n\r\t")


def _validate_code(code: str) -> str:
    code = (code or "").strip()
    if not _CODE_RE.match(code):
        raise UssdError(
            "كود USSD غير صالح — يُسمح بالأرقام و * و # و + فقط"
        )
    return code


def _validate_reply(text: str) -> str:
    if not (text or "").strip():
        raise UssdError("نص الرد فارغ")
    if any(ord(ch) < 32 or ch in _UNSAFE_REPLY for ch in text):
        raise UssdError("نص الرد يحتوي محارف غير مسموحة")
    return text
_ERRORS = {
    "connection problem or invalid mmi code.",
    "حدثت مشكلة في الاتصال أو رمز mmi غير صالح.",
}


def parse_dialog(xml: str) -> tuple[str, bool]:
    if not xml:
        return "", False
    text = html.unescape(xml)
    nodes = re.findall(r'text="([^"]*)"', text)
    interactive = any(t.strip().lower() in {"send", "cancel", "إرسال", "إلغاء"}
                      for t in nodes)
    bodies = [
        t for t in nodes
        if t.strip() and t.strip().lower() not in _LABELS
        and t.strip().lower() not in _ERRORS
    ]
    message = max(bodies, key=len) if bodies else ""
    for suffix in ("Connection problem or invalid MMI code.",
                   "حدثت مشكلة في الاتصال أو رمز MMI غير صالح."):
        message = message.replace(suffix, "")
    return message.strip(), interactive


def parse_mode(log: str, code: str | None = None) -> int | None:
    matches = re.findall(r"UNSOL_ON_USSD\s+(\d+)", log or "")
    return int(matches[-1]) if matches else None


def _find_button(xml: str, labels=("Send", "إرسال")) -> tuple[int, int] | None:
    text = html.unescape(xml or "")
    for tag in re.findall(r"<node\b[^>]*>", text):
        if not any('text="%s"' % label in tag for label in labels):
            continue
        m = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', tag)
        if m:
            x1, y1, x2, y2 = map(int, m.groups())
            return ((x1 + x2) // 2, (y1 + y2) // 2)
    return None


# --- primitives ----------------------------------------------------------
def _current_netmode(api: WebApi) -> str:
    try:
        data = api.call("getnetworkmode")
    except MifiError:
        return "1"
    params = data.get("params") or {}
    value = params.get("netmode") or data.get("netmode") or "1"
    return str(value)


def _set_mode(api: WebApi, mode: str) -> None:
    api.call("setnetworkmode", {"netmode": str(mode)})


def _wait_cs(adb: Adb, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if adb.prop("gsm.network.type") in CS_TYPES:
                return
        except AdbDown:
            pass
        if time.monotonic() >= deadline:
            raise UssdError(
                "لم تنتقل الشبكة إلى 3G/2G خلال %.0f ثانية — لا يمكن إرسال USSD"
                % timeout
            )
        time.sleep(1.0)


def _wait_lte(adb: Adb, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if "LTE" in adb.prop("gsm.network.type"):
                return True
        except AdbDown:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(1.0)


def _wake(adb: Adb) -> None:
    for key in ("224", "82"):
        try:
            adb.shell("input keyevent %s" % key, timeout=10.0)
        except AdbDown:
            pass


def _dial(adb: Adb, code: str) -> None:
    target = code.replace("#", "%23")
    adb.shell(
        "am start -a android.intent.action.CALL -d 'tel:%s'" % target,
        timeout=15.0,
    )


def _dump(adb: Adb) -> str:
    try:
        adb.shell("uiautomator dump /sdcard/ussd.xml >/dev/null 2>&1", timeout=15.0)
        return adb.shell("cat /sdcard/ussd.xml", timeout=15.0)
    except AdbDown:
        return ""


def _read_dialog(adb: Adb, settle: float = 0.0) -> tuple[str, bool, str]:
    if settle:
        time.sleep(settle)
    deadline = time.monotonic() + 20.0
    last = ("", False, "")
    while time.monotonic() < deadline:
        xml = _dump(adb)
        text, interactive = parse_dialog(xml)
        if text:
            last = (text, interactive, xml)
            break
        time.sleep(1.0)
    if not last[0]:
        raise UssdError("لم يظهر رد USSD على الشاشة خلال 20 ثانية")
    time.sleep(2.0)
    xml = _dump(adb)
    text, interactive = parse_dialog(xml)
    if text:
        return text, interactive, xml
    return last


def _read_mode(adb: Adb) -> int | None:
    try:
        return parse_mode(adb.shell("logcat -b radio -d", timeout=15.0))
    except AdbDown:
        return None


def _close_dialog(adb: Adb) -> None:
    try:
        adb.shell("input keyevent 4", timeout=10.0)
    except AdbDown:
        pass


def _restore(adb: Adb, api: WebApi, original: str, keep: bool = False) -> None:
    if keep:
        _clear_pending()
        return
    if str(original) != "2":
        try:
            current = adb.prop("gsm.network.type")
        except AdbDown:
            current = ""
        already = str(original) == "1" and "LTE" in current
        if not already:
            _set_mode(api, original)
            if str(original) == "1":
                _wait_lte(adb)
    _clear_pending()


# --- public --------------------------------------------------------------
def send(cfg: Config, adb: Adb, api: WebApi, code: str,
         keep_3g: bool = False, cancel: bool = False) -> UssdResult:
    code = _validate_code(code)
    pending = _read_pending()
    if pending:
        if pending.get("dialog_open"):
            raise UssdError(
                "توجد جلسة USSD تفاعلية مفتوحة — أكملها بـ ussd reply "
                "أو أغلقها بـ ussd cancel"
            )
        restore_pending(adb, api)  # repair a switch left by a crash
    original = _current_netmode(api)
    _write_pending({
        "action": "ussd",
        "original_netmode": original,
        "code": code,
        "started_at": time.time(),
        "dialog_open": False,
        "keep_3g": bool(keep_3g),
    })
    try:
        _set_mode(api, "2")
        _wait_cs(adb)
        _wake(adb)
        _dial(adb, code)
        text, interactive, xml = _read_dialog(adb)
        mode = _read_mode(adb)
        if mode == 2:
            raise UssdError(
                "فشل إرسال USSD (UNSOL_ON_USSD 2) — تأكد أن الشبكة على 3G"
            )
        result = UssdResult(True, text, interactive, mode, xml)
        if interactive and not cancel:
            _write_pending({
                "action": "ussd",
                "original_netmode": original,
                "code": code,
                "started_at": time.time(),
                "dialog_open": True,
                "keep_3g": bool(keep_3g),
            })
            return result
        _close_dialog(adb)
        _restore(adb, api, original, keep=keep_3g)
        return result
    except BaseException:
        _close_dialog(adb)
        try:
            _restore(adb, api, original, keep=keep_3g)
        except MifiError:
            pass  # journal stays; doctor --fix will restore later
        raise


def reply(cfg: Config, adb: Adb, api: WebApi, text: str) -> UssdResult:
    pending = _read_pending()
    if not pending or not pending.get("dialog_open"):
        raise UssdError("لا توجد جلسة USSD مفتوحة — أرسل الكود أولاً")
    text = _validate_reply(text)
    _wake(adb)
    xml = _dump(adb)
    current, interactive = parse_dialog(xml)
    if not current:
        raise UssdError("لا توجد نافذة USSD على الشاشة")
    if not interactive:
        raise UssdError("النافذة الحالية لا تقبل رداً (لا يوجد زر إرسال)")
    coords = _find_button(xml)
    if not coords:
        raise UssdError("لم أجد زر الإرسال في نافذة USSD")
    safe = text.replace(" ", "%s")
    adb.shell("input text '%s'" % safe, timeout=15.0)
    adb.shell("input tap %d %d" % coords, timeout=15.0)
    new_text, new_interactive, new_xml = _read_dialog(adb, settle=2.0)
    mode = _read_mode(adb)
    if mode == 2:
        raise UssdError("فشل إرسال الرد (UNSOL_ON_USSD 2)")
    result = UssdResult(True, new_text, new_interactive, mode, new_xml)
    if new_interactive:
        pending["dialog_open"] = True
        _write_pending(pending)
        return result
    _close_dialog(adb)
    _restore(adb, api, pending.get("original_netmode", "1"),
             keep=bool(pending.get("keep_3g")))
    return result



def cancel(cfg: Config, adb: Adb, api: WebApi) -> None:
    pending = _read_pending()
    _close_dialog(adb)
    if pending:
        _restore(adb, api, pending.get("original_netmode", "1"))
    else:
        _clear_pending()


def restore_pending(adb: Adb, api: WebApi) -> bool:
    """Repair a journaled netmode change left by a crash/reboot."""
    pending = _read_pending()
    if not pending:
        _clear_pending()
        return False
    if pending.get("dialog_open"):
        _close_dialog(adb)
    _restore(adb, api, pending.get("original_netmode", "1"))
    return True
