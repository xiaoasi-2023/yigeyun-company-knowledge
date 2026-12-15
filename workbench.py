"""Manage the native Windows knowledge workbench without a system installation."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

from workbench.common import ASSETS, BRIDGE_PORT, BRIDGE_URL, PORTAL_URL, ROOT, SOURCE, STATE, WEB_PORT, WEB_URL, local_config, save_json

PROCESSES = STATE / "processes.json"
PYTHON = Path(sys.executable)
BACKEND = ASSETS / "bin/WeKnora-lite.exe"


def process_identity(pid):
    """Creation time prevents a recycled PID from authorizing termination."""
    if os.name != "nt":
        raise RuntimeError("This launcher targets the current Windows installation")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return None
    try:
        length = wintypes.DWORD(32768)
        name = ctypes.create_unicode_buffer(length.value)
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(length)):
            return None
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        return {"pid": int(pid), "image": str(Path(name.value).resolve()),
                "created": (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime}
    finally:
        kernel.CloseHandle(handle)


def owned(entry):
    return bool(entry and process_identity(entry["pid"]) == entry)


def read_processes():
    return json.loads(PROCESSES.read_text(encoding="utf-8")) if PROCESSES.is_file() else {}


def probe(url):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=2) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def free_port(port):
    with socket.socket() as connection:
        try:
            connection.bind(("127.0.0.1", port))
        except OSError:
            raise RuntimeError(f"Port {port} is occupied by a different process") from None


def backend_environment(config):
    environment = os.environ.copy()
    # Do not inherit unrelated application storage or model credentials.
    for key in list(environment):
        if key.startswith(("OPENAI_", "REDIS_", "DB_", "DOCREADER_", "LANGFUSE_", "COS_", "MINIO_", "YIGE_KNOWLEDGE_RELAY_", "YIGE_KNOWLEDGE_CONTROL_")):
            environment.pop(key)
    environment.update({
        "GIN_MODE": "release", "LOG_LEVEL": "warn", "SERVER_HOST": "127.0.0.1", "SERVER_PORT": str(WEB_PORT),
        "DB_DRIVER": "sqlite", "DB_PATH": str(STATE / "data/weknora.db"), "RETRIEVE_DRIVER": "sqlite",
        "STORAGE_TYPE": "local", "LOCAL_STORAGE_BASE_DIR": str(STATE / "data/files"),
        "STREAM_MANAGER_TYPE": "memory", "SYSTEM_AES_KEY": config["aes_key"], "JWT_SECRET": config["jwt_secret"],
        "NEO4J_ENABLE": "false", "ENABLE_GRAPH_RAG": "false", "WEKNORA_SANDBOX_MODE": "disabled",
        "CONCURRENCY_POOL_SIZE": "2", "WEKNORA_WIKI_ASYNQ_CONCURRENCY": "1", "GOMAXPROCS": "2",
        "GOMEMLIMIT": "1400MiB", "DOCREADER_TRANSPORT": "http",
        "DOCREADER_ADDR": BRIDGE_URL + "/parser/" + config["parser_token"],
        "WEKNORA_WEB_DIR": str(SOURCE / "frontend/dist"), "FRONTEND_BASE_URL": PORTAL_URL,
        "PROJECT_BRIDGE_TOKEN": config["gateway_token"], "PROJECT_OWNER_EMAIL": config["email"],
        "PROJECT_HARNESS_FRAME_ENABLED": "0",
        "SSRF_WHITELIST": "127.0.0.1,localhost", "WEKNORA_BOOTSTRAP_SYSTEM_ADMIN_EMAIL": config["email"],
        "DISABLE_REGISTRATION": "true" if config.get("registered") else "false",
    })
    return environment


def launch(name, args, cwd, environment):
    (STATE / "logs").mkdir(parents=True, exist_ok=True)
    with (STATE / f"logs/{name}.log").open("ab", buffering=0) as output:
        child = subprocess.Popen([str(a) for a in args], cwd=cwd, env=environment,
                                 stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(0.4)
    entry = process_identity(child.pid)
    if child.poll() is not None or not entry:
        raise RuntimeError(f"{name} did not start; inspect state/workbench/logs/{name}.log locally")
    return entry


def await_service(name, entry, url):
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        if not owned(entry):
            raise RuntimeError(f"{name} exited; inspect its local log")
        if probe(url):
            return
        time.sleep(0.5)
    raise RuntimeError(f"{name} is still starting; inspect its local log")


def api(method, path, *, payload=None, token=None):
    request = urllib.request.Request(WEB_URL + "/api/v1" + path, method=method,
                                     data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
                                     headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=30) as response:
            value = json.load(response)
            if value.get("success") is False:
                raise RuntimeError(f"Workbench API rejected {method} {path}")
            return value
    except urllib.error.HTTPError as exc:
        # Error bodies may contain source text or tokens, so keep them out of console output.
        raise RuntimeError(f"Workbench API returned HTTP {exc.code} for {method} {path}") from None


def setup(config):
    from model_api import DEFAULT_PROFILE, ResponsesClient

    credentials = {key: config[key] for key in ("email", "password")}
    if not config.get("registered"):
        try:
            api("POST", "/auth/login", payload=credentials)
        except RuntimeError:
            api("POST", "/auth/register", payload={**credentials, "username": config["username"]})
        config["registered"] = True
        save_json(STATE / "local.json", config)
    token = api("POST", "/auth/login", payload=credentials)["token"]

    bases = api("GET", "/knowledge-bases", token=token)["data"]
    if isinstance(bases, dict):
        bases = bases.get("items", [])
    saved = config.get("knowledge_bases", {}).get("company")
    company = next((item for item in bases if item["id"] == saved), None)
    if company is None:
        company = next((item for item in bases if item["name"] == "Company documents"), None)
    if company is None:
        company = api("POST", "/knowledge-bases", token=token, payload={
            "name": "Company documents",
            "description": "Local documents and reviewed company knowledge",
            "type": "document",
            "indexing_strategy": {"vector_enabled": False, "keyword_enabled": False,
                                  "wiki_enabled": True, "graph_enabled": False},
            "chunking_config": {"chunk_size": 1800, "chunk_overlap": 100, "parser_engine_rules": [
                {"file_types": ["pdf", "xlsx", "png", "jpg", "jpeg", "webp", "bmp", "tiff"],
                 "engine": "project_local"},
            ]},
            "vlm_config": {"enabled": False},
        })["data"]
    config.setdefault("knowledge_bases", {})["company"] = company["id"]

    if DEFAULT_PROFILE.is_file():
        profile = ResponsesClient(DEFAULT_PROFILE).profile
        label = "Company model"
        models = api("GET", "/models", token=token).get("data", [])
        model = next((item for item in models if item["display_name"] == label
                      and item["type"] == "KnowledgeQA"), None)
        parameters = {"base_url": BRIDGE_URL, "api_key": config["gateway_token"],
                      "provider": "openai", "supports_vision": False, "context_window": 64000,
                      "max_output_tokens": 8000, "max_concurrency": 2,
                      "spec": {"api": "openai-responses", "input": ["text"]}}
        model_info = {"name": profile["model"], "display_name": label, "type": "KnowledgeQA",
                      "source": "remote", "parameters": parameters}
        if model is None:
            model = api("POST", "/models", token=token, payload=model_info)["data"]
        else:
            api("PUT", "/models/" + model["id"], token=token, payload=model_info)
        config["KnowledgeQA_model_id"] = model["id"]
        api("PUT", "/tenants/kv/default-settings", token=token, payload={
            "chat_model_id": model["id"], "utility_model_id": model["id"],
            "vlm_model_id": "", "embedding_model_id": "", "rerank_model_id": "", "asr_model_id": "",
        })
        for identifier in ("builtin-smart-reasoning", "builtin-wiki-researcher"):
            agent = api("GET", "/agents/" + identifier, token=token)["data"]
            agent_config = agent["config"]
            agent_config.update(model_id=model["id"], kb_selection_mode="selected",
                                knowledge_bases=[company["id"]], allowed_tools=[
                                    "wiki_search", "wiki_read_page", "read_document"],
                                web_search_enabled=False, mcp_selection_mode="none",
                                skills_selection_mode="none")
            api("PUT", "/agents/" + identifier, token=token, payload={
                "name": agent["name"], "description": agent.get("description", ""), "config": agent_config,
            })

    config["initialized"] = True
    save_json(STATE / "local.json", config)
    account = f"URL: {WEB_URL}\nAccount: {config['email']}\nPassword: {config['password']}\n"
    (STATE / "local-login.txt").write_text(account, encoding="utf-8")


def start(open_browser=False):
    if not BACKEND.is_file() or not PYTHON.is_file() or not (SOURCE / "frontend/dist/index.html").is_file():
        raise RuntimeError("Native backend, Python environment or frontend build is missing; run setup-workbench.ps1 first")
    config = local_config(create=True)
    (STATE / "data/files").mkdir(parents=True, exist_ok=True)
    entries = read_processes()
    if not owned(entries.get("bridge")):
        free_port(BRIDGE_PORT)
        entries["bridge"] = launch("bridge", [PYTHON, "-m", "uvicorn", "workbench.bridge:create_company_app", "--factory", "--host", "127.0.0.1",
                                               "--port", BRIDGE_PORT, "--no-access-log", "--log-level", "warning"], ROOT, os.environ.copy())
        save_json(PROCESSES, entries)
    await_service("bridge", entries["bridge"], BRIDGE_URL + "/health")
    if not owned(entries.get("weknora")):
        free_port(WEB_PORT)
        entries["weknora"] = launch("weknora", [BACKEND], SOURCE, backend_environment(config))
        save_json(PROCESSES, entries)
    await_service("weknora", entries["weknora"], WEB_URL + "/api/v1/auth/config")
    if not config.get("initialized"):
        setup(config)
    if open_browser:
        webbrowser.open(WEB_URL)
    return {"status": "running", "url": WEB_URL, "account_file": str(STATE / "local-login.txt"),
            "storage": str(STATE / "data")}


def stop():
    entries = read_processes()
    for name in ("weknora", "bridge"):
        entry = entries.get(name)
        if owned(entry):
            # PID and exact creation time/image were checked immediately before terminating our tree.
            subprocess.run(["taskkill", "/PID", str(entry["pid"]), "/T", "/F"], capture_output=True, check=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    save_json(PROCESSES, {})
    return {"status": "stopped", "data_preserved": True}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="本机可视化知识工作台")
    parser.add_argument("command", choices=["start", "status", "stop", "configure"])
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "start":
            result = start(args.open)
        elif args.command == "stop":
            result = stop()
        elif args.command == "configure":
            setup(local_config())
            result = {"status": "configured"}
        else:
            entries = read_processes()
            result = {"url": WEB_URL, "processes": {name: owned(entries.get(name)) for name in ("weknora", "bridge")},
                      "web_ready": probe(WEB_URL + "/api/v1/auth/config"), "bridge_ready": probe(BRIDGE_URL + "/health"),
                      "project_ready": probe(WEB_URL + "/platform/project/network")}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
