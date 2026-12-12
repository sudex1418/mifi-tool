import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mifi import webapi
from mifi.config import Config
from mifi.errors import ApiDead
from mifi.webapi import WebApi


class FakeAdb:
    def __init__(self):
        self.forwarded = 0

    def ensure_device(self, wait_s=90.0):
        return None

    def ensure_forward(self):
        self.forwarded += 1


class WebApiTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config()
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            mock.patch.object(webapi, "SESSION_PATH",
                              Path(self.tmp.name) / "session.json"),
            mock.patch.object(webapi, "LOCK_PATH",
                              Path(self.tmp.name) / "session.lock"),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def _api(self, transport):
        return WebApi(self.cfg, FakeAdb(), transport=transport)

    def test_call_sends_auth_and_session_id(self):
        seen = {}

        def t(method, url, headers, body, timeout):
            seen.update(headers)
            seen["body"] = body
            return 200, json.dumps({"reply": "ok", "params": {"a": 1}})

        api = self._api(t)
        api._session = "S1"
        out = api.call("getoverview")
        self.assertEqual(out["params"], {"a": 1})
        self.assertEqual(seen["Authorization"], "S1")
        self.assertIn("sessionId", seen["body"])
        self.assertEqual(seen["Content-Type"], "application/json")

    def test_empty_body_is_api_dead(self):
        api = self._api(lambda *a, **k: (200, ""))
        api._session = "S1"
        with self.assertRaises(ApiDead):
            api.call("getoverview")

    def test_non_ok_reply_is_api_dead(self):
        api = self._api(lambda *a, **k: (200, '{"reply":"error"}'))
        api._session = "S1"
        with self.assertRaises(ApiDead):
            api.call("getoverview")

    def test_empty_body_relogins_once_and_recovers(self):
        replies = iter([
            (200, ""),
            (200, '{"reply":"ok","session":"NEW"}'),
            (200, '{"reply":"ok","params":{"x":1}}'),
        ])
        api = self._api(lambda *a, **k: next(replies))
        api._session = "OLD"
        out = api.call("getoverview")
        self.assertEqual(out["params"], {"x": 1})
        self.assertEqual(api._session, "NEW")

    def test_session_out_relogins_once_and_recovers(self):
        replies = iter([
            (200, '{"reply":"SessionOut"}'),
            (200, '{"reply":"ok","session":"NEW"}'),
            (200, '{"reply":"ok","params":{"y":2}}'),
        ])
        api = self._api(lambda *a, **k: next(replies))
        api._session = "OLD"
        out = api.call("setnetworkmode", {"netmode": "2"})
        self.assertEqual(out["params"], {"y": 2})
        self.assertEqual(api._session, "NEW")

    def test_ensure_session_reuses_valid_session(self):
        calls = []

        def t(m, u, headers, body, timeout):
            calls.append(body)
            return 200, '{"reply":"ok","session":"NEW"}'

        api = self._api(t)
        api._session = "OLD"
        api.ensure_session()
        self.assertEqual(api._session, "OLD")
        self.assertEqual(calls, [])

    def test_ensure_session_relogins_once_when_forced(self):
        api = self._api(lambda *a, **k: (200, '{"reply":"ok","session":"NEW"}'))
        api._session = "OLD"
        api.ensure_session(force=True)
        self.assertEqual(api._session, "NEW")

    def test_session_file_is_private_and_reused_by_new_instance(self):
        api = self._api(lambda *a, **k: (200, '{"reply":"ok","session":"NEW"}'))
        api.login()
        self.assertEqual(
            oct(os.stat(webapi.SESSION_PATH).st_mode & 0o777), "0o600"
        )
        other = self._api(lambda *a, **k: (200, '{"reply":"ok","session":"X"}'))
        other.ensure_session()
        self.assertEqual(other._session, "NEW")

    def test_login_failure_without_session_is_api_dead(self):
        api = self._api(lambda *a, **k: (200, '{"reply":"error"}'))
        with self.assertRaises(ApiDead):
            api.login()

    def test_call_ensures_forward(self):
        api = self._api(lambda *a, **k: (200, '{"reply":"ok"}'))
        api._session = "S1"
        api.call("getwifinfo")
        self.assertEqual(api.adb.forwarded, 1)


if __name__ == "__main__":
    unittest.main()
