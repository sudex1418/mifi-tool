import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mifi import diag, ussd
from mifi.config import Config
from mifi.errors import AdbDown, ApiDead
from mifi.status import state


class FakeAdb:
    def __init__(self, network="LTE", uptime="42.0"):
        self.network = network
        self._uptime = uptime
        self.shell_out = "Row: 0 _id=1, address=A, date=1511775169, type=1, read=1, body=x"
        self.shell_calls = []

    def ensure_device(self, wait_s=90.0):
        return None

    def ensure_forward(self):
        return None

    def uptime(self):
        return float(self._uptime)

    def prop(self, name):
        return {
            "gsm.network.type": self.network,
            "gsm.operator.alpha": "Test Operator",
            "gsm.sim.state": "READY",
        }.get(name, "")

    def shell(self, cmd, timeout=20.0):
        self.shell_calls.append(cmd)
        return self.shell_out

    def reboot(self):
        self.rebooted = True


class FakeApi:
    def __init__(self, adb=None, dead=False):
        self.adb = adb
        self.dead = dead
        self.calls = []

    def call(self, cmdid, params=None, timeout=None):
        if self.dead:
            raise ApiDead("رد فارغ")
        self.calls.append((cmdid, params))
        if cmdid == "getnetworkmode":
            return {"reply": "ok", "params": {"netmode": "1"}}
        if cmdid == "setnetworkmode" and self.adb is not None:
            self.adb.network = "HSPA" if str(params.get("netmode")) == "2" else "LTE"
        return {"reply": "ok"}


class StateTest(unittest.TestCase):
    def test_state_uses_adb_and_tolerates_api_dead(self):
        adb = FakeAdb(network="LTE", uptime="42")
        s = state(Config(), adb, FakeApi(dead=True))
        self.assertTrue(s["adb_ok"])
        self.assertFalse(s["api_ok"])
        self.assertEqual(s["network_type"], "LTE")
        self.assertEqual(s["operator"], "Test Operator")
        self.assertEqual(s["sim_state"], "READY")
        self.assertAlmostEqual(s["uptime_s"], 42.0)
        self.assertEqual(s["sms_count"], 1)
        self.assertIn("pending", s)

    def test_state_reports_adb_down(self):
        class Down(FakeAdb):
            def ensure_device(self, wait_s=90.0):
                raise AdbDown("no device")

        s = state(Config(), Down(), FakeApi())
        self.assertFalse(s["adb_ok"])
        self.assertEqual(s["netmode"], "1")  # api still works
        self.assertIn("ADB", s["last_error"])


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pending = Path(self.tmp.name) / "pending.json"
        p1 = mock.patch.object(ussd, "PENDING_PATH", self.pending)
        p1.start(); self.addCleanup(p1.stop)
        p2 = mock.patch.object(diag, "_fetch_cmdids", return_value=None)
        p2.start(); self.addCleanup(p2.stop)
        p3 = mock.patch("mifi.ussd.time.sleep")
        p3.start(); self.addCleanup(p3.stop)
        counter = {"t": 0.0}

        def now():
            counter["t"] += 1
            return counter["t"]

        p4 = mock.patch("mifi.ussd.time.monotonic", side_effect=now)
        p4.start(); self.addCleanup(p4.stop)

    def test_doctor_flags_pending_restore(self):
        self.pending.write_text(json.dumps({
            "action": "ussd", "original_netmode": "1",
            "code": "*001#", "dialog_open": True,
        }))
        adb = FakeAdb(network="HSPA")
        api = FakeApi(adb=adb)
        checks = {c["check"]: c for c in
                  diag.doctor(Config(), adb, api, fix=False)}
        self.assertFalse(checks["pending_restore"]["ok"])

    def test_doctor_fix_restores_pending(self):
        self.pending.write_text(json.dumps({
            "action": "ussd", "original_netmode": "1",
            "code": "*001#", "dialog_open": True,
        }))
        adb = FakeAdb(network="HSPA")
        api = FakeApi(adb=adb)
        checks = {c["check"]: c for c in
                  diag.doctor(Config(), adb, api, fix=True)}
        self.assertTrue(checks["pending_restore"]["ok"])
        self.assertFalse(self.pending.exists())
        self.assertEqual(adb.network, "LTE")

    def test_doctor_checks_sms_read_and_api(self):
        adb = FakeAdb()
        checks = {c["check"]: c for c in
                  diag.doctor(Config(), adb, FakeApi(adb=adb))}
        self.assertTrue(checks["sms_read"]["ok"])
        self.assertTrue(checks["api"]["ok"])
        self.assertTrue(checks["adb"]["ok"])

    def test_doctor_english_messages(self):
        adb = FakeAdb()
        checks = {c["check"]: c for c in
                  diag.doctor(Config(), adb, FakeApi(adb=adb), lang="en")}
        self.assertEqual(checks["adb"]["detail"], "device connected")
        self.assertEqual(checks["sms_read"]["detail"], "works")
        self.assertEqual(checks["pending_restore"]["detail"], "nothing pending")

    def test_doctor_reports_sms_read_failure(self):
        class NoSms(FakeAdb):
            def shell(self, cmd, timeout=20.0):
                if "content query" in cmd:
                    raise AdbDown("Permission Denial")
                return super().shell(cmd, timeout)

        checks = {c["check"]: c for c in
                  diag.doctor(Config(), NoSms(), FakeApi())}
        self.assertFalse(checks["sms_read"]["ok"])
        self.assertIn("Permission", checks["sms_read"]["detail"])


if __name__ == "__main__":
    unittest.main()
