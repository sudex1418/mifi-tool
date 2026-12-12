import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from mifi import ussd
from mifi.config import Config
from mifi.server import create_app


class FakeAdb:
    def __init__(self, network="LTE"):
        self.network = network

    def ensure_device(self, wait_s=90.0):
        return None

    def ensure_forward(self):
        return None

    def uptime(self):
        return 42.0

    def prop(self, name):
        return {
            "gsm.network.type": self.network,
            "gsm.operator.alpha": "Test Operator",
            "gsm.sim.state": "READY",
        }.get(name, "")

    def shell(self, cmd, timeout=20.0):
        return ("Row: 0 _id=1, address=A, date=1511775169, "
                "type=1, read=1, body=one\n")

    def reboot(self):
        self.rebooted = True


class FakeApi:
    def __init__(self, adb=None):
        self.adb = adb
        self.calls = []

    def call(self, cmdid, params=None, timeout=None):
        self.calls.append((cmdid, params))
        if cmdid == "getnetworkmode":
            return {"reply": "ok", "params": {"netmode": "1"}}
        if cmdid == "getwifiinfo":
            return {"reply": "ok", "params": {
                "wifistate": "open", "wifissid": "old", "wifipass": "12345678",
                "wifichan": "6", "wifiauth": "4", "wifibrocast": True}}
        if cmdid == "setnetworkmode" and self.adb is not None:
            self.adb.network = "LTE"
        return {"reply": "ok"}


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.adb = FakeAdb()
        self.api = FakeApi(self.adb)
        self.app = create_app(Config(), self.adb, self.api)
        self.client = TestClient(self.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(ussd, "PENDING_PATH",
                              Path(self.tmp.name) / "pending.json")
        p.start(); self.addCleanup(p.stop)
        p2 = mock.patch("mifi.ussd.time.sleep")
        p2.start(); self.addCleanup(p2.stop)

    def test_state_endpoint(self):
        r = self.client.get("/api/state")
        self.assertEqual(r.status_code, 200)
        self.assertIn("network_type", r.json())
        self.assertEqual(r.json()["network_type"], "LTE")

    def test_ussd_requires_code(self):
        self.assertEqual(self.client.post("/api/ussd", json={}).status_code, 422)

    def test_ussd_rejects_non_code_characters(self):
        r = self.client.post("/api/ussd", json={"code": "*000#; reboot"})
        self.assertEqual(r.status_code, 422)

    def test_sms_limit_must_be_positive(self):
        self.assertEqual(self.client.get("/api/sms?limit=-1").status_code, 422)

    def test_sms_list(self):
        r = self.client.get("/api/sms?limit=5")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()[0]["id"], 1)

    def test_net_set_validates_mode(self):
        self.assertEqual(
            self.client.post("/api/net", json={"mode": "5g"}).status_code, 400
        )
        r = self.client.post("/api/net", json={"mode": "3g"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(("setnetworkmode", {"netmode": "2"}), self.api.calls)

    def test_wifi_set_validates_password(self):
        r = self.client.post("/api/wifi",
                             json={"ssid": "new", "password": "short"})
        self.assertEqual(r.status_code, 400)

    def test_wifi_set_rejects_empty_ssid(self):
        r = self.client.post("/api/wifi",
                             json={"ssid": "  ", "password": "12345678"})
        self.assertEqual(r.status_code, 400)

    def test_ussd_forwards_keep_3g(self):
        result = ussd.UssdResult(True, "x", False, 0, "<xml/>")
        with mock.patch("mifi.server.ussd.send", return_value=result) as send:
            r = self.client.post("/api/ussd",
                                 json={"code": "*000#", "keep_3g": True})
        self.assertEqual(r.status_code, 200)
        send.assert_called_once()
        self.assertTrue(send.call_args.kwargs["keep_3g"])

    def test_reboot_requires_confirm(self):
        self.assertEqual(self.client.post("/api/reboot", json={}).status_code, 400)
        r = self.client.post("/api/reboot", json={"confirm": True})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self.adb.rebooted)

    def test_index_is_rtl_dashboard(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn('dir="rtl"', r.text)
        self.assertIn('id="ussd-out"', r.text)

    def test_index_has_language_toggle(self):
        body = self.client.get("/").text
        self.assertIn('id="btn-lang"', body)
        self.assertIn('data-i18n="tab.overview"', body)
        self.assertIn('"MiFi Dashboard"', body)
        self.assertIn('"العربية"', body)

    def test_index_has_no_default_ussd_code(self):
        body = self.client.get("/").text
        self.assertNotRegex(body, r'id="ussd-code"[^>]*value="\*')
        self.assertNotIn("btn-balance2", body)

    def test_api_error_maps_to_503(self):
        self.api.call = mock.Mock(side_effect=__import__(
            "mifi.errors", fromlist=["ApiDead"]).ApiDead("رد فارغ"))
        r = self.client.get("/api/state")
        self.assertEqual(r.status_code, 200)  # state tolerates api death
        r = self.client.post("/api/net", json={"mode": "lte"})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["code"], "ApiDead")


if __name__ == "__main__":
    unittest.main()
