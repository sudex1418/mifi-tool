"""Configuration and cache locations.

The admin password lives only in ~/.config/mifi_tool/config.json (mode 600)
or in the MIFI_PASS environment variable. It is never printed or committed.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "mifi_tool" / "config.json"
CACHE_DIR = Path.home() / ".cache" / "mifi_tool"


@dataclass
class Config:
    serial: str = ""
    host: str = "127.0.0.1"
    local_port: int = 8099
    remote_port: int = 8000
    admin_user: str = "admin"
    admin_pass: str = ""
    api_timeout: float = 8.0


def config_dir() -> Path:
    return CONFIG_PATH.parent


def load() -> Config:
    cfg = Config()
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    known = {f.name for f in fields(Config)}
    for key, value in raw.items():
        if key in known and value is not None:
            setattr(cfg, key, value)
    env_pass = os.environ.get("MIFI_PASS")
    if env_pass:
        cfg.admin_pass = env_pass
    return cfg


def save(cfg: Config) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_PATH.parent, 0o700)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(asdict(cfg), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG_PATH)
