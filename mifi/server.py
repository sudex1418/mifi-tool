"""FastAPI backend for the local dashboard. It wraps the same core as the CLI."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import diag, sms, status, ussd
from .adb import Adb
from .config import Config
from .errors import MifiError
from .webapi import WebApi

STATIC = Path(__file__).parent / "static" / "index.html"
NETMODE = {"lte": "1", "4g": "1", "3g": "2"}
EXPORT_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json",
    "html": "text/html; charset=utf-8",
}


class UssdIn(BaseModel):
    code: str = Field(min_length=1, pattern=r"^[*#+0-9]+$")
    keep_3g: bool = False


class ReplyIn(BaseModel):
    text: str = Field(min_length=1)


class NetIn(BaseModel):
    mode: str


class WifiIn(BaseModel):
    ssid: str
    password: str


class RebootIn(BaseModel):
    confirm: bool = False


def create_app(cfg: Config, adb: Adb, api: WebApi) -> FastAPI:
    app = FastAPI(title="mifi-tool", docs_url=None, redoc_url=None)
    app.state.cfg = cfg
    app.state.adb = adb
    app.state.api = api

    @app.exception_handler(MifiError)
    async def _mifi_error(request: Request, exc: MifiError):
        return JSONResponse(
            status_code=503,
            content={"code": type(exc).__name__, "message": str(exc)},
        )

    @app.get("/api/state")
    def api_state():
        return status.state(cfg, adb, api)

    @app.get("/api/sms")
    def api_sms(limit: int | None = Query(default=None, ge=1, le=1000)):
        return sms.list_messages(adb, limit=limit)

    @app.get("/api/sms/export")
    def api_sms_export(fmt: str = "csv"):
        if fmt not in EXPORT_TYPES:
            raise HTTPException(400, "الصيغة يجب أن تكون csv أو json أو html")
        with tempfile.TemporaryDirectory() as tmp:
            paths = sms.export(adb, Path(tmp))
            data = paths[fmt].read_bytes()
        return Response(
            content=data,
            media_type=EXPORT_TYPES[fmt],
            headers={"Content-Disposition": "attachment; filename=sms.%s" % fmt},
        )

    @app.post("/api/ussd")
    def api_ussd(body: UssdIn):
        result = ussd.send(cfg, adb, api, body.code, keep_3g=body.keep_3g)
        return result.__dict__

    @app.post("/api/ussd/reply")
    def api_ussd_reply(body: ReplyIn):
        result = ussd.reply(cfg, adb, api, body.text)
        return result.__dict__

    @app.post("/api/ussd/cancel")
    def api_ussd_cancel():
        ussd.cancel(cfg, adb, api)
        return {"ok": True}

    @app.post("/api/net")
    def api_net(body: NetIn):
        mode = body.mode.lower()
        if mode not in NETMODE:
            raise HTTPException(400, "الوضع يجب أن يكون lte أو 3g")
        api.call("setnetworkmode", {"netmode": NETMODE[mode]})
        return {"ok": True, "mode": mode}

    @app.post("/api/wifi")
    def api_wifi(body: WifiIn):
        if not (8 <= len(body.password) <= 32):
            raise HTTPException(400, "كلمة المرور يجب أن تكون 8–32 حرفاً")
        if not body.ssid.strip():
            raise HTTPException(400, "اسم الشبكة مطلوب")
        if len(body.ssid) > 64:
            raise HTTPException(400, "اسم الشبكة يجب ألا يتجاوز 64 حرفاً")
        params = api.call("getwifiinfo").get("params") or {}
        params["wifissid"] = body.ssid
        params["wifipass"] = body.password
        if str(params.get("wifiauth", "0")) == "0":
            params["wifiauth"] = "4"
        api.call("setwifiinfo", params)
        return {"ok": True, "warning": "سيُقطع اتصال العملاء الحاليين"}

    @app.get("/api/doctor")
    def api_doctor(fix: bool = False, lang: str = "ar"):
        return diag.doctor(cfg, adb, api, fix=fix, lang=lang)

    @app.post("/api/reboot")
    def api_reboot(body: RebootIn):
        if not body.confirm:
            raise HTTPException(400, "إعادة التشغيل تتطلب تأكيداً صريحاً")
        adb.reboot()
        return {"ok": True}

    @app.get("/")
    def index():
        if not STATIC.exists():
            raise HTTPException(404, "index.html غير موجود")
        return FileResponse(STATIC)

    return app
