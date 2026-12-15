"""Paths and persistent local configuration; never contains supplier credentials."""
from __future__ import annotations

import json
from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state/workbench"
ASSETS = STATE
SOURCE = STATE / "vendor/WeKnora-0.9.0"
CONFIG = STATE / "local.json"
WEB_PORT = 18965
BRIDGE_PORT = 18966
WEB_URL = f"http://127.0.0.1:{WEB_PORT}"
BRIDGE_URL = f"http://127.0.0.1:{BRIDGE_PORT}"
PORTAL_URL = WEB_URL
PROJECT_URL = PORTAL_URL + "/platform/project/network"


def save_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def local_config(*, create=False):
    if CONFIG.is_file():
        result = json.loads(CONFIG.read_text(encoding="utf-8"))
        if result.get("schema_version") != 1:
            raise ValueError("Unsupported local configuration")
        return result
    if not create:
        raise FileNotFoundError("Run workbench.py start first")
    result = {
        "schema_version": 1,
        "gateway_token": secrets.token_urlsafe(32),
        "parser_token": secrets.token_urlsafe(32),
        "jwt_secret": secrets.token_hex(32),
        "aes_key": secrets.token_hex(16),
        "email": "owner@company-knowledge.local",
        "password": secrets.token_urlsafe(20),
        "username": "依格云公司知识库",
    }
    save_json(CONFIG, result)
    return result
