"""Client for the device's admin web server, with one shared session.

The daemon is fragile: it loses sessions when idle and sometimes answers an
empty body until the device reboots. Every caller (CLI process or web
dashboard) shares one session file, guarded by a file lock, and the client
re-logs-in at most once per failed request.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time

from .adb import Adb
from .config import CACHE_DIR, Config
from .errors import ApiDead

SESSION_PATH = CACHE_DIR / "session.json"
LOCK_PATH = CACHE_DIR / "session.lock"


def _requests_transport(method: str, url: str, headers: dict, body: str,
                        timeout: float):
    import requests

    try:
        resp = requests.request(
            method, url, headers=headers, data=body, timeout=timeout
        )
    except requests.RequestException as exc:
        raise ApiDead(
            "تعذّر الوصول إلى خادم الويب (forward أو الجهاز) — %s" % exc
        ) from exc
    return resp.status_code, resp.text


@contextlib.contextmanager
def _lock():
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(LOCK_PATH.parent, 0o700)
    fd = os.open(str(LOCK_PATH), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


class WebApi:
    def __init__(self, cfg: Config, adb: Adb, transport=None):
        self.cfg = cfg
        self.adb = adb
        self.transport = transport or _requests_transport
        self._session = None

    # --- session ---------------------------------------------------------
    def _url(self) -> str:
        return "http://%s:%d/himiapi/json" % (self.cfg.host, self.cfg.local_port)

    def _read_session(self) -> str | None:
        try:
            raw = json.loads(SESSION_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        session = raw.get("session")
        return session or None

    def _write_session(self, session: str) -> None:
        SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(SESSION_PATH.parent, 0o700)
        tmp = SESSION_PATH.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"session": session, "saved_at": time.time()}),
            encoding="utf-8",
        )
        os.chmod(tmp, 0o600)
        os.replace(tmp, SESSION_PATH)

    def _login_unlocked(self) -> str:
        body = json.dumps({
            "cmdid": "login",
            "username": self.cfg.admin_user,
            "password": self.cfg.admin_pass,
        })
        headers = {"Content-Type": "application/json"}
        status, text = self.transport(
            "POST", self._url(), headers, body, self.cfg.api_timeout
        )
        if status != 200:
            raise ApiDead("رفض الخادم تسجيل الدخول (HTTP %d)" % status)
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ApiDead("رد غير صالح من الخادم عند تسجيل الدخول") from exc
        session = data.get("session")
        if data.get("reply") != "ok" or not session:
            raise ApiDead("فشل تسجيل الدخول — تحقّق من كلمة المرور")
        self._session = session
        self._write_session(session)
        return session

    def login(self) -> str:
        with _lock():
            return self._login_unlocked()

    def ensure_session(self, force: bool = False) -> str:
        with _lock():
            if self._session and not force:
                return self._session
            if not force:
                stored = self._read_session()
                if stored:
                    self._session = stored
                    return stored
            return self._login_unlocked()

    # --- api -------------------------------------------------------------
    def call(self, cmdid: str, params: dict | None = None,
             timeout: float | None = None) -> dict:
        self.adb.ensure_forward()
        self.ensure_session()
        try:
            return self._post(cmdid, params, timeout)
        except ApiDead as exc:
            if not getattr(exc, "retryable", False):
                raise
            self.ensure_session(force=True)
            return self._post(cmdid, params, timeout)

    def _post(self, cmdid: str, params: dict | None,
              timeout: float | None) -> dict:
        sid = self._session
        if not sid:
            raise ApiDead("لا توجد جلسة صالحة")
        body = json.dumps({
            "cmdid": cmdid,
            "sessionId": sid,
            "params": params or {},
        })
        headers = {
            "Content-Type": "application/json",
            "Authorization": sid,
        }
        status, text = self.transport(
            "POST", self._url(), headers, body,
            timeout if timeout is not None else self.cfg.api_timeout,
        )
        if status != 200:
            raise ApiDead("خطأ من خادم الويب (HTTP %d)" % status)
        if not text or not text.strip():
            err = ApiDead("الخادم لا يستجيب (رد فارغ) — جرّب إعادة تشغيل الجهاز")
            err.retryable = True
            raise err
        try:
            data = json.loads(text)
        except ValueError as exc:
            err = ApiDead("رد غير صالح من الخادم (ليس JSON)") 
            err.retryable = True
            raise err from exc
        if data.get("reply") != "ok":
            reply = data.get("reply")
            err = ApiDead("رفض الخادم الأمر %s: %s" % (cmdid, reply))
            if reply in ("SessionOut", "SessionTimeout"):
                err.retryable = True
            raise err
        return data
