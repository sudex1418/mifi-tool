import subprocess
import unittest
from unittest import mock

from mifi.adb import Adb, discover
from mifi.config import Config
from mifi.errors import AdbDown, MifiError


def fake_run(returncode=0, stdout="", stderr=""):
    return mock.Mock(returncode=returncode, stdout=stdout, stderr=stderr)


class AdbTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config()

    def test_uptime_parses_first_field(self):
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run(stdout="123.45 999.0\n")
            self.assertAlmostEqual(Adb(self.cfg).uptime(), 123.45)

    def test_ensure_device_raises_after_timeout(self):
        with mock.patch("subprocess.run") as r, mock.patch("time.sleep"):
            r.return_value = fake_run(returncode=1, stderr="device offline")
            with self.assertRaises(AdbDown):
                Adb(self.cfg).ensure_device(wait_s=0.3)

    def test_ensure_device_passes_when_state_is_device(self):
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run(stdout="device\n")
            Adb(self.cfg).ensure_device(wait_s=1.0)
            self.assertIn("get-state", " ".join(r.call_args.args[0]))

    def test_ensure_forward_runs_forward(self):
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run()
            Adb(self.cfg).ensure_forward()
            joined = " ".join(r.call_args.args[0])
            self.assertIn("forward", joined)
            self.assertIn("tcp:8099", joined)
            self.assertIn("tcp:8000", joined)

    def test_prop_strips_crlf(self):
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run(stdout="LTE\r\n")
            self.assertEqual(Adb(self.cfg).prop("gsm.network.type"), "LTE")

    def test_run_raises_adbdown_on_nonzero(self):
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run(returncode=1, stderr="error: no devices")
            with self.assertRaises(AdbDown):
                Adb(self.cfg).shell("true")

    def test_missing_adb_binary_is_adbdown(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("adb")):
            with self.assertRaises(AdbDown):
                Adb(self.cfg).shell("true")

    def test_timeout_is_adbdown(self):
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("adb", 1)):
            with self.assertRaises(AdbDown):
                Adb(self.cfg).shell("true", timeout=1)

    def test_run_omits_serial_when_unset(self):
        cfg = Config()
        cfg.serial = ""
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run(stdout="")
            Adb(cfg).shell("true")
        self.assertEqual(r.call_args.args[0], ["adb", "shell", "true"])

    def test_discover_single_device(self):
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run(
                stdout="List of devices attached\nABC123\tdevice\n"
            )
            self.assertEqual(discover(), "ABC123")

    def test_discover_rejects_multiple_devices(self):
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run(
                stdout="List of devices attached\nA\tdevice\nB\tdevice\n"
            )
            with self.assertRaises(MifiError):
                discover()

    def test_discover_raises_when_no_device(self):
        with mock.patch("subprocess.run") as r:
            r.return_value = fake_run(
                stdout="List of devices attached\nA\toffline\n"
            )
            with self.assertRaises(AdbDown):
                discover()


if __name__ == "__main__":
    unittest.main()
