"""Cheap, read-mostly device state assembled from ADB + the web API."""
from __future__ import annotations

from .adb import Adb
from .config import Config
from .errors import MifiError
from .ussd import _read_pending
from .webapi import WebApi


def _sms_count(adb: Adb) -> int | None:
    try:
        out = adb.shell(
            "content query --uri content://sms --projection _id", timeout=30.0
        )
    except MifiError:
        return None
    return out.count("_id=")


def state(cfg: Config, adb: Adb, api: WebApi) -> dict:
    out = {
        "adb_ok": False,
        "api_ok": False,
        "uptime_s": None,
        "netmode": None,
        "network_type": None,
        "operator": None,
        "sim_state": None,
        "sms_count": None,
        "pending": bool(_read_pending()),
        "last_error": None,
    }

    try:
        adb.ensure_device(wait_s=2.0)
        out["adb_ok"] = True
        out["uptime_s"] = adb.uptime()
        out["network_type"] = adb.prop("gsm.network.type") or None
        out["operator"] = adb.prop("gsm.operator.alpha") or None
        out["sim_state"] = adb.prop("gsm.sim.state") or None
        out["sms_count"] = _sms_count(adb)
    except MifiError as exc:
        out["last_error"] = "ADB: %s" % exc

    try:
        data = api.call("getnetworkmode")
        params = data.get("params") or {}
        value = params.get("netmode") or data.get("netmode")
        out["netmode"] = str(value) if value is not None else None
        out["api_ok"] = True
    except MifiError as exc:
        message = "API: %s" % exc
        out["last_error"] = (
            out["last_error"] + " | " + message if out["last_error"] else message
        )

    return out
