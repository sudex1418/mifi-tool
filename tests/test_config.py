import os
import tempfile
import unittest
from unittest import mock

from mifi import config


class ConfigTest(unittest.TestCase):
    def test_defaults_when_missing(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(config, "CONFIG_PATH", config.Path(d) / "config.json"), \
             mock.patch.object(config, "CACHE_DIR", config.Path(d) / "cache"):
            cfg = config.load()
            self.assertEqual(cfg.serial, "")
            self.assertEqual(cfg.host, "127.0.0.1")
            self.assertEqual(cfg.local_port, 8099)
            self.assertEqual(cfg.remote_port, 8000)
            self.assertEqual(cfg.admin_user, "admin")

    def test_save_is_private_and_roundtrips(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(config, "CONFIG_PATH", config.Path(d) / "config.json"), \
             mock.patch.object(config, "CACHE_DIR", config.Path(d) / "cache"):
            cfg = config.load()
            cfg.admin_pass = "x"
            config.save(cfg)
            self.assertEqual(oct(os.stat(config.CONFIG_PATH).st_mode & 0o777), "0o600")
            self.assertEqual(config.load().admin_pass, "x")

    def test_env_password_overrides_file(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(config, "CONFIG_PATH", config.Path(d) / "config.json"), \
             mock.patch.object(config, "CACHE_DIR", config.Path(d) / "cache"), \
             mock.patch.dict(os.environ, {"MIFI_PASS": "from-env"}):
            cfg = config.load()
            self.assertEqual(cfg.admin_pass, "from-env")


if __name__ == "__main__":
    unittest.main()
