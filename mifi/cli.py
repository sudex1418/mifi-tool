"""Command line interface. Every command accepts --json where it matters."""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from . import config
from .adb import Adb, discover
from .config import Config
from .diag import doctor as run_doctor
from .errors import MifiError
from .sms import export as sms_export
from .sms import list_messages
from .status import state
from .ussd import cancel as ussd_cancel
from .ussd import reply as ussd_reply
from .ussd import send as ussd_send
from .webapi import WebApi

NETMODE = {"lte": "1", "4g": "1", "3g": "2"}


def _make():
    cfg = config.load()
    if not cfg.serial:
        cfg.serial = discover()
    adb = Adb(cfg)
    return cfg, adb, WebApi(cfg, adb)


def _emit(obj, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            if value is not None:
                print("%s: %s" % (key, value))
    else:
        print(obj)


def _sms_table(messages: list[dict]) -> None:
    print("%-4s %-16s %-18s %s" % ("#", "التاريخ", "المرسل", "النص"))
    for m in messages:
        date = (m["date_iso"].replace("T", " ")[:16]
                if m.get("date_iso") else "غير معروف")
        body = m["body"].replace("\n", " ")
        if len(body) > 60:
            body = body[:57] + "..."
        print("%-4d %-16s %-18s %s" % (m["id"], date, m["address"], body))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mifi", description="إدارة MiFi T-ELEK-4G-412B (TM3-E) عبر ADB"
    )
    sub = parser.add_subparsers(dest="cmd")

    status = sub.add_parser("status", help="حالة الجهاز")
    status.add_argument("--json", action="store_true")

    sms = sub.add_parser("sms", help="الرسائل النصية")
    sms_sub = sms.add_subparsers(dest="sub")
    sl = sms_sub.add_parser("list")
    sl.add_argument("--limit", type=int)
    sl.add_argument("--unread", action="store_true")
    sl.add_argument("--json", action="store_true")
    se = sms_sub.add_parser("export")
    se.add_argument("--dir")

    ussd = sub.add_parser("ussd", help="أكواد USSD (3G فقط)")
    u_sub = ussd.add_subparsers(dest="sub")
    us = u_sub.add_parser("send")
    us.add_argument("code", nargs="?")
    us.add_argument("--keep-3g", action="store_true", dest="keep_3g")
    us.add_argument("--cancel", action="store_true")
    us.add_argument("--json", action="store_true")
    ur = u_sub.add_parser("reply")
    ur.add_argument("text", nargs="?")
    ur.add_argument("--json", action="store_true")
    u_sub.add_parser("cancel")

    net = sub.add_parser("net", help="وضع الشبكة")
    n_sub = net.add_subparsers(dest="sub")
    n_sub.add_parser("show")
    ns = n_sub.add_parser("set")
    ns.add_argument("mode", choices=sorted(NETMODE))

    wifi = sub.add_parser("wifi", help="نقطة اتصال الجهاز")
    w_sub = wifi.add_subparsers(dest="sub")
    w_sub.add_parser("show")
    ws = w_sub.add_parser("set")
    ws.add_argument("ssid")
    ws.add_argument("password")

    apn = sub.add_parser("apn", help="إعدادات APN")
    a_sub = apn.add_subparsers(dest="sub")
    a_sub.add_parser("show")

    device = sub.add_parser("device", help="معلومات/إعادة تشغيل")
    d_sub = device.add_subparsers(dest="sub")
    d_sub.add_parser("info")
    dr = d_sub.add_parser("reboot")
    dr.add_argument("--yes", action="store_true")

    doc = sub.add_parser("doctor", help="فحص وإصلاح")
    doc.add_argument("--fix", nargs="?", const=True, default=False,
                     choices=[True, "reboot"])
    doc.add_argument("--json", action="store_true")

    serve = sub.add_parser("serve", help="لوحة ويب محلية")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--host", default="127.0.0.1")

    cfg = sub.add_parser("config", help="إعدادات الأداة")
    c_sub = cfg.add_subparsers(dest="sub")
    cs = c_sub.add_parser("set")
    cs.add_argument("--pass", dest="password")
    cs.add_argument("--user", dest="user")
    cs.add_argument("--serial", dest="serial")

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 2

    if args.cmd == "config":
        if args.sub != "set":
            parser.parse_args(["config", "--help"])
            return 2
        cfg = config.load()
        if args.password is not None:
            cfg.admin_pass = args.password
        if args.user is not None:
            cfg.admin_user = args.user
        if args.serial is not None:
            cfg.serial = args.serial
        config.save(cfg)
        print("حُفظت الإعدادات في %s (صلاحية 600)" % config.CONFIG_PATH)
        return 0

    try:
        cfg, adb, api = _make()
        if args.cmd == "serve":
            return _serve(args, cfg, adb, api)
        return _run(args, cfg, adb, api)
    except MifiError as exc:
        print("خطأ: %s" % exc, file=sys.stderr)
        return 1


