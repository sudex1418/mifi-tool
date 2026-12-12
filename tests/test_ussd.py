import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mifi import ussd
from mifi.config import Config
from mifi.errors import ApiDead, UssdError

XML_BAL = (
    '<node text="Balance: 500.07" bounds="[0,0][100,40]"/>'
    '<node text="Connection problem or invalid MMI code." '
    'bounds="[0,45][100,60]"/>'
    '<node text="OK" bounds="[0,80][100,100]"/>'
)
XML_MENU = (
    '<node text="1.الخيار الأول&#10;2.الخيار الثاني" '
    'bounds="[0,0][100,20]"/>'
    '<node text="Cancel" bounds="[0,80][40,100]"/>'
    '<node text="Send" bounds="[60,80][100,100]"/>'
)


class FakeApi:
    def __init__(self, adb=None, original="1"):
        self.calls = []
        self.original = original
        self.adb = adb

    def call(self, cmdid, params=None, timeout=None):
        self.calls.append((cmdid, params))
        if cmdid == "getnetworkmode":
            return {"reply": "ok", "params": {"netmode": self.original}}
        if cmdid == "setnetworkmode" and self.adb is not None:
            self.original = str(params.get("netmode"))
            self.adb.net = "HSPA" if self.original == "2" else "LTE"
        return {"reply": "ok"}


class FakeAdb:
    def __init__(self, net="HSPA", dumps=None, log="UNSOL_ON_USSD 0\n"):
        self.net = net
        self.dumps = list(dumps or [XML_BAL])
        self.log = log
        self.calls = []

    def prop(self, name):
        if name == "gsm.network.type":
            return self.net
        if name == "gsm.sim.state":
            return "READY"
        return ""

    def shell(self, cmd, timeout=20.0):
        self.calls.append(cmd)
        if "uiautomator dump" in cmd:
            return ""
        if cmd.startswith("cat /sdcard/ussd.xml"):
            if len(self.dumps) > 1:
                return self.dumps.pop(0)
            return self.dumps[0]
        if cmd.startswith("logcat"):
            return self.log
        return ""


class UssdParseTest(unittest.TestCase):
    def test_parse_balance_dialog(self):
        text, interactive = ussd.parse_dialog(XML_BAL)
        self.assertIn("500.07", text)
        self.assertNotIn("Connection problem", text)
        self.assertFalse(interactive)

    def test_parse_interactive_dialog(self):
        text, interactive = ussd.parse_dialog(XML_MENU)
        self.assertIn("الخيار", text)
        self.assertTrue(interactive)

    def test_parse_empty_dialog(self):
        self.assertEqual(ussd.parse_dialog(""), ("", False))

    def test_mode_from_log(self):
        log = "[4255]> SEND_USSD *******\n[UNSL]< UNSOL_ON_USSD 1\n"
        self.assertEqual(ussd.parse_mode(log), 1)

    def test_mode_missing(self):
        self.assertIsNone(ussd.parse_mode("nothing here"))


class UssdFlowTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pending = Path(self.tmp.name) / "pending.json"
        self.patches = [
            mock.patch.object(ussd, "PENDING_PATH", self.pending),
            mock.patch("mifi.ussd.time.sleep"),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def _clock(self, ticks=1):
        # monotonic must advance across mocked sleeps
        counter = {"t": 0.0}
        def now():
            counter["t"] += ticks
            return counter["t"]
        return mock.patch("mifi.ussd.time.monotonic", side_effect=now)

    def _api(self, adb, original="1"):
        return FakeApi(adb=adb, original=original)

    def test_send_rejects_shell_metacharacters(self):
        adb = FakeAdb(net="LTE")
        api = self._api(adb)
        with self.assertRaises(UssdError):
            ussd.send(self.cfg, adb, api, "*000#; reboot")
        self.assertEqual(adb.calls, [])
        self.assertFalse(self.pending.exists())

    def test_reply_rejects_control_characters(self):
        adb = FakeAdb(net="HSPA", dumps=[XML_MENU])
        api = self._api(adb)
        self.pending.write_text(json.dumps({
            "action": "ussd", "original_netmode": "1",
            "code": "*000#", "dialog_open": True,
        }))
        with self.assertRaises(UssdError):
            ussd.reply(self.cfg, adb, api, "1\nreboot")
        self.assertEqual(adb.calls, [])

    def test_send_repairs_a_crashed_switch_before_starting(self):
        adb = FakeAdb(net="HSPA")
        api = self._api(adb, original="1")
        self.pending.write_text(json.dumps({
            "action": "ussd", "original_netmode": "1",
            "code": "*000#", "dialog_open": False,
        }))
        with self._clock():
            ussd.send(self.cfg, adb, api, "*000#")
        modes = [p for c, p in api.calls if c == "setnetworkmode"]
        self.assertEqual(modes[0], {"netmode": "1"})
        self.assertEqual(modes[-1], {"netmode": "1"})
        self.assertFalse(self.pending.exists())

    def test_send_refuses_while_an_interactive_session_is_open(self):
        adb = FakeAdb(net="HSPA")
        api = self._api(adb, original="1")
        self.pending.write_text(json.dumps({
            "action": "ussd", "original_netmode": "1",
            "code": "*000#", "dialog_open": True,
        }))
        with self.assertRaises(UssdError):
            ussd.send(self.cfg, adb, api, "*000#")
        self.assertEqual(adb.calls, [])
        self.assertTrue(self.pending.exists())

    def test_send_balance_restores_lte_and_closes(self):
        adb = FakeAdb(net="LTE", dumps=[XML_BAL],
                      log="[UNSL]< UNSOL_ON_USSD 0")
        api = self._api(adb)
        with self._clock():
            res = ussd.send(self.cfg, adb, api, "*000#")
        self.assertIn("500.07", res.text)
        self.assertFalse(res.interactive)
        self.assertEqual(res.mode, 0)
        self.assertIn(("setnetworkmode", {"netmode": "2"}), api.calls)
        self.assertIn(("setnetworkmode", {"netmode": "1"}), api.calls)
        self.assertTrue(any("keyevent 4" in c for c in adb.calls))
        self.assertFalse(self.pending.exists())

    def test_send_interactive_stays_open_and_keeps_3g(self):
        adb = FakeAdb(net="LTE", dumps=[XML_MENU],
                      log="[UNSL]< UNSOL_ON_USSD 1")
        api = self._api(adb)
        with self._clock():
            res = ussd.send(self.cfg, adb, api, "*001#")
        self.assertTrue(res.interactive)
        self.assertEqual(adb.net, "HSPA")
        self.assertNotIn(("setnetworkmode", {"netmode": "1"}), api.calls)
        self.assertFalse(any("keyevent 4" in c for c in adb.calls))
        data = json.loads(self.pending.read_text())
        self.assertTrue(data["dialog_open"])
        self.assertEqual(data["original_netmode"], "1")

    def test_send_interactive_with_cancel_closes_and_restores(self):
        adb = FakeAdb(net="LTE", dumps=[XML_MENU],
                      log="[UNSL]< UNSOL_ON_USSD 1")
        api = self._api(adb)
        with self._clock():
            ussd.send(self.cfg, adb, api, "*001#", cancel=True)
        self.assertEqual(adb.net, "LTE")
        self.assertIn(("setnetworkmode", {"netmode": "1"}), api.calls)
        self.assertTrue(any("keyevent 4" in c for c in adb.calls))
        self.assertFalse(self.pending.exists())

    def test_send_on_lte_failure_raises_and_restores(self):
        adb = FakeAdb(net="LTE", dumps=[XML_BAL],
                      log="[UNSL]< UNSOL_ON_USSD 2")
        api = self._api(adb)
        with self._clock():
            with self.assertRaises(UssdError):
                ussd.send(self.cfg, adb, api, "*000#")
        self.assertIn(("setnetworkmode", {"netmode": "1"}), api.calls)
        self.assertFalse(self.pending.exists())

    def test_send_fails_when_never_switches_to_cs(self):
        adb = FakeAdb(net="LTE", dumps=[XML_BAL])
        adb.net = "LTE"  # setnetworkmode doesn't change it in this fake
        api = FakeApi(adb=None, original="1")

        with self._clock(ticks=10):
            with self.assertRaises(UssdError):
                ussd.send(self.cfg, adb, api, "*000#")
        self.assertFalse(self.pending.exists())

    def test_reply_completes_and_restores(self):
        adb = FakeAdb(net="LTE", dumps=[XML_MENU],
                      log="[UNSL]< UNSOL_ON_USSD 1")
        api = self._api(adb)
        with self._clock():
            ussd.send(self.cfg, adb, api, "*001#")
        adb.dumps = [XML_MENU, XML_BAL]
        adb.log = "[UNSL]< UNSOL_ON_USSD 0"
        with self._clock():
            res = ussd.reply(self.cfg, adb, api, "1")
        self.assertIn("500.07", res.text)
        self.assertFalse(res.interactive)
        self.assertEqual(adb.net, "LTE")
        self.assertTrue(any(c.startswith("input text") for c in adb.calls))
        self.assertTrue(any(c.startswith("input tap") for c in adb.calls))
        self.assertFalse(self.pending.exists())

    def test_reply_honours_keep_3g_from_the_journal(self):
        adb = FakeAdb(net="HSPA", dumps=[XML_MENU, XML_BAL])
        api = self._api(adb, original="1")
        self.pending.write_text(json.dumps({
            "action": "ussd", "original_netmode": "1",
            "code": "*000#", "dialog_open": True, "keep_3g": True,
        }))
        with self._clock():
            ussd.reply(self.cfg, adb, api, "1")
        self.assertEqual(adb.net, "HSPA")
        self.assertFalse(self.pending.exists())

    def test_reply_without_session_raises(self):
        adb = FakeAdb()
        with self.assertRaises(UssdError):
            ussd.reply(self.cfg, adb, FakeApi(adb=adb), "1")

    def test_cancel_restores_from_journal(self):
        adb = FakeAdb(net="HSPA", dumps=[XML_MENU])
        api = self._api(adb)
        self.pending.write_text(json.dumps({
            "action": "ussd", "original_netmode": "1",
            "code": "*001#", "dialog_open": True,
        }))
        with self._clock():
            ussd.cancel(self.cfg, adb, api)
        self.assertEqual(adb.net, "LTE")
        self.assertFalse(self.pending.exists())

    def test_cancel_clears_journal_when_already_lte_and_api_dead(self):
        class DeadApi:
            def call(self, *args, **kwargs):
                raise ApiDead("down")

        adb = FakeAdb(net="LTE", dumps=[XML_MENU])
        self.pending.write_text(json.dumps({
            "action": "ussd", "original_netmode": "1",
            "code": "*001#", "dialog_open": True,
        }))
        with self._clock():
            ussd.cancel(self.cfg, adb, DeadApi())
        self.assertFalse(self.pending.exists())


if __name__ == "__main__":
    unittest.main()
