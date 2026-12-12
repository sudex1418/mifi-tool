import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from mifi import cli, config


class FakeAdb:
    def __init__(self, network="LTE"):
        self.network = network
        self.calls = []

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
        self.calls.append(cmd)
        return ("Row: 0 _id=1, address=A, date=1511775169, "
                "type=1, read=1, body=one\n"
                "Row: 1 _id=2, address=B, date=1454947293, "
                "type=1, read=0, body=two\n")

    def reboot(self):
        self.rebooted = True


class FakeApi:
    def __init__(self):
        self.calls = []

    def call(self, cmdid, params=None, timeout=None):
        self.calls.append((cmdid, params))
        if cmdid == "getnetworkmode":
            return {"reply": "ok", "params": {"netmode": "1"}}
        if cmdid == "getwifiinfo":
            return {"reply": "ok", "params": {
                "wifistate": "open", "wifissid": "old", "wifipass": "12345678",
                "wifichan": "6", "wifiauth": "4", "wifibrocast": True}}
        return {"reply": "ok"}


class CliTest(unittest.TestCase):
    def setUp(self):
        self.adb = FakeAdb()
        self.api = FakeApi()
        self._make_patch = mock.patch.object(
            cli, "_make", return_value=(config.Config(), self.adb, self.api)
        )
        self._make_patch.start()
        self.addCleanup(self._make_patch.stop)

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_status_json_is_valid(self):
        code, out, _ = self.run_cli(["status", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["network_type"], "LTE")
        self.assertEqual(data["netmode"], "1")
        self.assertTrue(data["adb_ok"])

    def test_ussd_send_without_code_exits_2(self):
        code, _, err = self.run_cli(["ussd", "send"])
        self.assertEqual(code, 2)
        self.assertIn("الكود", err)

    def test_sms_list_json_and_unread_filter(self):
        code, out, _ = self.run_cli(["sms", "list", "--unread", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["id"], 2)

    def test_device_reboot_requires_yes(self):
        code, _, err = self.run_cli(["device", "reboot"])
        self.assertEqual(code, 2)
        self.assertIn("--yes", err)
        self.assertFalse(hasattr(self.adb, "rebooted"))

    def test_net_set_maps_lte_to_1(self):
        code, _, _ = self.run_cli(["net", "set", "lte"])
        self.assertEqual(code, 0)
        self.assertIn(("setnetworkmode", {"netmode": "1"}), self.api.calls)

    def test_wifi_set_keeps_other_fields(self):
        code, out, _ = self.run_cli(["wifi", "set", "NewSSID", "12345678"])
        self.assertEqual(code, 0)
        cmd, params = [c for c in self.api.calls if c[0] == "setwifiinfo"][0]
        self.assertEqual(params["wifissid"], "NewSSID")
        self.assertEqual(params["wifipass"], "12345678")
        self.assertEqual(params["wifichan"], "6")
        self.assertIn("قطع", out)

    def test_wifi_set_rejects_short_password(self):
        code, _, err = self.run_cli(["wifi", "set", "NewSSID", "short"])
        self.assertEqual(code, 2)
        self.assertIn("8", err)

    def test_wifi_set_rejects_empty_ssid(self):
        code, _, err = self.run_cli(["wifi", "set", "", "12345678"])
        self.assertEqual(code, 2)
        self.assertIn("اسم الشبكة", err)

    def test_config_set_writes_private_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            with mock.patch.object(config, "CONFIG_PATH", path):
                code, _, _ = self.run_cli(
                    ["config", "set", "--pass", "secret", "--serial", "XYZ"]
                )
                self.assertEqual(code, 0)
                self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
                data = json.loads(path.read_text())
                self.assertEqual(data["admin_pass"], "secret")
                self.assertEqual(data["serial"], "XYZ")


class MakeFailureTest(unittest.TestCase):
    def test_discovery_failure_is_reported_in_arabic(self):
        err = io.StringIO()
        with mock.patch.object(cli, "_make",
                               side_effect=cli.MifiError("لا يوجد جهاز")), \
             redirect_stderr(err):
            code = cli.main(["status"])
        self.assertEqual(code, 1)
        self.assertIn("خطأ", err.getvalue())


class MakeTest(unittest.TestCase):
    def test_make_discovers_serial_when_missing(self):
        with mock.patch.object(cli.config, "load",
                               return_value=config.Config()), \
             mock.patch.object(cli, "discover", return_value="XYZ") as d:
            cfg, adb, api = cli._make()
        self.assertEqual(cfg.serial, "XYZ")
        d.assert_called_once()


if __name__ == "__main__":
    unittest.main()