def _serve(args, cfg: Config, adb: Adb, api: WebApi) -> int:
    import uvicorn

    from .server import create_app

    app = create_app(cfg, adb, api)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _need_sub(args, parser_name: str) -> bool:
    if not getattr(args, "sub", None):
        print("خطأ: حدّد أمراً فرعياً لـ %s" % parser_name, file=sys.stderr)
        return False
    return True


def _run(args, cfg: Config, adb: Adb, api: WebApi) -> int:
    if args.cmd == "status":
        _emit(state(cfg, adb, api), args.json)
        return 0

    if args.cmd == "sms":
        if not _need_sub(args, "sms"):
            return 2
        if args.sub == "list":
            messages = list_messages(adb, limit=args.limit)
            if args.unread:
                messages = [m for m in messages if not m["read"]]
            if args.json:
                _emit(messages, True)
            else:
                _sms_table(messages)
            return 0
        target = Path(args.dir) if args.dir else Path("sms_export")
        paths = sms_export(adb, target)
        for kind, path in paths.items():
            print("%s: %s" % (kind, path))
        return 0

    if args.cmd == "ussd":
        if not _need_sub(args, "ussd"):
            return 2
        if args.sub == "send":
            if not args.code:
                print("خطأ: مرّر الكود (كود USSD من المشغّل)",
                      file=sys.stderr)
                return 2
            result = ussd_send(cfg, adb, api, args.code,
                               keep_3g=args.keep_3g, cancel=args.cancel)
            _ussd_print(result, args.json)
            return 0
        if args.sub == "reply":
            if not args.text:
                print("خطأ: مرّر نص الرد، مثال: mifi ussd reply 1",
                      file=sys.stderr)
                return 2
            result = ussd_reply(cfg, adb, api, args.text)
            _ussd_print(result, args.json)
            return 0
        ussd_cancel(cfg, adb, api)
        print("أُغلقت نافذة USSD وأُعيد وضع الشبكة الأصلي")
        return 0

    if args.cmd == "net":
        if not _need_sub(args, "net"):
            return 2
        if args.sub == "show":
            snapshot = state(cfg, adb, api)
            _emit({k: snapshot[k] for k in
                   ("netmode", "network_type", "operator", "sim_state")}, False)
            return 0
        api.call("setnetworkmode", {"netmode": NETMODE[args.mode]})
        print("تم ضبط وضع الشبكة على %s" % args.mode)
        return 0

    if args.cmd == "wifi":
        if not _need_sub(args, "wifi"):
            return 2
        if args.sub == "show":
            data = api.call("getwifiinfo").get("params") or {}
            shown = dict(data)
            if shown.get("wifipass"):
                shown["wifipass"] = "*" * len(shown["wifipass"])
            _emit(shown, True)
            return 0
        if not (8 <= len(args.password) <= 32):
            print("خطأ: كلمة مرور الواي فاي يجب أن تكون 8–32 حرفاً",
                  file=sys.stderr)
            return 2
        if not args.ssid.strip():
            print("خطأ: اسم الشبكة مطلوب", file=sys.stderr)
            return 2
        if len(args.ssid) > 64:
            print("خطأ: اسم الشبكة يجب ألا يتجاوز 64 حرفاً", file=sys.stderr)
            return 2
        params = api.call("getwifiinfo").get("params") or {}
        params["wifissid"] = args.ssid
        params["wifipass"] = args.password
        if str(params.get("wifiauth", "0")) == "0":
            params["wifiauth"] = "4"
        api.call("setwifiinfo", params)
        print("حُفظت إعدادات الواي فاي. تنبيه: سيُقطع اتصال العملاء الحاليين.")
        return 0

    if args.cmd == "apn":
        if not _need_sub(args, "apn"):
            return 2
        _emit(api.call("getapninfo").get("params") or {}, True)
        return 0

    if args.cmd == "device":
        if not _need_sub(args, "device"):
            return 2
        if args.sub == "info":
            info = {
                "produce": api.call("getproduceinfo").get("params"),
                "system": api.call("getsysinfo").get("params"),
            }
            _emit(info, True)
            return 0
        if not args.yes:
            print("خطأ: إعادة التشغيل تتطلب --yes", file=sys.stderr)
            return 2
        adb.reboot()
        print("أُرسل أمر إعادة التشغيل")
        return 0

    if args.cmd == "doctor":
        checks = run_doctor(cfg, adb, api, fix=args.fix)
        if args.json:
            _emit(checks, True)
        else:
            for c in checks:
                print("%s %s — %s" % ("✓" if c["ok"] else "✗",
                                      c["check"], c["detail"]))
        return 0 if all(c["ok"] for c in checks) else 1

    print("أمر غير معروف", file=sys.stderr)
    return 2


def _ussd_print(result, as_json: bool) -> None:
    if as_json:
        _emit(dataclasses.asdict(result), True)
        return
    print(result.text)
    print("— mode=%s، تفاعلي=%s" % (result.mode, "نعم" if result.interactive else "لا"))
    if result.interactive:
        print("أكمل بـ: mifi ussd reply <نص>  أو أغلق بـ: mifi ussd cancel")
